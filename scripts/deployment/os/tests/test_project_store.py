"""All writes target disposable directories, including deliberate damage and crashes."""
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

LIB = Path(__file__).resolve().parents[1] / "rootfs/usr/local/lib/szm-forge"
sys.path.insert(0, str(LIB))
import project_store as store


def box(x=1):
    return {"version": 1, "savedAt": 42, "bodyParts": [
        dict(id="cube", name="Cube", type="box", lengthUnit="mm", materialId="m1",
             position=dict(x=x, y=0, z=0), size=dict(x=10, y=10, z=10))],
        "extension": {"untouched": ["future", 12.34]}}


def raw(x=1):
    return json.dumps(box(x), indent=3).encode()


class RevisionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.first = store.save(self.folder, raw())

    def intact(self):
        self.assertEqual(store.recover(self.folder), (self.first, raw()))

    def test_unsupported_and_incomplete_records_cannot_displace_last_save(self):
        part = box()["bodyParts"][0]
        for bad in (dict(version=2), dict(savedAt=None), dict(bodyParts=[part, part]),
                    dict(bodyParts=[dict(part, lengthUnit="in")]),
                    dict(bodyParts=[dict(part, droppedCustomGeometry=True)]),
                    dict(bodyParts=[dict(part, customGeometryJson={})]),
                    dict(members=[dict(id="a", attachTo="missing")]),
                    dict(bodyJoints=[dict(id="j", type="bolt", partAId="cube", partBId="missing",
                                         position=part["position"], size=1)])):
            with self.subTest(fields=bad), self.assertRaises(ValueError):
                store.save(self.folder, json.dumps(box() | bad).encode())
            self.intact()

    def test_digest_valid_but_invalid_history(self):
        bad = raw(2).replace(b'"mm"', b'"bad"')
        path = self.folder / f"000000000002-{hashlib.sha256(bad).hexdigest()}.szm-project.json"
        path.write_bytes(bad)
        self.intact()
        with self.assertRaises(ValueError):
            store.recover(self.folder, path.name)

    def test_explicit_revision_and_independent_backup(self):
        other = self.folder / "backup"
        other.mkdir()
        second = store.save(self.folder, raw(2))
        self.assertEqual(store.recover(self.folder, self.first.name), (self.first, raw()))
        self.assertEqual(store.recover(self.folder), (second, raw(2)))
        self.assertEqual(store.usage(self.folder), (2, len(raw()) + len(raw(2))))
        self.assertEqual(second.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(ValueError):
            store.backup(self.folder, second.name, self.folder)
        copy = store.backup(self.folder, second.name, other)
        self.assertFalse(copy.samefile(second))
        self.assertEqual(store.recover(other), (copy, raw(2)))
        second.write_bytes(raw(3))
        with self.assertRaisesRegex(ValueError, "checksum"):
            store.read_project(second)
        with self.assertRaises(ValueError):
            store.backup(self.folder, second.name, other)
        self.assertEqual(store.recover(other), (copy, raw(2)))
        self.intact()

    def test_busy_and_disk_full_and_sync_error(self):
        fd = os.open(self.folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                store.save(self.folder, raw(2))
        finally:
            os.close(fd)
        for error in (errno.ENOSPC, errno.EROFS, errno.EIO):
            with patch("project_store.os.fsync", side_effect=OSError(error, "fixture")), self.assertRaises(OSError):
                store.save(self.folder, raw(2))
            self.intact()
        with patch("project_store.os.fsync", side_effect=[None, OSError(errno.EIO, "directory")]), \
                self.assertRaisesRegex(OSError, "durability"):
            store.save(self.folder, raw(2))
        self.assertEqual(self.first.read_bytes(), raw())

    def test_crash_before_publication_in_new_interpreter(self):
        code = """import os, sys, project_store as store
from pathlib import Path
store.os.fsync = lambda fd: os._exit(71)
store.save(Path(sys.argv[1]), sys.stdin.buffer.read())
"""
        child = subprocess.run([sys.executable, "-B", "-c", code, str(self.folder)], input=raw(2), cwd=LIB)
        self.assertEqual(child.returncode, 71)
        self.assertEqual(len(list(self.folder.glob(".saving-*"))), 1)
        self.intact()
        self.assertTrue(store.save(self.folder, raw(3)).name.startswith("000000000002-"))

    def test_revision_space_exhausted(self):
        self.first = self.first.rename(self.folder / ("999999999999" + self.first.name[12:]))
        with self.assertRaises(ValueError):
            store.save(self.folder, raw(2))
        self.intact()

    def test_different_published_bytes_never_report_success(self):
        with patch("project_store._read_bytes", return_value=raw(7)), self.assertRaisesRegex(OSError, "readback"):
            store.save(self.folder, raw(2))
        self.assertEqual(store.recover(self.folder, self.first.name), (self.first, raw()))
