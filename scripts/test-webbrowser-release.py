"""Offline promotion tests using two releases with disjoint package layouts."""
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "browser", Path(__file__).with_name("webbrowser-release.py"))
browser = importlib.util.module_from_spec(spec)
spec.loader.exec_module(browser)


class BrowserRelease(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.config = self.root / "browser.json"
        stack.enter_context(patch.object(browser, "CONFIG", self.config))
        stack.enter_context(patch.object(browser, "PROJECT", self.root))
        stack.enter_context(patch.object(browser, "architectures",
                                         return_value={"x86_64", "aarch64", "ppc64le", "riscv64"}))
        (self.root / "key").touch()
        self.releases = {}
        self.identity = {}
        self.requests = []
        stack.enter_context(patch.object(browser, "release", side_effect=self.release))
        stack.enter_context(patch.object(browser, "verified", side_effect=self.verified))
        stack.enter_context(patch.object(browser, "package_info",
                                         side_effect=lambda path: self.identity[path.name]))
        old = self.assets("153.9.0-r4", browser.FIREFOX_PACKAGES, browser.architectures())
        self.config.write_text(json.dumps({
            "release": "old", "release_url": "old", "download_base": "old",
            "packages": old, "origin": browser.BROWSER, "repository": "repo",
            "firefox": "153.9.0", "signing_key": "key",
        }))
        self.assets("160.0.8195.19_pre1-r0", {browser.BROWSER}, browser.NATIVE)
        self.assets("160.0.8195.19-r0", {browser.BROWSER}, browser.architectures())

    def assets(self, version, packages, arches):
        tag = "old" if version.startswith("153.") else ("preview" if "_pre" in version else "full")
        assets = self.releases[tag] = {}
        result = {}
        for package in packages:
            records = {}
            for arch in arches:
                name = f"{package}-{version}.{arch}.apk"
                assets[name] = {"size": len(name)}
                assets[name + ".sig"] = {"size": 1}
                self.identity[name] = {"pkgname": package, "pkgver": version,
                                       "arch": arch, "origin": browser.BROWSER}
                digest = hashlib.sha512(name.encode()).hexdigest()
                records[arch] = {"asset": name, "size": len(name),
                                 "sha512": digest, "apk_sha512": digest}
            result[package] = {"version": version, "arches": records}
        return result

    def release(self, repo, tag, token):
        assets = self.releases[tag]
        return {"html_url": tag}, assets, tag, {n: f"{tag}/{n}" for n in assets}

    def verified(self, name, key, directory, urls, token):
        tag = urls[name].split("/")[0]
        self.assertIn(name, self.releases[tag])
        self.assertIn(name + ".sig", self.releases[tag])
        self.requests.append((tag, name))
        path = directory / name
        path.write_text(name)
        return path

    def update(self):
        browser.main(["update", "--release", "preview", "--native-pair"])

    def test_promote_update_and_return_to_full(self):
        original = browser.configuration()
        self.update()
        self.update()
        config = browser.configuration()
        for package, record in config["legacy"]["packages"].items():
            for arch in browser.FIREFOX:
                self.assertEqual(record["arches"][arch],
                                 original["packages"][package]["arches"][arch])
        browser.main(["check"])
        self.requests.clear()
        spool = self.root / "packages"
        browser.main(["fetch", "--all-arches", "--to", str(spool)])
        self.assertEqual(len(self.requests), 10)
        for tag, name in self.requests:
            arch = browser.architecture(name)
            self.assertEqual(tag, "old" if arch in browser.FIREFOX else "preview")
            self.assertEqual((spool / arch / name.replace(f".{arch}.apk", ".apk")).read_text(), name)
        browser.main(["update", "--release", "full"])
        self.assertNotIn("legacy", browser.configuration())
        browser.main(["check"])

    def test_incomplete_or_unrequested_pair_does_not_change_lock(self):
        before = self.config.read_bytes()
        with self.assertRaises(SystemExit):
            browser.main(["update", "--release", "preview"])
        name = next(n for n in self.releases["preview"] if n.endswith(".aarch64.apk"))
        del self.releases["preview"][name]
        with self.assertRaises(SystemExit):
            self.update()
        self.assertEqual(before, self.config.read_bytes())

    def test_reject_missing_firefox_signature_and_incomplete_stack(self):
        self.update()
        config = browser.configuration()
        entry = config["legacy"]["packages"][browser.BROWSER + "-intl"]["arches"]
        record = entry.pop("ppc64le")
        del self.releases["old"][record["asset"] + ".sig"]
        with self.assertRaises(SystemExit):
            browser.main(["check"])
        with self.assertRaises(SystemExit):
            browser.sources(config)


if __name__ == "__main__":
    unittest.main()
