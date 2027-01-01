import json
import runpy
import unittest
from unittest.mock import patch
from pathlib import Path

import bridge_release as bridge


class Contract(unittest.TestCase):
    def setUp(self):
        self.version = "0.1.0-r0"
        self.tag = "v0.1.0"
        self.files = dict.fromkeys(bridge.inventory(self.version), "f" * 128)
        self.manifest = {"version": self.version, "files": self.files}

    def test_inventory(self):
        self.assertEqual(len(bridge.validate(self.manifest, self.tag)), 13)
        self.assertFalse(any("box64" in name and "x86_64" in name for name in self.files))

    def test_no_partial_releases(self):
        for name in list(self.files):
            removed = self.files.pop(name)
            with self.assertRaises(ValueError):
                bridge.validate(self.manifest, self.tag)
            self.files[name] = removed

    def test_unexpected_packages(self):
        self.files["../payload.apk"] = "e" * 128
        with self.assertRaises(ValueError):
            bridge.validate(self.manifest, self.tag)

    def test_wrong_version(self):
        with self.assertRaises(ValueError):
            bridge.validate(self.manifest, "v1.0.0")

    def test_bad_hash(self):
        self.files[next(iter(self.files))] = "not-a-digest"
        with self.assertRaises(ValueError):
            bridge.validate(self.manifest, self.tag)

    @patch.object(bridge, "download")
    def test_invalid_tag_no_network(self, download):
        with self.assertRaises(ValueError):
            bridge.release("../latest")
        download.assert_not_called()

    def test_scoped_imports(self):
        matrix = runpy.run_path(str(Path(__file__).with_name("ci-matrix.py")))
        arches = json.loads((bridge.ROOT / "config/architectures.json").read_text())
        for name in ["uflinux-bridge", "uflinux-webbrowser"]:
            config = matrix["configuration"](arches, "workflow_dispatch", "refs/heads/main", name)
            self.assertEqual(config["expect"], name)
            self.assertFalse(config["packages"]["include"])
        with self.assertRaises(ValueError):
            matrix["configuration"](arches, "workflow_dispatch", "refs/heads/main", "uflinux-bridg")


if __name__ == "__main__":
    unittest.main()
