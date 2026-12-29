#!/usr/bin/env python3
"""Verify browser release signatures, native APKs and asset pins before publishing."""
import apk3
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
CONFIG = PROJECT / "config" / "webbrowser.json"
API = "https://api.github.com"
SUFFIX = ".apk"
BROWSER = "uflinux-webbrowser"
NATIVE = {"x86_64", "aarch64"}
FIREFOX = {"ppc64le", "riscv64"}
FIREFOX_PACKAGES = {BROWSER, BROWSER + "-intl", BROWSER + "-ublock", BROWSER + "-codec-filter"}
# What has to be there before an APK is worth indexing. .PKGINFO's `pkgver`
# already carries the -rN release.
IDENTITY = ("pkgname", "pkgver", "arch", "origin")


def configuration():
    return json.loads(CONFIG.read_text())


def on_hold(config):
    """Whether the record says this repository publishes no browser, on purpose.

    The browser is republished rather than built, so there are weeks in which the
    release this repository would pin cannot be indexed here: a baseline move
    leaves the published APKs naming libraries the new baseline no longer has.
    Saying so in the record keeps `check` and `fetch` reporting a decision instead
    of failing on an absence or, worse, passing over one silently.
    """
    return bool(config.get("hold"))


def get(url, token=None, timeout=600, accept="application/vnd.github+json"):
    request = urllib.request.Request(url)
    request.add_header("Accept", accept)
    request.add_header("User-Agent", "uflinux-apps")
    if token and url.startswith(API + "/"):
        request.add_unredirected_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as failure:
        raise SystemExit(f"GET {url}: HTTP {failure.code}")
    except urllib.error.URLError as failure:
        raise SystemExit(f"GET {url}: {failure.reason}")


def digest(path, algorithm="sha512"):
    hasher = hashlib.new(algorithm)
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            hasher.update(block)
    return hasher.hexdigest()


def architecture(name):
    """Read the architecture suffix from a signed release asset name."""
    if not name.endswith(SUFFIX):
        raise SystemExit(f"{name}: not an APK asset")
    return name[:-len(SUFFIX)].rsplit(".", 1)[1]


def package_info(path):
    subprocess.run([apk3.binary(), "--keys-dir", PROJECT / "keys", "verify", path], check=True)
    return apk3.metadata(path)


def checked(name, fields, arch, origin):
    """Fail unless an asset really is the package and architecture its name says."""
    if fields["arch"] not in ("noarch", arch):
        raise SystemExit(f"{name}: .PKGINFO says {fields['arch']}, not {arch}")
    if not name.startswith(f"{fields['pkgname']}-{fields['pkgver']}."):
        raise SystemExit(f"{name}: .PKGINFO says {fields['pkgname']}-{fields['pkgver']}")
    if fields["origin"] != origin:
        raise SystemExit(f"{name}: origin is {fields['origin']}, "
                         f"expected {origin}")
    return fields["pkgname"], fields["pkgver"]


def verified(name, key, directory, urls, token=None):
    """Download an asset and its .sig, and check the signature before returning it.

    The detached signature covers the compressed asset, because that is what the
    release ships, so it is checked before anything is decompressed: a wrong byte
    is then a failed download rather than a hash mismatch three steps later.
    """
    asset = directory / name
    # An API asset URL serves metadata unless bytes are asked for; the release's
    # own URL serves bytes either way.
    asset.write_bytes(get(urls[name], token, accept="application/octet-stream"))
    (directory / (name + ".sig")).write_bytes(
        get(urls[name + ".sig"], token, accept="application/octet-stream"))
    result = subprocess.run(["openssl", "dgst", "-sha384", "-verify", str(key),
                             "-signature", str(directory / (name + ".sig")), str(asset)],
                            capture_output=True)
    if result.returncode:
        raise SystemExit(f"{name}: signature does not verify against {key.name}")
    return asset


