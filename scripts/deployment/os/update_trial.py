"""Exercise signed A/B decisions in a throwaway directory only. No bootloader or network."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from os_common import sha256_file, write_json


def openssl(*args):
    subprocess.run(["openssl", *args], check=True, capture_output=True)


def verify(directory, key, minimum):
    metadata = directory / "metadata.json"
    openssl("pkeyutl", "-verify", "-pubin", "-inkey", key, "-rawin",
            "-in", metadata, "-sigfile", directory / "metadata.sig")
    record = json.loads(metadata.read_bytes())
    if (record.get("schema") != "zero-disposable-update/v1" or record.get("arch") != "x86_64"
            or record.get("expires", 0) <= time.time() or type(record.get("version")) is not int
            or record["version"] < minimum or record.get("sha256") != sha256_file(directory / "payload")):
        raise ValueError("untrusted, stale or incompatible update")
    return record


def save_state(root, state):
    target = root / "state.json"
    write_json(target, state)
    with target.open("rb") as stream:
        os.fsync(stream.fileno())
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def trial(root, public, candidate, probe):
    """Only a successful health check advances the high-water mark."""
    state = json.loads((root / "state.json").read_bytes())
    previous = state["active"]
    if previous not in ("A", "B") or candidate not in ("A", "B") or (root / candidate).is_symlink():
        raise ValueError("invalid disposable trial slot")
    if state["pending"] is not None or candidate == previous:
        raise ValueError("recover the previous trial first")
    approved = verify(root / candidate, public, state["version"] + 1)
    save_state(root, {**state, "pending": candidate})
    if not probe(root / candidate):
        return rollback(root, public)
    if verify(root / candidate, public, approved["version"]) != approved:
        raise ValueError("candidate changed during health check")
    state.update(active=candidate, version=approved["version"], pending=None)
    save_state(root, state)
    return state


def rollback(root, public):
    state = json.loads((root / "state.json").read_bytes())
    previous = verify(root / state["active"], public, state["version"])
    if previous["version"] != state["version"]:
        raise ValueError("no verified fallback")
    state["pending"] = None
    save_state(root, state)
    return state


def demo():
    with tempfile.TemporaryDirectory(prefix="zero-update-trial-") as temporary:
        root = Path(temporary)
        secret, public = root / "ephemeral", root / "public"
        openssl("genpkey", "-algorithm", "ED25519", "-out", secret)
        openssl("pkey", "-in", secret, "-pubout", "-out", public)
        project = root / "projects" / "example.json"
        write_json(project, {"id": "disposable-project", "edits": [26, 40, 55]})
        original = project.read_bytes()

        def check_project():
            if project.read_bytes() != original:
                raise ValueError("project changed during update")

        def prepare(name, version, arch="x86_64"):

            slot = root / name
            slot.mkdir(exist_ok=True)
            (slot / "payload").write_bytes(f"disposable build {version}".encode())
            metadata = slot / "metadata.json"
            write_json(metadata, {"schema": "zero-disposable-update/v1", "version": version,
                                  "sha256": sha256_file(slot / "payload"), "arch": arch,
                                  "expires": int(time.time()) + 600})
            openssl("pkeyutl", "-sign", "-inkey", secret, "-rawin", "-in", metadata,
                    "-out", slot / "metadata.sig")
        prepare("A", 1)
        prepare("B", 2, "aarch64")
        save_state(root, {"version": 1, "pending": None, "active": "A"})
        try:
            trial(root, public, "B", lambda _: True)
        except ValueError:
            if json.loads((root / "state.json").read_bytes()) != {"active": "A", "pending": None, "version": 1}:
                raise ValueError("incompatible update altered selection")
        else:
            raise ValueError("accepted incompatible architecture")
        check_project()
        prepare("B", 2)
        failed = trial(root, public, "B", lambda path: False)

        check_project()

        def interrupt(_):
            raise InterruptedError("simulated startup interruption")

        try:
            trial(root, public, "B", interrupt)
        except InterruptedError:
            recovered = rollback(root, public)
        check_project()
        accepted = trial(root, public, "B", lambda p: (p / "payload").read_bytes() == b"disposable build 2")
        check_project()
        rejected = ["architecture"]
        for reason, change in (("downgrade", None), ("payload", "payload"), ("signature", "metadata.sig")):
            if change:
                (root / "A" / change).write_bytes(b"bad")
            try:
                if change:
                    verify(root / "A", public, 1)
                else:
                    trial(root, public, "A", lambda p: True)
            except (ValueError, subprocess.CalledProcessError):
                rejected.append(reason)
            check_project()
        return {"project_unchanged": True, "health_failure": failed["active"], "interruption": recovered["active"],
                "accepted": accepted["active"], "refused": rejected, "production": False}


if __name__ == "__main__":
    print(json.dumps(demo(), indent=2))
