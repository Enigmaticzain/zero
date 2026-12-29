from __future__ import annotations

import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from os_common import branding, release_input, safe_relative, sha256_file, write_json
from build import (assemble_hybrid_iso, build_live_payload, configure_live, enable_vm_network_service,
                   find_boot_file, normalize_casper_uuid, wheelhouse_for_archive)
from verify_iso import validate_casper_uuid_binding, validate_firmware_entries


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
        self.assertIn(["lb", "binary_disk"], commands)
        self.assertNotIn(["lb", "binary"], commands)
        forbidden = {"binary_syslinux", "binary_grub", "binary_grub2", "binary_iso",
                     "binary_tar", "binary_hdd"}
        self.assertFalse(any(len(command) > 1 and command[1] in forbidden for command in commands))

    def test_configure_live_binds_casper_uuid_to_boot_options(self):
        medium_uuid = "12345678-1234-4123-8234-123456789abc"
        with tempfile.TemporaryDirectory() as temporary:
            live = Path(temporary) / "live"
            with patch("build.run") as mocked_run:
                self.assertEqual(configure_live(live, medium_uuid), medium_uuid)
            config_command = mocked_run.call_args.args[0]
            self.assertEqual(config_command[:2], ["lb", "config"])
            boot_options = config_command[config_command.index("--bootappend-live") + 1]
            self.assertIn(f"uuid={medium_uuid}", boot_options)
            self.assertIn("boot=casper", boot_options)

    def test_casper_uuid_requires_canonical_single_value(self):
        medium_uuid = "12345678-1234-4123-8234-123456789abc"
        self.assertEqual(normalize_casper_uuid(medium_uuid.upper()), medium_uuid)
        for invalid in ("", " 123456781234-4123-8234-123456789abc",
                        medium_uuid + " ", "not-a-uuid"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                normalize_casper_uuid(invalid)

    def test_iso_uuid_binding_requires_matching_grub_kernel_entries(self):
        medium_uuid = "12345678-1234-4123-8234-123456789abc"
        config = f"menuentry 'Forge' {{\n  linux /casper/vmlinuz boot=casper uuid={medium_uuid} --\n}}"
        self.assertEqual(validate_casper_uuid_binding(config, medium_uuid), medium_uuid)
        rejected = (
            config.replace(f"uuid={medium_uuid}", "ignore_uuid"),
            config.replace(f"uuid={medium_uuid}", "uuid=00000000-0000-4000-8000-000000000000"),
            config.replace("boot=casper", "boot=live"),
            config.replace(f" boot=casper uuid={medium_uuid}", ""),
            config.replace("boot=casper", "boot=casper boot=live"),
        )
        for invalid in rejected:
            with self.subTest(config=invalid), self.assertRaises(ValueError):
                validate_casper_uuid_binding(invalid, medium_uuid)
        for invalid_disk in ("", medium_uuid + "\n", "not-a-uuid", medium_uuid.upper()):
            with self.subTest(disk=invalid_disk), self.assertRaises(ValueError):
                validate_casper_uuid_binding(config, invalid_disk)

    def test_both_boot_records_must_be_bootable(self):
        bios = "El Torito boot img :   1  BIOS  y   none"
        efi = "El Torito boot img :   2  UEFI  y   none"
        validate_firmware_entries(bios + "\n" + efi)
        for value in (bios, efi, "", bios + efi.replace(" y ", " n ")):
            with self.assertRaises(ValueError):
                validate_firmware_entries(value)

    def test_grub_mkrescue_produces_the_hybrid_iso_without_isohybrid(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            live = root / "live"
            casper = live / "binary/casper"
            casper.mkdir(parents=True)
            (casper / "vmlinuz-6.8.0-40-generic").write_bytes(b"kernel")
            (casper / "initrd.img-6.8.0-40-generic").write_bytes(b"initrd")
            (casper / "filesystem.squashfs").write_bytes(b"payload")
            output = root / "candidate.hybrid.iso"
            brand = {
                "OS_INTERNAL_ID": "szm-forge-live",
                "OS_VERSION": "0.1.0-alpha",
                "OS_BOOT_BRANDING": "SZM Forge",
            }
            medium_uuid = "12345678-1234-4123-8234-123456789abc"
            with patch("build.require"), patch("build.run") as mocked_run:
                mocked_run.return_value.returncode = 0
                assemble_hybrid_iso(live, output, brand, casper_uuid=medium_uuid)
            commands = [call.args[0] for call in mocked_run.call_args_list]
            self.assertEqual(commands[0][:2], ["grub-mkrescue", "-o"])
            self.assertFalse(any(command[0] == "isohybrid" for command in commands))
            manifest = (live / "iso-root/md5sum.txt").read_text()
            self.assertIn("./casper/filesystem.squashfs", manifest)
            self.assertNotIn("md5sum.txt", manifest)
            self.assertTrue((live / "iso-root/casper/filesystem.squashfs").samefile(casper / "filesystem.squashfs"))
            grub_config = (live / "iso-root/boot/grub/grub.cfg").read_text(encoding="utf-8")
            self.assertEqual(validate_casper_uuid_binding(grub_config, medium_uuid), medium_uuid)
            self.assertEqual((live / "iso-root/.disk/casper-uuid-generic").read_text(encoding="utf-8"),
                             medium_uuid + "\n")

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

    def test_vm_network_helper_is_root_boot_test_only(self):
        rootfs = Path(__file__).resolve().parents[1] / "rootfs"
        helper = (rootfs / "usr/local/bin/szm-forge-vm-network").read_text(encoding="utf-8")
        unit = (rootfs / "etc/systemd/system/szm-forge-vm-network.service").read_text(encoding="utf-8")
        self.assertIn("forge_vm_test=1", helper)
        self.assertIn("ip addr replace 10.0.2.15/24", helper)
        self.assertIn("ExecStart=/usr/local/bin/szm-forge-vm-network", unit)
        self.assertIn("WantedBy=multi-user.target", unit)
        self.assertNotIn("dhclient", helper)

    def test_vm_network_service_is_enabled_in_the_chroot(self):
        with tempfile.TemporaryDirectory() as temporary:
            chroot = Path(temporary)
            enable_vm_network_service(chroot)
            link = chroot / "etc/systemd/system/multi-user.target.wants/szm-forge-vm-network.service"
            self.assertTrue(link.is_symlink())
            self.assertEqual(link.readlink(), Path("../szm-forge-vm-network.service"))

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
                "requirements_sha256": release_input()["application"]["requirements_sha256"],
                "wheels": [{"name": "demo.whl", "bytes": 5, "sha256": sha256_file(wheelhouse / "demo.whl")}],
            })
            import json
            lock = json.loads((root / "wheelhouse-provenance.json").read_text())["wheels"]
            with patch("intake.locked_wheels", return_value=lock):
                self.assertEqual(wheelhouse_for_archive(archive), wheelhouse)
                (wheelhouse / "demo.whl").write_bytes(b"wrong")
                with self.assertRaises(RuntimeError):
                    wheelhouse_for_archive(archive)
            archive.write_bytes(b"different archive")
            with self.assertRaises(RuntimeError):
                wheelhouse_for_archive(archive)


if __name__ == "__main__":
    unittest.main()
