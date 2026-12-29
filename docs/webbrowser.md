# Importing browser releases

[UFLinux Web Browser](https://github.com/UFlinux-project/uflinux-webbrowser)
produces a single signed APKv3 for each new browser target. Translations and
the codec probe ship in the APK. Test artifacts have disposable signatures.
Use the published assets from a protected signing run.

## Upgrade x86_64 and aarch64

For a `preview` or `native` release, set `TAG` to the published tag and run
the following in this repository.

```sh
python3 scripts/webbrowser-release.py update --release "$TAG" --native-pair
python3 scripts/webbrowser-release.py check
git diff -- config/webbrowser.json
```

The importer requires exactly x86_64 and aarch64. The `legacy` entry retains
the existing Firefox tag, download base, versions and hashes for ppc64le and
riscv64, including the codec filter, translations and uBlock packages.
Subsequent pair updates preserve those same pins. If either stack is
incomplete the importer rejects the update.

Commit the reviewed lock. To update the feed without rebuilding other apps,
dispatch the apps build with `packages` set to `uflinux-webbrowser`. The
workflow fetches both releases, checks the detached SHA-384 and native APKv3
signatures against `keys/uflinux-2026.ec384.pub`, and verifies each package's
hash, name, version, architecture and origin. Each architecture gets only its
selected packages. The publisher preserves the signed bytes.

## Promote all four architectures

Once a complete signed source build is available, import it without the
pair option. This removes the Firefox pins and requires a new native browser
APK for every architecture.

```sh
python3 scripts/webbrowser-release.py update --release "$TAG"
python3 scripts/webbrowser-release.py check
git diff -- config/webbrowser.json
```

Run `python3 scripts/test-webbrowser-release.py` for offline coverage of the
transition, repeat updates and incomplete releases.
