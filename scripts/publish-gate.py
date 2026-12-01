#!/usr/bin/env python3
"""Decide whether this run is still allowed to publish the site.

The repository is one Pages deployment and every full run rebuilds all of it, so
the last run to finish wins - not the newest release. That is usually the same
thing and occasionally is not: a release cut in the morning whose slowest shard
(ppc64le under emulation, or a riscv64 package) takes nine hours reaches its
publish job after an evening release has already published, and the site goes
back to the morning's packages without anything turning red. For the web browser
that reads as a fix that did not work: the index would quietly go back to the
Firefox the previous release pinned.

So the publish job asks the deployed site how old it is and stays out of the way
if it is newer. The answer comes from the deployed index's own timestamp: apk
writes SOURCE_DATE_EPOCH into the tar header of every member of
APKINDEX.tar.gz, and the epoch a run publishes with is the commit date of the ref
it built, so the two are directly comparable and neither side has to record the
version twice.

Deliberately timid. Anything unexpected - no site yet, an index that will not
parse, a run that is not a release tag - publishes. A gate that can block a
release has to be wrong in the direction of publishing too much: the cost of
publishing an old repository is one more deployment, the cost of never publishing
the new one is a release that did not happen.

Usage: publish-gate.py --base-url URL --epoch N [--release true|false]
Writes `current=true|false` to $GITHUB_OUTPUT (or stdout without it), explains
itself either way, and always exits 0: being superseded is not an error.
"""

import argparse
import io
import json
import os
import sys
import tarfile
import urllib.error
import urllib.request
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]


def deployed_epoch(base_url, repository, arches, timeout=60):
    """The timestamp of the deployed index, or None when there is nothing to
    compare against. Every architecture's index is signed in the same job with
    the same epoch, so the first one that answers is enough; they are all tried,
    because an architecture can be missing from an older deployment."""
    for arch in arches:
        url = f"{base_url.rstrip('/')}/{repository}/{arch}/APKINDEX.tar.gz"
        request = urllib.request.Request(url)
        request.add_header("User-Agent", "uflinux-apps")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                blob = response.read()
        except (urllib.error.HTTPError, urllib.error.URLError, OSError):
            continue
        try:
            with tarfile.open(fileobj=io.BytesIO(blob)) as archive:
                for member in archive.getmembers():
                    if member.mtime:
                        return int(member.mtime)
        except tarfile.TarError:
            continue        # not an index; ask the next architecture
    return None


def emit(pairs):
    out = os.environ.get("GITHUB_OUTPUT")
    if not out:
        for key, value in pairs.items():
            print(f"{key}={value}")
        return
    with open(out, "a", encoding="utf-8") as stream:
        for key, value in pairs.items():
            stream.write(f"{key}={value}\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", required=True,
                        help="Pages root, without the repository path")
    parser.add_argument("--epoch", required=True, type=int,
                        help="SOURCE_DATE_EPOCH this run publishes with")
    parser.add_argument("--release", default="false",
                        help="true when the ref being published is a version tag")
    parser.add_argument("--repository",
                        help="repository path; default: repository_path from "
                             "config/repository.json")
    parser.add_argument("--arches", nargs="+",
                        help="architectures to ask, in order; default: every "
                             "architecture in config/architectures.json")
    args = parser.parse_args()

    repository = args.repository or json.loads(
        (PROJECT / "config/repository.json").read_text())["repository_path"]
    arches = args.arches or list(json.loads(
        (PROJECT / "config/architectures.json").read_text()))

    current, note = True, "nothing is deployed yet, or its index cannot be read"
    if args.release != "true":
        note = "this is not a release tag, so the branch is what should publish"
    else:
        deployed = deployed_epoch(args.base_url, repository, arches)
        if deployed is None:
            pass
        elif deployed > args.epoch:
            current = False
            note = (f"the deployed repository is timestamped {deployed}, newer "
                    f"than this run's {args.epoch}")
        else:
            note = (f"the deployed repository is timestamped {deployed}, which "
                    f"is not newer than this run's {args.epoch}")

    emit({"current": "true" if current else "false"})
    if current:
        print(f"publish-gate: publishing ({note})")
    else:
        print("::warning::" + note)
        print("publish-gate: not publishing. This run built an older commit than "
              "the one already deployed, and publishing would move every package "
              "back to that older version, the web browser with it. Re-run this "
              "release's workflow if the newer publication was itself a mistake.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
