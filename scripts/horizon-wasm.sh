#!/bin/sh
# Build the one architecture-independent runtime from the package's source pin.
set -eu
project=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
recipe="$project/aports/apps/horizonmc/APKBUILD"
commit=$(sed -n 's/^_commit=\([0-9a-f]\{40\}\)$/\1/p' "$recipe")
test -n "$commit"
requested=${1:?output path required}
mkdir -p "$(dirname -- "$requested")"
output=$(CDPATH='' cd -- "$(dirname -- "$requested")" && pwd)/$(basename -- "$requested")
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
cd "$scratch"
archive="horizon-free-$commit.tar.gz"
curl --fail --silent --show-error --location --retry 3 \
	"https://codeload.github.com/0CYBER/horizon-free/tar.gz/$commit" -o "$archive"
awk -v file="$archive" '$2 == file && length($1) == 128 {print; found=1} END {exit !found}' "$recipe" |
	sha512sum --check --strict
tar -xzf "$archive"
cd "horizon-free-$commit"
toolchain=$(cat tools/ci/rust-version)
rustup toolchain install "$toolchain" --profile minimal --component rust-src --target wasm32-unknown-unknown --no-self-update
RUSTC_BOOTSTRAP=1 cargo "+$toolchain" run --locked -p cargo-horizon-mod -- wasm-std "$output"
test -s "$output"
