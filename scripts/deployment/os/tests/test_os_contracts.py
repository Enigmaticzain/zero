from __future__ import annotations

import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from os_common import branding, release_input, safe_relative, sha256_file, write_json
from build import temporary_chroot_resolver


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

    def test_chroot_resolver_is_temporary_and_restores_symlink(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            host = root / "host-resolv.conf"
            host.write_text("nameserver 127.0.0.1\nnameserver 8.8.8.8\n", encoding="utf-8")
            chroot = root / "chroot"
            (chroot / "etc").mkdir(parents=True)
            target = chroot / "etc/resolv.conf"
            target.symlink_to("../run/systemd/resolve/stub-resolv.conf")
            with temporary_chroot_resolver(chroot, host):
                self.assertFalse(target.is_symlink())
                self.assertEqual(target.read_text(encoding="utf-8"), "nameserver 8.8.8.8\n")
            self.assertTrue(target.is_symlink())
            self.assertEqual(target.readlink(), Path("../run/systemd/resolve/stub-resolv.conf"))


if __name__ == "__main__":
    unittest.main()
