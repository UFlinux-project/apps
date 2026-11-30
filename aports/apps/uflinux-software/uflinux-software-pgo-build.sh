#!/bin/sh
# Build the software centre's two shipped executables with PGO followed by BOLT.
#
# Usage: sh uflinux-software-pgo-build.sh [target] [workspace]
#
# The two are `uflinux-software` and `uflinux-software-refresh`. The privileged helper is not
# here: it needs root, the system bus and polkit to do anything at all, so its "training run"
# would be argument parsing, and a binary that answers one request in 15 MiB has no hot loop for
# a profile to find. The recipe builds it plainly, in the ordinary target directory.
#
# Both profile sets live under `<target-dir>/pgo-bolt/<target>/<binary>` so that a plain
# `cargo build` and another architecture's run cannot see them, and the rewritten executables
# are installed over `<target-dir>/release/<name>` only after every one of them has passed its
# workload twice more - the recipe's package() looks in the place it always looked in.
set -eu

target=${1:-$(rustc -vV | sed -n 's/^host: //p')}
root=$(CDPATH='' cd -- "${2:-$PWD}" && pwd)
cd "$root"

case "$target" in
	x86_64-*-linux-* | aarch64-*-linux-*) ;;
	*)
		echo "PGO+BOLT requires an x86_64 or aarch64 Linux target: $target" >&2
		exit 2
		;;
esac
host=$(rustc -vV | sed -n 's/^host: //p')
if [ "$target" != "$host" ]; then
	echo "PGO+BOLT training runs the binaries, so it needs a native build ($host), got $target" >&2
	exit 2
fi
if [ -n "${CARGO_ENCODED_RUSTFLAGS:-}" ]; then
	echo "Use RUSTFLAGS, not CARGO_ENCODED_RUSTFLAGS, with cargo-pgo" >&2
	exit 2
fi
if [ "$(id -u)" -eq 0 ]; then
	echo "PGO+BOLT training must run as an ordinary user: the store writes its cache in \$HOME" >&2
	exit 2
fi
for tool in cargo cargo-pgo llvm-bolt merge-fdata labwc dbus-run-session gdbus gapplication \
	timeout python3 rustc id; do
	command -v "$tool" >/dev/null 2>&1 || {
		echo "PGO+BOLT requires $tool on PATH" >&2
		exit 2
	}
done

here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
# Overridable so the pipeline itself can be tested with a workload that does not need a
# compositor: uflinux-software-pgo-driver.py runs this file end to end against a mock.
train=${UFLINUX_SOFTWARE_PGO_TRAIN:-$here/uflinux-software-pgo-train.sh}
[ -f "$train" ] || {
	echo "PGO+BOLT training script is missing: $train" >&2
	exit 2
}

base=${CARGO_TARGET_DIR:-$root/target}
mkdir -p "$base"
base=$(CDPATH='' cd -- "$base" && pwd)
stage=$base/pgo-bolt/$target
export CARGO_INCREMENTAL=0
# BOLT needs symbols and relocations until its final rewrite; abuild strips the installed
# artifact later, and the workspace profile would otherwise strip these ones.
export CARGO_PROFILE_RELEASE_STRIP=none
# The training run reads the alias table out of the source tree, the same file the package
# installs, so the classifier decides what an application is from the data that ships.
export UFLINUX_SOFTWARE_DATA_DIR="${UFLINUX_SOFTWARE_DATA_DIR:-$root/data}"
# Alpine enables packed relative relocations by default and LLVM 22 BOLT rewrites RELR addends
# wrongly, so the whole pipeline is linked with ordinary RELA relocations. This is appended so
# it wins over the flag abuild puts in front of it without dropping anything else.
RUSTFLAGS="${RUSTFLAGS:-} -Clink-arg=-Wl,-z,nopack-relative-relocs"
# BOLT 22 reads `.warm` inside a legacy Rust symbol name as a split-function suffix, and this
# workspace links tantivy, whose module paths produce exactly those names.
RUSTFLAGS="$RUSTFLAGS -Csymbol-mangling-version=v0"
export RUSTFLAGS
# musl on AArch64 ignores DT_FINI and BOLT prefers it to DT_FINI_ARRAY, so without this the
# instrumented binary never flushes what it collected and the profile is silently empty.
case "$target" in
	aarch64-*-linux-musl*)
		RUSTFLAGS="$RUSTFLAGS -Clink-arg=-Wl,-fini,0"
		export RUSTFLAGS
		;;
esac

cargo pgo info

# The refresh first: the GUI workload needs a catalogue to be pointed at, and it seeds one with
# the binary of the stage it is being run against, so the two profiles always come from builds
# that were instrumented the same way.
for name in uflinux-software-refresh uflinux-software; do
	work=$stage/$name
	rm -rf "$work/pgo-profiles" "$work/bolt-profiles"
	set -- --frozen --target "$target" --target-dir "$work" -p "$name" --bin "$name"
	binary=$work/$target/release/$name
	seeder=$stage/uflinux-software-refresh/$target/release/uflinux-software-refresh

	train_with() {
		# $1 the suffix this stage's binaries carry, $2 the binary to train, $3 the profile file
		# pattern, which only the PGO stage needs because cargo-pgo decides where BOLT's own
		# profiles go. Named apart from the loop's variables: a function in a build script shares
		# its scope, and a `binary=` here would move the path the next call is about to build.
		# Through `env` rather than as a command prefix, so the variables belong to the child.
		suffix=$1
		subject=$2
		pattern=$3
		if [ -n "$pattern" ]; then
			env UFLINUX_SOFTWARE_TRAIN_REFRESH="$seeder$suffix" \
				LLVM_PROFILE_FILE="$pattern" sh "$train" "$subject"
		else
			env UFLINUX_SOFTWARE_TRAIN_REFRESH="$seeder$suffix" sh "$train" "$subject"
		fi
	}

	cargo pgo build -- "$@"
	train_with "" "$binary" "$work/pgo-profiles/$name-%m-%p.profraw"
	# An empty profile directory is the failure mode every one of these guards exists for:
	# a killed process, a binary that could not reach a bus, or a linker flag BOLT disliked
	# all look like a successful build of a binary that was never measured.
	if ! find "$work/pgo-profiles" -name '*.profraw' -type f -size +0c | grep -q .; then
		echo "PGO training produced no profiles for $name" >&2
		exit 1
	fi

	cargo pgo bolt build --with-pgo -- "$@"
	train_with "-bolt-instrumented" "$binary-bolt-instrumented" ""
	if ! find "$work/bolt-profiles/$name" -name '*.fdata' -type f -size +0c | grep -q .; then
		echo "BOLT training produced no profiles for $name" >&2
		exit 1
	fi

	cargo pgo bolt optimize --with-pgo -- "$@"
	train_with "-bolt-optimized" "$binary-bolt-optimized" ""
done

mkdir -p "$base/release"
for name in uflinux-software-refresh uflinux-software; do
	install -m755 "$stage/$name/$target/release/$name-bolt-optimized" "$base/release/$name"
done
echo "PGO+BOLT binaries published into $base/release"
