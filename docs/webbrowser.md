# The web browser is republished, not built

`uflinux-webbrowser` is in this repository's index, but no recipe here builds it.
[UFlinux-project/uflinux-webbrowser](https://github.com/UFlinux-project/uflinux-webbrowser)
builds Firefox from source: hours of compiler time per architecture, a PGO and
BOLT training run, its own signing key, and ~1 GiB of objdir per architecture. As
a recipe here it would be rebuilt by every push that touches anything, and every
release run of this repository would pay for it again.

So the browser repository builds, signs and publishes its APKs as a GitHub
release, and this repository *republishes* them: the APKs join the index, so one
repository URL and one `apk add` line install the whole desktop.

```
config/webbrowser.json           what release is pinned and what it contains
keys/uflinux-webbrowser.ec384.pub the browser project's public key
scripts/webbrowser-release.py    update / check / fetch, the three commands
```

## The record

`config/webbrowser.json` is a lock file in the same spirit as
`config/apps.lock.json`: it names a release tag, its download URL, and per
architecture and package the asset name, the SHA-512 of the compressed asset and
of the APK inside it, and its size. `scripts/webbrowser-release.py update
--release v153.8.0` writes it, after verifying every asset's detached `.sig`
against `keys/uflinux-webbrowser.ec384.pub` and reading the package identity out
of each APK's `.PKGINFO`. Nothing is recorded that was not verified, so the file
is a claim about a release rather than a hand-typed guess: a wrong hash in it is
a lie about a download, and CI will catch it.

Bumping the browser is therefore two steps: run `update` with the new tag, commit
the result with everything else in the release. The `packages` key lists what has
to be in the release, so a release that lost a subpackage is an error rather than
a repository that quietly got smaller.

The pinned release does not have to be newer than the one before it. The browser
tracks Firefox ESR, which is a stable branch with its own number series: moving
from a rapid-release build to an ESR build is a *downgrade* in version terms, and
`apk` will not take an installed 161.0 down to 153.8.0 on its own. `apk add -u`
leaves the newer package in place; the upgrade needs `--allow-downgrades`. That is
the cost of shipping the supported branch rather than whatever was cut last week,
and it is a one-time cost per transition, paid by the person doing the upgrade.

## What CI does

`checks` runs `webbrowser-release.py check`, which asks the release - metadata
only, no downloads - whether the record still matches it: that the release exists
and is *published*, that every recorded asset is still there at the recorded
size, and that every recorded architecture is one this repository indexes. A
release that was unpublished, replaced under the same tag, or left a draft fails
there in seconds instead of an hour later, after every shard compiled.

`publish` runs `webbrowser-release.py fetch` after the artifacts have been sorted
into the spool and before the repository is indexed. It re-downloads each asset,
checks its signature, its hash, and that its `.PKGINFO` still says the package,
version, architecture and origin the record says, and writes it into
`out/packages/<arch>/` as `<name>-<version>.apk`. From there `build.py --stage
index` indexes it beside the packages this workflow built.

`gate` runs between the two, at publish time rather than when `checks` ran hours
earlier, and asks the *deployed* site how old it is
(`scripts/publish-gate.py`). Publishing replaces the whole repository, so the last
run to finish wins, and a release whose slowest shard is an emulated architecture
can arrive after a later release has already published. The browser is the package
where that shows: the index would move back to the Firefox the older release
pinned, which looks exactly like a fix that never happened. The gate then skips the
publication instead.

A `v*` release tag publishes for real. A draft does not: GitHub answers an
anonymous GET of a draft's asset with 404, and a recipe cannot verify a download
it cannot make. That is why `check` refuses a draft rather than warning about it.

## Signatures, and why nothing is re-signed

An APK's signature is a gzip member in front of the archive it covers. Adding a
second signature - which is what re-signing with this repository's key amounts to
- invalidates the first: measured with apk-tools 3.0.9, `apk index` then reports
`BAD signature` for that package, even with both keys trusted. Stripping the
signature and signing afresh fails the same way. So the browser's APKs go into
this repository's index exactly as published, and:

- `build.py` installs `keys/uflinux-webbrowser.ec384.pub` in the indexing chroot,
  because `apk index` verifies an APK's own signature before it will describe it;
- the same key file is published beside the repository and named on the landing
  page, because a client verifies that signature before installing;
- only `APKINDEX.tar.gz` is signed here, with this repository's key, which is what
  proves the index itself came from this repository.

A client therefore needs both keys, and the landing page's snippet copies both.
The browser's key is a committed file, not a secret: rotating it upstream is a
commit here, and a client that trusts the old key stops verifying the browser
until it fetches the new one.

## Architectures

The browser ships `x86_64` and `aarch64`; this repository also targets
`ppc64le` and `riscv64`. `fetch` skips an architecture whose spool directory does
not exist, so an architecture with no browser build simply does not get the
package. If a build shard failed, the same mechanism keeps the browser version
that is already published for that architecture, since the carry-over recognises
the browser's origin as one this repository publishes.

## Trying it without a release

`fetch` accepts `--base` and `--to`, so a local directory of assets can stand in
for the release:

```sh
python3 scripts/webbrowser-release.py fetch --base file:///tmp/assets --to out/packages
sudo scripts/build.sh --stage index --baseline-url ""
```

The assets have to be the real ones: the signature is checked against the
committed key, so a re-made APK will not pass.
