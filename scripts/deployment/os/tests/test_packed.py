"""Compare final package metadata with the build record, without executing the guest."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

OS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(OS))
import inventory_report as report
from os_common import release_input


class PackedInventoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.fs = Path(tmp.name)
        self.status = self.fs / "var/lib/dpkg/status"
        self.status.parent.mkdir(parents=True)
        self.status.write_text("Package: fixture\nStatus: install ok installed\nArchitecture: amd64\n"
                               "Version: 1:2.3-1\nMaintainer: Example <test@example.org>\nDescription: fixture\n\n")
        self.meta = self.fs / report.CAD_SITE / "example-4.dist-info/METADATA"
        self.meta.parent.mkdir(parents=True)
        self.meta.write_text("Metadata-Version: 2.1\nName: example\nVersion: 4\n\n")
        app = release_input()["application"]
        self.deps = dict(os_source_commit="a"*40, wheels=report.locked_wheels(), application=app, components=[
            dict(type="library", name="fixture", version="1:2.3-1",
                 purl="pkg:deb/ubuntu/fixture@1%3A2.3-1?arch=amd64"),
            dict(type="library", name="example", version="4", purl="pkg:pypi/example@4"),
            dict(type="application", name="SZM Forge", version=app["version"],
                 hashes=[{"alg": "SHA-256", "content": app["archive_sha256"]}])])
        self.sbom = dict(components=self.deps["components"].copy())

    def verify(self):
        for name, data in (("dependencies.json", self.deps), ("sbom.cdx.json", self.sbom)):
            (self.fs / name).write_text(json.dumps(data))
        return report.check_packed(self.fs, self.fs, "a"*40)

    def test_match_and_package_drift(self):
        self.assertEqual(self.verify(), {"dpkg": 1, "cad_python": 1, "applications": 1})
        self.status.write_text(self.status.read_text().replace("amd64", "arm64"))
        with self.assertRaisesRegex(ValueError, "package"):
            self.verify()

    def test_changed_or_duplicate_cad_distribution(self):
        self.meta.write_text("Name: example\nVersion: 5\n")
        with self.assertRaisesRegex(ValueError, "package"):
            self.verify()
        self.meta.write_text("Name: example\nVersion: 4\n")
        extra = self.meta.parents[1] / "another.dist-info"
        extra.mkdir()
        (extra / "METADATA").write_bytes(self.meta.read_bytes())
        with self.assertRaisesRegex(ValueError, "package"):
            self.verify()

    def test_missing_metadata_wrong_lock_and_changed_sbom(self):
        self.sbom["components"].pop()
        with self.assertRaises(ValueError):
            self.verify()
        self.sbom["components"] = self.deps["components"]
        self.deps["wheels"].pop()
        with self.assertRaises(ValueError):
            self.verify()
        self.deps["wheels"] = report.locked_wheels()
        self.meta.unlink()
        with self.assertRaises(ValueError):
            self.verify()