def release(repository, tag, token):
    """One release's metadata, its assets, and how to download them."""
    # /releases/tags/{tag} would be the direct answer, but it only knows about
    # published releases, and `update` has to be runnable against the nightly
    # draft to see what a release holds before it is published.
    body = [item for item in
            json.loads(get(f"{API}/repos/{repository}/releases", token).decode())
            if item.get("tag_name") == tag]
    if not body:
        raise SystemExit(f"{repository} has no release tagged {tag} that this "
                         "request could see: it does not exist, or it is a draft "
                         "and no token was given")
    body = body[0]
    assets = {asset["name"]: asset for asset in body.get("assets", [])}
    if not assets:
        raise SystemExit(f"release {tag} has no assets")
    # The URL a build uses needs no token, which is the whole point of publishing
    # a release. A draft answers 404 there even with a token, so reading one goes
    # through the API's own asset URL instead; the recorded base stays the
    # anonymous one, because that is what a build will use.
    base = next(iter(assets.values()))["browser_download_url"].rsplit("/", 1)[0]
    urls = {name: (asset["url"] if body.get("draft") and token else f"{base}/{name}")
            for name, asset in assets.items()}
    return body, assets, base, urls


def architectures():
    return set(json.loads((PROJECT / "config/architectures.json").read_text()))


def browser_packages(packages, targets):
    """The new browser ships as one native package per selected architecture."""
    if set(packages) != {BROWSER} or set(packages[BROWSER]["arches"]) != targets:
        raise SystemExit(f"expected only {BROWSER} for {', '.join(sorted(targets))}")


def firefox_pins(config):
    """Keep the original signed Firefox release across successive native updates."""
    old = config.get("legacy", config)
    if not old.get("firefox") or set(old["packages"]) != FIREFOX_PACKAGES:
        raise SystemExit("a two-target update requires the existing Firefox release")
    legacy = {key: old[key] for key in ("firefox", "release", "release_url", "download_base")}
    legacy["packages"] = {}
    for package, entry in old["packages"].items():
        if not FIREFOX <= set(entry["arches"]):
            raise SystemExit(f"missing Firefox pins for {package}")
        legacy["packages"][package] = {
            "version": entry["version"],
            "arches": {arch: entry["arches"][arch] for arch in sorted(FIREFOX)},
        }
    return legacy


def sources(config):
    """Require one complete browser stack on each architecture before any download."""
    arches = architectures()
    if "legacy" in config:
        browser_packages(config["packages"], NATIVE)
        if arches != NATIVE | FIREFOX or firefox_pins(config) != config["legacy"]:
            raise SystemExit("invalid Firefox architecture or package selection")
        return [config, config["legacy"]]
    expected = FIREFOX_PACKAGES if "firefox" in config else {BROWSER}
    if set(config["packages"]) != expected or any(
        set(entry["arches"]) != arches for entry in config["packages"].values()
    ):
        raise SystemExit("browser release does not cover every architecture")
    return [config]


