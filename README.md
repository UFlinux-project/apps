# UFLinux Apps

Applications for [UFLinux](https://github.com/UFlinux-project/uflinux),
packaged as Alpine APKs and published to the unified UFLinux repository.

Builds use Alpine minirootfs chroots with abuild and QEMU for foreign architectures.
The local index stage creates a test repository. GitHub Actions sends verified
packages to the shared APK v3 publisher.

## Using the repository

Existing installations need the new P-384 key and Zstandard-enabled apk-tools. Follow the [verified installation and upgrade guide](https://github.com/UFlinux-project/uflinux/blob/main/docs/apkv3.md) before using this feed, or install a fresh image.

UFLinux publishes applications, system packages, GPU drivers and kernels together.
Keep the Alpine 3.25 main and community entries. On an existing 3.25 system,
replace all previous UFLinux entries in `/etc/apk/repositories` and
`/etc/apk/repositories.d/*.list` with this single line.

```text
v3 https://repo.uflinux.org/apk/v3.25/uflinux
```

Check the signing keys in `/etc/apk/keys` against the distribution source before
running `doas apk update` and `doas apk upgrade`. The signed index for each
architecture is `Packages.adb`. Old repository addresses have no redirects.

## What is here

| Package | Upstream | Notes |
| --- | --- | --- |
| `horizonmc`, `horizonmc-client` | [Horizon Free](https://github.com/0CYBER/horizon-free) | Launcher and native game client. See [build profiles](#horizonmc-build-profiles). |
| `uflinux-files` | [UFLinux Files](https://github.com/UFlinux-project/uflinux-files) | Rust, GTK4 file manager; pinned to the head of upstream's default branch, since upstream has no releases |
| `mission-center` | [mission-center](https://gitlab.com/mission-center-devs/mission-center) | Rust, GTK4 system monitor (UI plus the `missioncenter-magpie` gatherer); tracks upstream's releases |
| `gnome-disk-utility` | [GNOME Disks](https://apps.gnome.org/DiskUtility/) | Local GTK 4 and libadwaita build with Zstandard restore and UDisks2 LVM management. Clang, LLD and full LTO at `-Os`. |
| `hylki` | [Hylki](https://github.com/hyprlab/hylki) | Rust, GTK4 email client built from upstream's stable releases |
| `uflinux-hardinfo2` | [uflinux-hardinfo2-gtk4](https://github.com/UFlinux-project/uflinux-hardinfo2-gtk4) | UFlinux System Information, a C fork of HardInfo2 for GTK 4.24 and libadwaita 1.10. Pinned to the head of upstream's default branch, since upstream has no releases. Built with clang and full LTO at `-Os` |
| `uflinux-software` | [UFLinux Software](https://github.com/UFlinux-project/store) | Rust, GTK4 software centre: the window, the catalogue builder and the root helper in one package, with the package-to-component overlay split as `-data` so a wrong mapping is fixed by an update rather than a rebuild; pinned to the head of upstream's default branch, since upstream has no releases |
| `uflinux-rds`, `-server`, `-web`, `-system`, `-vaapi` | [uflinux-rds](https://github.com/UFlinux-project/uflinux-rds) | Rust, IronRDP-based Remote Desktop Services: the broker, the per-user session process, the web gateway and the polkit helper, split into one subpackage per privilege boundary; the browser client is a `wasm32-unknown-unknown` build embedded in the gateway. Pinned to the head of upstream's default branch, since upstream has no releases. The distribution's images install it and leave the service stopped |
| `uflinux-rds-moonlight` | [Wolf](https://github.com/games-on-whales/wolf) | Native GameStream server and GStreamer plugins for Moonlight desktop sessions |
| `uflinux-webbrowser`, `-intl`, `-ublock`, `-codec-filter` | [Firefox ESR](https://www.mozilla.org/firefox/enterprise/) | Republished from [UFlinux-project/uflinux-webbrowser](https://github.com/UFlinux-project/uflinux-webbrowser)'s releases, pinned in `config/webbrowser.json` and signed with the shared UFLinux P-384 key. Covers all four architectures. |
| `linux-firmware-nouveau` | [NVIDIA 340.108](https://www.nvidia.com/Download/index.aspx), [envytools](https://github.com/envytools/firmware) | Video Processor firmware for the in-kernel nouveau driver, cut out of NVIDIA's own driver by the recipe because the licence keeps it out of linux-firmware: GeForce 8 through GeForce 700, ION included. `noarch`, frozen on purpose, and the images install it |

The Craft apps were built and indexed here up to and including `v2026.12.05`.
Their generated recipes, their lockfile and the scripts that maintained both are
in the history, which is where to look if they come back.

The full build targets `x86_64`, `aarch64`, `ppc64le` and `riscv64`.
The pinned browser release in `config/webbrowser.json` provides packages for
`x86_64`, `aarch64`, `ppc64le` and `riscv64`.
Apps share the system libraries for OpenH264, PipeWire, Mesa and other
dependencies. This repository provides FFmpeg and its `ffmpeg-libav*` and
`ffmpeg-libsw*` packages as compatible upgrades to Alpine 3.25. It builds the
Alpine recipe with Clang 23, `-O3` and ThinLTO, plus NVIDIA support on `x86_64`,
Rockchip MPP on `aarch64`, and OpenCL and the extra media libraries on all four
architectures. The release includes the FFmpeg packages and their new library
dependencies together once all four builds pass.

## Layout

```
aports/apps/<pkgname>/APKBUILD   one hand-written recipe per package (+ patches and data files)
aports/.shellcheckrc             shellcheck knobs for sourced recipes (no shebang)
config/architectures.json        architecture -> runner, qemu-user, qemu machine
config/repository.json           Alpine version, rootfs locks, publish path, signing key
config/webbrowser.json           the pinned web browser release, per architecture and package
keys/uflinux-2026.ec384.pub the key the republished browser APKs are signed with
scripts/build.py                 the build driver: chroot, abuild, index, local index
scripts/build.sh                 thin wrapper so `sh scripts/build.sh` works
scripts/ci-matrix.py             the GitHub Actions matrix, from the config files
scripts/check-distfiles.py       verify a recipe's shipped files against its sha512sums
scripts/webbrowser-release.py    record / verify / download the republished browser APKs
scripts/update-files.py          re-pins uflinux-files to upstream's default branch
scripts/update-hardinfo2.py      re-pins uflinux-hardinfo2 to upstream's default branch
scripts/update-rds.py            re-pins uflinux-rds to upstream's default branch
scripts/update-software.py       re-pins uflinux-software to upstream's default branch
scripts/update-mission-center.py re-pins mission-center to its newest upstream release
scripts/update-hylki.py          re-pins hylki to its newest stable upstream release
scripts/update-horizonmc.py      re-pins horizonmc to Horizon Free's newest stable launcher release
scripts/test-horizon-build.sh    checks Horizon release profiles on all four targets
scripts/collect-packages.py      turns workflow artifacts back into out/packages/<arch>/
.github/workflows/build.yml      build every package, then publish the repository
.github/workflows/update.yml     daily: bump pinned recipes, release if upstream moved
```

Every recipe here is hand-written, with its pin in the recipe itself and a pinner
script that keeps it current: `aports/apps/horizonmc/APKBUILD`,
`aports/apps/uflinux-files/APKBUILD`,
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

`aports/apps/linux-firmware-nouveau/APKBUILD` is hand-written like the rest and is
the one published recipe with no pinner script. It downloads NVIDIA's driver and
runs envytools' extractor over it, and the driver branch it reads has been end of
life since 2019 and is the last one that still carries every image the package
ships, so a pinner chasing upstream would only churn a checksum and could lose the
GeForce 8 and 9 firmware. Its pin is frozen by decision rather than by neglect.

## Building locally

`scripts/build.py` runs on any Linux machine where you can be root; the checkout
does not need Alpine on it.

```sh
# One package, native architecture: unpacks .state/x86_64/root, writes out/packages/x86_64/
sudo scripts/build.sh --arch x86_64 --package mission-center --stage packages

# Build the matching WASM library before compiling HorizonMC
wasm="$(mktemp -d)/horizon-wasm-std.wasm"
sh scripts/horizon-wasm.sh "$wasm"
sudo scripts/build.sh --arch x86_64 --package horizonmc --stage packages \
    --horizon-wasm "$wasm"

# Everything for one architecture, then index it
sudo scripts/build.sh --arch x86_64 --horizon-wasm "$wasm"
rm -f "$wasm"
rmdir "$(dirname "$wasm")"

# Index and sign whatever is already in out/packages/, for local testing
sudo scripts/build.sh --stage index
```

Build GNOME Disks locally with the same four architecture targets.

```sh
sudo scripts/build.sh --arch x86_64 --package gnome-disk-utility --stage packages
python3 scripts/update-gnome-disk-utility.py --check
```

The GNOME Disks updater checks that the three local patches apply before
changing the `main` commit pin. GNOME Disks is a local APK target. The
publishing workflow uses its existing package list.

Use **Restore Disk Image** for `.img.zst` and `.iso.zst` images. Disks
verifies the expanded image before opening the destination for writing. Open
**Logical Volumes** from the main menu to manage volume groups, physical
volumes, logical volumes, and thin pools.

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
- Build with disposable development keys. The protected `apk-signing` job
  verifies each build signature, signs native APKv3 packages and produces
  `Packages.adb` using Zstandard level 9. Browser release signatures are preserved.

Before pushing, the checks CI runs are all local: `python3 scripts/update-files.py --check`,
`python3 scripts/update-hardinfo2.py --check`,
`python3 scripts/update-rds.py --check`,
`python3 scripts/update-software.py --check`,
`python3 scripts/update-mission-center.py --check`,
`python3 scripts/update-hylki.py --check`,
`python3 scripts/update-horizonmc.py --check`,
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

The weekly schedule, manual runs and release tags publish packages using the
shared UFLinux SFTP workflow. Scoped rebuilds replace only the origins supplied
for each architecture. The signed browser APKs retain their original signatures.
See [the publisher guide](https://github.com/UFlinux-project/uflinux/blob/main/docs/github-setup.md).

### HorizonMC build profiles

Horizon uses ThinLTO for the launcher, game and command-line tools. On x86_64
and aarch64, Cargo uses optimization level 3 and 4 codegen units. On ppc64le
and riscv64, it optimizes for size with 128 codegen units. Cross-builds use
host Cargo, Clang and LLD with the target Alpine sysroot. QEMU runs the
target package checks and installation smoke tests with a 256 MiB stack.

The launcher uses system FreeType and the controller backend uses Alpine's
shared HIDAPI. The build prepares the matching WASM standard library and
checks the launch API without downloading gameplay assets.

A mixed release carries the existing Horizon version forward if the new pair fails.
