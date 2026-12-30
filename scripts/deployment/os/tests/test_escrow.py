"""Exercise private offline transfer with tiny synthetic approvals and no network."""
import contextlib
import errno
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import escrow
from os_common import sha256_file, write_json


class EscrowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "application"
        self.mirror = self.root / "offline"
        wheels = self.source / "wheelhouse"
        wheels.mkdir(parents=True)
        archive = self.source / escrow.NAME
        archive.write_bytes(b"approved")
        wheel = wheels / "fixture.whl"
        wheel.write_bytes(b"wheel")
        pins = [{"name": wheel.name, "sha256": sha256_file(wheel), "bytes": 5}]
        write_json(self.root / "wheels.json", pins)
        app = {"commit": "a" * 40, "requirements_sha256": "b" * 64,
               "archive_sha256": sha256_file(archive), "wheels_sha256": sha256_file(self.root / "wheels.json")}
        for module in ("build", "intake", "escrow"):
            self.enterContext(patch(module + ".release_input", return_value={"application": app}))
        for module in ("intake", "escrow"):
            self.enterContext(patch(module + ".OS_DIR", self.root, create=True))
        write_json(self.source / "wheelhouse-provenance.json", {
            "wheels": pins, "requirements_sha256": app["requirements_sha256"],
            "application_archive_sha256": app["archive_sha256"]})
        # The online acquisition record has no offline schema or approval.json.
        write_json(self.source / "provenance.json", {
            "source": "verified GitHub run", "approved": app, "portable_archive_sha256": app["archive_sha256"]})

    def test_read_only_check_and_clean_restore_including_legacy_copy(self):
        escrow.transfer(self.source, self.mirror)
        self.source.rename(self.root / "unavailable")
        self.assertEqual(stat.S_IMODE(self.mirror.stat().st_mode), 0o700)
        self.assertEqual((self.mirror / "wheels.json").read_bytes(), (self.root / "wheels.json").read_bytes())
        before = {p: p.stat().st_mtime_ns for p in self.mirror.rglob("*")}
        with contextlib.redirect_stdout(io.StringIO()), patch("escrow.transfer", side_effect=AssertionError):
            escrow.main(["--verify-only", str(self.mirror)])
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in self.mirror.rglob("*")})
        restored = escrow.transfer(self.mirror, self.root / "replay")
        self.assertEqual(restored.read_bytes(), b"approved")
        self.assertEqual((restored.parent / "wheelhouse/fixture.whl").read_bytes(), b"wheel")
        record = self.mirror / "provenance.json"
        write_json(record, dict(json.loads(record.read_text()), schema="zero-offline/v1"))
        (self.mirror / "wheels.json").unlink()
        escrow.transfer(self.mirror, self.root / "legacy-replay")

    def test_changed_or_missing_backup_material_is_not_published(self):
        escrow.transfer(self.source, self.mirror)
        for name in ("wheels.json", "approval.json", "provenance.json", "wheelhouse/fixture.whl"):
            with self.subTest(name=name):
                item = self.mirror / name
                old = item.read_bytes()
                for damaged in (b"{}", None):
                    if damaged is None:
                        item.unlink()
                    else:
                        item.write_bytes(damaged)
                    with self.assertRaises((ValueError, RuntimeError)):
                        escrow.transfer(self.mirror, self.root / "refused")
                    self.assertFalse((self.root / "refused").exists())
                item.write_bytes(old)

    def test_metadata_link_refused_even_when_bytes_match(self):
        link = self.root / "linked"
        link.symlink_to(self.root)
        with self.assertRaises(ValueError):
            escrow.transfer(self.source, link / "offline")
        self.assertFalse(self.mirror.exists())
        report = self.source / "wheelhouse-provenance.json"
        report.rename(self.root / "external")
        report.symlink_to(self.root / "external")
        with self.assertRaises(ValueError):
            escrow.transfer(self.source, self.mirror)

    def test_copy_and_sync_errors_leave_source_replayable(self):
        for operation in ("shutil.copyfile", "os.fsync"):
            with self.subTest(operation=operation):
                with patch(operation, side_effect=OSError(errno.ENOSPC, "full")):
                    with self.assertRaises(OSError):
                        escrow.transfer(self.source, self.mirror)
                self.assertFalse(self.mirror.exists())
        escrow.transfer(self.source, self.mirror)

    def test_failed_parent_sync_is_reported_after_publication(self):
        def fail_parent(fd):
            if self.root.stat().st_ino == os.fstat(fd).st_ino:
                raise OSError(errno.EIO, "sync failed")
        with patch("os.fsync", side_effect=fail_parent):
            with self.assertRaisesRegex(OSError, "durability"):
                escrow.transfer(self.source, self.mirror)
        escrow.check(self.mirror)
        with self.assertRaises(FileExistsError):
            escrow.transfer(self.source, self.mirror)
