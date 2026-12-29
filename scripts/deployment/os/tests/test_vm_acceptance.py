from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from vm_acceptance import direct_ui_boot, latest_event, parse_grub_boot_entry, read_events


class VMEvidenceTests(unittest.TestCase):
    def test_reads_only_structured_events_and_uses_latest(self):
        with tempfile.TemporaryDirectory() as temporary:
            log = Path(temporary) / "serial.log"
            log.write_text("kernel noise\n" + json.dumps({"event": "cad_ready", "health": {"step_capable": False}}) +
                           "\n" + json.dumps({"event": "forge_ready", "ok": True}) + "\n",
                           encoding="utf-8")
            events = read_events(log)
            self.assertEqual(len(events), 2)
            self.assertEqual(latest_event(events, "forge_ready")["ok"], True)
            self.assertIsNone(latest_event(events, "missing"))

    def test_missing_log_is_not_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            self.assertEqual(read_events(Path(temporary) / "missing"), [])

    def test_grub_entry_reuses_the_iso_boot_files(self):
        config = """menuentry 'SZM Forge' {
  linux /casper/vmlinuz-6.8.0-40-generic boot=casper uuid=12345678-1234-4123-8234-123456789abc console=ttyS0 --
  initrd /casper/initrd.img-6.8.0-40-generic
}
menuentry 'Other' {
  linux /casper/other --
  initrd /casper/other.img
}
"""
        self.assertEqual(
            parse_grub_boot_entry(config),
            ("/casper/vmlinuz-6.8.0-40-generic",
             ["boot=casper", "uuid=12345678-1234-4123-8234-123456789abc", "console=ttyS0"],
             "/casper/initrd.img-6.8.0-40-generic"),
        )

    def test_direct_ui_boot_adds_only_the_test_flag(self):
        config = """menuentry 'SZM Forge' {
  linux /casper/vmlinuz-test boot=casper uuid=12345678-1234-4123-8234-123456789abc console=ttyS0 --
  initrd /casper/initrd.img-test
}
"""
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)

            def fake_extract(_iso, source, destination):
                if source == "/boot/grub/grub.cfg":
                    destination.write_text(config, encoding="utf-8")
                else:
                    destination.write_bytes(source.encode("utf-8"))

            with patch("vm_acceptance.extract_iso_file", side_effect=fake_extract):
                kernel, initrd, append = direct_ui_boot(Path("candidate.iso"), output)
            self.assertEqual(kernel.name, "vmlinuz-test")
            self.assertEqual(initrd.name, "initrd.img-test")
            self.assertIn("boot=casper", append)
            self.assertIn("uuid=12345678-1234-4123-8234-123456789abc", append)
            self.assertTrue(append.endswith("forge_vm_test=1"))
            self.assertNotIn(" --", append)


if __name__ == "__main__":
    unittest.main()
