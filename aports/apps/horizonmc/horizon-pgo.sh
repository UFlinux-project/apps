#!/bin/sh
set -eu

target=$1
work=$2
release=$3
prepare_training=$4
mkdir -p "$work"
rm -rf "$work/pgo-profiles" "$work/bolt-profiles"
binary="$work/$target/release/horizon-official"
rm -f "$binary-bolt-instrumented" "$binary-bolt-optimized"

export CARGO_PROFILE_RELEASE_STRIP=none
export RUSTFLAGS="$RUSTFLAGS -Csymbol-mangling-version=v0 -Clink-arg=-Wl,-z,nopack-relative-relocs"
case "$target" in
	aarch64-*)
		export RUSTFLAGS="$RUSTFLAGS -Clink-arg=-Wl,-fini,0"
		mkdir -p "$work/bolt-shim"
		printf '#!/bin/sh\nexec /usr/lib/llvm23/bin/llvm-bolt --drop-cortex-a53-843419-veneers "$@"\n' \
			>"$work/bolt-shim/llvm-bolt"
		chmod 755 "$work/bolt-shim/llvm-bolt"
		export PATH="$work/bolt-shim:$PATH"
		;;
esac

# Only compiler outputs belong under CARGO_TARGET_DIR (an Actions cache).
scratch=$(mktemp -d /tmp/horizon-training.XXXXXXXX)
compositor=
cleanup() {
	if [ -n "$compositor" ]; then
		kill "$compositor" 2>/dev/null || true
		wait "$compositor" 2>/dev/null || true
	fi
	rm -rf "$scratch" "$work/pgo-profiles" "$work/bolt-profiles"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
set -- --frozen --target "$target" --target-dir "$work" -p horizon-official --bin horizon-official
# Avoid the compiler stack spike when LLVM instruments this large binary.
# "off" disables even local ThinLTO. Both profile-use steps retain ThinLTO.
export CARGO_PROFILE_RELEASE_LTO=thin
echo "Instrumenting Horizon without LTO"
CARGO_PROFILE_RELEASE_LTO=off cargo pgo build -- "$@"

export XDG_RUNTIME_DIR="$scratch/run"
mkdir -m 700 "$XDG_RUNTIME_DIR"
export HORIZON_GRAPHICS_API=vulkan HORIZON_NO_AUDIO=1 HORIZON_TELEMETRY_URL=off
resources="$scratch/resources"
echo "Preparing pinned Horizon resources for PGO and BOLT"
(
	export HOME="$scratch/prepare" HORIZON_LAUNCHER_HOME="$scratch/prepare/launcher"
	export HORIZON_DOWNLOAD_RETRIES=5
	mkdir -p "$HOME"
	timeout -k 30 1800 "$prepare_training" "$release/horizon-prepare" "$resources"
	"$release/horizon-prepare" --root "$PWD" --check --output "$resources"
)
# Release the download store, imported jars and exporter scratch before linking again.
rm -rf "$scratch/prepare"
export LP_NUM_THREADS=2
# Mesa can choose any installed ICD, so point it at its software driver.
for icd in /usr/share/vulkan/icd.d/lvp_icd*.json; do
	test -r "$icd"
	export VK_DRIVER_FILES="$icd"
	break
done
# The offscreen benchmark still runs winit's event loop and opens a hidden window.
# shellcheck source=/dev/null
. /usr/libexec/pila-headless.sh
pila_headless_start

train() (
	name=$1
	echo "Running Horizon village benchmark for $name"
	export HOME="$scratch/$name" HORIZON_HOME="$scratch/$name"
	export HORIZON_LAUNCHER_HOME="$scratch/$name/launcher"
	export XDG_DATA_HOME="$scratch/$name/data" XDG_CACHE_HOME="$scratch/$name/cache"
	export XDG_CONFIG_HOME="$scratch/$name/config" XDG_STATE_HOME="$scratch/$name/state"
	mkdir -p "$HORIZON_HOME"
	cd "$HORIZON_HOME"
	timeout -k 30 900 "$work/$target/release/$name" --offscreen --benchmark village \
		--render-distance 8 --width 640 --height 480 --resources "$resources" \
		--game-dir "$HORIZON_HOME"
	# The benchmark thread can report failure and still quit the game normally.
	if ! jq -e 'any(.frames[]; .phase == "village" and (.frames | type == "number" and . > 0))' \
		benchmarks/*.json >/dev/null; then
		echo "Horizon benchmark did not complete for $name" >&2
		exit 1
	fi
)

LLVM_PROFILE_FILE="$work/pgo-profiles/horizon-%m-%p.profraw" train horizon-official
if ! find "$work/pgo-profiles" -name '*.profraw' -type f -size +0c | grep -q .; then
	echo "Horizon benchmark produced no LLVM profile" >&2
	exit 1
fi
cargo pgo bolt build --with-pgo -- "$@"
train horizon-official-bolt-instrumented
if ! find "$work/bolt-profiles/horizon-official" -name '*.fdata' -type f -size +0c | grep -q .; then
	echo "Horizon benchmark produced no BOLT profile" >&2
	exit 1
fi
cargo pgo bolt optimize --with-pgo -- "$@"
train horizon-official-bolt-optimized
install -m755 "$binary-bolt-optimized" "$release/horizon-client"
