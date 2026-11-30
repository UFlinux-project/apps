#!/bin/sh
# The software centre's training workload, for every stage of the PGO+BOLT pipeline.
#
# Usage: sh uflinux-software-pgo-train.sh <binary>
#
# The role comes from the binary's own name, because the three stages of one binary differ only
# by a suffix: `uflinux-software-refresh`, `…-refresh-bolt-instrumented`, `…-refresh-bolt-optimized`
# are the headless workload, and `uflinux-software` and its two suffixed siblings are the GUI one.
# The same file is used to check the finished executable after BOLT has rewritten it, which is the
# only reason the pipeline is allowed to publish it.
#
# Everything is in a scratch tree: the refresh writes its catalogue and index there, the store
# reads them back from the same place, and neither touches the build user's home.
set -eu

binary=$(realpath "$1")
name=$(basename "$binary")
if [ "${2:-}" != --session ]; then
	exec dbus-run-session sh "$0" "$binary" --session
fi

scratch=$(mktemp -d)
compositor=
app=
cleanup() {
	status=$?
	if [ "$status" -ne 0 ]; then
		cat "$scratch/store.log" "$scratch/compositor.log" "$scratch/refresh.log" >&2 || :
	fi
	[ -z "$app" ] || kill "$app" 2>/dev/null || :
	[ -z "$compositor" ] || kill "$compositor" 2>/dev/null || :
	rm -rf "$scratch"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

export HOME="$scratch/home"
export XDG_RUNTIME_DIR="$scratch/runtime"
export XDG_CONFIG_HOME="$scratch/config"
export XDG_DATA_HOME="$scratch/data"
export XDG_CACHE_HOME="$scratch/cache"
export XDG_DATA_DIRS="$scratch/data"
export UFLINUX_SOFTWARE_CACHE_DIR="$scratch/cache/uflinux-software"
# The private session bus stands in for the system bus. The helper is not installed and cannot be
# activated by a user build, so the store's first D-Bus call fails, which is the path a machine
# without the helper takes - and the one worth having in the profile, because it is the one that
# runs on a machine where polkit has not been configured.
export DBUS_SYSTEM_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-}"
export WAYLAND_DISPLAY=wayland-0
export WLR_BACKENDS=headless WLR_RENDERER=pixman
export GDK_BACKEND=wayland GSK_RENDERER=cairo GTK_A11Y=none
mkdir -p "$HOME" "$XDG_RUNTIME_DIR" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME"
chmod 700 "$XDG_RUNTIME_DIR"

# A refresh is the store's own heaviest CPU: two indexes parsed, 28,000 entries merged, the
# catalogue and the Tantivy index written. It is also what gives the GUI something to draw.
train_refresh() {
	timeout 300 "$binary" refresh >"$scratch/refresh.log" 2>&1 ||
		echo "training: the first refresh did not finish; profiling what it managed" >&2
	# `--json` twice over: the offline rebuild is a second pass over the same parse, merge and
	# write code, and the entry count is the one number that says the profile is not empty.
	offline=$(timeout 300 "$binary" refresh --offline --json 2>&1) || true
	entries=$(printf '%s' "$offline" | sed -n 's/.*"entries":\([0-9][0-9]*\).*/\1/p')
	if [ "${entries:-0}" -lt 1000 ]; then
		echo "training: only ${entries:-0} catalogue entries built, so the profile would be" \
			"thin: is /etc/apk/repositories reachable from this build?" >&2
		exit 1
	fi
	timeout 60 "$binary" status >"$scratch/status.log" 2>&1 || true
	timeout 60 "$binary" status --json >"$scratch/status.log" 2>&1 || true
	echo "headless training profiled $entries catalogue entries: $binary"
}

