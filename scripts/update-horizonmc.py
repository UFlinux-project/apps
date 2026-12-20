#!/usr/bin/env python3
"""Refresh the horizonmc recipe from Horizon Free's latest stable launcher release."""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import urllib.request

RECIPE = Path(__file__).resolve().parents[1] / "aports/apps/horizonmc/APKBUILD"
REPO = "0CYBER/horizon-free"
RELEASE = f"https://api.github.com/repos/{REPO}/releases/latest"
ARCHIVE = f"https://codeload.github.com/{REPO}/tar.gz/"
VERSION = r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
COMMIT = r"[0-9a-f]{40}"


def fetch(url, token=None):
    request = urllib.request.Request(url, headers={"User-Agent": "uflinux-apps-update-horizonmc"})
    if token:
        request.add_unredirected_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def latest_version():
    release = json.loads(fetch(RELEASE, os.environ.get("GITHUB_TOKEN")))
    tag = release.get("tag_name") if isinstance(release, dict) else None
    match = re.fullmatch(rf"launcher@({VERSION})", tag) if isinstance(tag, str) else None
    if not match or release.get("draft") is not False or release.get("prerelease") is not False:
        raise ValueError(f"latest GitHub release has no stable launcher tag ({tag!r})")
    return match[1]


def tagged_commit(version):
    tag = f"refs/tags/launcher@{version}"
    peeled = tag + "^{}"
    result = subprocess.run(
        ["git", "ls-remote", "--exit-code", f"https://github.com/{REPO}.git", tag, peeled],
        check=True, capture_output=True, text=True, timeout=120)
    refs = {ref: sha for sha, ref in (line.split("\t") for line in result.stdout.splitlines())}
    commit = refs.get(peeled) or refs.get(tag, "")
    if not re.fullmatch(COMMIT, commit):
        raise ValueError(f"could not resolve launcher@{version} to a commit")
    return commit


def check_patches(archive, commit):
    """Apply the recipe patches in order before accepting a new source pin."""
    sources = re.search(r'^source="([^"]+)"', RECIPE.read_text(), re.M)[1].split()
    with tempfile.TemporaryDirectory() as work:
        for name in sources:
            if not name.endswith(".patch"):
                continue
            patch = RECIPE.parent / name
            for target in re.findall(r"^--- a/(\S+)", patch.read_text(), re.M):
                path = Path(work) / target
                if Path(target).is_absolute() or ".." in Path(target).parts:
                    raise ValueError(f"Invalid patch path: {target}")
                if not path.exists():
                    member = archive.getmember(f"horizon-free-{commit}/{target}")
                    if not member.isfile():
                        raise ValueError(f"Expected regular file: {target}")
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(archive.extractfile(member).read())
            subprocess.run(["git", "apply", str(patch)], cwd=work, check=True)


def source_checksum(commit, version):
    blob = fetch(ARCHIVE + commit)
    path = f"horizon-free-{commit}/launcher/Cargo.toml"
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as archive:
        manifest = archive.getmember(path)
        if not manifest.isfile():
            raise ValueError(f"{path} is not a regular file")
        package = tomllib.loads(archive.extractfile(manifest).read().decode())["package"]
        # Cargo package names can change even when the binary names stay stable.
        for crate, binary in re.findall(r"-p ([\w-]+) --bin ([\w-]+)", RECIPE.read_text()):
            base = f"horizon-free-{commit}/crates/{crate}"
            config = tomllib.loads(archive.extractfile(f"{base}/Cargo.toml").read().decode())
            targets = {entry["name"] for entry in config.get("bin", [])}
            if config["package"].get("autobins", True) and f"{base}/src/main.rs" in archive.getnames():
                targets.add(config["package"]["name"])
            if config["package"]["name"] != crate or binary not in targets:
                raise ValueError(f"{crate} does not provide the expected {binary} binary")
        check_patches(archive, commit)
    if package.get("name") != "horizon-launcher" or package.get("version") != version:
        raise ValueError(f"{path} does not describe launcher version {version}")
    return hashlib.sha512(blob).hexdigest()


def update(check):
    text = RECIPE.read_text()
    fields = {}
    for name, pattern in (("pkgver", VERSION), ("pkgrel", r"[0-9]+"), ("_commit", COMMIT)):
        match = re.search(rf"^{name}=({pattern})$", text, re.M)
        if not match:
            raise ValueError(f"APKBUILD is missing a valid {name}")
        fields[name] = match[1]
    old_version, old_revision, old_commit = (fields[k] for k in ("pkgver", "pkgrel", "_commit"))
    archive_line = re.search(rf"^([0-9a-f]{{128}})  horizon-free-{old_commit}\.tar\.gz$", text, re.M)
    if not archive_line:
        raise ValueError("APKBUILD is missing the pinned archive checksum")

    version = latest_version()
    if tuple(map(int, version.split("."))) < tuple(map(int, old_version.split("."))):
        raise ValueError(f"latest upstream release {version} is older than the pin {old_version}")
    if version == old_version:
        # The recipe can include follow-up fixes made after the release tag.
        if source_checksum(old_commit, old_version) != archive_line[1]:
            raise ValueError(f"source checksum changed for the pinned commit {old_commit}")
        print(f"current    horizonmc {old_version}-r{old_revision}")
        return 0

    commit = tagged_commit(version)
    checksum = source_checksum(commit, version)
    if not check:
        updated = text.replace(archive_line[0], f"{checksum}  horizon-free-{commit}.tar.gz", 1)
        for name, new in (("pkgver", version), ("pkgrel", "0"), ("_commit", commit)):
            updated = re.sub(rf"^{name}={re.escape(fields[name])}$",
                             f"{name}={new}", updated, count=1, flags=re.M)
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

    print(f"updated    horizonmc {old_version}-r{old_revision} -> {version}-r0 "
          "(pkgver, pkgrel, _commit, sha512sums)")
    return int(check)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="report a stale recipe without writing")
    args = parser.parse_args()
    try:
        return update(args.check)
    except (OSError, ValueError, KeyError, tarfile.TarError, subprocess.SubprocessError) as error:
        print(f"failed     horizonmc: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
