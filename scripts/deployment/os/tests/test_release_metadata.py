from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from release_metadata import build_metadata


class ReleaseStateTests(unittest.TestCase):
    def test_candidate_is_not_public(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            iso = root / "candidate.iso"
            archive = root / "app.tar.gz"
            iso.write_bytes(b"iso")
            archive.write_bytes(b"app")
            metadata = build_metadata(iso=iso, app_archive=archive, os_commit="a" * 40,
                                      test_results={"status": "passed", "independent_verified": True,
                                                    "iso_verified": True},
                                      application_verified=True)
            self.assertFalse(metadata["download"]["available"])
            self.assertIsNone(metadata["download"]["url"])
            self.assertFalse(metadata["states"]["ready_for_public_release"])
            self.assertFalse(metadata["states"]["integrated"])
            self.assertIn("owner release authorization is missing", metadata["blockers"])

    def test_missing_iso_blocks_release(self):
        metadata = build_metadata(iso=None, app_archive=None, os_commit="a" * 40)
        self.assertFalse(metadata["states"]["built"])
        self.assertTrue(metadata["states"]["blocked"])
        self.assertEqual(metadata["verification"]["status"], "not_run")

    def test_owner_authorization_does_not_bypass_verification(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            iso = root / "candidate.iso"
            archive = root / "app.tar.gz"
            iso.write_bytes(b"iso")
            archive.write_bytes(b"app")
            metadata = build_metadata(iso=iso, app_archive=archive, os_commit="a" * 40,
                                      owner_authorized=True, integrated=True,
                                      release_url="https://example.invalid/release.iso")
            self.assertFalse(metadata["states"]["ready_for_public_release"])
            self.assertIsNone(metadata["download"]["url"])


if __name__ == "__main__":
    unittest.main()