# The GUI, on a private bus and a headless compositor, driven over the window's exported action
# group. Every interaction the person has: type a query, widen the list, refresh, follow a link.
train_gui() {
	seeder=${UFLINUX_SOFTWARE_TRAIN_REFRESH:-}
	if [ -z "$seeder" ] || [ ! -x "$seeder" ]; then
		echo "training: no refresh binary to seed a catalogue with ($seeder)" >&2
		exit 1
	fi
	timeout 300 "$seeder" refresh >"$scratch/refresh.log" 2>&1 || {
		echo "training: could not build a catalogue to show, so the GUI would profile" \
			"an empty store" >&2
		exit 1
	}

	labwc -C "$XDG_CONFIG_HOME" >"$scratch/compositor.log" 2>&1 &
	compositor=$!
	waited=0
	while [ ! -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; do
		waited=$((waited + 1))
		if [ "$waited" -ge 100 ] || ! kill -0 "$compositor" 2>/dev/null; then
			cat "$scratch/compositor.log" >&2
			exit 1
		fi
		sleep 0.1
	done

	path=/org/uflinux/Software/window/1
	call() {
		method=$1
		shift
		gdbus call --session --dest org.uflinux.Software --object-path "$path" \
			--method "org.gtk.Actions.$method" "$@" >/dev/null
	}
	activate() {
		call Activate "$1" "${2:-[]}" '{}'
	}

	# Three launch shapes, because a person arrives in three ways and the store answers each with
	# a different page: no argument at all is the Explore list, `--show` is one component's page,
	# and a bare link is what a desktop's scheme handler sends. The unknown id is on purpose: an
	# id the catalogue does not have becomes a sentence rather than an empty page, and that is a
	# path nobody would think to train on and one that is easy to break.
	for shape in explore shown link; do
		case $shape in
			explore) set -- ;;
			shown) set -- --show org.gnome.Calculator ;;
			link) set -- "appstream://org.example.NotInAnyCatalogue" ;;
		esac
		timeout 60 "$binary" "$@" >"$scratch/store.log" 2>&1 &
		app=$!
		waited=0
		until actions=$(gdbus call --session --dest org.uflinux.Software --object-path "$path" \
			--method org.gtk.Actions.List 2>/dev/null); do
			waited=$((waited + 1))
			if [ "$waited" -ge 100 ] || ! kill -0 "$app" 2>/dev/null; then
				echo "training: could not reach $path on the session bus ($shape): $binary" >&2
				app=
				cat "$scratch/store.log" >&2
				exit 1
			fi
			sleep 0.1
		done
		# Not politeness: an action the window does not export is answered by nothing at all, so
		# a renamed action would train a profile of the process starting up and exiting.
		for action in search refresh show-all focus-search; do
			case "$actions" in
				*"'$action'"*) ;;
				*)
					echo "training: the window does not export a '$action' action: $actions" >&2
					exit 1
					;;
			esac
		done

		sleep 1
		# A query that matches, one that matches nothing, and the way back to the whole list: the
		# three answers the list has to be able to make, through the debounce that turns keystrokes
		# into one query and the generation counter that drops a late answer.
		for query in fire zzzz-nothing ""; do
			activate search "[<'$query'>]"
			sleep 1
		done
		activate show-all
		sleep 1
		# The refresh is the workload that has a D-Bus round trip in it, and it is the one the
		# autostart entry runs on every login.
		activate refresh
		sleep 2
		activate focus-search
		sleep 1

		# A normal exit, because the LLVM and BOLT atexit hooks are what flush the profile: a
		# killed process leaves a build that compiled three times and measured nothing.
		gapplication quit org.uflinux.Software
		if ! wait "$app"; then
			echo "training: the store did not exit cleanly ($shape)" >&2
			app=
			cat "$scratch/store.log" >&2
			exit 1
		fi
		app=
	done
	echo "GUI training passed: $binary"
}

case "$name" in
	uflinux-software-refresh*) train_refresh ;;
	uflinux-software*) train_gui ;;
	*)
		echo "training: not a binary of this package: $name" >&2
		exit 2
		;;
esac
