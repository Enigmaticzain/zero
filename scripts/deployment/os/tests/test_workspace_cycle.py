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


class CubeEvidenceTests(unittest.TestCase):
    def test_guest_steps_and_evidence_replay(self):
        from unittest.mock import Mock, patch
        from audit import validate_cube
        import forge_shell
        from vm_acceptance import send_fixture
        shell = forge_shell.ForgeShell.__new__(forge_shell.ForgeShell)
        shell.root = Mock()
        shell.forge = Mock(returncode=-9)
        events = []

        def collect(event, **fields):
            events.append(dict(event=event, **fields))

        def cube(x):
            project = guide_project(x)
            block, part = project["bodyParts"]
            block.update(name="Manual Block 100 mm", position=dict(x=-100, y=0, z=0),
                         size=dict(x=100, y=100, z=100))
            part.update(name="Imported Cube 10 mm", position=dict(x=x/1000, y=0, z=0),
                        size=dict(x=0.01, y=0.01, z=0.01))
            return project

        with tempfile.TemporaryDirectory() as tmp, patch.object(Path, "is_mount", return_value=True):
            folder = Path(tmp)
            one, two = cube(150), cube(175)
            initial = json.dumps(one).encode()
            with patch.object(forge_shell, "Path", return_value=folder), patch.object(forge_shell, "emit", collect):
                send_fixture(folder, "edited.json", initial)
                shell.fixture()
                shell.forge.kill.assert_called_once()
                first = recover(folder)[0].name
                (folder / "reopen").touch()
                shell.fixture()
                send_fixture(folder, "again.json", json.dumps(two).encode())
                shell.fixture("second")
                second = recover(folder)[0].name
                damaged = "000000000003" + second[12:]
                send_fixture(folder, damaged, initial)
                (folder / "check-fallback").touch()
                shell.fixture("fallback")
            ui = dict(events=events[:2], workspace=dict(parts=one["bodyParts"], first=first))
            record = dict(parts=one["bodyParts"], first=first, second=second, damaged=damaged, fallback=second, second_parts=two["bodyParts"])
            reopen = dict(events=events[2:], workspace=record)
            validate_cube(ui, reopen)
            for key, bad in (("fallback", first), ("damaged", second), ("second_parts", one["bodyParts"])):
                with self.subTest(field=key), self.assertRaises(ValueError):
                    validate_cube(ui, dict(reopen, workspace=record | {key: bad}))
            with self.assertRaises(ValueError):
                validate_cube(ui, dict(reopen, events=events[2:-1]))
            # A consistent fabrication in every report must not define its own reference.
            for field in (dict(id=None), dict(id="plate-001"), dict(lengthUnit="cm"),
                          dict(size=dict(x=0.01, y=0.10, z=0.01)), dict(position=dict(x=0.120, y=0, z=0))):
                a, b = cube(150)["bodyParts"], cube(175)["bodyParts"]
                a[1].update(field)
                if "position" not in field:
                    b[1].update(field)
                with self.subTest(changed=field), self.assertRaises(ValueError):
                    validate_cube(dict(ui, workspace=dict(ui["workspace"], parts=a)),
                                  dict(reopen, workspace=dict(record, parts=a, second_parts=b)))
