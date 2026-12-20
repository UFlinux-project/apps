#!/bin/sh
# Check the release profiles and packaging handoff without compiling the game.
set -eu
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT
export root PATH="$root:$PATH"
cp "$(dirname "$0")/../aports/apps/horizonmc/APKBUILD" "$root/"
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
CTARGET=$3
if [ -n "${HORIZON_CROSS_TARGET:-}" ]; then
    CTARGET=x86_64-alpine-linux-musl
fi
CARCH=${CTARGET%%-*}
CARGO_TARGET_DIR=$root/targets
CARGO_PROFILE_RELEASE_LTO=false
CARGO_PROFILE_RELEASE_CODEGEN_UNITS=64
CARGO_PROFILE_RELEASE_OPT_LEVEL=s
. ./APKBUILD
_cross_toolchain() { :; }
cargo() {
    test "$1" = build || return 1
    echo "$CARGO_PROFILE_RELEASE_LTO $CARGO_PROFILE_RELEASE_CODEGEN_UNITS $CARGO_PROFILE_RELEASE_OPT_LEVEL $RUST_MIN_STACK $(ulimit -Ss) $*" >>calls
    mkdir -p "$CARGO_TARGET_DIR/horizon/client/$_horizon_target/release"
    touch "$CARGO_TARGET_DIR/horizon/client/$_horizon_target/release/horizon-official"
}
build
test "$(wc -l <calls)" -eq 2
test "$(grep -c "^thin $1 $2 67108864 65536 .*--target $3 " calls)" -eq 2
test -x "$CARGO_TARGET_DIR/horizon/client/$3/release/horizon-client"
grep -q -- '--bin horizon-launcher$' calls
grep -q -- '-p horizon-ctl --bin horizon-ctl ' calls
grep -q -- '--bin horizon-server .*--bin horizon-official' calls
MOCK
for target in powerpc64le-alpine-linux-musl riscv64-alpine-linux-musl; do
    : >calls
    HORIZON_CROSS_TARGET=$target busybox ash profiles 128 s "$target"
done
for target in x86_64-alpine-linux-musl aarch64-alpine-linux-musl; do
    : >calls
    busybox ash profiles 4 3 "$target"
done
echo "Horizon release profile checks passed"
