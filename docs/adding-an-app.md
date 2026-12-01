# Adding or updating a package

Everything below is about a package this repository builds from source. The one
exception is `uflinux-webbrowser`: it has no recipe, it is pinned in
`config/webbrowser.json` and republished from its own repository's release, so
bumping it is one command rather than a recipe change - see
[webbrowser.md](webbrowser.md).

## Craft apps

Their recipes are generated. `scripts/gen-app-recipes.py` holds the per-app
deltas (description, extra `-dev` packages, optional cargo features, whether
upstream ships a man page) and `config/apps.lock.json` holds the version, the
tarball hash and the binary names. The common phases live in
`aports/apps/craft-common.sh`, which each recipe sources, so a change to how
Craft apps are built applies to every Craft recipe.

### Bumping a version

Usually nothing needs to happen: `.github/workflows/update.yml` runs the script
below once a day and releases the result. Bump by hand to pin an app to an older
version than the newest release, to unpin one, or to get a fix out without waiting
for the next scheduled run.

```sh
python3 scripts/update-checksums.py            # all apps
python3 scripts/update-checksums.py --app photocraft
```

The script asks GitHub for the newest non-prerelease release of each app,
downloads the tarball, reads `[workspace.package] version` from its root
`Cargo.toml` and refuses to record a tag whose version does not match — that
cross-check is what keeps a mis-tagged release from producing a package whose
`pkgver` lies. It then rewrites the lockfile and runs the recipe generator, so
the commit it leaves behind is exactly what CI expects. It writes nothing unless
every app resolved: one unreachable repository leaves the lockfile alone and exits
nonzero, which is why the update workflow reports it instead of releasing a bump
that quietly omits an app.

`python3 scripts/update-checksums.py --check` does the same comparison without
writing anything. The build workflow runs it on every run and turns a stale
lockfile into a warning annotation rather than a failure: a release published
yesterday is not a defect in the change being built, and it should not hold up
publishing the other packages. Now that the update workflow releases
daily, that annotation is a backstop - it goes off if the update workflow is
broken or disabled, not in the normal course of events. A checksum that is simply
*wrong* is a different matter - abuild verifies it and fails the build.

`uflinux-files` is not in the lockfile and is not touched by any of this. It is
still bumped automatically, but by `scripts/update-files.py` in the same daily
run: upstream has no releases, so that script resolves the head of the upstream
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
gitlinks are the reason it needs its own script rather than a variant of the
Craft one: the release archive omits them, so it reads the gatherer's commit out
of the tag's tree with a blobless `git fetch --filter=blob:none` plus
`git ls-tree`, then the app-detection commit out of the gatherer's tree the same
way. The nvtop snapshot the gatherer unpacks while it compiles is vendored here
and hashed as a distfile, so the script compares the commit named by the
gatherer's `nvtop.json` against `_nvtop_commit` and reports `failed` when they
differ - a new nvtop pin means downloading and vendoring a new tarball by hand.

### Adding an app

1. Add it to `APPS` in `scripts/gen-app-recipes.py`: the description, and any of
   `bins` (defaults to `<app>` and `<app>-cli`), `feats`, `man` and `mk` — the
   extra `makedepends`, using the `DEP_*` names already defined there.
2. Run the generator. It fetches nothing and only writes the recipe:

   ```sh
   python3 scripts/gen-app-recipes.py
   ```

3. Add the app to `config/apps.lock.json` by running the update script for it.
   The generator cross-checks the app set against the lockfile and fails if the
   two disagree, so an app missing from either side is caught immediately.
4. Build it once locally (`sudo scripts/build.sh --arch x86_64 --package <app>`)
   before opening the pull request. `abuild` will tell you about a missing
   `makedepend` or an unexpected file left in the recipe directory.

If the new app needs a shared library that Alpine packages, add the `-dev`
package to `mk` and the runtime package to the recipe's `depends`: the point of
this repository is that an installed app reuses the libraries the base system
already has.

### UI fonts and translations

Every Craft build logs one warning that is expected:

```
warning: UI fonts: no craft-fonts found (set CRAFT_FONTS_DIR or clone
storytold/craft-fonts next to the repo); using the built-in fallback fonts
```

Each app's `build.rs` looks for two optional build inputs that upstream's release
workflow supplies from `craft-common-actions`: a `craft-fonts` checkout
(`CRAFT_FONTS_DIR`, `CRAFT_FONTS_REQUIRED=1`), whose Inter and JetBrains Mono
replace egui's bundled faces, and a `craft-i18n` checkout (`CRAFT_I18N_DIR`),
which turns the interface catalogs in. We build without either, so our packages
use the fallback fonts and are English-only.

This is a considered trade, not an oversight. `craft-fonts` has no releases, so
it can only be pinned by commit, and the pin differs per app: the Craft apps
presently name several different revisions, each a 29-39 MB tarball, which would
have to be vendored, hashed and bumped separately for every application. Worse,
the pins are not self-consistent - several of them predate the Latin catalog
entirely and contain no `Inter-Regular.ttf` at all, so honoring them literally
would still leave the warning standing. `craft-i18n` is pinned by a
`craft-i18n.rev` file that only `pdfcraft` and `wordcraft` currently have.

If that stops being the right answer, the mechanism is contained: put a
`.noauto` tarball in each recipe's `$source`, unpack it to
`aports/apps/craft-fonts` - which every app's `discover()` finds, since it walks
up four directories from the manifest - and export `CRAFT_FONTS_DIR` in
`craft-common.sh`. `update-checksums.py` would then have to learn to read
`craft-fonts-ref` out of each app's `release.yml`, so the lockfile tracks
upstream's choice rather than ours.

