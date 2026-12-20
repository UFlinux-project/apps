#!/usr/bin/env python3
"""Build uflinux3-apps APKs inside an Alpine chroot and index them.

Runs on a disposable Linux build host as root. The host only needs tar, curl
and (for a foreign architecture) qemu-user binfmt registration; every build
step happens inside a chroot unpacked from a locked Alpine minirootfs, so the
resulting APKs match what Alpine's own builders produce.

Stages
  packages  unpack the rootfs, install makedepends, run abuild, collect APKs
  index     generate and sign Packages.adb for every architecture found
  all       packages followed by index

Layout produced under --outdir:
  packages/<arch>/*.apk   freshly built packages, one directory per architecture
  repository/<arch>/      signed repository (APKs plus Packages.adb)
  repository/<key id>     the public signing key to drop in /etc/apk/keys
"""

import argparse
import contextlib
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
CONFIG = json.loads((PROJECT / "config/repository.json").read_text())
ARCHES = json.loads((PROJECT / "config/architectures.json").read_text())
BROWSER = json.loads((PROJECT / "config/webbrowser.json").read_text())
# Every package built here, one directory and one hand-written recipe each. There
# is no lockfile: each recipe carries its own pin and has a pinner script that
# keeps it current, except linux-firmware-nouveau, whose pin is frozen on purpose.
# GNOME Disks is a local-build target until the repository publisher accepts its origin.
PACKAGES = sorted(["ffmpeg", "gnome-disk-utility", "horizonmc", "hylki", "linux-firmware-nouveau", "mission-center", "uflinux-files",
                   "uflinux-hardinfo2", "uflinux-rds", "uflinux-rds-moonlight", "uflinux-software"])
# Free space a Rust release build plus an Alpine toolchain comfortably needs.
MINIMUM_FREE_BYTES = 10 * 1024**3

# Concurrent rustc processes for a native build. See the comment in
# stage_packages(); an explicit CARGO_BUILD_JOBS in the environment wins. Both
# hosted runners offer the same four vCPUs, and the peak that matters is the one
# the link phase reaches, not the one the compile phase is allowed to reach.
NATIVE_BUILD_JOBS = "2"

# Codegen units for a native build, which keeps LTO enabled, in its thin form.
NATIVE_CODEGEN_UNITS = "16"

# Concurrent rustc processes for a qemu-user build, where the ceiling is wall
# clock rather than memory. See the comment in stage_packages().
EMULATED_BUILD_JOBS = "4"

EMULATED_CODEGEN_UNITS = "64"


def run(args, **kwargs):
    print("+", shlex.join(str(a) for a in args), flush=True)
    return subprocess.run([str(a) for a in args], check=True, **kwargs)


def memory_report():
    """One line describing the memory this build starts with.

    A build that needs more than the machine's RAM and swap does not fail with a
    message about memory: on a hosted runner it takes the whole virtual machine
    with it, and the job reports only that the runner received a shutdown signal.
    Printing what the build had before it starts is the cheapest way to tell that
    kind of failure apart from a build that genuinely failed.
    """
    try:
        lines = Path("/proc/meminfo").read_text().splitlines()
    except OSError:
        return "memory: /proc/meminfo unavailable"

    def field(name):
        for line in lines:
            if line.startswith(name + ":"):
                return int(line.split()[1]) * 1024
        return 0

    gib = 1024**3
    total, available = field("MemTotal"), field("MemAvailable")
    swap, swap_free = field("SwapTotal"), field("SwapFree")
    limit = "none"
    # The container's own ceiling, if it has one: what a build can actually use
    # can be far below what the machine has.
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            value = Path(path).read_text().strip()
        except OSError:
            continue
        limit = "unlimited" if value == "max" else f"{int(value) / gib:.1f} GiB"
        break
    return (f"memory: {total / gib:.1f} GiB total, {available / gib:.1f} GiB available, "
            f"swap {swap / gib:.1f} GiB ({(swap - swap_free) / gib:.1f} GiB used), "
            f"cgroup limit {limit}")


def digest(path, algorithm="sha512"):
    hasher = hashlib.new(algorithm)
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


# apk's version grammar, from apk-tools src/version.c:
#   digit{.digit}...{letter}{_suffix{#}}...{~hex}{-r#}
# The numbers are apk's own token enum values, used only to reject a version
# whose parts appear in an order apk would not accept.
# apk splits a version-release string into tokens; the ranks mirror the
# TOKEN_* enum in apk-tools src/version.c, so a token list can be compared with
# the same lockstep walk apk itself uses.
PART = {
    "initial_digit": 0,
    "digit": 1,
    "letter": 2,
    "suffix": 3,
    "suffix_no": 4,
    "commit_hash": 5,
    "revision_no": 6,
    "end": 7,
}

# apk's suffix enum: the empty name appears twice, and the gap between _rc and
# _cvs is the plain release, which is why a pre-release ranks below a version
# that simply ends.
SUFFIX_RANK = {
    "": 0,
    "alpha": 1,
    "beta": 2,
    "pre": 3,
    "rc": 4,
    "none": 5,
    "cvs": 6,
    "svn": 7,
    "git": 8,
    "hg": 9,
    "p": 10,
}

