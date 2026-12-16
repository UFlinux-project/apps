# Importing browser releases

[UFLinux Web Browser](https://github.com/UFlinux-project/uflinux-webbrowser)
builds Firefox from source and publishes directly installable APKv3 packages
for x86_64, aarch64, riscv64 and ppc64le. Each package uses Zstandard level 9
and carries a native signature and a detached SHA-384 signature.

Update the release lock from a trusted checkout and review the diff before committing it.

```sh
python3 scripts/webbrowser-release.py update --release v153.9.0-r3
python3 scripts/webbrowser-release.py check
git diff -- config/webbrowser.json
```

The importer verifies the release with `keys/uflinux-2026.ec384.pub` and checks
the package identity, architecture and origin. The apps workflow checks the
locked downloads, preserves their original signed bytes and includes them
in its signed index. The shared publisher verifies the packages again before
merging the applications into the unified feed.
