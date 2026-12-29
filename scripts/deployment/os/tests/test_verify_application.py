from __future__ import annotations

import io
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from verify_application import extract_tar_safely


def archive_with(member: tarfile.TarInfo, data: bytes = b"x") -> bytes:
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as bundle:
        member.size = len(data)
        bundle.addfile(member, io.BytesIO(data))
    return output.getvalue()


class ArchiveSafetyTests(unittest.TestCase):
    def test_rejects_parent_traversal(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "bad.tar.gz"
            member = tarfile.TarInfo("szm-forge/../escape")
            archive.write_bytes(archive_with(member))
            with self.assertRaises(ValueError):
                extract_tar_safely(archive, Path(temporary) / "out")

    def test_rejects_symlinks(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "bad.tar.gz"
            member = tarfile.TarInfo("szm-forge/link")
            member.type = tarfile.SYMTYPE
            member.linkname = "/etc/passwd"
            archive.write_bytes(archive_with(member, b""))
            with self.assertRaises(ValueError):
                extract_tar_safely(archive, Path(temporary) / "out")

    def test_rejects_nonempty_extraction_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "ok.tar.gz"
            archive.write_bytes(archive_with(tarfile.TarInfo("szm-forge/file")))
            destination = Path(temporary) / "out"
            destination.mkdir()
            (destination / "old").write_text("do not mix payloads")
            with self.assertRaises(ValueError):
                extract_tar_safely(archive, destination)
            self.assertEqual((destination / "old").read_text(), "do not mix payloads")


if __name__ == "__main__":
    unittest.main()
