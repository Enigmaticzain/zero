from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import escrow
from os_common import write_json, sha256_file
from update_trial import demo
from intake import acquire


class TrialTests(unittest.TestCase):
    def test_signed_trial_recovers_before_promotion(self):
        self.assertEqual(demo(), {"project_unchanged": True, "health_failure": "A", "interruption": "A", "accepted": "B",
                                  "refused": ["architecture", "downgrade", "payload", "signature"], "production": False})

    def test_mirror_rejects_wrong_digest_before_extraction(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "stored.zip"
            source.write_bytes(b"fixture")
            app = {"artifact_digest": "sha256:" + sha256_file(source)}
            target = root / "copy.zip"
            acquire(app, target, source)
            self.assertEqual(target.read_bytes(), b"fixture")
            source.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                acquire(app, target, source)

    def test_offline_replay_requires_approved_bytes_even_with_local_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            original = root / "acquired"
            wheels = original / "wheelhouse"
            wheels.mkdir(parents=True)
            pkg = original / escrow.NAME
            pkg.write_bytes(b"fixture")
            wheel = wheels / "demo.whl"
            wheel.write_bytes(b"fixture")
            app = {"commit": "e" * 40, "archive_sha256": sha256_file(pkg), "requirements_sha256": "d" * 64}
            pins = [{"name": wheel.name, "sha256": sha256_file(wheel), "bytes": 7}]
            write_json(original / "wheelhouse-provenance.json", {
                "application_archive_sha256": sha256_file(pkg), "wheels": pins,
                "requirements_sha256": app["requirements_sha256"]})
            with (patch("intake.release_input", return_value={"application": app}),
                  patch("escrow.release_input", return_value={"application": app}),
                  patch("build.release_input", return_value={"application": app}),
                  patch("intake.locked_wheels", return_value=pins)):
                mirror = root / "offline"
                escrow.transfer(original, mirror)
                restored = escrow.transfer(mirror, root / "restored")
                self.assertEqual(restored.read_bytes(), pkg.read_bytes())
                with self.assertRaises(FileExistsError):
                    escrow.transfer(original, mirror)
                (mirror / escrow.NAME).write_bytes(b"other")
                with self.assertRaises(ValueError):
                    escrow.transfer(mirror, root / "refused")
                self.assertFalse((root / "refused").exists())
