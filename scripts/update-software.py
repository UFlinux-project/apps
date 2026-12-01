#!/usr/bin/env python3
"""Refresh aports/apps/uflinux-software/APKBUILD from upstream's default branch.

uflinux-software is not a Craft app: the store's repository publishes no releases
and no tags, so there is no "latest version" to resolve. The only addressable
thing upstream publishes is a commit, so this pins the recipe to the head of the
default branch and re-hashes the archive of that commit - the same shape as
update-files.py, against a repository whose name is not the package's.

    git ls-remote --symref <repo> HEAD      default branch name and its head sha
    archive/<sha>.tar.gz                    the source, hashed and read for its
                                            [workspace.package] version

The repository is `store` and the package is `uflinux-software`, so GitHub's
archive unpacks to `store-<commit>` while the distfile is
`uflinux-software-<commit>.tar.gz`. The archive's own root name is checked
because the recipe's `builddir` asserts it: a change in how GitHub names the tree
should fail here, where the message names the package and the reason, rather than
as abuild failing to find a source directory.

A new commit that also raises the workspace version becomes a new pkgver with
pkgrel reset. A new commit at the same version raises pkgrel instead, which
matters because a release that rebuilds only this package carries the previous
build over from the published repository: without a higher version-release apk
would keep offering the older file.

The recipe's sha512sums has three more entries - the files its PGO pipeline is
made of - and those are shipped by this repository rather than downloaded, so
they are this script's to leave alone. The archive's line is therefore matched by
the commit in its distfile's name rather than by the `uflinux-software-` prefix,
which `uflinux-software-pgo-build.sh` has too, so a rewrite can only ever move
the one hash that belongs to the archive.

The GitHub REST API is deliberately not used, as in update-checksums.py:
unauthenticated requests are limited to 60/hour per IP and shared runners
routinely exceed that, while these endpoints are not rate limited.

    current    uflinux-software 0.1.0-r2             nothing to do
    updated    uflinux-software 0.1.0-r1 -> 0.1.0-r2 (_commit, sha512sums, pkgrel)
    failed     uflinux-software: <reason>            on stderr

The second field of an `updated` line is the package name, which is how
update.yml works out what to rebuild.

    --check   exit 1 if the recipe is not current (no writes)
"""

import argparse
import hashlib
import io
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECIPE = os.path.join(ROOT, "aports", "apps", "uflinux-software", "APKBUILD")
REPO = "UFlinux-project/store"
ARCHIVE = "https://github.com/" + REPO + "/archive/"

USER_AGENT = "uflinux3-apps-update-software"

# The sha512sums entry for the archive, and only that one: see the header on why
# the commit in the distfile's name is the thing to match on. Group 2 is the
# untouched distance between the hash and the file name, group 3 the suffix.
SHA_LINE = re.compile(
    r'^([0-9a-f]{128})(\s+uflinux-software-)[0-9a-f]{40}(\.tar\.gz)$',
    re.MULTILINE)


def head_commit():
    """The default branch's head commit, in one unauthenticated request.

    --symref makes git report which branch HEAD points at, so the script follows
    a rename of the default branch without being told about it.
    """
    result = subprocess.run(
        ["git", "ls-remote", "--symref", "https://github.com/" + REPO, "HEAD"],
        check=True, capture_output=True, text=True, timeout=120)
    sha = ""
    branch = ""
    for line in result.stdout.splitlines():
        fields = line.split("\t")
        if len(fields) != 2 or fields[1] != "HEAD":
            continue
        if fields[0].startswith("ref:"):
            branch = fields[0].split()[1]
        elif re.fullmatch(r"[0-9a-f]{40}", fields[0]):
            sha = fields[0]
    if not sha or not branch:
        raise RuntimeError("could not resolve HEAD of " + REPO)
    return sha, branch


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=300) as response:
        return response.read()


