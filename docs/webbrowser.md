# Importing browser releases

[UFLinux Web Browser](https://github.com/UFlinux-project/uflinux-webbrowser)
builds Chromium and CEF from source. New releases must supply one signed
`uflinux-webbrowser` APKv3 package with the codec policy and translations
for x86_64, aarch64, riscv64 and ppc64le. Each package uses Zstandard level 9
and carries a native signature and a detached SHA-384 signature.

The current signed release remains available to image builds during the transition.
The update command rejects the previous multi-package layout. Set `TAG` to the
signed CEF release tag and review the lock changes before committing.

```sh
python3 scripts/webbrowser-release.py update --release "$TAG"
python3 scripts/webbrowser-release.py check
git diff -- config/webbrowser.json
```

The importer verifies the release with `keys/uflinux-2026.ec384.pub` and checks
the package identity, architecture and origin. The apps workflow checks the
locked downloads, preserves their original signed bytes and includes them
in its signed index. The shared publisher verifies the packages again before
merging the applications into the unified feed.
