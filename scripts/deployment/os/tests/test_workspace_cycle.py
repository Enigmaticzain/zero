"""Bounds of the assembly evidence check. Browser and VM proof require qualify.py."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vm_acceptance import guide_parts, guide_project
from project_store import recover, save


class GuideEvidenceTests(unittest.TestCase):
    def test_mixed_units_two_edits_and_digest_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            first, second = [json.dumps(guide_project(x)).encode() for x in (40, 55)]
            prior = save(folder, first)
            latest = save(folder, second)
            path, raw = recover(folder)
            self.assertEqual((path, raw), (latest, second))
            plate, stop = guide_parts(raw, 55)
            self.assertEqual((plate["lengthUnit"], plate["size"]["x"]), ("mm", 160))
            self.assertEqual((stop["lengthUnit"], stop["position"]["x"]), ("m", 0.055))
            latest.write_bytes(json.dumps(guide_project(26)).encode())
            self.assertEqual(recover(folder), (prior, first))
            self.assertEqual(guide_parts(prior.read_bytes(), 40)[1]["position"]["x"], 0.040)

    def test_reject_changed_authored_fields_and_stale_edit(self):
        for key in ("id", "name", "type", "lengthUnit", "size", "position", "materialId"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                doc = guide_project(55)
                del doc["bodyParts"][1][key]
                guide_parts(json.dumps(doc), 55)
        doc = guide_project(40)
        with self.assertRaises(ValueError):
            guide_parts(json.dumps(doc), 55)
        doc["bodyJoints"][0]["partBId"] = "missing"
        with self.assertRaises(ValueError):
            guide_parts(json.dumps(doc), 40)

    def test_replay_requires_two_changes_intact_fallback_and_capture(self):
        import base64
        import hashlib
        from audit import validate_assembly
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            png = b"\x89PNG\r\n\x1a\nfixture"
            profiles = {}
            for name in ("ui", "reopen"):
                folder = root / f"vm-{name}"
                folder.mkdir()
                capture = folder / "assembly-screen.json"
                capture.write_text(json.dumps({"mime": "image/png", "base64": base64.b64encode(png).decode()}))
                record = dict(first_sha256="a"*64, parts=guide_project(40)["bodyParts"], seconds=1,
                              capture_sha256=hashlib.sha256(png).hexdigest(), storage="host-project-store")
                profiles[name] = {"workspace": {"assembly": record}}
            record.update(second_sha256="b"*64, fallback_sha256="a"*64, second_parts=guide_project(55)["bodyParts"])
            validate_assembly(root, profiles)
            for key, value in (("fallback_sha256", "b"*64), ("second_sha256", "a"*64),
                               ("second_parts", record["parts"]), ("capture_sha256", "c"*64)):
                before = record[key]
                record[key] = value
                with self.subTest(key=key), self.assertRaises(ValueError):
                    validate_assembly(root, profiles)
                record[key] = before