def cmd_update(args):
    """Rewrite the lock file from a release of the browser repository."""
    config = configuration()
    token = args.token or os.environ.get("GITHUB_TOKEN", "")
    body, assets, base, urls = release(config["repository"], args.release, token)
    if body.get("draft"):
        print("note: this is a draft release, so its assets answer 404 without a "
              "token: a build cannot download what it cannot verify")
    key = PROJECT / config["signing_key"]
    packages = {}
    with tempfile.TemporaryDirectory() as scratch:
        directory = Path(scratch)
        for name in sorted(assets):
            if not name.endswith(SUFFIX) or args.skip in name:
                continue
            asset = verified(name, key, directory, urls, token)
            apk = asset
            arch = architecture(name)
            fields = package_info(apk)
            package, version = checked(name, fields, arch, config["origin"])
            if fields["arch"] != arch:
                raise SystemExit(f"{name} must be a native APK")
            entry = packages.setdefault(package, {"version": version, "arches": {}})
            if entry["version"] != version:
                raise SystemExit(f"{package}: {arch} is at {version}, another "
                                 f"architecture at {entry['version']}")
            if arch in entry["arches"]:
                raise SystemExit(f"duplicate {package} package for {arch}")
            entry["arches"][arch] = {
                "asset": name,
                "sha512": digest(asset),
                "apk_sha512": digest(apk),
                "size": asset.stat().st_size,
            }
            print(f"{package:34} {arch:8} {asset.stat().st_size / 2**20:7.1f} MiB")
    if not packages:
        raise SystemExit(f"release {args.release} publishes no APKs to republish")
    browser_packages(packages, NATIVE if args.native_pair else architectures())
    if args.native_pair:
        config["legacy"] = firefox_pins(config)
    else:
        config.pop("legacy", None)
    config.update({"release": args.release, "release_url": body["html_url"],
                   "download_base": base, "packages": packages})
    version = next(iter(packages.values()))["version"].split("-r")[0]
    config.pop("firefox", None)
    if "_pre" in version and not args.native_pair:
        raise SystemExit("preview builds require --native-pair")
    config.update({"engine": "cef", "chromium": version.split("_")[0]})
    # Recording a release that can be indexed here is what ending a hold means;
    # leaving the note behind would say the repository publishes no browser while
    # the record two lines below lists four architectures of it.
    config.pop("hold", None)
    sources(config)
    CONFIG.write_text(json.dumps(config, indent=2) + "\n")
    print(f"recorded {sum(len(entry['arches']) for entry in packages.values())} APKs "
          f"from {args.release} in {CONFIG.relative_to(PROJECT)}")


def cmd_check(args):
    """Say whether the record describes a release a build can download.

    Cheap on purpose: metadata and sizes only, no bodies. The expensive proof is
    `fetch`, and the point of checking first is that a record that names a
    released-then-deleted asset, or a release that was left a draft, fails in
    seconds instead of after every architecture spent an hour compiling.
    """
    config = configuration()
    token = args.token or os.environ.get("GITHUB_TOKEN", "")
    key = PROJECT / config["signing_key"]
    if not key.is_file():
        raise SystemExit(f"{config['signing_key']}: the browser's public key is missing")
    if not config.get("packages") and on_hold(config):
        # Nothing to ask the release about: this repository publishes no browser
        # until the hold is lifted, and the reason is in the record rather than in
        # this step's absence.
        print(f"web browser on hold, so this repository indexes none: "
              f"{config['hold']}")
        return
    for source in sources(config):
        check_release(config["repository"], source, token, key)


def check_release(repository, config, token, key):
    body, assets, base, _ = release(repository, config["release"], token)
    if body.get("draft"):
        raise SystemExit(f"{config['release']} is still a draft: GitHub answers an "
                         f"anonymous GET of its assets with 404, so a build could "
                         f"not download it (publish it, or record another release)")
    if base != config["download_base"]:
        raise SystemExit(f"{config['release']}: the release now downloads from "
                         f"{base}, the record says {config['download_base']}")
    recorded = {(entry["arches"][arch]["asset"], arch): entry["arches"][arch]
                for entry in config["packages"].values() for arch in entry["arches"]}
    if not recorded:
        raise SystemExit(f"{CONFIG.name} records no APKs; run webbrowser-release.py "
                         f"update --release {config['release']}")
    for (name, arch), record in sorted(recorded.items()):
        if name not in assets or name + ".sig" not in assets:
            raise SystemExit(f"{name}: the {config['release']} release no longer "
                             "publishes this asset and signature")
        if assets[name]["size"] != record["size"]:
            raise SystemExit(f"{name}: the release publishes {assets[name]['size']} "
                             f"bytes, the record was made from {record['size']}; the "
                             "asset was replaced, run webbrowser-release.py update")
    print(f"{config['release']} publishes {len(recorded)} web browser APKs for "
          f"{', '.join(sorted({arch for _, arch in recorded}))}, "
          f"signed by {key.name}")


