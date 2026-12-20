# Adding or updating a package

Everything below is about a package this repository builds from source. The one
exception is `uflinux-webbrowser`: it has no recipe, it is pinned in
`config/webbrowser.json` and republished from its own repository's release, so
bumping it is one command rather than a recipe change - see
[webbrowser.md](webbrowser.md).

## Transition to Pila

The pinned Files, Software and Remote Desktop sources need the local
`uflinux-pila.patch` files. When a new pin includes the corresponding change,
remove that recipe's patch from disk, `source` and `sha512sums` together.
Run `python3 scripts/check-distfiles.py` and test the build against the new pin.
Keep the private Pila training package in `aports/build-tools/pila` aligned
with the distribution's source, patches and headless helper.

## Bumping a version

The update workflow runs the package pinners once a day and releases the
result. Bump by hand to pin a package
below what upstream offers, or to get a fix out without waiting for the next
scheduled run.

```sh
python3 scripts/update-files.py            # one package's recipe
python3 scripts/update-software.py --check # the same comparison, writing nothing
```

Each script resolves what its upstream publishes, downloads the archive, reads the
version out of the source (`[workspace.package] version` in the root `Cargo.toml`,
or `set(HARDINFO2_VERSION ...)` in `CMakeLists.txt`) and refuses to record an
archive whose version disagrees with the pin - that cross-check is what keeps a
mis-tagged release from producing a package whose `pkgver` lies. A script writes
nothing until its source has been verified. A failed check usually blocks the
update run. A failed Horizon Free check leaves its pin in place and lets the
workflow release updates for other apps.

`scripts/update-horizonmc.py` follows Horizon Free's stable `launcher@X.Y.Z`
releases. It resolves the release tag to a commit and checks
`launcher/Cargo.toml` before updating the recipe and its SHA-512 checksum.
When the release version matches the recipe, it verifies the current archive
without changing the pinned commit.

`--check` makes the comparison without writing. The build workflow runs it for
every package on every run and turns a stale pin into a warning annotation rather
than a failure: a release published yesterday is not a defect in the change being
built, and it should not hold up publishing the other packages. Now that the
update workflow releases daily, that annotation is a backstop - it goes off if the
update workflow is broken or disabled, not in the normal course of events. A
checksum that is simply *wrong* is a different matter - abuild verifies it and
fails the build.

`uflinux-files` is bumped by `scripts/update-files.py` in that same daily run:
upstream has no releases, so that script resolves the head of the upstream
repository's default branch with `git ls-remote --symref`, re-hashes the archive
of that commit, and rewrites `_commit`, `pkgver`, `pkgrel` and `sha512sums` in the
recipe. A commit that also raises the workspace version becomes a new `pkgver`
with `pkgrel` reset; a commit at the same version raises `pkgrel` instead, which
matters because a partial release carries the previous build over from the
published repository and apk has to prefer the new file. Run it the same way
(`python3 scripts/update-files.py`, or `--check`), and treat its `--check` result
as a warning rather than a failure, exactly as above.

`uflinux-hardinfo2` is bumped by `scripts/update-hardinfo2.py`, which is the same
shape as the `uflinux-files` one for the same reason: the fork has no releases, so
the script resolves the head of its default branch, re-hashes that commit's
archive, and rewrites `_commit`, `pkgver`, `pkgrel` and `sha512sums`. The version
comes from `set(HARDINFO2_VERSION ...)` in the tarball's `CMakeLists.txt`, which is
what upstream writes into the binary and its own metainfo.

`uflinux-software` is bumped by `scripts/update-software.py`, that same shape
again for the same reason: the store's repository has no releases, so the script
resolves the head of its default branch, re-hashes that commit's archive, and
rewrites `_commit`, `pkgver`, `pkgrel` and `sha512sums`. The version comes from
`[workspace.package] version` in the tarball's root `Cargo.toml`, and a new commit
usually leaves it alone, so a bump is normally `pkgrel` going up by one. Two
details are specific to this recipe. The repository is `store` rather than
`uflinux-software`, so the script checks that the archive unpacks to
`store-<commit>`, which is what the recipe's `builddir` claims, and fails here
rather than leaving abuild to find no source directory. And it identifies the
archive's `sha512sums` line by the commit in the distfile's name rather than by the
`uflinux-software-` prefix, because the three PGO files the recipe ships share that
prefix and their hashes are this repository's to change, not upstream's.

`mission-center` is bumped by `scripts/update-mission-center.py`, also in the
daily run and with the same `--check` convention. Upstream does have releases, so
that script resolves GitLab's `releases/permalink/latest`, rejects a prerelease or
a tag whose archive does not carry the matching `[package] version`, and rewrites
`pkgver`, `pkgrel` and the four archive checksums it owns in the recipe. The three
gitlinks are the reason it needs its own script: the release archive omits
them, so it reads the gatherer's commit out of the tag's tree with a blobless
`git fetch --filter=blob:none` plus
`git ls-tree`, then the app-detection commit out of the gatherer's tree the same
way. The nvtop snapshot the gatherer unpacks while it compiles is vendored here
and hashed as a distfile, so the script compares the commit named by the
gatherer's `nvtop.json` against `_nvtop_commit` and reports `failed` when they
differ - a new nvtop pin means downloading and vendoring a new tarball by hand.

