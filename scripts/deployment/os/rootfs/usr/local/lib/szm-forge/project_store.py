"""Keep byte-exact Forge exports in one explicitly selected Linux folder per project."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import sys

LIMIT = 20 * 1024**2  # Forge MAX_PROJECT_FILE_BYTES at a5ceb21b
SNAPSHOT = re.compile(r"([0-9]{12})-([a-f0-9]{64})\.szm-project\.json")


def _unique(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("Duplicate JSON field.")
    return value


def _finite(number):
    value = float(number)
    if not math.isfinite(value):
        raise ValueError("Non-finite project number.")
    return value


def _number(value):
    return type(value) in (int, float) and abs(value) <= sys.float_info.max


def _vector(value):
    return isinstance(value, dict) and all(_number(value.get(k)) for k in "xyz")


def _rows(doc, field):
    rows = doc.get(field, [])
    if not isinstance(rows, list):
        raise ValueError(f"Invalid {field} collection.")
    result = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"] or row["id"] in result:
            raise ValueError(f"Invalid or duplicate identity in {field}.")
        result[row["id"]] = row
    return result


def decode(raw):
    """Preflight the envelope and body graph. Only Forge can validate full semantics."""
    if len(raw) > LIMIT:
        raise ValueError("Forge project files are limited to 20 MiB.")
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_finite,
                         parse_float=_finite)
    except (RecursionError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Choose a complete UTF-8 Forge export.") from exc
    if not isinstance(doc, dict) or type(doc.get("version")) is not int or doc["version"] != 1:
        raise ValueError("Only Forge project schema v1 is supported.")
    if not _number(doc.get("savedAt")):
        raise ValueError("Invalid save timestamp.")
    bodies = _rows(doc, "bodyParts")
    if not bodies:
        raise ValueError("This prototype requires a project with body geometry.")
    for part in bodies.values():
        if (not isinstance(part.get("name"), str) or part.get("type") not in ("box", "plate", "cylinder", "custom")
                or part.get("lengthUnit", "mm") not in ("mm", "m")
                or not isinstance(part.get("materialId", ""), str)
                or not _vector(part.get("position")) or not _vector(part.get("size"))
                or not _number(part.get("bendAngle", 0)) or part.get("bendAxis", "x") not in ("x", "y", "z")):
            raise ValueError("Invalid body, dimensions, units or material ID.")
        if "droppedCustomGeometry" in part:
            raise ValueError("Incomplete custom geometry. Export again from Forge.")
        if "customGeometryJson" in part:
            geometry = part["customGeometryJson"]
            try:
                position = geometry["data"]["attributes"]["position"]
                coords = position["array"]
                if (position["itemSize"] != 3 or not isinstance(coords, list) or not coords
                        or len(coords) % 3 or not all(map(_number, coords))):
                    raise ValueError("Invalid mesh positions.")
                if "index" in geometry["data"]:
                    index = geometry["data"]["index"]
                    limit = {"Uint16Array": 65535, "Uint32Array": 4294967295}[index["type"]]
                    if (not isinstance(index["array"], list) or any(
                            type(i) is not int or i < 0 or i >= len(coords) // 3 or i > limit
                            for i in index["array"])):
                        raise ValueError("Invalid mesh index.")
            except (KeyError, TypeError) as exc:
                raise ValueError("Incomplete mesh data.") from exc
    for joint in _rows(doc, "bodyJoints").values():
        a, b = joint.get("partAId"), joint.get("partBId")
        if (not isinstance(a, str) or not isinstance(b, str) or a == b or a not in bodies or b not in bodies
                or not _number(joint.get("size")) or not isinstance(joint.get("type"), str)
                or not _vector(joint.get("position"))):
            raise ValueError("Invalid joint or missing body reference.")
    members = _rows(doc, "members")
    for key, member in members.items():
        ref = member.get("attachTo")
        if ref is not None and (not isinstance(ref, str) or ref == key or ref not in members):
            raise ValueError("Invalid member reference.")
    return doc


def _read_bytes(path, dir_fd):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Choose a regular project file.")
        raw = stream.read(LIMIT + 1)
    return raw


def read_project(path, *, dir_fd=None):
    raw = _read_bytes(path, dir_fd)
    match = SNAPSHOT.fullmatch(Path(path).name)
    if match and hashlib.sha256(raw).hexdigest() != match[2]:
        raise ValueError("Snapshot checksum mismatch. Choose an earlier revision.")
    decode(raw)
    return raw


@contextmanager
def _folder(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield fd
    finally:
        os.close(fd)


def _names(fd):
    return sorted((name for name in os.listdir(fd) if SNAPSHOT.fullmatch(name)), reverse=True)


def snapshots(directory):
    with _folder(directory) as fd:
        return [directory / name for name in _names(fd)]


def usage(directory):
    """Count only regular revisions, including damaged ones. Bytes are logical size."""
    with _folder(directory) as fd:
        entries = (os.stat(name, dir_fd=fd, follow_symlinks=False) for name in _names(fd))
        sizes = [entry.st_size for entry in entries if stat.S_ISREG(entry.st_mode)]
        return len(sizes), sum(sizes)


def _verified(fd, name):
    match = SNAPSHOT.fullmatch(name)
    if not match:
        raise ValueError("Select a revision in this folder.")
    return read_project(name, dir_fd=fd)


def recover(directory, name=None):
    """An explicit choice must never silently substitute another revision."""
    with _folder(directory) as fd:
        if name is not None:
            return directory / name, _verified(fd, name)
        for candidate in _names(fd):
            try:
                return directory / candidate, _verified(fd, candidate)
            except (ValueError, OSError, OverflowError):
                continue
    raise ValueError("No complete compatible snapshot in the selected workspace.")


def save(directory: Path, raw: bytes):
    decode(raw)
    with _folder(directory) as fd:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        versions = _names(fd)
        if os.fstatvfs(fd).f_flag & os.ST_RDONLY or not os.access(".", os.W_OK, dir_fd=fd):
            raise PermissionError("Selected storage is read-only.")
        if shutil.disk_usage(fd).free < len(raw) + 1024**2:
            raise OSError("Insufficient space. Free space or select another workspace.")
        number = int(versions[0][:12]) + 1 if versions else 1
        if number >= 10**12:
            raise ValueError("No revision numbers left. Select a new folder.")
        target = f"{number:012}-{hashlib.sha256(raw).hexdigest()}.szm-project.json"
        temporary = ".saving-" + secrets.token_hex(16)
        stage = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd)
        try:
            with os.fdopen(stage, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            # link publishes a complete file without replacing a racing writer.
            os.link(temporary, target, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
        except BaseException:
            os.unlink(temporary, dir_fd=fd)
            raise
        try:
            os.unlink(temporary, dir_fd=fd)
            os.fsync(fd)
            # Exact equality to the validated input also binds its precomputed
            # digest. Avoid constructing another full CAD object graph here.
            if _read_bytes(target, fd) != raw or not os.path.samestat(os.stat(directory), os.fstat(fd)):
                raise ValueError("Workspace changed during save.")
        except (OSError, ValueError, OverflowError) as exc:
            raise OSError("Revision published but durability or readback uncertain. Check history before retrying.") from exc
        return directory / target


def backup(directory, name, destination):
    """An independent file, re-read through the public recovery path on the destination."""
    if directory.samefile(destination):
        raise ValueError("Choose a separate backup folder.")
    _, raw = recover(directory, name)
    target = save(destination, raw)
    if recover(destination, target.name)[1] != raw:
        raise ValueError("Backup verification failed. Keep the original.")
    return target