DIGIT_LIKE = {PART["initial_digit"], PART["digit"], PART["suffix_no"],
              PART["revision_no"]}
LOWER = set("abcdefghijklmnopqrstuvwxyz")


def version_tokens(version):
    """Tokenise an apk version-release string the way apk-tools does.

    Returns ``(rank, number, raw, suffix)`` tuples, where ``rank`` mirrors the
    TOKEN_* enum, ``number`` is the numeric value of a digit-like token (None
    when zero padded, which apk then compares as text), and ``suffix`` is the
    rank of a version suffix. Raises ValueError for anything apk would reject,
    so a malformed pin fails loudly instead of sorting wrongly.
    """
    tokens = []

    def emit(kind, text, suffix=None):
        rank = PART[kind]
        number = None
        if rank in DIGIT_LIKE and text[0] != "0":
            number = int(text)
        tokens.append((rank, number, text, suffix))
        return rank

    def take_digits(text):
        match = re.match(r"[0-9]+", text)
        if not match:
            raise ValueError("malformed apk version: " + version)
        return match.group(), text[match.end():]

    group, rest = take_digits(version)
    state = emit("initial_digit", group)
    while rest:
        head, rest = rest[0], rest[1:]
        if head in LOWER:
            # A letter token is one character wide, and apk only accepts a
            # lowercase one; anything else ends the walk as an invalid token.
            if state > PART["digit"]:
                raise ValueError("malformed apk version: " + version)
            state = emit("letter", head)
        elif head in ".0123456789":
            if state <= PART["digit"]:
                kind = "digit"
            elif state in (PART["suffix"], PART["suffix_no"]):
                kind = "suffix_no"
            else:
                raise ValueError("malformed apk version: " + version)
            group, rest = take_digits(rest if head == "." else head + rest)
            state = emit(kind, group)
        elif head == "_":
            if state > PART["suffix_no"]:
                raise ValueError("malformed apk version: " + version)
            match = re.match(r"[a-z]+", rest)
            if not match:
                raise ValueError("malformed apk version: " + version)
            group, rest = match.group(), rest[match.end():]
            if group not in SUFFIX_RANK or group == "none":
                raise ValueError("unknown apk version suffix: _" + group)
            state = emit("suffix", group, SUFFIX_RANK[group])
        elif head == "~":
            if state >= PART["commit_hash"]:
                raise ValueError("malformed apk version: " + version)
            match = re.match(r"[0-9a-f]+", rest)
            if not match:
                raise ValueError("malformed apk version: " + version)
            group, rest = match.group(), rest[match.end():]
            state = emit("commit_hash", group)
        elif head == "-":
            if state >= PART["revision_no"] or not rest.startswith("r"):
                raise ValueError("malformed apk version: " + version)
            group, rest = take_digits(rest[1:])
            state = emit("revision_no", group)
        else:
            raise ValueError("malformed apk version: " + version)
    return tokens


def _token_cmp(left, right):
    """apk's token_cmp: how one pair of same-kind tokens orders."""
    rank, number, raw, suffix = left
    other_number, other_raw, other_suffix = right[1], right[2], right[3]
    if rank in DIGIT_LIKE and number is not None and other_number is not None:
        return (number > other_number) - (number < other_number)
    if rank == PART["suffix"]:
        return (suffix > other_suffix) - (suffix < other_suffix)
    if rank == PART["letter"]:
        # apk compares only the first character, and a letter token is one
        # character wide anyway.
        return (raw > other_raw) - (raw < other_raw)
    return (raw > other_raw) - (raw < other_raw)


def version_compare(left, right):
    """Compare two apk version-release strings: negative, zero, or positive.

    A faithful port of apk_version_compare(): walk both token lists in lockstep
    and stop at the first difference. When one version runs out, the longer one
    wins unless its next token is a pre-release suffix (_alpha, _beta, _pre,
    _rc), which ranks below the plain release.
    """
    a = version_tokens(left)
    b = version_tokens(right)
    for index in range(min(len(a), len(b))):
        if a[index][0] != b[index][0]:
            break
        result = _token_cmp(a[index], b[index])
        if result:
            return result
    else:
        index = min(len(a), len(b))
    tail_a = a[index] if index < len(a) else (PART["end"], None, "", None)
    tail_b = b[index] if index < len(b) else (PART["end"], None, "", None)
    if tail_a[0] == tail_b[0]:
        return 0
    if tail_a[0] == PART["suffix"] and tail_a[3] < SUFFIX_RANK["none"]:
        return -1
    if tail_b[0] == PART["suffix"] and tail_b[3] < SUFFIX_RANK["none"]:
        return 1
    return -1 if tail_a[0] > tail_b[0] else 1


def apk_metadata(path):
    import apk3
    info = apk3.metadata(path)
    return info["name"], info["version"], info["origin"]