## Adding a package

Every recipe here is hand-written, with its pin and its checksums maintained in
this repository: `uflinux-files`, `uflinux-hardinfo2`, `mission-center`,
`uflinux-rds` and
`uflinux-software`. Files and Mission Center are adapted from the packaging
upstream already ships; hardinfo2, Remote Desktop and the software centre publish
none at all, so their recipes are written from that project's build options.
`linux-firmware-nouveau` is the one recipe here with no pinner script: the driver
branch it reads is end of life and is the last one that carries every image the
package ships, so its pin is frozen by decision and re-running it would only churn
a checksum. The rules that apply to any recipe here:

- One directory per package under `aports/apps/`, and nothing in it that is not
  listed in `$source`. abuild only warns about a stray file, so the warning is
  easy to miss in a long log; keeping the directory clean is what makes it
  meaningful when it does appear. A leftover `src/` or `pkg/` from a local build
  is fine — those are on abuild's allow-list.
- `sha512sums` is positional and matches `$source` entry by entry. The name
  abuild hashes is the left-hand side of `::`, so renaming a `source` entry
  means regenerating the checksums (`abuild -F checksum`). Editing a file the
  recipe ships rather than downloads invalidates its sum too, and abuild only
  notices after it has resolved every dependency and started the build, so the
  shard fails some minutes in, once per architecture. `checks` runs
  `scripts/check-distfiles.py`, which hashes those files without building
  anything.
- Anything that must be fetched and checksummed but not unpacked, or unpacked
  but not auto-applied, uses the `.noauto` suffix — the same convention Alpine
  uses. A distfile that is committed to this repository belongs in `$source` as
  a plain name, not `name::https://…`: abuild skips the "file next to the
  APKBUILD" check for every remote entry, so a `::` URL turns the file into a
  stray-file warning even though it is listed. Keep the upstream URL as a
  comment instead.
- A new recipe is named in two lists: `PACKAGES` in `scripts/build.py`, which is what
  `--package` accepts and what a local build runs, and `PACKAGES` in `scripts/ci-matrix.py`,
  which is what CI builds and therefore what reaches the published repository. Both are
  written out rather than read from `aports/apps/` so that the two can differ while a package
  is being introduced: one that the shared publisher's application origin list does not
  accept yet — `gnome-disk-utility` today — is built locally only, and joins the matrix in the
  same change that adds it to the origin list and to the image builder, so no run ever
  publishes an APK the publisher would reject as an unexpected owner.
- Use `arch="x86_64 aarch64 ppc64le riscv64"` for apps built for every target.
  `config/architectures.json` defines the CI matrix. The recipe's `arch=` also
  applies when abuild runs outside the project builder.
- Recipe shell code has to parse under **busybox ash**, because that is the
  interpreter abuild runs (`#!/bin/ash -e`). Bashisms are the nasty class of bug
  here: `${var^^}` or `${var:0:1}` pass `sh -n` on a Debian/Ubuntu runner and then
  abort the build halfway through, reported as a syntax error inside `abuild`
  itself. CI checks every shell file in the repository — `find aports scripts`
  restricted to `*.sh` and `APKBUILD`, pruning `src`/`pkg`/`tmp` — which is
  deliberately a walk and not a glob, so that a helper script added beside a
  recipe is covered without the step having to name it.
  Locally:
  `podman run --rm --privileged -v "$PWD":/p:ro alpine busybox ash -n /p/aports/...`
  (`--privileged` because SELinux otherwise denies the container read access to a
  home directory bind mount).
- A Rust package may take profile-guided optimization followed by a BOLT layout
  rewrite, and the three GTK ones do. The gate is a `case "$CARCH:${PKGNAME_PGO:-1}"`
  on `x86_64:1|aarch64:1`, which adds `llvm23 llvm23-bolt pila font-dejavu
  coreutils` to `makedepends`: collecting a profile means running the instrumented
  binary, and the two emulated architectures build under qemu-user, where neither
  `perf record` nor BOLT follows the program. `scripts/build.py` computes the same
  condition, exports the switch into the chroot, and builds
  `aports/build-tools/llvm23-bolt` before resolving the dependencies of any recipe
  that asks for it. What a package opts into is three files beside its APKBUILD: a
  build script that runs `cargo pgo` and the BOLT pass, a training script that
  exercises the real workload, and a test of the orchestration against a mocked
  toolchain (`uflinux-software-pgo-driver.py`) — that last one is what makes the
  pipeline reviewable on an architecture which will never run it, and it is what
  catches a wrong `RUSTFLAGS` order in seconds rather than at the end of a native
  build. The cost is that the workspace compiles three times per trained binary, so
  a recipe trains the executables that do measurable work and builds the rest
  plainly: the software centre leaves its privileged helper out of the pipeline
  because that helper needs root and a system bus to do anything, which leaves
  argument parsing to profile.

## How CI decides what to build