## A package of its own

`uflinux-files`, `uflinux-hardinfo2`, `mission-center` and `uflinux-software` are
the non-generated cases: hand-written recipes, with the pin and the checksums
maintained here. Files and Mission Center are adapted from the packaging upstream
already ships; hardinfo2 and the software centre publish none at all, so their
recipes are written from that project's build options. The rules that apply to any
recipe here:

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
- Use `arch="x86_64 aarch64 ppc64le riscv64"` for apps built for every target.
  `config/architectures.json` defines the CI matrix. The recipe's `arch=` also
  applies when abuild runs outside the project builder.
- Recipe shell code has to parse under **busybox ash**, because that is the
  interpreter abuild runs (`#!/bin/ash -e`). Bashisms are the nasty class of bug
  here: `${var^^}` or `${var:0:1}` pass `sh -n` on a Debian/Ubuntu runner and then
  abort the build halfway through, reported as a syntax error inside `abuild`
  itself. CI checks every shell file in the repository — `find aports scripts`
  restricted to `*.sh` and `APKBUILD`, pruning `src`/`pkg`/`tmp` — which is
  deliberately a walk and not a glob, because `aports/apps/*/*.sh` misses
  `aports/apps/craft-common.sh`, the helper every generated recipe sources.
  Locally:
  `podman run --rm --privileged -v "$PWD":/p:ro alpine busybox ash -n /p/aports/...`
  (`--privileged` because SELinux otherwise denies the container read access to a
  home directory bind mount).
- A Rust package may take profile-guided optimization followed by a BOLT layout
  rewrite, and the three GTK ones do. The gate is a `case "$CARCH:${PKGNAME_PGO:-1}"`
  on `x86_64:1|aarch64:1`, which adds `llvm22 llvm22-bolt labwc font-dejavu
  coreutils` to `makedepends`: collecting a profile means running the instrumented
  binary, and the two emulated architectures build under qemu-user, where neither
  `perf record` nor BOLT follows the program. `scripts/build.py` computes the same
  condition, exports the switch into the chroot, and builds
  `aports/build-tools/llvm22-bolt` before resolving the dependencies of any recipe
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

`scripts/ci-matrix.py` reads the three config files and emits the build matrix
plus the outputs the publish job needs:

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
On ppc64le, a cold `vectorcraft` build previously spent the entire 330-minute
build step in its final link. The driver writes the overrides to abuild's user
config, which loads after Alpine's default Cargo settings. The same settings
apply to the Craft apps, UFLinux Files and Mission Center.

aarch64 is the one native 64-bit architecture where the profile is not the whole
story. `lightcraft` and `vectorcraft` failed there by losing the runner rather
than by failing: the log stops mid-compile with "The runner has received a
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

The three apps that ship a man page (`cadcraft`, `photocraft`, `soundcraft`) build
their documentation generator as a second `cargo` run, which is upstream's own
arrangement and costs a large part of the graph a second compile - see the comment
in `craft-common.sh`. That is the main reason those three shards are the slow ones.

Every shard uploads its own artifact, and `collect-packages.py` keeps the
architectures strictly apart, because the same package name is expected to appear
in several of them: `anicraft-0.1.0-r0.apk` is built once per architecture, and
abuild builds `-doc` and the completion subpackages as `subpkgarch=noarch`, which
the build stage files into the *building* architecture's directory anyway. Each
architecture's directory is therefore self-contained, and `apk index
--rewrite-arch` gives those subpackages the real architecture, so a client needs
only the one index. That is deliberate: a separate `noarch/` directory would work
too, but it would make the landing page and the "Indexed for" list depend on
whether a given package happened to have a subpackage.

`publish` runs with `!cancelled()`, so a red shard no longer stops the rest of a
release: the job collects the artifacts that did arrive and `build.py --stage
index` fetches the deployed `APKINDEX.tar.gz` for each architecture, downloads the
APKs it lists - keeping only entries whose origin is a recipe in this repository -
and indexes them again beside the fresh ones. A package whose build failed
therefore keeps the version clients already have instead of disappearing. Two
consequences: a partial release must not *lose* a package, which is what
`--expect-packages` is for (a scoped run fails if a name is neither built nor
published), and the carried over APKs have to verify against the current signing
key, so after rotating `APK_SIGNING_*` do a full release before relying on a
partial one.

## Required repository configuration

GitHub Pages has to be enabled for the repository, with the workflow as the
source. The workflow needs two secrets, both copied from the UFLinux repository,
so this repository signs with the key UFLinux already trusts:

- `APK_SIGNING_PRIVATE_KEY` — the contents of `signing/uflinux3.ec384`
- `APK_SIGNING_PUBLIC_KEY` — the contents of `signing/uflinux3.ec384.pub`

An ECDSA keypair over P-384, not RSA: `openssl ecparam -name secp384r1 -genkey
-noout` for the private half, `openssl pkey -pubout` for the public one.
`abuild-keygen` cannot make this key, since it only ever runs `openssl genrsa`.
The signature member is still named `.SIGN.RSA256.` whatever the key type, because
apk-tools derives the required digest from that name and accepts only SHA-256.

Both jobs need them, not just the one that publishes. abuild signs every package
it builds and `apk index` verifies each package's own signature before it will
describe it, so a build shard that cannot see the key signs with a throwaway of
its own and the index then rejects its output as `BAD signature`. Since the index
replaces the whole repository, a run that cannot sign must not publish either:
`checks` fails such a run up front rather than after every package has been
built, and without the secrets the index stage would otherwise generate a
throwaway key that no existing client can verify.
