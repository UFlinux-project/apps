#!/usr/bin/env python3
"""Sort downloaded build artifacts into the per-architecture spool.

The compile job uploads one artifact per (architecture, package) shard, named
"apk-<arch>-<package>". An APK filename itself carries no architecture - abuild
records it in the directory above the file, which artifacts flatten away - so
the architecture is taken from the artifact directory that download-artifact
creates. The APKs are written back out as out/packages/<arch>/*.apk, which is
what "build.py --stage index" expects.

The same filename is expected to turn up under several architectures: mission-center is
built once per architecture and named the same every time, and abuild builds
-doc and the completion subpackages as noarch, which the build stage collects
into the building architecture's own directory so that every architecture's
directory is self-contained. Architectures are therefore kept strictly apart
here; only two artifacts for the *same* architecture disagreeing about one name
is an error.
"""

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
ARCHES = sorted(json.loads((PROJECT / "config/architectures.json").read_text()),
                key=len, reverse=True)
PREFIX = "apk-"
HORIZON_PACKAGES = ("horizonmc", "horizonmc-client")
HORIZON_SHARDS = {f"{PREFIX}{arch}-horizonmc" for arch in ARCHES}
FFMPEG_PACKAGES = (
    "ffmpeg", "ffmpeg-dbg", "ffmpeg-dev", "ffmpeg-doc", "ffplay", "ffmpeg-libs",
    "ffmpeg-libavcodec", "ffmpeg-libavdevice", "ffmpeg-libavfilter", "ffmpeg-libavformat",
    "ffmpeg-libavutil", "ffmpeg-libswresample", "ffmpeg-libswscale",
)
FFMPEG_DEPENDENCIES = ("libvmaf", "openapv", "zvbi")
FFMPEG_SHARDS = {f"{PREFIX}{arch}-ffmpeg" for arch in ARCHES}



def architecture(name):
    """Return the architecture an artifact directory name refers to."""
    if not name.startswith(PREFIX):
        return None
    remainder = name[len(PREFIX):]
    return next((arch for arch in ARCHES if remainder.startswith(arch + "-")), None)


def digest(path):
    return hashlib.sha256(path.read_bytes()).digest()


def collect(spool, spooled, omitted=()):
    """Copy every artifact's APKs into <spooled>/<arch>, and report what was found."""
    found = 0
    architectures = set()
    for artifact in sorted(p for p in spool.iterdir() if p.is_dir()):
        if artifact.name in omitted:
            continue
        arch = architecture(artifact.name)
        if arch is None:
            raise SystemExit("unexpected artifact name: " + artifact.name)
        target = spooled / arch
        target.mkdir(parents=True, exist_ok=True)
        architectures.add(arch)
        for apk in sorted(artifact.rglob("*.apk")):
            destination = target / apk.name
            # One architecture builds any given package exactly once, so a
            # collision here means the spool is inconsistent - unless the bytes
            # agree, which makes the second copy harmless.
            if destination.exists() and digest(destination) != digest(apk):
                raise SystemExit(f"{apk.name}: built for {arch} twice with "
                                 "different content")
            shutil.copy2(apk, destination)
            if apk.with_suffix(".pub").exists():
                shutil.copy2(apk.with_suffix(".pub"), destination.with_suffix(".pub"))
            found += 1
    return found, architectures


def horizon_error(spool):
    versions = set()
    for arch in ARCHES:
        shard = spool / f"apk-{arch}-horizonmc"
        apks = list(shard.rglob("*.apk"))
        if len(apks) != len(HORIZON_PACKAGES):
            return f"{arch}: expected a Horizon launcher and client APK from this run"
        for package in HORIZON_PACKAGES:
            files = list(shard.glob(f"{package}-[0-9]*.apk"))
            if len(files) != 1:
                return f"{arch}: expected one {package} APK from this run"
            versions.add(files[0].stem.removeprefix(package + "-"))
    if len(versions) != 1:
        return "Horizon launcher and client versions differ across build shards"
    return None


def ffmpeg_error(spool):
    versions = set()
    for arch in ARCHES:
        shard = spool / f"apk-{arch}-ffmpeg"
        dependencies = FFMPEG_DEPENDENCIES + (("rockchip-mpp",) if arch == "aarch64" else ())
        for package in FFMPEG_PACKAGES + dependencies:
            files = list(shard.glob(f"{package}-[0-9]*.apk"))
            if len(files) != 1:
                return f"{arch}: expected one {package} APK from this run"
            if package in FFMPEG_PACKAGES:
                versions.add(files[0].stem.removeprefix(package + "-"))
    if len(versions) != 1:
        return "FFmpeg component versions differ across build shards"
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from", dest="spool", default=str(PROJECT / ".spool"))
    parser.add_argument("--to", dest="spooled", default=str(PROJECT / "out" / "packages"))
    horizon = parser.add_mutually_exclusive_group()
    horizon.add_argument("--require-horizon", action="store_true")
    horizon.add_argument("--optional-horizon", action="store_true")
    ffmpeg = parser.add_mutually_exclusive_group()
    ffmpeg.add_argument("--require-ffmpeg", action="store_true")
    ffmpeg.add_argument("--optional-ffmpeg", action="store_true")
    args = parser.parse_args(argv)

    spool, spooled = Path(args.spool), Path(args.spooled)
    if not spool.is_dir():
        raise SystemExit("no spool directory: " + str(spool))
    omitted = set()
    for name, shards, verify, required, optional in (
        ("Horizon", HORIZON_SHARDS, horizon_error, args.require_horizon, args.optional_horizon),
        ("FFmpeg", FFMPEG_SHARDS, ffmpeg_error, args.require_ffmpeg, args.optional_ffmpeg),
    ):
        if required or optional or any((spool / shard).is_dir() for shard in shards):
            if error := verify(spool):
                if required:
                    raise SystemExit(error)
                print(f"::warning::{name} update omitted. {error}", file=sys.stderr)
                omitted.update(shards)
    stray = [str(p.relative_to(spool)) for p in spool.rglob("*.apk")
             if architecture(p.parent.name) is None and p.relative_to(spool).parts[0] not in omitted]
    if stray:
        raise SystemExit("APKs outside a build artifact directory: " + ", ".join(stray))
    found, architectures = collect(spool, spooled, omitted)
    if not found:
        raise SystemExit("no packages in " + str(spool))
    print(f"collected {found} packages for {len(architectures)} architectures: "
          + " ".join(sorted(architectures)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
