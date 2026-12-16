#!/usr/bin/env python3
"""Stage a checksum-pinned private prepared-resource archive outside build caches."""
import hashlib
import os
import re
import shutil
import sys
import tarfile
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

url = os.environ.get("FIXTURE_URL", "")
expected = os.environ.get("FIXTURE_SHA256", "")
if urllib.parse.urlsplit(url).scheme != "https" or not re.fullmatch(r"[a-f0-9]{64}", expected):
    sys.exit("Set HORIZON_PGO_FIXTURE_URL and HORIZON_PGO_FIXTURE_SHA256 before a native release.")

target = Path(sys.argv[1])
with tempfile.TemporaryDirectory(dir=target.parent) as temp:
    archive = Path(temp) / "fixture.tar"
    try:
        with urllib.request.urlopen(url, timeout=120) as response, archive.open("wb") as file:
            shutil.copyfileobj(response, file)
    except OSError:
        sys.exit("Could not download the private Horizon fixture.")
    with archive.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != expected:
            sys.exit("The private Horizon fixture has an unexpected SHA-256.")
    resources = Path(temp) / "resources"
    resources.mkdir()
    with tarfile.open(archive, "r:*") as stream:
        entries = stream.getmembers()
        if any(not (entry.isdir() or entry.isfile()) for entry in entries):
            sys.exit("The Horizon fixture must contain only directories and regular files.")
        stream.extractall(resources, members=entries, filter="data")
    for path in [resources, *resources.rglob("*")]:
        path.chmod(0o755 if path.is_dir() else 0o644)
    resources.rename(target)
