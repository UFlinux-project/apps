#!/bin/sh
# Exercise the real training driver with stand-ins for the multi-hour builds.
set -eu
driver=$(dirname "$0")/../aports/apps/horizonmc/horizon-pgo.sh
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT
export root PATH="$root:$PATH" RUSTFLAGS="" target failure
mkdir -p "$root/release"
# Substitute just the two absolute paths supplied by the Alpine build tools.
sed -e "s|/usr/libexec/pila-headless.sh|$root/pila-headless.sh|" \
    -e "s|/usr/share/vulkan/icd.d|$root|" "$driver" >"$root/driver"
cp "$(dirname "$driver")/APKBUILD" "$root/"
cd "$root"

# Exercise the recipe under Alpine's shell with the generic CI defaults
# deliberately set to values that Horizon must override.
cat >pkg-config <<'MOCK'
#!/bin/sh
exit 0
MOCK
chmod +x pkg-config
cat >profiles <<'MOCK'
set -eu
srcdir=$root
CARCH=x86_64
CTARGET=x86_64-alpine-linux-musl
CARGO_TARGET_DIR=$root/targets
CARGO_PROFILE_RELEASE_LTO=false
CARGO_PROFILE_RELEASE_CODEGEN_UNITS=64
CARGO_PROFILE_RELEASE_OPT_LEVEL=s
HORIZON_PGO=0
. ./APKBUILD
_cross_toolchain() { :; }
cargo() {
    echo "$CARGO_PROFILE_RELEASE_LTO $CARGO_PROFILE_RELEASE_CODEGEN_UNITS $CARGO_PROFILE_RELEASE_OPT_LEVEL $RUST_MIN_STACK $(ulimit -Ss) $*" >>calls
    mkdir -p "$CARGO_TARGET_DIR/horizon/client/$_horizon_target/release"
    touch "$CARGO_TARGET_DIR/horizon/client/$_horizon_target/release/horizon-official"
}
build
test "$(wc -l <calls)" -eq 2
test "$(grep -c "^thin $1 $2 67108864 65536 .*--target $_horizon_target " calls)" -eq 2
grep -q -- '--bin horizon-server .*--bin horizon-official' calls
MOCK
for target in powerpc64le-alpine-linux-musl riscv64-alpine-linux-musl; do
    : >calls
    HORIZON_CROSS_TARGET=$target busybox ash profiles 128 s
done
: >calls
busybox ash profiles 32 3
echo "Horizon release profile checks passed"

touch lvp_icd.json
echo 'pila_headless_start() { test -r "$VK_DRIVER_FILES"; }' >pila-headless.sh
cat >cargo <<'MOCK'
#!/bin/sh
set -eu
case "$target" in
    aarch64-*)
        echo "$RUSTFLAGS" | grep -q -- '-Wl,-fini,0'
        grep -q -- '--drop-cortex-a53-843419-veneers' "$(command -v llvm-bolt)" ;;
esac
case "$*" in
    "pgo build "*) suffix= ;;
    "pgo bolt build --with-pgo "*) suffix=-bolt-instrumented ;;
    "pgo bolt optimize --with-pgo "*) suffix=-bolt-optimized ;;
    *) exit 2 ;;
esac
if [ -z "$suffix" ]; then
    test "$CARGO_PROFILE_RELEASE_LTO" = off
else
    test "$CARGO_PROFILE_RELEASE_LTO" = thin
fi
test "$failure" != "cargo$suffix"
mkdir -p "work/$target/release" work/pgo-profiles work/bolt-profiles/horizon-official
cp client "work/$target/release/horizon-official$suffix"
MOCK
cat >prepare <<'MOCK'
#!/bin/sh
set -eu
echo "$2" >resources-path
test "$HORIZON_DOWNLOAD_RETRIES" -gt 0
test "$failure" != preparation
mkdir "$2"
MOCK
cat >release/horizon-prepare <<'MOCK'
#!/bin/sh
set -eu
test "$3" = --check && test -d "$5" && test "$failure" != checksum
MOCK
cat >client <<'MOCK'
#!/bin/sh
set -eu
test "$1 $2 $3" = '--offscreen --benchmark village'
test "${11}" = "$(cat "$root/resources-path")"
test -d "${11}"
test "$PWD" = "$HORIZON_HOME"
mkdir benchmarks
stage=${0##*/}
echo "$stage" >>"$root/runs"
case "$stage" in
    horizon-official)
        [ "$failure" = missing-pgo ] || echo pgo >"$LLVM_PROFILE_FILE"
        if [ "$failure" = zero-pgo ]; then : >"$LLVM_PROFILE_FILE"; fi ;;
    *-instrumented)
        out="$root/work/bolt-profiles/horizon-official/profile.1.fdata"
        [ "$failure" = missing-bolt ] || echo bolt >"$out"
        if [ "$failure" = zero-bolt ]; then : >"$out"; fi ;;
    *-optimized)
        case "$failure" in
            final) exit 13 ;;
            timeout) exit 124 ;;
            missing-report) exit 0 ;;
            invalid-json) echo '{' >benchmarks/bad.json; exit 0 ;;
        esac ;;
esac
frames=5
scene=village
[ "$failure" != no-frames ] || frames=0
[ "$failure" != wrong-scene ] || scene=forest
printf '{"frames":[{"phase":"%s","frames":%s}]}' "$scene" "$frames" >benchmarks/game.json
MOCK
chmod +x cargo prepare release/horizon-prepare client

for target in x86_64-alpine-linux-musl aarch64-alpine-linux-musl; do
    for failure in preparation checksum missing-pgo zero-pgo missing-bolt zero-bolt \
        no-frames wrong-scene missing-report invalid-json cargo-bolt-instrumented \
        cargo-bolt-optimized timeout final success; do
        rm -f release/horizon-client resources-path runs
        mkdir -p work/pgo-profiles work/bolt-profiles/horizon-official
        echo stale >work/pgo-profiles/stale.profraw
        echo stale >work/bolt-profiles/horizon-official/stale.fdata
        status=0
        busybox ash driver "$target" "$root/work" "$root/release" "$root/prepare" >log 2>&1 || status=$?
        test ! -e work/pgo-profiles && test ! -e work/bolt-profiles || exit 1
        if [ "$failure" = success ]; then
            test "$status" = 0 && test -x release/horizon-client &&
                test "$(cat runs)" = "$(printf '%s\n' horizon-official \
                    horizon-official-bolt-instrumented horizon-official-bolt-optimized)" ||
                    { cat log; exit 1; }
        elif [ "$status" = 0 ] || [ -e release/horizon-client ]; then
            echo "Horizon training accepted $failure on $target" >&2
            exit 1
        fi
        test -s resources-path && test ! -e "$(dirname "$(cat resources-path)")" || exit 1
    done
    echo "Horizon training driver checks passed for $target"
done
