"""No GTK, hardware or network access. Exercise the real supervisor's fail-closed branches."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

OS_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(OS_DIR))
sys.path.insert(0, str(OS_DIR / "rootfs/usr/local/lib/szm-forge"))
import forge_shell
from os_common import release_input
from identity import inventory


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.shell = forge_shell.ForgeShell.__new__(forge_shell.ForgeShell)
        self.shell.app = release_input()["application"]
        self.shell.hardware = {"architecture": "x86_64"}
        self.shell.expected_app_commit = self.shell.app["commit"]
        self.shell.shutting_down = False
        self.shell.forge_ready = self.shell.cad_ready = False
        self.shell.forge, self.shell.cad = Mock(), Mock()
        self.shell.forge.poll.return_value = self.shell.cad.poll.return_value = None
        self.shell.root, self.shell.status_label = Mock(), Mock()
        self.shell.show_recovery, self.shell.stop_process = Mock(), Mock()
        self.shell.deadline = float("inf")

    def test_unchanged_and_changed_install(self):
        with tempfile.TemporaryDirectory() as temp:
            app = Path(temp)
            ui = app / "index.html"
            ui.write_text("fixture")
            self.shell.os_release = {"inventory": inventory(app)}
            self.shell.start_cad = Mock()
            with (patch.object(forge_shell, "APP_ROOT", app), patch.object(forge_shell, "PROFILE", app),
                  patch.object(forge_shell.os, "geteuid", return_value=1000)):
                self.shell.begin()
                self.shell.start_cad.assert_called_once()
                ui.write_text("mismatched")
                self.shell.begin()
                self.shell.start_cad.assert_called_once()
                self.shell.show_recovery.assert_called_once()

    def test_failed_cad_is_actionable(self):
        self.shell.launch_forge = Mock()
        with patch.object(forge_shell, "request_json", return_value=(200, {"step_capable": True})):
            self.shell.poll_cad()
        self.shell.show_recovery.assert_called_once()
        self.shell.launch_forge.assert_not_called()

    def test_missing_native_build_is_terminal(self):
        with patch.object(forge_shell, "request_json", return_value=(200, {})):
            self.shell.poll_forge()
        self.assertFalse(self.shell.forge_ready)
        self.shell.stop_process.assert_called_once()
        self.shell.show_recovery.assert_called_once()
        self.shell.root.withdraw.assert_not_called()

    def test_timeout_and_post_launch_exit(self):
        self.shell.deadline = 0
        self.shell.poll_forge()
        self.shell.show_recovery.assert_called_once()
        self.shell.forge_ready = True
        self.shell.cad.poll.return_value = 1
        self.shell.monitor()
        self.assertEqual(self.shell.show_recovery.call_count, 2)

    def test_diagnostics_are_private_and_do_not_dump_the_profile(self):
        with tempfile.TemporaryDirectory() as temp:
            self.shell.export_dir = Path(temp)
            self.shell.detail_label = Mock()
            self.shell.os_release = {"inventory": {"private_notes": "fixture"}}
            self.shell.export_diagnostics()
            file, = self.shell.export_dir.iterdir()
            self.assertEqual(file.stat().st_mode & 0o777, 0o600)
            self.assertEqual(set(json.loads(file.read_text())),
                             {"hardware", "application", "cad_ready", "forge_ready"})

    def test_release_matches_recorded_upstream_manifest(self):
        evidence = json.loads((OS_DIR / "evidence/forge-artifact-manifest.json").read_text())
        self.assertEqual(evidence["build"]["commit"], self.shell.app["commit"])
        self.assertEqual(evidence["build"]["build_id"], self.shell.app["commit"])
        record, = [item for item in evidence["files"] if item["path"] == self.shell.app["artifact_name"] + ".tar.gz"]
        self.assertEqual(record["sha256"], self.shell.app["archive_sha256"])

    def test_cancel_exit_does_not_stop_forge(self):
        with patch.object(self.shell, "confirm_exit", return_value=False):
            self.shell.request_exit()
            self.shell.restart_workspace()
            self.shell.power("reboot")
        self.shell.stop_process.assert_not_called()
        self.shell.root.destroy.assert_not_called()

    def test_export_omits_display_and_project_fields(self):
        with tempfile.TemporaryDirectory() as temp:
            self.shell.export_dir = Path(temp)
            self.shell.detail_label = Mock()
            self.shell.hardware.update(display="private", project="private")
            self.shell.export_diagnostics()
            file, = self.shell.export_dir.iterdir()
            self.assertEqual(json.loads(file.read_text())["hardware"], {"architecture": "x86_64"})
