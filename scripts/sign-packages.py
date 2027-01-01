#!/usr/bin/env python3
"""Verify each disposable build signature, then sign one APK at a time."""
import json
import os
from pathlib import Path
import subprocess as sp
import tempfile
import apk3

root = Path("out/packages")
pub = Path("keys") / apk3.KEY
apk = apk3.binary()
with tempfile.TemporaryDirectory() as work:
    private = Path(work) / 'signing'
    secret = os.environ.pop('APK_SIGNING_PRIVATE_KEY')
    private.write_text(secret.strip() + '\n')
    private.chmod(0o600)
    if sp.check_output(['openssl', 'pkey', '-in', private, '-pubout']) != pub.read_bytes():
        raise ValueError('incorrect signing key')
    catalog = {}
    for folder in sorted(root.iterdir()):
        if not folder.is_dir():
            continue
        packages = sorted(folder.glob('*.apk'))
        for path in packages:
            apk3.require(path)
            if apk3.metadata(path).get('origin') not in {'uflinux-webbrowser', 'uflinux-bridge'}:
                signature = path.with_suffix('.pub')
                trust = Path(work) / 'build'
                trust.mkdir(exist_ok=True)
                (trust / 'build.pub').write_bytes(signature.read_bytes())
                sp.run([apk, '--keys-dir', trust, 'verify', path], check=True)
                sp.run([apk, 'adbsign', '--allow-untrusted', '--reset-signatures', '--compression',
                        'zstd:9', '--sign-key', private, path], check=True)
                signature.unlink()
            sp.run([apk, '--keys-dir', pub.parent.resolve(), 'verify', path], check=True)
        index = folder / 'Packages.adb'
        sp.run([apk, '--keys-dir', pub.parent.resolve(), 'mkndx', '--compression', 'zstd:9', '--sign-key', private,
                '--pkgname-spec', folder.name + '/${hash}/${name}-${version}.apk',
                '--output', index, *packages], check=True)
        sp.run([apk, '--keys-dir', pub.parent.resolve(), 'verify', index], check=True)
        items = json.loads(sp.check_output([apk, 'adbdump', '--format', 'json', index]))['packages']
        catalog[folder.name] = {f"{p['name']}-{p['version']}.apk": dict(p, project='apps') for p in items}
        if len(catalog[folder.name]) != len(packages):
            raise ValueError('incomplete apps index')
    (root / 'manifest.json').write_text(json.dumps({'catalog': catalog}, sort_keys=True))
    sp.run(['openssl', 'dgst', '-sha256', '-sign', private, '-out', root / 'manifest.sig',
            root / 'manifest.json'], check=True)
