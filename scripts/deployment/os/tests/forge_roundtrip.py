"""Offline host regression using the approved Forge source, independent of VM tests.

From the repository root with Node 24 and a checkout containing the UI Git blobs:
    (cd 'new ui' && npm ci --ignore-scripts --no-audit --no-fund)
    python3 -B scripts/deployment/os/tests/forge_roundtrip.py

Only locked three@0.185.1 is needed. To reuse a standalone install instead,
set ZERO_THREE to its node_modules/three directory. No downloads during the test.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

OS = Path(__file__).resolve().parents[1]
ROOT = OS.parents[2]
sys.path.insert(0, str(OS / "rootfs/usr/local/lib/szm-forge"))
from project_store import recover, save

# Enigmaticzain/szm_forge commit -> new ui tree (same Git object in ZERO).
FORGE = "a5ceb21bc8f129fc6babf76ae26fc02c1d1bbd31"
UI = "53b6e20d58728afb9d09a3f799b87c6d1058b89a"
THREE = {
    "package.json": "1d5c438acdc1fe5a52fb8ede2e417afd91fec91d22275c40f7b739591b24e4df",
    "build/three.module.js": "bbf5ed13fe4373f5bd38b14ea8e62e9f157327da5638edc6d3863e08b167c9c7",
    "build/three.core.js": "3718df126d69c125362a03340913204470d8c50238605150e57f808840fb7759",
}


def stage_codec(folder):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, env={**os.environ, "GIT_NO_LAZY_FETCH": "1"})

    commit = json.loads((OS / "release.json").read_bytes())["application"]["commit"]
    if commit != FORGE or git("rev-parse", "HEAD:new ui").decode().strip() != UI:
        raise ValueError("Recheck the approved Forge UI tree before replaying this oracle.")
    for name in ("offline/projectPersistence", "offline/partContract", "offline/familyOccurrence",
                 "components/mechanical/gearboxOperatingPoint", "components/mechanical/gearTrainModel"):
        target = folder / (name + ".ts")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(git("cat-file", "blob", f"{UI}:src/{name}.ts"))
    three = Path(os.environ.get("ZERO_THREE", ROOT / "new ui/node_modules/three"))
    for file, expected in THREE.items():
        raw = (three / file).read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError(f"Unexpected three@0.185.1 file {file}")
        target = folder / "node_modules/three" / file
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
    (folder / "package.json").write_text('{"type":"module"}')
    (folder / "check.mjs").write_bytes(Path(__file__).with_suffix(".mjs").read_bytes())


class ForgeRoundTrip(unittest.TestCase):
    def test_assembly(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            stage_codec(root)
            store = root / "snapshots"
            store.mkdir()

            def forge(action, raw=b""):
                # Every open starts a new Node process with an empty Web Storage profile.
                result = subprocess.run(
                    ["node", "--experimental-webstorage", "--experimental-strip-types",
                     f"--localstorage-file={root}/{action}.sqlite", "check.mjs", action],
                    cwd=root, input=raw, capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr.decode())
                return result.stdout

            raw = b""
            revisions = []
            for action in ("create", "move", "resize"):
                exported = forge(action, raw)
                path = save(store, exported)
                revisions.append((path, exported))
                self.assertEqual(recover(store), revisions[-1])
                raw = path.read_bytes()
                self.assertEqual(raw, exported)
            forge("reopen", raw)

            # Simulate valid JSON damaged in storage. Only the digest distinguishes it.
            revisions[-1][0].write_bytes(revisions[0][1])
            self.assertEqual(recover(store), revisions[1])
            forge("fallback", recover(store)[1])

            controls = json.loads(forge("reject", raw))
            self.assertEqual(len(controls), 7)
            for name, project in controls.items():
                with self.subTest(name=name):
                    destination = root / name
                    destination.mkdir()
                    previous = save(destination, raw)
                    with self.assertRaises(ValueError):
                        save(destination, json.dumps(project).encode())
                    self.assertEqual(recover(destination), (previous, raw))


if __name__ == "__main__":
    unittest.main(verbosity=2)
