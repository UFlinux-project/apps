#!/usr/bin/env python3
"""Refresh the GNOME Disks main-branch pin after verifying the local patches."""

import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
import urllib.request

PACKAGE = "gnome-disk-utility"
UPSTREAM = f"https://gitlab.gnome.org/GNOME/{PACKAGE}"
RECIPE = Path(__file__).resolve().parents[1] / "aports" / "apps" / PACKAGE / "APKBUILD"


def field(text, name):
    return re.search(rf"^{name}=([^\s]+)$", text, re.MULTILINE)[1]


def verify_source(commit, patches):
    name = f"{PACKAGE}-{commit}"
    with tempfile.TemporaryDirectory() as work:
        work = Path(work)
        archive = work / f"{name}.tar.gz"
        with urllib.request.urlopen(f"{UPSTREAM}/-/archive/{commit}/{archive.name}", timeout=60) as response:
            archive.write_bytes(response.read())
        with archive.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha512").hexdigest()
        with tarfile.open(archive, "r:gz") as source:
            source.extractall(work, filter="data")
        tree = work / name
        meson = (tree / "meson.build").read_text()
        version = re.search(r"^\s*version:\s*'([0-9]+(?:\.[0-9]+)*(?:\.(?:alpha|beta|rc)[0-9]*)?)'", meson, re.MULTILINE)
        if not version or "dependency('gtk4'" not in meson:
            raise ValueError("expected a GTK 4 GNOME Disks version in meson.build")
        if patches:
            # One git apply call checks and applies the complete stack atomically.
            subprocess.run(["git", "apply", *(str(RECIPE.parent / p) for p in patches)],
                           cwd=tree, check=True, capture_output=True, text=True)
    return re.sub(r"\.(alpha|beta|rc)", r"_\1", version[1]), checksum


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="report changes without rewriting the recipe")
    args = parser.parse_args()
    try:
        text = RECIPE.read_text()
        old_commit, old_version, old_release = (field(text, key) for key in ("_commit", "pkgver", "pkgrel"))
        remote = subprocess.check_output(
            ["git", "ls-remote", "--exit-code", f"{UPSTREAM}.git", "refs/heads/main"],
            text=True, timeout=60,
        )
        commit = remote.split()[0]
        if not re.fullmatch(r"[a-f0-9]{40}", commit):
            raise ValueError("could not resolve upstream main")
        archive_pattern = rf"^[0-9a-f]{{128}}  {PACKAGE}-{old_commit}\.tar\.gz$"
        if len(re.findall(archive_pattern, text, re.MULTILINE)) != 1:
            raise ValueError("expected a single source archive checksum")
        patches = re.findall(r"^\s+(\d{4}-[\w-]+\.patch)$", text, re.MULTILINE)
        version, checksum = verify_source(commit, patches)
        new_archive = f"{checksum}  {PACKAGE}-{commit}.tar.gz"
        if commit == old_commit:
            if version != old_version or not re.search(archive_pattern.replace("[0-9a-f]{128}", checksum), text, re.MULTILINE):
                raise ValueError("the pinned archive version or digest changed")
            print(f"current    {PACKAGE} {version}-r{old_release}")
            return 0
        release = int(old_release) + 1 if version == old_version else 0
        changes = {"_commit": commit, "pkgver": version, "pkgrel": str(release)}
        for key, value in changes.items():
            text = re.sub(rf"^{key}=.*$", f"{key}={value}", text, count=1, flags=re.MULTILINE)
        text = re.sub(archive_pattern, new_archive, text, count=1, flags=re.MULTILINE)
        print(f"updated    {PACKAGE} {old_version}-r{old_release} -> {version}-r{release} ({commit[:12]})")
        if args.check:
            return 1
        with tempfile.NamedTemporaryFile(mode="w", dir=RECIPE.parent, delete=False) as output:
            output.write(text)
        temporary = Path(output.name)
        try:
            temporary.chmod(RECIPE.stat().st_mode & 0o777)
            temporary.replace(RECIPE)
        finally:
            temporary.unlink(missing_ok=True)
        return 0
    except (OSError, ValueError, TypeError, IndexError, tarfile.TarError, subprocess.SubprocessError) as error:
        print(f"failed     {PACKAGE}: {getattr(error, 'stderr', None) or error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