class Build:
    def __init__(self, args):
        self.args = args
        self.arch = args.arch
        self.root = Path(args.workdir) / "root"
        self.cache = Path(args.cache).resolve()
        self.out = Path(args.outdir).resolve()
        self.packages = self.out / "packages" / self.arch
        self.repository = self.out / "repository"
        self.key = "uflinux-apps-development.pub"
        self.epoch = os.environ.get("SOURCE_DATE_EPOCH", "")
        self.mounts = []
        self.env = {
            "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
            "HOME": "/root",
            "TERM": "dumb",
            "TZ": "UTC",
            "LC_ALL": "C.UTF-8",
            # abuild-sign accepts only RSA (SHA-1) and RSA256 (SHA-256) and
            # files the signature as .SIGN.<that>.<key id>. apk-tools 3.0.9 does
            # verify an EC signature, but it derives the digest from that member
            # name: measured on Alpine 3.24, SHA-256 is accepted and SHA-1,
            # SHA-384 and SHA-512 are all rejected as UNTRUSTED. So an EC key
            # has to be signed with SHA-256 under this misleading name, and
            # "RSA256" here means "ECDSA with a SHA-256 digest", not the key.
            "sigtype": "RSA256",
            # Keep downloads and Cargo state out of the recipe directory so an
            # Actions cache can restore them between runs.
            "SRCDEST": "/cache/distfiles",
            "CARGO_HOME": "/cache/cargo",
            "CARGO_TARGET_DIR": "/cache/target",
            "REPODEST": "/home/builder/packages",
        }
        if self.epoch:
            self.env["SOURCE_DATE_EPOCH"] = self.epoch

    # -- chroot plumbing ----------------------------------------------------

    def chroot(self, *command, stack_bytes=None, **kwargs):
        env = dict(self.env, **kwargs.pop("extra_env", {}))
        argv = ["chroot", str(self.root), "/usr/bin/env", "-i",
                *[f"{key}={value}" for key, value in env.items()], *command]
        if stack_bytes is not None:
            # Set the soft limit before binfmt starts QEMU. Leave the hard limit alone.
            argv = ["prlimit", f"--stack={stack_bytes}:", "--", *argv]
        return run(argv, **kwargs)

    def write(self, name, content, mode=0o644):
        path = self.root / name.lstrip("/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        path.chmod(mode)
        return path

    def bind(self, source, destination):
        target = self.root / destination.lstrip("/")
        if Path(source).is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.touch(exist_ok=True)
        run(["mount", "--bind", source, target])
        self.mounts.append(target)

    @contextlib.contextmanager
    def mounted(self):
        try:
            self.bind("/dev", "dev")
            # Do not propagate nested device binds into the host's /dev when the
            # runner uses shared mount propagation.
            run(["mount", "--make-private", self.root / "dev"])
            for device in ("null", "zero", "full", "random", "urandom", "tty"):
                self.bind("/dev/" + device, "dev/" + device)
            self.bind("/dev/pts", "dev/pts")
            self.bind("/dev/shm", "dev/shm")
            (self.root / "proc").mkdir(exist_ok=True)
            run(["mount", "-t", "proc", "proc", self.root / "proc"])
            self.mounts.append(self.root / "proc")
            for name in ("apk", "cargo", "target", "distfiles"):
                host = self.cache / self.arch / name
                host.mkdir(parents=True, exist_ok=True)
                self.bind(host, "cache/" + name)
            yield
        finally:
            for path in reversed(self.mounts):
                if subprocess.run(["umount", "-l", str(path)], check=False).returncode:
                    print("warning: could not unmount", path, file=sys.stderr)
            self.mounts.clear()

    # -- inputs -------------------------------------------------------------

    def download(self, spec):
        cache = self.cache / "downloads"
        cache.mkdir(parents=True, exist_ok=True)
        path = cache / (spec["sha512"] + "-" + spec["url"].rsplit("/", 1)[1])
        if not path.exists():
            partial = path.with_suffix(".partial")
            for attempt in range(3):
                try:
                    with urllib.request.urlopen(spec["url"], timeout=120) as response, partial.open("wb") as stream:
                        shutil.copyfileobj(response, stream)
                    if digest(partial) != spec["sha512"]:
                        raise RuntimeError("Checksum mismatch: " + spec["url"])
                    partial.replace(path)
                    break
                except OSError:
                    partial.unlink(missing_ok=True)
                    if attempt == 2:
                        raise
                    time.sleep(2 * (attempt + 1))
        elif digest(path) != spec["sha512"]:
            raise RuntimeError("Corrupt cached download: " + str(path))
        return path

    def preflight(self):
        if os.geteuid() != 0:
            raise RuntimeError("Run as root on a disposable Linux build host")
        if self.arch != platform.machine():
            entry = next((p for p in Path("/proc/sys/fs/binfmt_misc").glob("qemu-" + ARCHES[self.arch]["qemu_user"] + "*")), None)
            if entry is None:
                raise RuntimeError("No binfmt entry for " + self.arch + "; install qemu-user-binfmt")
            information = entry.read_text()
            if "enabled" not in information or not re.search(r"^flags:.*F", information, re.M):
                raise RuntimeError("binfmt entry for " + self.arch + " is not enabled with the F (fix binary) flag")
        # The figure below is what the largest of the trained Rust builds needs for
        # its target directory, and only the build stage creates that. Indexing
        # reads the APKs that already exist and writes an index per architecture,
        # so it must not demand the same headroom - that would make "build on a
        # big disk, index anywhere" impossible and is the only thing standing
        # between a small runner and a finished repository.
        if self.args.stage in {"packages", "all"}:
            free = shutil.disk_usage(self.args.workdir).free
            if free < MINIMUM_FREE_BYTES:
                raise RuntimeError(f"Need at least {MINIMUM_FREE_BYTES // 1024**3} GiB free, found {free // 1024**3} GiB")
            print(memory_report(), flush=True)

    def unpack(self):
        marker = self.root / ".uflinux-apps-rootfs"
        fingerprint = hashlib.sha256(json.dumps(CONFIG["rootfs"][self.arch], sort_keys=True).encode()).hexdigest()
        if marker.exists():
            if marker.read_text() != fingerprint:
                raise RuntimeError("Rootfs lock changed: use a fresh --workdir")
        else:
            if self.root.exists() and any(self.root.iterdir()):
                raise RuntimeError("Incomplete rootfs: remove this build's --workdir and retry")
            archive = self.download(CONFIG["rootfs"][self.arch])
            self.root.mkdir(parents=True, exist_ok=True)
            run(["tar", "--numeric-owner", "-xpf", archive, "-C", self.root])
            marker.write_text(fingerprint)
        resolv = self.root / "etc/resolv.conf"
        resolv.unlink(missing_ok=True)
        resolv.write_bytes(Path("/etc/resolv.conf").read_bytes())
        # apk reads its download cache from this path; mounted() binds the
        # persistent host directory underneath it, so makedepends survive a
        # runner change and never need fetching twice.
        apk_cache = self.root / "etc/apk/cache"
        if apk_cache.is_dir() and not apk_cache.is_symlink():
            shutil.rmtree(apk_cache)
        elif apk_cache.is_symlink():
            apk_cache.unlink()
        apk_cache.symlink_to("/cache/apk")
        mirror, version = CONFIG["alpine"]["mirror"], CONFIG["alpine"]["version"]
        self.write("etc/apk/repositories", "".join(f"{mirror}/v{version}/{branch}\n" for branch in CONFIG["alpine"]["branches"]))
        import apk3
        shutil.copy2(apk3.binary(self.arch), self.root / "sbin/apk")
        # apk is the first target binary the build executes. Use it to verify
        # that the chroot runs and reports the expected architecture.
        try:
            reported = self.chroot("apk", "--print-arch", stdout=subprocess.PIPE).stdout.decode().strip()
        except subprocess.CalledProcessError as failure:
            raise RuntimeError(
                f"Cannot execute the {self.arch} chroot on this {platform.machine()} host "
                f"(exit {failure.returncode}). Check qemu-user-binfmt on cross-architecture hosts."
            ) from failure
        if reported != self.arch:
            raise RuntimeError(f"The chroot reports {reported!r}, expected {self.arch!r}")
        project = self.root / "project"
        if project.exists():
            shutil.rmtree(project)
        shutil.copytree(PROJECT, project, ignore=shutil.ignore_patterns(".git", ".state", ".cache", "out", "__pycache__", "*.pyc"))

    # -- signing ------------------------------------------------------------

    def signing_key(self, owner=0):
        # Paths inside the chroot: openssl runs there, so it must never see a
        # host path, and abuild reads the key names from abuild.conf, which is
        # only meaningful as an in-chroot path.
        in_root = "/var/lib/uflinux-apps/keys"
        directory = self.root / in_root.lstrip("/")
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        # abuild-sign derives the public key name by appending ".pub" to the
        # private one, so the two have to be <key id> and <key id>.pub.
        private = directory / Path(self.key).stem
        private_in_root = in_root + "/" + Path(self.key).stem
        public = directory / self.key
        if os.environ.get("APK_SIGNING_PRIVATE_KEY"):
            raise RuntimeError("Only the protected signing job may use release credentials")
        if not private.exists():
            # P-384. abuild-keygen cannot generate this key, because it only ever
            # runs `openssl genrsa`, so the throwaway has to be made here. The
            # public half goes through `pkey -pubout` rather than `ec`, so the
            # file is a SubjectPublicKeyInfo like any other, which is the one
            # shape apk reads from /etc/apk/keys.
            self.chroot("openssl", "ecparam", "-name", "secp384r1", "-genkey",
                        "-noout", "-out", private_in_root)
            result = self.chroot("openssl", "pkey", "-in", private_in_root,
                                 "-pubout", stdout=subprocess.PIPE)
            public.write_bytes(result.stdout)
        os.chown(directory, owner, owner)
        os.chown(private, owner, owner)
        private.chmod(0o600)
        public.chmod(0o644)
        shutil.copy2(public, self.root / "etc/apk/keys" / self.key)
        self.env.update(PACKAGER_PRIVKEY=private_in_root,
                        PACKAGER_PUBKEY=in_root + "/" + self.key)
        return public

    # -- stages -------------------------------------------------------------

    def cross_horizon(self, jobs):
        """Compile on the host against the target abuild's installed dependencies."""
        target = {"ppc64le": "powerpc64le", "riscv64": "riscv64"}[self.arch]
        triple = target + "-alpine-linux-musl"
        host_args = argparse.Namespace(**vars(self.args))
        host_args.arch = platform.machine()
        host_args.workdir = self.root.parent / "horizon-host"
        host_args.cache = self.cache / self.arch / "horizon-host"
        host = Build(host_args)
        host.unpack()
        with host.mounted():
            host.chroot("apk", "add", "--no-progress", "abuild", "build-base", "cargo",
                        "rust", "clang", "llvm", "lld", "pkgconf", "git")
            # Mount only the sysroot. The target's builder home, signing keys
            # and virtual filesystems are not needed by the host compiler.
            for path in ("lib", "usr/lib", "usr/include", "usr/share/pkgconfig"):
                if (self.root / path).is_dir():
                    host.bind(self.root / path, "horizon-sysroot/" + path)
                    run(["mount", "-o", "remount,bind,ro", host.mounts[-1]])
            host.chroot("sh", "-ec", """
                id builder >/dev/null 2>&1 || adduser -D -u 1000 builder
                addgroup builder abuild 2>/dev/null || true
                mkdir -p /home/builder/.abuild
                chown -R builder:builder /home/builder/.abuild /project/aports/apps/horizonmc \
                    /cache/cargo /cache/target /cache/distfiles
            """)
            host.write("home/builder/.abuild/abuild.conf",
                       f"export CARGO_BUILD_JOBS={shlex.quote(jobs or EMULATED_BUILD_JOBS)}\n")
            host.chroot("su", "-s", "/bin/sh", "builder", "-c",
                        "cd /project/aports/apps/horizonmc && abuild clean unpack prepare build",
                        extra_env={"HORIZON_CROSS_TARGET": triple})
        self.bind(host.cache / host.arch / "target/horizon", "horizon-input/binaries")
        run(["mount", "-o", "remount,bind,ro", self.mounts[-1]])
        return "/horizon-input/binaries"

    def stage_packages(self):
        self.unpack()
        with self.mounted():
            self.chroot("apk", "add", "--no-progress", "alpine-keys", "abuild", "alpine-sdk",
                        "git", "openssl", "shadow", "sudo")
            self.chroot("sh", "-ec", "id builder >/dev/null 2>&1 || adduser -D -u 1000 builder; addgroup builder abuild 2>/dev/null || true")
            self.signing_key(owner=1000)
            source = self.root / "project/aports"
            for path in (source, *source.rglob("*")):
                os.chown(path, 1000, 1000)
            # A restored Actions cache belongs to the host user, not to uid 1000.
            self.chroot("chown", "-R", "builder:builder", "/cache/cargo", "/cache/target", "/cache/distfiles")
            self.chroot("install", "-d", "-o", "builder", "-g", "builder", "/home/builder/packages", "/home/builder/.abuild")
            jobs = os.environ.get("CARGO_BUILD_JOBS", "")
            # A Rust release profile asks for fat LTO with a single codegen unit,
            # so the last link of the biggest binary holds the whole program in one
            # compiler process. Native and emulated shards need different profile
            # overrides because they fail in different directions: one runs out
            # of memory, the other runs out of time.
            #
            #   exit 143 with "the runner has received a shutdown signal" - the
            #   VM ran out of RAM and swap and stopped responding before the
            #   kernel could log an OOM. This is a native-shard failure. It was
            #   seen on the largest shards this repository has carried, on both
            #   native architectures, minutes after the last `Compiling` line,
            #   which is the final link. The ARM runner ships 9 GiB of swap and
            #   still was not enough, so the peak is above what paging can
            #   absorb, and paging is what the step's own wall clock would have
            #   paid for.
            #
            #   exit 137 at exactly the step's `timeout` plus its --kill-after,
            #   with gigabytes still free. That SIGKILL is the timeout, not the
            #   OOM killer, so 137 on its own says nothing about memory. This is
            #   an emulated-shard failure, seen on ppc64le and riscv64.
            #
            # Splitting the link is the one change that helps against both, and
            # it is the one thing `jobs` cannot do: the job count bounds the
            # compile phase, but fat LTO merges every codegen unit back into one
            # module and links it as one process no matter how many cores are
            # idle or how many units the compile phase was cut into. That is why
            # the aarch64 override this replaces, which split units but kept fat
            # LTO, did not fix it: thin LTO is the part that actually
            # keeps the link in pieces, so it is now the answer for both native
            # architectures, not just the one that had already shown the
            # failure.
            #
            # Cold qemu-user builds instead time out during compilation: every
            # instruction the compiler emits is later interpreted again by qemu,
            # so the cost of optimization is paid twice, and a hosted job cannot
            # be given more than six hours of it. Drop cross-crate LTO, drop to
            # opt-level s, and split codegen more finely than a native build
            # needs. Two releases ago seven emulated shards went to the ceiling
            # with opt-level 2 and 16 units, and the last run lost five more with
            # this profile, because two compiler jobs on a four core runner
            # leaves half the machine idle while every one of those instructions
            # is being interpreted. Emulated shards therefore ask for every core
            # the runner has: their link is already split and unoptimized, so the
            # memory the extra processes need is the cheap part, and the workflow
            # adds a swapfile to absorb what is left.
            emulated = self.arch != platform.machine()
            cargo = {}
            if emulated:
                cargo.update(
                    CARGO_BUILD_JOBS=EMULATED_BUILD_JOBS,
                    CARGO_PROFILE_RELEASE_LTO="false",
                    CARGO_PROFILE_RELEASE_OPT_LEVEL="s",
                    CARGO_PROFILE_RELEASE_CODEGEN_UNITS=EMULATED_CODEGEN_UNITS,
                )
            else:
                cargo.update(
                    CARGO_BUILD_JOBS=NATIVE_BUILD_JOBS,
                    CARGO_PROFILE_RELEASE_LTO="thin",
                    CARGO_PROFILE_RELEASE_CODEGEN_UNITS=NATIVE_CODEGEN_UNITS,
                )
            if jobs:
                cargo["CARGO_BUILD_JOBS"] = jobs
            # abuild's default.conf sets these same variables unconditionally.
            # Its user config loads afterward, so the overrides reach Cargo.
            self.write("home/builder/.abuild/abuild.conf",
                       f'PACKAGER="{CONFIG["packager"]}"\n'
                       f'PACKAGER_PRIVKEY="{self.env["PACKAGER_PRIVKEY"]}"\n'
                       f'PACKAGER_PUBKEY="/var/lib/uflinux-apps/keys/{self.key}"\n'
                       + "".join(f"export {name}={shlex.quote(value)}\n"
                                 for name, value in cargo.items()))
            # BOLT executes instrumented binaries and requires a native worker.
            # Build its Alpine tool package locally before resolving the PGO
            # recipes' dependencies; it is not available in the Alpine
            # repositories, and every hand-written recipe that uses it - Files,
            # Mission Center, the software centre, Remote Desktop - installs it.
            pgo = not emulated and self.arch in {"x86_64", "aarch64"}
            if pgo and "uflinux-files" in self.args.selected():
                # The chroot has no login session to create the builder's runtime directory.
                self.chroot("install", "-d", "-m", "0700", "-o", "builder", "-g", "builder",
                            "/run/user/1000")
            # Even --launch-api checks for 136 MiB of usable stack. Under
            # qemu-user Horizon's re-exec can inherit the same 8 MiB mapping.
            # Allow for the guard gap and argv in both target-side checks.
            horizon_stack = 256 * 1024**2 if emulated else None
            horizon_env = {}
            if "horizonmc" in self.args.selected():
                if self.args.horizon_wasm is None or not self.args.horizon_wasm.is_file():
                    raise RuntimeError("Horizon needs --horizon-wasm from the pinned source")
                self.bind(self.args.horizon_wasm, "horizon-input/wasm-std.wasm")
                run(["mount", "-o", "remount,bind,ro", self.mounts[-1]])
                horizon_env["HORIZON_WASM_STD"] = "/horizon-input/wasm-std.wasm"
                self.chroot("sh", "-ec", """
                    output=/home/builder/packages/apps/$(apk --print-arch)
                    rm -f "$output"/horizonmc-[0-9]*.apk "$output"/horizonmc-client-[0-9]*.apk
                """)
            pgo_env = {
                "UFLINUX_FILES_PGO": "1" if pgo else "0",
                "MISSION_CENTER_PGO": "1" if pgo else "0",
                "UFLINUX_RDS_PGO": "1" if pgo else "0",
                "UFLINUX_SOFTWARE_PGO": "1" if pgo else "0",
            }
            if pgo and ({"uflinux-files", "mission-center", "uflinux-rds",
                         "uflinux-software"} & set(self.args.selected())):
                directory = "cd /project/aports/build-tools/llvm23-bolt && "
                self.chroot("sh", "-ec", directory + "abuild -F deps", extra_env={"SUDO_APK": "apk"})
                try:
                    self.chroot("su", "-s", "/bin/sh", "builder", "-c", directory + "abuild")
                    self.chroot("sh", "-ec", "apk add /home/builder/packages/build-tools/*/llvm23-bolt-*.apk")
                finally:
                    self.chroot("sh", "-ec", directory + "abuild -F undeps", extra_env={"SUDO_APK": "apk"})
            # This private compositor package supplies the same headless
            # backend and launcher as the desktop before its index is available.
            if pgo and ({"uflinux-files", "mission-center", "uflinux-software"}
                        & set(self.args.selected())):
                directory = "cd /project/aports/build-tools/pila && "
                self.chroot("sh", "-ec", directory + "abuild -F deps", extra_env={"SUDO_APK": "apk"})
                try:
                    self.chroot("su", "-s", "/bin/sh", "builder", "-c", directory + "abuild")
                    self.chroot("sh", "-ec", "apk add /home/builder/packages/build-tools/*/pila-[0-9]*.apk")
                finally:
                    self.chroot("sh", "-ec", directory + "abuild -F undeps", extra_env={"SUDO_APK": "apk"})
            try:
                for package in self.args.selected():
                    if package == "ffmpeg":
                        self.build_ffmpeg_dependencies()
                    directory = f"cd /project/aports/apps/{package} && "
                    package_env = horizon_env if package == "horizonmc" else pgo_env
                    # qemu-user cannot elevate through a setuid binary, so resolve
                    # dependencies as root and compile unprivileged. Plain abuild
                    # still verifies that every makedepend is installed.
                    self.chroot("sh", "-ec", directory + "abuild -F deps",
                                extra_env={**package_env, "SUDO_APK": "apk"})
                    try:
                        if package == "horizonmc" and emulated and self.arch in {"ppc64le", "riscv64"}:
                            package_env["HORIZON_CROSS_INPUT"] = self.cross_horizon(jobs)
                        self.chroot("su", "-s", "/bin/sh", "builder", "-c", directory + "abuild",
                                    extra_env=package_env,
                                    stack_bytes=horizon_stack if package == "horizonmc" else None)
                    finally:
                        self.chroot("sh", "-ec", directory + "abuild -F undeps",
                                    extra_env={**package_env, "SUDO_APK": "apk"})
                if "ffmpeg" in self.args.selected():
                    self.check_ffmpeg_packages()
                if "horizonmc" in self.args.selected():
                    self.chroot("sh", "-ec", """
                        output=/home/builder/packages/apps/$(apk --print-arch)
                        apk add --virtual .horizon-smoke \
                            "$output"/horizonmc-[0-9]*.apk "$output"/horizonmc-client-[0-9]*.apk
                        smoke=$(mktemp -d)
                        trap 'rm -rf "$smoke"; apk del .horizon-smoke' EXIT
                        chown builder:builder "$smoke"
                        su -s /bin/sh builder -c '
                            marker=/usr/lib/horizon/.installed
                            test -f "$marker" && test -r "$marker" &&
                                test ! -L "$marker" && test ! -s "$marker"
                        '
                        HORIZON_LAUNCHER_HOME="$smoke" su -s /bin/sh builder -c \
                            'horizonmc versions --installed | grep -F "* uflinux-apk"'
                        /usr/lib/horizon/horizon-client --launch-api
                    """, stack_bytes=horizon_stack)
            finally:
                # The cache is uploaded by the Actions agent, which is neither root
                # nor builder, and the files above are the ones the build itself
                # created. Cargo leaves parts of the registry unreadable to anyone
                # but their owner, tar then reports "Cannot open: Permission
                # denied", and the whole upload is lost as a warning in the log -
                # so the next run rebuilds from nothing and the cache costs the
                # time it was supposed to save. Readable directories and files are
                # all the upload needs; the chown above is what the build needs.
                # This runs whatever the build did, because a cache from a failed
                # build is the one that most wants to be resumed.
                try:
                    self.chroot("chmod", "-R", "a+rX", "/cache/cargo", "/cache/target",
                                "/cache/distfiles", "/cache/apk")
                except subprocess.CalledProcessError as error:
                    print("warning: could not make the build cache readable:", error)
            # Build tools live in their own abuild repository and must not be
            # copied into the public apps repository.
            built = self.root / "home/builder/packages/apps"
            if self.packages.exists():
                shutil.rmtree(self.packages)
            self.packages.mkdir(parents=True, exist_ok=True)
            found = 0
            for apk in sorted(built.rglob("*.apk")):
                if apk.parent.name in (self.arch, "noarch"):
                    import apk3
                    self.chroot("apk", "verify", "/" + str(apk.relative_to(self.root)))
                    apk3.pack(apk, self.packages / apk.name,
                              self.root / self.env["PACKAGER_PRIVKEY"].lstrip("/"), root=self.root)
                    shutil.copy2(self.root / "etc/apk/keys" / self.key, self.packages / (apk.stem + ".pub"))
                    found += 1
            if not found:
                raise RuntimeError("abuild produced no packages for " + self.arch)
            print(f"built {found} packages into {self.packages}")

    def build_ffmpeg_dependencies(self):
        names = ["libvmaf", "openapv", "zvbi"]
        if self.arch == "aarch64":
            names.append("rockchip-mpp")
        for name in names:
            directory = f"cd /project/aports/apps/{name} && "
            self.chroot("sh", "-ec", directory + "abuild -F deps", extra_env={"SUDO_APK": "apk"})
            try:
                self.chroot("su", "-s", "/bin/sh", "builder", "-c", directory + "abuild")
            finally:
                self.chroot("sh", "-ec", directory + "abuild -F undeps", extra_env={"SUDO_APK": "apk"})
            # Install only the runtime and development APKs needed by FFmpeg.
            # Avoid pinning the debug, documentation and tooling subpackages.
            out = f"/home/builder/packages/apps/{self.arch}"
            self.chroot("sh", "-ec",
                        f"apk add {out}/{name}-[0-9]*.apk {out}/{name}-dev-[0-9]*.apk")

    def check_ffmpeg_packages(self):
        self.chroot("sh", "-ec", """
            output=/home/builder/packages/apps/$(apk --print-arch)
            apk add --virtual .ffmpeg-smoke "$output"/ffmpeg-[0-9]*.apk "$output"/ffmpeg-lib*.apk
            smoke=$(mktemp -d)
            trap 'rm -rf "$smoke"; apk del .ffmpeg-smoke' EXIT
            ffmpeg -hide_banner -buildconf
            case $(apk --print-arch) in
                x86_64)
                    ffmpeg -hide_banner -encoders | grep -w h264_nvenc
                    ffmpeg -hide_banner -decoders | grep -w h264_cuvid
                    ffmpeg -hide_banner -filters | grep -w scale_cuda
                    ;;
                aarch64)
                    ffmpeg -hide_banner -decoders | grep -w h264_rkmpp
                    ;;
            esac
            ffmpeg -v error -f lavfi -i testsrc2=size=128x128:rate=5 \
                -filter_complex '[0:v]split=2[a][b];[a][b]libvmaf' \
                -frames:v 2 -c:v libx264 "$smoke/video.mp4"
            test "$(ffprobe -v error -select_streams v:0 -count_packets \
                -show_entries stream=codec_name,nb_read_packets -of csv=p=0 "$smoke/video.mp4")" = h264,2
        """)

    def prune_duplicates(self, directory):
        """Drop every but the newest APK of each package name; return what is left.

        Two APKs of one name in one architecture directory make `apk index`
        describe both, and apk then picks the newer at install time while the
        repository ships both files. That happens when a carried-over package is
        also present in the spool at an older version, so it is resolved here in
        favour of the newest.
        """
        newest = {}
        for apk in directory.glob("*.apk"):
            name, version, _ = apk_metadata(apk)
            if name not in newest or version_compare(version, newest[name][0]) > 0:
                newest[name] = (version, apk)
        keep = {apk.name for _, apk in newest.values()}
        for apk in directory.glob("*.apk"):
            if apk.name not in keep:
                print("removing superseded " + apk.name)
                apk.unlink()
        return sorted(directory.glob("*.apk"))

    def stage_index(self):
        self.unpack()
        with self.mounted():
            self.chroot("apk", "add", "--no-progress", "alpine-keys", "abuild", "apk-tools", "openssl")
            self.signing_key()
            public = PROJECT / BROWSER["signing_key"]
            public_dir = self.root / "etc/apk/keys"
            shutil.copy2(public, public_dir / public.name)
            trusted = {public.name}
            shutil.rmtree(self.repository, ignore_errors=True)
            self.repository.mkdir(parents=True, exist_ok=True)
            packages = self.out / "packages"
            architectures = []
            for name in sorted(ARCHES):
                directory = packages / name
                directory.mkdir(parents=True, exist_ok=True)
                architectures.append(directory)
            if not any(any(d.iterdir()) for d in architectures):
                raise RuntimeError("No built packages to index under " + str(packages))
            indexed = []
            for directory in architectures:
                apks = self.prune_duplicates(directory)
                if not apks:
                    continue
                target = self.root / "repo" / directory.name
                if target.exists():
                    shutil.rmtree(target)
                target.mkdir(parents=True)
                for apk in apks:
                    sidecar = apk.with_suffix(".pub")
                    if sidecar.exists():
                        digest = hashlib.sha256(sidecar.read_bytes()).hexdigest()
                        key = f"build-{digest}.pub"
                        shutil.copy2(sidecar, public_dir / key)
                        trusted.add(key)
                    shutil.copy2(apk, target / apk.name)
                relative = "/" + str(target.relative_to(self.root))
                self.chroot("apk", "verify", *[relative + "/" + apk.name for apk in apks])
                # This directory also carries noarch subpackages for this target.
                self.chroot("apk", "mkndx", "--compression", "zstd:9", "--sign-key",
                            self.env["PACKAGER_PRIVKEY"], "--output", relative + "/Packages.adb",
                            "--pkgname-spec", directory.name + "/${name}-${version}.apk",
                            *[relative + "/" + apk.name for apk in apks])
                self.chroot("apk", "verify", relative + "/Packages.adb")
                final = self.repository / directory.name
                if final.exists():
                    shutil.rmtree(final)
                shutil.copytree(target, final)
                indexed.append(directory.name)
                print(f"indexed {len(apks)} packages for {directory.name}")
            if not indexed:
                raise RuntimeError("No built packages to index under " + str(self.out / "packages"))
            shutil.copy2(self.root / "etc/apk/keys" / self.key, self.repository / self.key)
            for key in trusted:
                shutil.copy2(public_dir / key, self.repository / key)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--arch", choices=sorted(ARCHES), default="x86_64")
    parser.add_argument("--package", action="append", choices=PACKAGES,
                        help="Build only this package (repeatable); default: every recipe")
    parser.add_argument("--stage", choices=["packages", "index", "all"], default="all")
    parser.add_argument("--workdir", default=str(PROJECT / ".state" / "{arch}"))
    parser.add_argument("--cache", default=str(PROJECT / ".cache/build"))
    parser.add_argument("--outdir", default=str(PROJECT / "out"))
    parser.add_argument("--horizon-wasm", type=lambda p: Path(p).resolve(),
                        help="Matching WASM standard library generated from the Horizon source pin")
    args = parser.parse_args(argv)
    args.workdir = str(Path(args.workdir.format(arch=args.arch)).resolve())
    # preflight() measures free space on the workdir's filesystem, so it has to
    # exist before anything else looks at it.
    os.makedirs(args.workdir, exist_ok=True)
    selected = args.package or PACKAGES
    args.selected = lambda: selected
    build = Build(args)
    build.preflight()
    for stage in (["packages", "index"] if args.stage == "all" else [args.stage]):
        getattr(build, "stage_" + stage)()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as failure:
        print("build: " + str(failure), file=sys.stderr)
        sys.exit(1)
