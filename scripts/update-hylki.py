#!/usr/bin/env python3
"""Refresh Hylki's recipe from its latest stable GitHub release."""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import sys
import tarfile
import tempfile
import tomllib
import urllib.request

RECIPE = Path(__file__).resolve().parents[1] / "aports/apps/hylki/APKBUILD"
RELEASE = "https://api.github.com/repos/hyprlab/hylki/releases/latest"
ARCHIVE = "https://codeload.github.com/hyprlab/hylki/tar.gz/refs/tags/v"
VERSION = r"[0-9]+\.[0-9]+\.[0-9]+"


def fetch(url, token=None):
    request = urllib.request.Request(url, headers={"User-Agent": "uflinux-apps-update-hylki"})
    if token:
        request.add_unredirected_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def latest_version():
    release = json.loads(fetch(RELEASE, os.environ.get("GITHUB_TOKEN")))
    tag = release.get("tag_name") if isinstance(release, dict) else None
    if (not isinstance(tag, str) or not re.fullmatch("v" + VERSION, tag)
            or release.get("draft") is not False or release.get("prerelease") is not False):
        raise ValueError(f"latest GitHub release has no stable version tag ({tag!r})")
    return tag[1:]


def source_checksum(version):
    blob = fetch(ARCHIVE + version)
    manifest_path = f"hylki-{version}/Cargo.toml"
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as archive:
        manifest = archive.getmember(manifest_path)
        if not manifest.isfile():
            raise ValueError(f"{manifest_path} is not a regular file")
        package = tomllib.loads(archive.extractfile(manifest).read().decode())["package"]
    if package.get("name") != "hylki" or package.get("version") != version:
        raise ValueError(f"{manifest_path} does not describe Hylki {version}")
    return hashlib.sha512(blob).hexdigest()


def update(check):
    text = RECIPE.read_text()
    version_field = re.search(rf"^pkgver=({VERSION})$", text, re.M)
    revision_field = re.search(r"^pkgrel=([0-9]+)$", text, re.M)
    if not version_field or not revision_field:
        raise ValueError("APKBUILD is missing a valid pkgver or pkgrel")
    old_version = version_field[1]
    old_revision = revision_field[1]
    checksum_line = re.search(rf"^([0-9a-f]{{128}})  hylki-{re.escape(old_version)}\.tar\.gz$",
                              text, re.M)
    if not checksum_line:
        raise ValueError(f"APKBUILD is missing the archive checksum for {old_version}")

    version = latest_version()
    if tuple(map(int, version.split("."))) < tuple(map(int, old_version.split("."))):
        raise ValueError(f"latest upstream release {version} is older than the pin {old_version}")
    checksum = source_checksum(version)
    if version == old_version:
        if checksum != checksum_line[1]:
            raise ValueError(f"source checksum changed for the pinned release {version}")
        print(f"current    hylki {version}-r{old_revision}")
        return 0

    if not check:
        updated = text.replace(checksum_line[0], f"{checksum}  hylki-{version}.tar.gz", 1)
        updated = re.sub(r"^pkgrel=[0-9]+$", "pkgrel=0", updated, count=1, flags=re.M)
        updated = re.sub(rf"^pkgver={VERSION}$", f"pkgver={version}", updated, count=1, flags=re.M)
        if RECIPE.read_text() != text:
            raise ValueError("APKBUILD changed during the update")
        fd, name = tempfile.mkstemp(dir=RECIPE.parent, suffix=".tmp")
        temporary = Path(name)
        try:
            with os.fdopen(fd, "w") as handle:
                handle.write(updated)
            temporary.chmod(stat.S_IMODE(RECIPE.stat().st_mode))
            temporary.replace(RECIPE)
        finally:
            temporary.unlink(missing_ok=True)

    print(f"updated    hylki {old_version}-r{old_revision} -> {version}-r0 (pkgver, pkgrel, sha512sums)")
    return int(check)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="report a stale recipe without writing")
    args = parser.parse_args()
    try:
        return update(args.check)
    except (OSError, ValueError, KeyError, tarfile.TarError) as error:
        print(f"failed     hylki: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
