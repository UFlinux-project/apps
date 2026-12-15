# UFLinux Apps

Applications for [UFLinux](https://github.com/UFlinux-project/uflinux),
packaged as Alpine APKs and published as an APK repository on GitHub Pages.

Everything is built the way Alpine's own builders build it: an Alpine minirootfs
is unpacked into a directory, `abuild` runs inside that chroot, and the resulting
`.apk` files are indexed with `apk index` and signed with `abuild-sign`. There is
no container runtime, no cross-compiler and no distro toolchain to maintain - the
build host only needs root, `tar`, and `qemu-user` for the foreign architectures.

## Using the repository

On a UFLinux system (the exact commands are also on the landing page of the
published site):

```sh
REPO="https://apps-repo.uflinux.org/apk/v3.25/uflinux-apps"
doas wget -qO /etc/apk/keys/uflinux3.ec384.pub "$REPO/uflinux3.ec384.pub"
# the web browser is signed by its own project, and indexed here as published
doas wget -qO /etc/apk/keys/uflinux-webbrowser.ec384.pub "$REPO/uflinux-webbrowser.ec384.pub"
# apk reads top-level *.list files from this directory, but no package creates it.
doas mkdir -p /etc/apk/repositories.d
printf '%s\n' "$REPO" | doas tee /etc/apk/repositories.d/uflinux-apps.list >/dev/null
doas apk update
doas apk add uflinux-software uflinux-files mission-center uflinux-hardinfo2 uflinux-rds uflinux-webbrowser
```

Packages are signed with the apps repository's ECDSA key over P-384. The
member carrying the signature is still named `.SIGN.RSA256.`: apk-tools takes the
digest from that name and the only one it accepts there is SHA-256, which an EC key
signs fine - see the `sigtype` comment in `scripts/build.py`. The key file is a
bare armoured public key, not a certificate; apk has no certificate chain to
validate. `config/repository.json` records the key id, the Alpine version the
packages are built against, and the path the repository is published under.

One package is signed by somebody else: `uflinux-webbrowser` is built and signed
by [UFlinux-project/uflinux-webbrowser](https://github.com/UFlinux-project/uflinux-webbrowser)
and indexed here as published, which is why the snippet above copies two keys.
Re-signing it here would break the signature it arrives with - see
[docs/webbrowser.md](docs/webbrowser.md).

## What is here

| Package | Upstream | Notes |
| --- | --- | --- |
| `uflinux-files` | [UFLinux Files](https://github.com/UFlinux-project/uflinux-files) | Rust, GTK4 file manager; pinned to the head of upstream's default branch, since upstream has no releases |
| `mission-center` | [mission-center](https://gitlab.com/mission-center-devs/mission-center) | Rust, GTK4 system monitor (UI plus the `missioncenter-magpie` gatherer); tracks upstream's releases |
| `hylki` | [Hylki](https://github.com/hyprlab/hylki) | Rust, GTK4 email client built from upstream's stable releases |
| `uflinux-hardinfo2` | [uflinux-hardinfo2-gtk4](https://github.com/UFlinux-project/uflinux-hardinfo2-gtk4) | UFlinux System Information, a C fork of HardInfo2 for GTK 4.24 and libadwaita 1.10. Pinned to the head of upstream's default branch, since upstream has no releases. Built with clang and full LTO at `-Os` |
| `uflinux-software` | [UFLinux Software](https://github.com/UFlinux-project/store) | Rust, GTK4 software centre: the window, the catalogue builder and the root helper in one package, with the package-to-component overlay split as `-data` so a wrong mapping is fixed by an update rather than a rebuild; pinned to the head of upstream's default branch, since upstream has no releases |
| `uflinux-rds`, `-server`, `-web`, `-system`, `-vaapi` | [uflinux-rds](https://github.com/UFlinux-project/uflinux-rds) | Rust, IronRDP-based Remote Desktop Services: the broker, the per-user session process, the web gateway and the polkit helper, split into one subpackage per privilege boundary; the browser client is a `wasm32-unknown-unknown` build embedded in the gateway. Pinned to the head of upstream's default branch, since upstream has no releases. The distribution's images install it and leave the service stopped |
| `uflinux-rds-moonlight` | [Wolf](https://github.com/games-on-whales/wolf) | Native GameStream server and GStreamer plugins for Moonlight desktop sessions |
| `uflinux-webbrowser`, `-intl`, `-ublock`, `-codec-filter` | [Firefox ESR](https://www.mozilla.org/firefox/enterprise/) | Republished from [UFlinux-project/uflinux-webbrowser](https://github.com/UFlinux-project/uflinux-webbrowser)'s releases, pinned in `config/webbrowser.json` and signed with that project's key. Covers all four architectures. |

The Craft apps were built and indexed here up to and including `v2026.12.05`.
Their generated recipes, their lockfile and the scripts that maintained both are
in the history, which is where to look if they come back.

The full build targets `x86_64`, `aarch64`, `ppc64le` and `riscv64`.
The pinned browser release in `config/webbrowser.json` provides packages for
`x86_64`, `aarch64`, `ppc64le` and `riscv64`.
Shared libraries come from Alpine wherever a
compatible package exists (`ffmpeg`, `openh264`, `pipewire`,
`mesa`, `fontconfig`, `icu`, ...), so an installed app pulls dependencies that
the base system already provides instead of carrying its own copies.

## Layout

```
aports/apps/<pkgname>/APKBUILD   one hand-written recipe per package (+ patches and data files)
aports/.shellcheckrc             shellcheck knobs for sourced recipes (no shebang)
config/architectures.json        architecture -> runner, qemu-user, qemu machine
config/repository.json           Alpine version, rootfs locks, publish path, signing key
config/webbrowser.json           the pinned web browser release, per architecture and package
keys/uflinux-webbrowser.ec384.pub the key the republished browser APKs are signed with
scripts/build.py                 the build driver: chroot, abuild, index, Pages payload
scripts/build.sh                 thin wrapper so `sh scripts/build.sh` works
scripts/ci-matrix.py             the GitHub Actions matrix, from the config files
scripts/check-distfiles.py       verify a recipe's shipped files against its sha512sums
scripts/webbrowser-release.py    record / verify / download the republished browser APKs
scripts/publish-gate.py          refuse to publish a repository older than the deployed one
scripts/update-files.py          re-pins uflinux-files to upstream's default branch
scripts/update-hardinfo2.py      re-pins uflinux-hardinfo2 to upstream's default branch
scripts/update-rds.py            re-pins uflinux-rds to upstream's default branch
scripts/update-software.py       re-pins uflinux-software to upstream's default branch
scripts/update-mission-center.py re-pins mission-center to its newest upstream release
scripts/update-hylki.py          re-pins hylki to its newest stable upstream release
scripts/collect-packages.py      turns workflow artifacts back into out/packages/<arch>/
.github/workflows/build.yml      build every package, then publish the repository
.github/workflows/update.yml     daily: bump pinned recipes, release if upstream moved
```

Every recipe here is hand-written, with its pin in the recipe itself and a pinner
script that keeps it current: `aports/apps/uflinux-files/APKBUILD`,
`aports/apps/uflinux-hardinfo2/APKBUILD`, `aports/apps/hylki/APKBUILD`,
`aports/apps/mission-center/APKBUILD`,
`aports/apps/uflinux-rds/APKBUILD` and
`aports/apps/uflinux-software/APKBUILD`. There is no generated recipe and no
lockfile to keep in step with one, so nothing to regenerate before a commit. The
mission-center and uflinux-software directories also
hold the three files their PGO pipelines are made of - the driver shell script,
the trainer and the mock-based self-test - which are `source` entries of the
recipe rather than stray files. Remote Desktop's pipeline lives in its own
repository instead, because it is a property of the workspace it trains: the
recipe only puts `cargo-pgo` and the BOLT tools on `PATH` and calls
`scripts/pgo-build.sh`.

## Building locally

`scripts/build.py` runs on any Linux machine where you can be root; the checkout
does not need Alpine on it.

```sh
# One package, native architecture: unpacks .state/x86_64/root, writes out/packages/x86_64/
sudo scripts/build.sh --arch x86_64 --package mission-center --stage packages

# Everything for one architecture, then index it
sudo scripts/build.sh --arch x86_64

# Index and sign whatever is already in out/packages/, and produce out/pages/
sudo scripts/build.sh --stage index
```

Useful details:

- Native `x86_64` and `aarch64` builds of `uflinux-files`, `mission-center`,
  `uflinux-rds` and
  `uflinux-software` train their executables with a PGO and BOLT pipeline. The build first compiles
  the pinned `llvm23-bolt` build-tool recipe locally; it is not published as an
  app. Training uses a headless compositor and private D-Bus sessions, and
  checks the optimized executables before packaging. Mission Center builds the
  gatherer first and trains it on its own, then trains the UI, which spawns that
  gatherer. Remote Desktop trains all five daemons and the control client by
  starting the broker, logging in through the web gateway and opening a headless
  session; its pipeline scripts are part of that workspace rather than of this
  repository, because they describe how one program is used. The software centre
  trains the refresh helper headlessly first, on a
  real index of the machine's own repositories, and then the window, which is
  seeded with the catalogue that refresh wrote and driven over its exported
  actions; its privileged helper is built plainly, because it needs root and a
  system bus to do anything and would profile only argument parsing. Other builds
  skip PGO and BOLT. `uflinux-files` uses the release
  profile with the architecture's compiler overrides, and `mission-center`
  optimizes for size. PGO builds require more time and disk space.
- `uflinux-hardinfo2` is the C build here, and it does not use PGO. Its recipe
  compiles with clang and full LTO (`-flto=full`, linked with `lld`) on top of
  Alpine's own flags, which already carry `-Os`. Full LTO keeps every
  translation unit of one target alive until the link, so it needs more memory
  than the incremental alternative; that mostly matters on the emulated shards.
- An `--arch` the host cannot execute natively needs `qemu-user-binfmt` with the
  `F` (fix-binary) flag; `build.py` refuses to start rather than fail obscurely
  later. CI builds x86_64 and aarch64 natively and emulates ppc64le and riscv64.
- Downloads, the apk cache, `CARGO_HOME` and `CARGO_TARGET_DIR` live under
  `--cache` (default `.cache/build/<arch>`), so re-running a build is incremental
  and safe to delete at any time.
- `--workdir` is disposable per architecture; if the rootfs lock in
  `config/repository.json` changes, remove it and start again.
- Both `--workdir` and `--cache` default to somewhere under the checkout and both
  accept any path, so a build can live entirely on another filesystem - a
  `tmpfs` is fast and self-cleaning, at the cost of the ~5 GiB a trained Rust
  build and its target directory need. `build.py` refuses to build if the target
  has less than 10 GiB free; `--stage index` needs almost nothing and does not ask.
- Set `APK_SIGNING_PRIVATE_KEY` and `APK_SIGNING_PUBLIC_KEY` whenever packages are
  built, not only when they are published: every package is signed as it is built
  and the index verifies those signatures, so a build without the key produces
  packages the index rejects. Without them a throwaway key is generated, which is
  fine for testing one recipe on one machine and useless to a client.
- `SOURCE_DATE_EPOCH` is honoured, so CI can produce bit-for-bit reproducible
  indexes.

Before pushing, the checks CI runs are all local: `python3 scripts/update-files.py --check`,
`python3 scripts/update-hardinfo2.py --check`,
`python3 scripts/update-rds.py --check`,
`python3 scripts/update-software.py --check`,
`python3 scripts/update-mission-center.py --check`,
`python3 scripts/update-hylki.py --check`,
`python3 scripts/check-distfiles.py` (the files a recipe ships rather than
downloads still match their sums),
`python3 scripts/webbrowser-release.py check` (the pinned browser release is still
published and still what the record says),
`shellcheck` plus `busybox ash -n` on every shell file under `aports/` and
`scripts/` - recipes and the scripts a recipe installs or source
alike, because abuild is `ash`, not `bash`, and a bashism only shows up as a
failed build - and `actionlint`.
See [docs/adding-an-app.md](docs/adding-an-app.md) for the details.

`uflinux-rds-moonlight` builds Wolf against Alpine's GStreamer, EGL and input
libraries. The recipe adds the UFLinux session, desktop and greeter dependencies
when it creates the APK. The apps build chroot can use the Alpine repositories
alone. Before releasing Moonlight, refresh the `uflinux-rds` source pin and
include its matching server APK, which provides `uflinux-rds-moonlight-session`.

## Releasing

Every day, `.github/workflows/update.yml` runs `scripts/update-files.py` for
the file manager, `scripts/update-hardinfo2.py` for the system monitor fork,
`scripts/update-rds.py` for the remote desktop broker,
`scripts/update-software.py` for the software centre,
`scripts/update-mission-center.py` for Mission Center and
`scripts/update-hylki.py` for Hylki. The file manager's upstream
has no releases to resolve, so that script pins the recipe to the head of the
default branch in the [UFLinux Files source repository](https://github.com/UFlinux-project/uflinux-files).
The hardinfo2 fork, [Remote Desktop Services](https://github.com/UFlinux-project/uflinux-rds) and
the [store repository](https://github.com/UFlinux-project/store)
have the same problem, and their scripts do the same thing there, reading the
version out of each tarball's `CMakeLists.txt` or root `Cargo.toml` instead of a
manifest. Mission Center does have releases, so its script resolves GitLab's
newest stable tag, re-hashes the archive, and follows
the two gitlinks the release archive omits - the gatherer and the app-detection
crate - pinning each at the commit the tag names. It also refuses a bump whose
vendored nvtop snapshot differs from the one hashed into this repository, since
that distfile has to be replaced by hand. Hylki's script checks GitHub's latest
stable release and verifies the version in the source archive's `Cargo.toml`.
When a pin changes, the workflow commits the re-pinned recipes to `main`, tags
the commit, and starts a release of it - so an upstream release becomes a package
here without anyone noticing it first.

The software centre's pin moves in that same run, which is what
`scripts/update-software.py` is for. Until it existed the store's `_commit` and
its hash moved by hand, so a daily run left the store at whatever commit the
recipe named and the gap was only ever closed by someone remembering to look. A
new upstream commit usually does not change the workspace's version, so a bump
raises `pkgrel` rather than `pkgver`, and the script rewrites only the
`sha512sums` line for the archive: the three files the recipe's PGO pipeline is
made of are shipped by this repository rather than downloaded, so their hashes
are this repository's to change.

Tags encode the date as `v<year>.<month>.<number-in-month>`. This matches the
build workflow's required `v<major>.<minor>.<patch>` format. Pushing such a tag
by hand releases whatever it points at, so a hand-made tag is still the way to
rebuild an existing set of versions. The weekly schedule and a manual run build
and publish the current `main` without a tag. A push to `main` or a pull request
builds `x86_64` only and does not publish: it is the cheap check that the recipes
and the index still work, and a pull request from a fork could not read the
signing key anyway - publishing with a different one would lock existing clients
out. Publishing replaces the whole repository, so it only ever happens from a run
that built every architecture.

A release dispatched by the update job rebuilds only the packages it bumped; the
names travel as the `packages` input of the dispatch. Everything else is taken
from the repository already deployed: `build.py --stage index` reads the live
`APKINDEX.tar.gz` per architecture, downloads the APKs it lists and indexes them
again beside the fresh ones, so the published repository stays complete. If a
staged change touches something shared rather than a bumped recipe - the
architecture list, `config/repository.json` - the update job drops the list
and rebuilds everything instead. A hand-made tag, the weekly schedule or a
manual run with an empty package list builds every package. Use a full build
for the first publication of a new architecture, since it has no APKs to carry
over.

The web browser takes no part in any of that, because nothing here builds it: the
daily update job does not watch Firefox, and its version moves only when someone
runs `python3 scripts/webbrowser-release.py update --release <tag>` and commits
the record. Every publication re-downloads the pinned release, verifies every APK
against the browser project's key, and indexes it beside whatever else that run
published, so the browser's version is identical in every release of this
repository until the record changes.
[docs/webbrowser.md](docs/webbrowser.md) is the whole story, including why the
APKs are indexed as published instead of being re-signed here.

Publication no longer waits for every shard: `publish` runs even when a build
failed, so the packages that did build are published and a package whose shard
failed keeps the version already published. What is *not* tolerated is a package
that is neither built nor published - a scoped run passes `--expect-packages` and
`build.py` fails rather than publishing a repository that quietly lost a package.

The automatic bump has no review step, so the trade is that a bad bump turns the
matrix run red rather than a pull request yellow. Nothing retries on its own - the
lockfile is already current, so the next day's check finds nothing to do - which
means a red release run is the thing to watch, and fixing the recipe and
re-tagging is a human job. If upstream is unreachable, or one app's release turns
out to be mis-tagged, the update workflow fails without committing anything,
naming the app.

A run that would publish but cannot read the signing key fails in the first job,
before any package is built, because packages are signed as they are built and the
index will not describe one it cannot verify. That also applies to the carried
over APKs: they were signed by an earlier run of this same workflow with the same
key, so after rotating `APK_SIGNING_*` do a full release before relying on a
partial one.

See [docs/adding-an-app.md](docs/adding-an-app.md) to add or update a package.