`scripts/ci-matrix.py` reads `config/architectures.json` and
`config/repository.json`, the package list it writes the matrix from, and the
event it was triggered on, and emits the build matrix plus the outputs the
publish job needs:

- a tag `v*`, a manual run or the weekly schedule builds every package for every
  architecture and publishes the result. Tags are dates
  (`v<year>.<month>.<number-in-month>`) and are normally created by the update
  workflow, which pushes one whenever upstream moves and then dispatches this
  workflow for it - a tag pushed with `GITHUB_TOKEN` would not start a run on its
  own, since GitHub ignores workflow events triggered by that token;
- anything else - a pull request, or a push to the branch the workflow watches -
  builds `x86_64` only and does not publish;
- the `packages` input of a manual run (which is how the update workflow releases
  a bump) narrows the build to the named packages; `scoped` says that happened and
  `expect` lists the names, so the publish job knows to carry the rest over from
  the deployed repository and to fail if a name is in neither place;
- `full` says which of those two cases this is, and `publish` gates on it rather
  than keeping its own copy of the rule - publishing replaces the entire
  repository, so a run that built one architecture must not deploy one
  architecture and silently drop the rest;
- `cache` is a digest of the configs plus every recipe body before its
  `sha512sums=` line, so bumping a version reuses the (expensive) dependency
  cache while changing a dependency list invalidates it;
- `epoch` is the commit timestamp, used as `SOURCE_DATE_EPOCH` so the index is
  reproducible.

A run that would publish is also required to be able to sign: `checks` fails
immediately when `full` is set and the signing secrets are missing, which is what
happens to a tag pushed to a fork. See the next section for why the *build* job
needs the key too, not only the one that publishes.

Emulation is what makes the matrix expensive, and `build.py` handles it rather
than the workflow: it compares the target against the runner's own `uname -m` and,
when qemu-user is involved, sets `CARGO_BUILD_JOBS=1` so instruction translation
stays inside the runner's memory. Emulated builds disable cross-crate
LTO and use `EMULATED_CODEGEN_UNITS` to split code generation into smaller units.
On ppc64le, a cold build of the largest Rust package this repository has carried
previously spent the entire 330-minute
build step in its final link. The driver writes the overrides to abuild's user
config, which loads after Alpine's default Cargo settings. The same settings
apply to every Rust package built here.

aarch64 is the one native 64-bit architecture where the profile is not the whole
story. The biggest shards this repository has carried failed there by losing the
runner rather than by failing: the log stops mid-compile with "The runner has received a
shutdown signal" and exit code 143, at the same point, repeatedly,
from a cold cache on a fresh VM each time, always during that final link. GitHub
documents that signature - a workload which exhausts RAM and swap takes the VM
down before the kernel can record an OOM, so the job cannot tell memory pressure
apart from any other way to lose a runner. It is worth learning the other two
signatures while reading a shard's last line, because they call for the opposite
fixes: exit 137 at exactly the build step's `timeout` plus its `--kill-after` is
that timeout's SIGKILL rather than the OOM killer, and says nothing at all about
memory; and exit 1 immediately after `>>> Build complete` is a recipe or cleanup
failure, not a resource one. The ARM runner is not the weaker machine (both are 4
vCPU, 16 GB and 14 GB of SSD), so the answer is to lower the peak rather than the
binary: the workflow adds a swapfile on that runner, and `build.py` caps
concurrent `rustc` at `ARM64_BUILD_JOBS` so an LTO link and its neighbours do
not all ask for memory at once, while `ARM64_CODEGEN_UNITS` splits the link into
several backends. LTO stays enabled on native aarch64. An explicit
`CARGO_BUILD_JOBS` still wins over the cap.

A recipe that runs `cargo` itself instead of leaving it to meson has to know that
`BUILD_ROOT` is abuild's own variable: it holds the directory `rootbld()` created
when abuild set up a chroot, and `cleanup()` treats a non-empty value as "clean up
this build chroot" at the end of every run. `build()` is a function inside the
abuild process, so an `export BUILD_ROOT=…` there survives into that cleanup and
the run ends with `abuild-rmtemp: setuid(0) failed` after the packages were
already written - and the helper would reject the path regardless, since it only
accepts `/var/tmp/abuild.XXXXXXXX`. `mission-center` therefore assigns the
variable to its two `cargo` invocations rather than exporting it; its PGO helper
script does export it, safely, because a script is a child process and the value
dies with it.

Each shard uploads its APKs. The shared publisher replaces the corresponding
origins per architecture and carries forward all others. Update the shared
publisher's application origin list and the image builder when adding a recipe. A
package the images are meant to install without anybody asking for it has to be
named in the distribution repository as well: firmware goes on
[`config/firmware-packages.txt`](https://github.com/UFlinux-project/uflinux/blob/main/config/firmware-packages.txt),
which the ISO profile, the boot overlay's package world and the device package set
all read, and which `scripts/check-packages.py` holds against the published apps
index for the names that repository provides.

Configure `APK_SIGNING_PRIVATE_KEY`, `APK_SIGNING_PUBLIC_KEY` and the separate
SFTP deployment credentials described in the
[publisher guide](https://github.com/UFlinux-project/uflinux/blob/main/docs/github-setup.md).
