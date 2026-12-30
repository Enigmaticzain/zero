"""Offline ZERO project intake, using only temporary files."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/deployment/os/rootfs/usr/local/lib/szm-forge"))
import project_store as store


class SnapshotBoundary(unittest.TestCase):
    def test_confined_selection_and_unsafe_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            vector = dict(x=1, y=2, z=3)
            raw = json.dumps(dict(version=1, savedAt=1, bodyParts=[
                dict(name="Block", type="box", id="a", size=vector, position=vector)])).encode()
            first = store.save(base, raw)
            link = base / f"000000000002-{hashlib.sha256(raw).hexdigest()}.szm-project.json"
            link.symlink_to(first)
            fifo = base / "fifo"
            os.mkfifo(fifo)
            for path in (link, fifo):
                with self.assertRaises((OSError, ValueError)):
                    store.read_project(path)
            self.assertEqual(store.recover(base), (first, raw))
            for name in ("../" + first.name, str(first), ".saving-leftover"):
                with self.assertRaises(ValueError):
                    store.recover(base, name)
            for data in (b'{"version":2,' + raw[1:], raw[:-1] + b',"x":NaN}',
                         raw[:-1] + b',"x":1e999}', raw.decode().encode("utf-16"),
                         raw.ljust(20 * 1024**2 + 1)):
                with self.assertRaises(ValueError):
                    store.save(base, data)
            self.assertEqual(store.recover(base), (first, raw))
