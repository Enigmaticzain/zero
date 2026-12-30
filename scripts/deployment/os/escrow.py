#!/usr/bin/env python3
"""Copy or check the approved portable package and wheel closure on private offline storage."""
import argparse
import os
from pathlib import Path
import shutil
import tempfile

from build import wheelhouse_for_archive
import intake
from os_common import OS_DIR, load_json, release_input, write_json

NAME = "szm-forge-linux-x86_64.tar.gz"
SCHEMA = "zero-offline/v2"


def require_record(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024 * 1024:
        raise ValueError(f"missing, linked or oversized {path.name}")


def check(directory, *, stored=False):
    release = release_input()
    app = release["application"]
    archive = directory / NAME
    if directory.is_symlink() or archive.is_symlink() or not archive.is_file():
        raise ValueError("missing regular Forge archive or linked source")
    if (directory / "wheelhouse").is_symlink():
        raise ValueError("wheel directory cannot be a link")
    require_record(directory / "wheelhouse-provenance.json")
    intake.approved_archive(archive, app["commit"])
    wheelhouse_for_archive(archive)  # Includes an exact comparison to the checkout's wheel pins.

    # Acquisition directories can predate offline storage and use build.py's own record.
    provenance = directory / "provenance.json"
    approval = directory / "approval.json"
    lock = directory / "wheels.json"
    offline = stored or any(p.exists() or p.is_symlink() for p in (approval, lock))
    if not offline and not provenance.exists() and not provenance.is_symlink():
        return app
    require_record(provenance)
    record = load_json(provenance)
    if record.get("approved") != app or record.get("portable_archive_sha256") != app["archive_sha256"]:
        raise ValueError("application provenance differs from checkout")
    if not offline and "schema" not in record:
        return app
    require_record(approval)
    if record.get("schema") not in ("zero-offline/v1", SCHEMA) or load_json(approval) != release:
        raise ValueError("offline approval differs from checkout")
    # v1 relied solely on the checkout lock. v2 retains the exact file as well.
    if record["schema"] == SCHEMA or lock.exists() or lock.is_symlink():
        require_record(lock)
        if lock.read_bytes() != (OS_DIR / "wheels.json").read_bytes():
            raise ValueError("offline wheel lock differs from checkout")
    return app


def sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def transfer(source, destination):
    """Replay is verified against this checkout, never against a key from the cache."""
    app = check(source)
    if destination.parent.is_symlink():
        raise ValueError("select a real destination parent directory")
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("select a new destination")
    with tempfile.TemporaryDirectory(dir=destination.parent) as stage:
        directory = Path(stage) / "verified"
        directory.mkdir(mode=0o700)
        shutil.copyfile(source / NAME, directory / NAME, follow_symlinks=False)
        cabinet = directory / "wheelhouse"
        cabinet.mkdir(mode=0o700)
        pins = intake.locked_wheels()
        for pin in pins:
            wheel = pin["name"]
            shutil.copyfile(source / "wheelhouse" / wheel, cabinet / wheel, follow_symlinks=False)
        shutil.copyfile(OS_DIR / "wheels.json", directory / "wheels.json")
        write_json(directory / "wheelhouse-provenance.json", {
            "schema": "szm-forge-os-wheelhouse/v1", "requirements_sha256": app["requirements_sha256"],
            "application_archive_sha256": app["archive_sha256"], "wheels": pins,
            "target": "CPython 3.12, Linux x86_64"})
        write_json(directory / "approval.json", release_input())
        write_json(directory / "provenance.json", {
            "schema": SCHEMA, "source": "exact approved portable package and wheel lock",
            "approved": app, "portable_archive_sha256": app["archive_sha256"]})
        check(directory, stored=True)
        for folder in (cabinet, directory):
            for item in folder.iterdir():
                if item != cabinet:
                    sync(item)
            sync(folder)
        if destination.exists() or destination.is_symlink():
            raise FileExistsError("select a new destination")
        directory.rename(destination)
    try:
        sync(destination.parent)
    except OSError as error:
        raise OSError("copy visible but durability uncertain; verify before reuse") from error
    return destination / NAME


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="verified application directory")
    parser.add_argument("destination", type=Path, nargs="?", help="new directory on operator-selected storage")
    parser.add_argument("--verify-only", action="store_true", help="check an offline copy without writing")
    args = parser.parse_args(argv)
    if args.verify_only:
        if args.destination is not None:
            parser.error("--verify-only takes no destination")
        app = check(args.source, stored=True)
        print(f"Verified offline Forge {app['commit']} and its locked wheels against this checkout.")
    elif args.destination is None:
        parser.error("select a new destination or use --verify-only")
    else:
        print(transfer(args.source, args.destination))


if __name__ == "__main__":
    main()
