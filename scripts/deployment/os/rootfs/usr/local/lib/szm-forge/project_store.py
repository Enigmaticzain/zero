"""One explicitly selected directory per Forge project. Immutable, durable v1 saves."""
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile

LIMIT = 32 * 1024**2
SNAPSHOT = re.compile(r"(\d{12})-([a-f0-9]{64})\.szm-project\.json")


def decode(raw):
    if len(raw) > LIMIT:
        raise ValueError("Project exceeds the 32 MiB prototype limit.")
    doc = json.loads(raw)
    if not isinstance(doc, dict) or type(doc.get("version")) is not int or doc["version"] != 1:
        raise ValueError("Only Forge project schema v1 is supported.")
    if not isinstance(doc.get("bodyParts"), list) or not doc["bodyParts"]:
        raise ValueError("This prototype requires a project with body geometry.")
    ids = set()
    for part in doc["bodyParts"]:
        if not isinstance(part, dict) or not isinstance(part.get("id"), str) or not part["id"] or part["id"] in ids:
            raise ValueError("Invalid or duplicate body identity.")
        ids.add(part["id"])
        for field in ("position", "size"):
            vector = part.get(field)
            if not isinstance(vector, dict) or any(
                    type(vector.get(k)) not in (float, int) or not math.isfinite(vector[k])
                    for k in ("x", "y", "z")):
                raise ValueError("Missing or invalid body dimensions.")
    return doc


def read_project(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Choose a regular project file.")
        raw = stream.read(LIMIT + 1)
    decode(raw)
    return raw


def snapshots(directory):
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Select an existing workspace directory.")
    return sorted((p for p in directory.iterdir() if SNAPSHOT.fullmatch(p.name)), reverse=True)


def recover(directory):
    for path in snapshots(directory):
        try:
            raw = read_project(path)
            if hashlib.sha256(raw).hexdigest() == SNAPSHOT.fullmatch(path.name)[2]:
                return path, raw
        except (ValueError, OSError, RecursionError, OverflowError):
            continue
    raise ValueError("No complete compatible snapshot in the selected workspace.")


def save(directory: Path, raw: bytes):
    decode(raw)
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        versions = snapshots(directory)
        if os.statvfs(directory).f_flag & os.ST_RDONLY or not os.access(directory, os.W_OK):
            raise PermissionError("Selected storage is read-only.")
        if shutil.disk_usage(directory).free < len(raw) + 1024**2:
            raise OSError("Insufficient space. Free space or select another workspace.")
        number = int(versions[0].name[:12]) + 1 if versions else 1
        digest = hashlib.sha256(raw).hexdigest()
        target = directory / f"{number:012}-{digest}.szm-project.json"
        with tempfile.NamedTemporaryFile(dir=directory, prefix=".saving-", delete=False) as stream:
            temporary = Path(stream.name)
            try:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
                os.replace(temporary, target)
                os.fsync(fd)
            finally:
                temporary.unlink(missing_ok=True)
        return target
    finally:
        os.close(fd)