def cmd_fetch(args):
    """Verify every recorded APK and place it in the spool for build.py."""
    config = configuration()
    token = args.token or os.environ.get("GITHUB_TOKEN", "")
    key = PROJECT / config["signing_key"]
    if not key.is_file():
        raise SystemExit(f"{config['signing_key']}: the browser's public key is missing")
    if not config.get("packages") and on_hold(config):
        if args.all_arches:
            raise SystemExit("cannot publish a browser-only update while the browser is on hold")
        # The publication loses nothing by this: an index without a browser is
        # what the hold in the record says this release publishes.
        print(f"web browser on hold, so nothing to fetch: {config['hold']}")
        return
    releases = sources(config)
    spool = Path(args.to)
    if args.all_arches:
        for arch in architectures():
            (spool / arch).mkdir(parents=True, exist_ok=True)
    built = sorted(path.name for path in spool.glob("*") if path.is_dir()) \
        if spool.is_dir() else []
    if not built:
        raise SystemExit(f"nothing built under {spool}; run collect-packages.py first")
    total = 0
    for source in releases:
        base = args.base if source is config and args.base else source["download_base"]
        total += fetch_release(source, base, config["origin"], token, key, spool, built)
    if not total:
        raise SystemExit("no architecture in the spool has a browser build")


def fetch_release(config, base, origin, token, key, spool, built):
    urls = {name: f"{base}/{name}"
            for entry in config["packages"].values()
            for record in entry["arches"].values()
            for name in (record["asset"], record["asset"] + ".sig")}
    total = 0
    for package, entry in sorted(config["packages"].items()):
        for arch, record in sorted(entry["arches"].items()):
            if arch not in built:
                # A local or partial build only needs the selected architectures.
                print(f"skip {package} for {arch}: this run built no {arch} packages")
                continue
            with tempfile.TemporaryDirectory() as scratch:
                directory = Path(scratch)
                asset = verified(record["asset"], key, directory, urls, token)
                if digest(asset) != record["sha512"]:
                    raise SystemExit(f"{record['asset']}: what {base} serves does not "
                                     f"match the {config['release']} record in "
                                     f"{CONFIG.name}; if the release is right, run "
                                     "webbrowser-release.py update")
                apk = asset
                if digest(apk) != record["apk_sha512"]:
                    raise SystemExit(f"{record['asset']}: the native APK does "
                                     "not match the record")
                found, version = checked(record["asset"], package_info(apk),
                                         arch, origin)
                if (found, version) != (package, entry["version"]):
                    raise SystemExit(f"{record['asset']}: .PKGINFO says {found}-{version}, "
                                     f"the record says {package}-{entry['version']}")
                destination = spool / arch / f"{package}-{entry['version']}.apk"
                destination.write_bytes(apk.read_bytes())
                total += 1
                print(f"{destination.relative_to(spool)}  "
                      f"{destination.stat().st_size / 2**20:.1f} MiB")
    print(f"republished {total} web browser APKs from {config['release']}")
    return total


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    update = commands.add_parser("update", help="record a release in the lock file")
    update.add_argument("--release", required=True, help="release tag to record, e.g. v161.0")
    update.add_argument("--token", help="GitHub token; defaults to $GITHUB_TOKEN")
    update.add_argument("--engine", choices=("cef",), help=argparse.SUPPRESS)
    update.add_argument("--native-pair", action="store_true",
                        help="update x86_64 and aarch64 and retain Firefox for ppc64le and riscv64")
    update.add_argument("--skip", default="-dbg",
                        help="leave out assets whose name contains this")
    update.set_defaults(function=cmd_update)
    check = commands.add_parser("check", help="say whether the record can be downloaded")
    check.add_argument("--token", help="GitHub token; defaults to $GITHUB_TOKEN")
    check.set_defaults(function=cmd_check)
    fetch = commands.add_parser("fetch", help="verify the recorded APKs into the spool")
    fetch.add_argument("--to", default=str(PROJECT / "out" / "packages"),
                       help="the spool that build.py --stage index reads")
    fetch.add_argument("--all-arches", action="store_true",
                       help="populate an empty spool for a browser-only update")
    fetch.add_argument("--base", help="where the assets live; defaults to the record")
    fetch.add_argument("--token", help="GitHub token, for a release not yet published")
    fetch.set_defaults(function=cmd_fetch)
    args = parser.parse_args(argv)
    args.function(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
