import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from os_common import release_input
from intake import approved_archive, validate_run
from vm_acceptance import matches_identity
from identity import check_cad, check_status
from qualify import check_profile
from project_store import recover, save

APP = release_input()["application"]


class IdentityTests(unittest.TestCase):
    def test_guest_is_not_a_source_of_approval(self):
        event = dict(commit=APP["commit"], ui_commit=APP["commit"], version=APP["version"],
                     ui_sha256=APP["ui_sha256"])
        self.assertTrue(matches_identity(event, APP))
        for key in event:
            for bad in (None, "", "f" * 40):
                self.assertFalse(matches_identity({**event, key: bad}, APP))
        self.assertFalse(matches_identity(None, APP))

    def test_cad(self):
        kernel = dict(APP["cad"], exact_brep_available=True, step_capable=True, step_round_trip_qualified=True)
        health = dict(kernel_identity=kernel, step_capable=True, status="healthy", service="SZM_CAD_Kernel")
        check_cad(health, APP)
        for key in kernel:
            with self.assertRaises(ValueError):
                check_cad(dict(health, kernel_identity={**kernel, key: "wrong"}), APP)

    def test_stale_ui(self):
        actual = dict(git_sha=APP["commit"], dirty=False, index_html_sha256=APP["ui_sha256"])
        ui = dict(found=True, same_commit_as_native=True, manifest_matches_served_bytes=True,
                  index_html_sha256=APP["ui_sha256"], manifest=actual)
        native = dict(git_sha=APP["commit"], dirty=False, workshop_identity="SZM_BUILD_ID=" + APP["commit"])
        status = dict(version=APP["version"], build=dict(ui=ui, native=native))
        self.assertTrue(matches_identity(check_status(status, APP), APP))
        actual["git_sha"] = "0" * 40
        with self.assertRaises(ValueError):
            check_status(status, APP)

    def test_source_and_artifact(self):
        repo = dict(id=APP["repository_id"], full_name=APP["repository"])
        run = dict(repository=repo, head_repository=repo, path=APP["workflow"], conclusion="success",
                   id=APP["run_id"], head_sha=APP["commit"], status="completed", run_attempt=APP["run_attempt"])
        artifact = dict(id=APP["artifact_id"], digest=APP["artifact_digest"], expired=False,
                        name=APP["artifact_name"], workflow_run=dict(id=run["id"], head_sha=APP["commit"],
                        repository_id=repo["id"], head_repository_id=repo["id"]))
        validate_run(APP, run, artifact)
        for data in (run, artifact):
            for key in data:
                broken = copy.deepcopy(data)
                broken[key] = None
                with self.assertRaises(ValueError):
                    validate_run(APP, broken if data is run else run, broken if data is artifact else artifact)

    def test_wrong_archive_and_direct_boot(self):
        with self.assertRaises(ValueError):
            approved_archive(Path(__file__), APP["commit"])
        with self.assertRaises(ValueError):
            check_profile("uefi", dict(status="passed", iso_sha256="a", boot_path="direct-diagnostic"), "a")


class RecoveryTests(unittest.TestCase):
    def test_last_complete_save(self):
        coords = dict(x=100, y=10, z=5)
        project = dict(version=1, savedAt=1, bodyParts=[dict(id="cube", name="Cube", type="box",
                                                            size=coords, position=coords)])
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            before = json.dumps(project).encode()
            first = save(directory, before)
            coords["x"] = 150
            after = json.dumps(project).encode()
            with patch("project_store.os.link", side_effect=OSError), self.assertRaises(OSError):
                save(directory, after)
            self.assertEqual(recover(directory), (first, before))
            second = save(directory, after)
            self.assertEqual(recover(directory), (second, after))
            second.write_bytes(b"broken")
            self.assertEqual(recover(directory), (first, before))
            with self.assertRaises(ValueError):
                save(directory, b'{"version":2}')
            with self.assertRaises(OSError):
                save(directory / "missing", before)
            with patch("project_store.os.access", return_value=False), self.assertRaises(PermissionError):
                save(directory, before)
            with patch("project_store.shutil.disk_usage") as disk, self.assertRaises(OSError):
                disk.return_value.free = 0
                save(directory, before)
            self.assertEqual(recover(directory), (first, before))