def workspace_version(blob, url, commit):
    """Read [workspace.package] version from the tarball's root Cargo.toml.

    Same check update-checksums.py makes: a version that disagrees with the
    source should fail while updating, not partway through a build. The archive
    root is checked in the same pass, because the recipe's builddir is built from
    the same name and would otherwise be where the surprise surfaces.
    """
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as archive:
        names = archive.getnames()
        roots = {n.split("/")[0] for n in names if "/" in n}
        # The repository is `store`, not `uflinux-software`; see the header.
        root = "store-" + commit
        if roots != {root}:
            raise RuntimeError(url + ": expected an archive rooted at " + root)
        if root + "/Cargo.toml" not in names:
            raise RuntimeError(url + ": no Cargo.toml at the root")
        text = archive.extractfile(root + "/Cargo.toml").read().decode("utf-8")
    in_pkg = False
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            in_pkg = line == "[workspace.package]"
        elif in_pkg and line.startswith("version"):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise RuntimeError(url + ": no [workspace.package] version")


def read_recipe():
    """The four fields this script owns, as strings."""
    with open(RECIPE) as handle:
        text = handle.read()
    fields = {}
    for name in ("pkgver", "pkgrel", "_commit"):
        match = re.search(r'^' + name + r'="?([^"\s]*)"?$', text, re.MULTILINE)
        if not match:
            raise RuntimeError("no " + name + "= assignment in the recipe")
        fields[name] = match.group(1)
    match = SHA_LINE.search(text)
    if not match:
        raise RuntimeError("no sha512sums entry for the archive in the recipe")
    fields["sha512"] = match.group(1)
    return fields, text


def rewrite(text, commit, version, release, sha512):
    """The recipe with the pin, version, release and checksum replaced."""
    # Each assignment keeps whichever style the recipe already used, so the diff
    # stays one line per field.
    text = re.sub(r'^_commit=?("[^"]*"|\S+)$', '_commit="' + commit + '"',
                  text, count=1, flags=re.MULTILINE)
    text = re.sub(r'^pkgver=?("[^"]*"|\S+)$', 'pkgver=' + version,
                  text, count=1, flags=re.MULTILINE)
    text = re.sub(r'^pkgrel=?("[^"]*"|\S+)$', 'pkgrel=' + str(release),
                  text, count=1, flags=re.MULTILINE)
    # \g<> rather than \2: the commit that follows is hex, so `\27141ee` would
    # read as group 27.
    text = SHA_LINE.sub(sha512 + r"\g<2>" + commit + r"\g<3>", text, count=1)
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true",
                        help="fail instead of writing when the recipe is stale")
    args = parser.parse_args()

    try:
        old = read_recipe()[0]
        commit, branch = head_commit()
        url = ARCHIVE + commit + ".tar.gz"
        blob = fetch(url)
        sha512 = hashlib.sha512(blob).hexdigest()
        version = workspace_version(blob, url, commit)
    except (RuntimeError, OSError, subprocess.CalledProcessError,
            urllib.error.URLError) as error:
        print("failed     uflinux-software: " + str(error), file=sys.stderr)
        return 1

    # A new commit at the same upstream version still has to be a newer
    # package, or a partial release would publish a file apk considers equal to
    # the one already online and keep serving the old build.
    release = 0 if version != old["pkgver"] else int(old["pkgrel"]) + 1
    if commit == old["_commit"] and sha512 == old["sha512"]:
        print("current    uflinux-software " + version + "-r" + old["pkgrel"]
              + " (" + branch + ")")
        return 0

    delta = []
    if commit != old["_commit"]:
        delta.append("_commit")
    if version != old["pkgver"]:
        delta.append("pkgver")
    if release != int(old["pkgrel"]):
        delta.append("pkgrel")
    if sha512 != old["sha512"]:
        delta.append("sha512sums")
    print("updated    uflinux-software %s-r%s -> %s-r%s (%s)"
          % (old["pkgver"], old["pkgrel"], version, release, ", ".join(delta)))
    if args.check:
        return 1

    text = rewrite(read_recipe()[1], commit, version, release, sha512)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(RECIPE), suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(text)
        os.replace(tmp, RECIPE)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    print("wrote      " + os.path.relpath(RECIPE, ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
