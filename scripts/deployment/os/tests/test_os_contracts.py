from __future__ import annotations

import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from os_common import branding, release_input, safe_relative, sha256_file, write_json
from build import assemble_hybrid_iso, build_live_payload, find_boot_file, wheelhouse_for_archive


class OSContractTests(unittest.TestCase):
    def test_branding_and_release_are_consistent(self):
        brand = branding()
        release = release_input()
        self.assertEqual(brand["OS_VERSION"], "0.1.0-alpha")
        self.assertEqual(release["os_version"], brand["OS_VERSION"])
        self.assertEqual(len(release["application"]["commit"]), 40)
        self.assertTrue(brand["OS_LOGO"])

    def test_safe_relative_rejects_escape(self):
        self.assertEqual(safe_relative("a/b.txt"), Path("a/b.txt"))
        for value in ("../escape", "/absolute", "a/../../escape", ""):
            with self.subTest(value=value), self.assertRaises(ValueError):
                safe_relative(value)

    def test_sha256_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "bytes"
            path.write_bytes(b"abc")
            self.assertEqual(sha256_file(path), hashlib.sha256(b"abc").hexdigest())

    def test_json_evidence_is_readable_by_the_actions_runner(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "report.json"
            write_json(path, {"status": "passed"})
            self.assertEqual(path.stat().st_mode & 0o777, 0o644)

    def test_find_boot_file_matches_versioned_initramfs(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            kernel = directory / "vmlinuz-6.8.0-40-generic"
            initrd = directory / "initrd.img-6.8.0-40-generic"
            kernel.write_bytes(b"kernel")
            initrd.write_bytes(b"initrd")
            self.assertEqual(find_boot_file(directory, "vmlinuz"), kernel)
            self.assertEqual(find_boot_file(directory, "initrd.img"), initrd)

    def test_live_payload_does_not_invoke_legacy_bootloader_stages(self):
        with patch("build.run") as mocked_run:
            mocked_run.return_value.returncode = 0
            build_live_payload(Path("/tmp/szm-live-test"))
        commands = [call.args[0] for call in mocked_run.call_args_list]
        self.assertIn(["lb", "binary_rootfs"], commands)
        self.assertIn(["lb", "binary_linux-image"], commands)
        self.assertNotIn(["lb", "binary"], commands)
        forbidden = {"binary_syslinux", "binary_grub", "binary_grub2", "binary_iso",
                     "binary_tar", "binary_hdd"}
        self.assertFalse(any(len(command) > 1 and command[1] in forbidden for command in commands))

    def test_grub_mkrescue_produces_the_hybrid_iso_without_isohybrid(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            live = root / "live"
            casper = live / "binary/casper"
            casper.mkdir(parents=True)
            (casper / "vmlinuz-6.8.0-40-generic").write_bytes(b"kernel")
            (casper / "initrd.img-6.8.0-40-generic").write_bytes(b"initrd")
            (live / "binary/filesystem.squashfs").write_bytes(b"payload")
            output = root / "candidate.hybrid.iso"
            brand = {
                "OS_INTERNAL_ID": "szm-forge-live",
                "OS_VERSION": "0.1.0-alpha",
                "OS_BOOT_BRANDING": "SZM Forge",
            }
            with patch("build.require"), patch("build.run") as mocked_run:
                mocked_run.return_value.returncode = 0
                assemble_hybrid_iso(live, output, brand)
            commands = [call.args[0] for call in mocked_run.call_args_list]
            self.assertEqual(commands[0][:2], ["grub-mkrescue", "-o"])
            self.assertFalse(any(command[0] == "isohybrid" for command in commands))
            self.assertTrue((live / "iso-root/boot/grub/grub.cfg").is_file())

    def test_serial_evidence_uses_a_dedicated_unprivileged_group(self):
        rootfs = Path(__file__).resolve().parents[1] / "rootfs"
        prepare = (rootfs / "usr/local/bin/szm-forge-prepare").read_text(encoding="utf-8")
        rule = (rootfs / "etc/udev/rules.d/99-szm-forge-serial.rules").read_text(encoding="utf-8")
        self.assertIn("usermod -a -G szm-forge-serial forge", prepare)
        self.assertIn('GROUP="szm-forge-serial"', rule)
        self.assertIn('MODE="0660"', rule)

    def test_vm_test_bind_is_not_overridden_by_the_launcher(self):
        launcher = (Path(__file__).resolve().parents[1] / "rootfs/usr/local/lib/szm-forge/forge_shell.py").read_text(
            encoding="utf-8")
        self.assertIn('environment.setdefault("SZM_API_HOST", "127.0.0.1")', launcher)
        self.assertNotIn('environment["SZM_API_HOST"] = "127.0.0.1"', launcher)

    def test_wheelhouse_must_match_application_archive(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "application.tar.gz"
            archive.write_bytes(b"first archive")
            wheelhouse = root / "wheelhouse"
            wheelhouse.mkdir()
            (wheelhouse / "demo.whl").write_bytes(b"wheel")
            write_json(root / "wheelhouse-provenance.json", {
                "application_archive_sha256": sha256_file(archive),
            })
            self.assertEqual(wheelhouse_for_archive(archive), wheelhouse)
            archive.write_bytes(b"different archive")
            with self.assertRaises(RuntimeError):
                wheelhouse_for_archive(archive)


if __name__ == "__main__":
    unittest.main()
