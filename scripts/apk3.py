"""Shared UFLinux APKv3 tooling. The bootstrap manifest is verified before use."""
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess as sp
import tarfile
import tempfile
import zlib

KEY = 'uflinux-2026.ec384.pub'
# Advance this seed and manifest together only after a signed build is published.
VERSION = '3.0.12-r100'
MANIFEST_SHA256 = 'b0813a9a5592b6f49391cc896bfded104b00a7f81b3168dbd3aa2963586de644'
BASE = 'https://github.com/UFlinux-project/uflinux/releases/download/apk-tools-' + VERSION
MAGIC = b'ADBc\x02\x09\x28\xb5\x2f\xfd'


def pinned_fingerprint():
    """The published key's digest, pinned once for the project in the source lock."""
    root = Path(__file__).resolve().parents[1]
    lock = root / 'config/sources.lock.json'
    if lock.is_file():
        digest = json.loads(lock.read_text())['apps'].get('repository_key_sha256')
        if not digest:
            raise ValueError(f'{lock}: apps.repository_key_sha256 is not pinned')
        return digest
    # The apps repository carries this file without a source lock of its own. There the
    # copy of the key it ships and passes to apk as --keys-dir is what the download of
    # the same key is checked against.
    key = root / 'keys' / KEY
    if not key.is_file():
        raise ValueError(f'{lock} or {key} is needed to pin the apps signing key')
    return hashlib.sha256(key.read_bytes()).hexdigest()


FINGERPRINT = pinned_fingerprint()


def fetch(name):
    if not re.fullmatch(r'[a-zA-Z0-9._-]+', name) or name.startswith('.'):
        raise ValueError(name)
    cache = Path.home() / '.cache/uflinux-apk' / VERSION
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / name
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        def get(asset):
            dest = Path(tmp) / asset
            sp.run(['curl', '-fsSL', '--retry', '4', '--proto', '=https',
                    '-o', dest, BASE + '/' + asset], check=True)
            return dest
        sums = cache / 'SHA256SUMS'
        if not sums.exists():
            pub = get(KEY)
            if hashlib.sha256(pub.read_bytes()).hexdigest() != FINGERPRINT:
                raise ValueError('unexpected bootstrap key')
            manifest = get('SHA256SUMS')
            sp.run(['openssl', 'dgst', '-sha384', '-verify', pub, '-signature',
                    get('SHA256SUMS.sig'), manifest], check=True, stdout=sp.DEVNULL)
            manifest.replace(sums)
        contents = sums.read_bytes()
        if hashlib.sha256(contents).hexdigest() != MANIFEST_SHA256:
            raise ValueError('unexpected bootstrap manifest')
        hashes = {line.split()[1]: line.split()[0] for line in contents.decode().splitlines()}
        source = target if target.exists() else get(name)
        if hashlib.sha256(source.read_bytes()).hexdigest() != hashes[name]:
            raise ValueError('damaged bootstrap asset ' + name)
        if source != target:
            source.chmod(0o755 if name.startswith('apk.static-') else 0o644)
            source.replace(target)
    return target


def binary(arch=None):
    return fetch('apk.static-' + (arch or platform.machine()))


def require(path):
    with Path(path).open('rb') as f:
        if f.read(len(MAGIC)) != MAGIC:
            raise ValueError(f'{path}: expected native APKv3 zstd:9')


def metadata(path):
    require(path)
    data = json.loads(sp.check_output([binary(), '--allow-untrusted', 'adbdump',
                                       '--format', 'json', path]))['info']
    return dict(data, pkgname=data['name'], pkgver=data['version'])


def control(path):
    """Read only abuild's staging control archive, including its install scripts."""
    import io
    with path.open('rb') as f:
        buf = b''
        for _ in range(2):
            decoder = zlib.decompressobj(31)
            raw = bytearray()
            while not decoder.eof:
                buf = buf or f.read(65536)
                if not buf or len(raw) > 16 << 20:
                    raise ValueError('invalid abuild control stream')
                raw.extend(decoder.decompress(buf, 1 << 20))
                buf = decoder.unconsumed_tail
            buf = decoder.unused_data
            with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
                if '.PKGINFO' in archive.getnames():
                    return {m.name: archive.extractfile(m).read() for m in archive if m.isfile()}
    raise ValueError('missing abuild control archive')


def pack(source, target, private=None, apk=None, root=None):
    """Repack local abuild output only. Never run any package install scripts."""
    # Resolve package users and groups in Alpine, including service accounts
    # such as greetd that need not exist on the Ubuntu runner.
    command = [apk or binary()]
    if root is not None:
        command.extend(['--root', root])
    files = control(source)
    fields = {}
    aliases = dict(pkgname='name', pkgver='version', pkgdesc='description', depend='depends',
                   builddate='build-time', provider_priority='provider-priority',
                   replaces_priority='replaces-priority', install_if='install-if', commit='repo-commit')
    for line in files.pop('.PKGINFO').decode().splitlines():
        if line.startswith('#') or not line.strip():
            continue
        key, value = line.split(' = ', 1)
        if key in ('size', 'datahash', 'packager') or not value:
            continue
        if key == 'commit' and not re.fullmatch('[a-f0-9]{40}', value):
            continue
        fields.setdefault(aliases.get(key, key), []).append(value)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        base = Path(temp)
        tree = base / 'root'
        tree.mkdir()
        sp.run([*command, '--allow-untrusted', 'extract', '--destination', tree, source], check=True)
        args = [*command, 'mkpkg', '--no-xattrs', '--compression', 'zstd:9', '--files', tree, '--output', base / 'pkg.apk']
        if private:
            args.extend(['--sign-key', private])
        for triggers in fields.pop('triggers', []):
            for trigger in triggers.split():
                args.extend(['--trigger', trigger])
        for name, values in fields.items():
            args.extend(['--info', name + ':' + ' '.join(values)])
        for name, contents in files.items():
            if name not in {'.pre-install', '.post-install', '.pre-upgrade', '.post-upgrade',
                            '.pre-deinstall', '.post-deinstall', '.trigger'}:
                raise ValueError('unrecognized install script ' + name)
            (base / name).write_bytes(contents)
            args.extend(['--script', name[1:] + ':' + str(base / name)])
        sp.run(args, check=True)
        require(base / 'pkg.apk')
        (base / 'pkg.apk').replace(target)
