#!/bin/sh
set -eu

target=$1
work=$2
release=$3
fixture=${HORIZON_PGO_RESOURCES:?provide prepared Horizon resources for profiling}
"$release/horizon-prepare" --root "$PWD" --check --output "$fixture"
mkdir -p "$work"
rm -rf "$work/pgo-profiles" "$work/bolt-profiles"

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

scratch=$(mktemp -d)
compositor=
cleanup() {
	if [ -n "$compositor" ]; then
		kill "$compositor" 2>/dev/null || true
		wait "$compositor" 2>/dev/null || true
	fi
	rm -rf "$scratch"
}
trap cleanup EXIT
export XDG_RUNTIME_DIR="$scratch/run"
mkdir -m 700 "$XDG_RUNTIME_DIR"
export HORIZON_GRAPHICS_API=vulkan HORIZON_NO_AUDIO=1 HORIZON_TELEMETRY_URL=off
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
	export HORIZON_HOME="$scratch/$name"
	export XDG_DATA_HOME="$scratch/$name/data" XDG_CACHE_HOME="$scratch/$name/cache"
	export XDG_CONFIG_HOME="$scratch/$name/config" XDG_STATE_HOME="$scratch/$name/state"
	mkdir -p "$HORIZON_HOME"
	cd "$HORIZON_HOME"
	timeout -k 30 900 "$work/$target/release/$name" --offscreen --benchmark village \
		--render-distance 8 --width 640 --height 480 --resources "$fixture"
	if ! find . -path '*/benchmarks/*.json' -type f -size +0c | grep -q .; then
		echo "Horizon benchmark did not complete for $name" >&2
		exit 1
	fi
)

set -- --frozen --target "$target" --target-dir "$work" -p horizon-official --bin horizon-official
cargo pgo build -- "$@"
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
install -m755 "$work/$target/release/horizon-official-bolt-optimized" "$release/horizon-client"
