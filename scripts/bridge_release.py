#!/usr/bin/env python3
"""Verify the complete signed Bridge release before staging a single APK."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess as sp
import tempfile

import apk3

ROOT = Path(__file__).resolve().parents[1]
PIN = ROOT / "config/bridge.json"
KEYS = ROOT / "keys"
URL = "https://github.com/UFlinux-project/uflinux-bridge/releases/download/"
NAME = "uflinux-bridge"
BACKENDS = {"x86_64": (), "aarch64": ("box64", "fex"), "riscv64": ("box64", "felix86"), "ppc64le": ("box64",)}


def download(tag, asset, target):
    sp.run(["curl", "--fail", "--silent", "--show-error", "--location", "--proto", "=https",
            "--proto-redir", "=https", "--retry", "4", "-o", target, URL + tag + "/" + asset], check=True)


def inventory(version):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+-r[0-9]+", version):
        raise ValueError("invalid Bridge version")
    return {f"{name}-{version}.{arch}.apk": (arch, name)
            for arch, backends in BACKENDS.items()
            for name in [NAME, NAME + "-advisor", NAME + "-youki", *(NAME + "-" + b for b in backends)]}


def validate(manifest, tag):
    version = manifest["version"]
    expected = inventory(version)
    if "v" + version.split("-")[0] != tag or set(manifest["files"]) != set(expected):
        raise ValueError("incomplete or unexpected Bridge release")
    for sha in manifest["files"].values():
        if not re.fullmatch("[a-f0-9]{128}", sha):
            raise ValueError("invalid Bridge digest")
    return expected


def release(tag, pin=None, dest=None):
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise ValueError("invalid Bridge release tag")
    with tempfile.TemporaryDirectory() as work:
        base = Path(work)
        path = base / "manifest.json"
        download(tag, path.name, path)
        download(tag, "manifest.sig", base / "manifest.sig")
        sp.run(["openssl", "dgst", "-sha384", "-verify", KEYS / apk3.KEY, "-signature",
                base / "manifest.sig", path], check=True)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if pin is not None and digest != pin:
            raise ValueError("Bridge manifest differs from the release pin")
        manifest = json.loads(path.read_bytes())
        version = manifest["version"]
        expected = validate(manifest, tag)
        for asset, (arch, name) in expected.items():
            package = base / asset
            download(tag, asset, package)
            with package.open("rb") as stream:
                if hashlib.file_digest(stream, "sha512").hexdigest() != manifest["files"][asset]:
                    raise ValueError("Bridge APK digest mismatch")
            sp.run([apk3.binary(), "--keys-dir", KEYS, "verify", package], check=True)
            data = apk3.metadata(package)
            if (data["name"], data["origin"], data["version"], data["arch"]) != (name, NAME, version, arch):
                raise ValueError(f"{asset}: incorrect APK identity")
        if dest:
            for asset, (arch, name) in expected.items():
                target = dest / arch / f"{name}-{version}.apk"
                if target.exists():
                    raise ValueError(f"duplicate package {target}")
            for asset, (arch, name) in expected.items():
                (dest / arch).mkdir(parents=True, exist_ok=True)
                shutil.copyfile(base / asset, dest / arch / f"{name}-{version}.apk")
        return {"tag": tag, "manifest_sha256": digest}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("pin", "check", "fetch"))
    parser.add_argument("--tag")
    parser.add_argument("--required", action="store_true")
    args = parser.parse_args()
    if args.action == "pin":
        if not args.tag:
            parser.error("pin requires --tag")
        pin = release(args.tag)
        PIN.write_text(json.dumps(pin, indent=2) + "\n")
        return
    pin = json.loads(PIN.read_text())
    if pin.get("hold"):
        if args.required:
            raise ValueError(pin["hold"])
        print(pin["hold"])
        return
    if not re.fullmatch("[a-f0-9]{64}", pin["manifest_sha256"]):
        raise ValueError("missing release pin")
    release(pin["tag"], pin["manifest_sha256"], ROOT / "out/packages" if args.action == "fetch" else None)


if __name__ == "__main__":
    main()
