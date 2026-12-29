#!/usr/bin/env python3
"""Copy a verified portable package and wheel closure to or from private offline storage."""
import argparse
from pathlib import Path
import shutil
import tempfile

from build import wheelhouse_for_archive
from intake import approved_archive, verify_wheels
from os_common import release_input, sha256_file, write_json

NAME = "szm-forge-linux-x86_64.tar.gz"


def check(directory):
    app = release_input()["application"]
    archive = directory / NAME
    if archive.is_symlink() or not archive.is_file():
        raise ValueError("missing regular Forge archive")
    approved_archive(archive, app["commit"])
    cabinet = wheelhouse_for_archive(archive)
    if cabinet.is_symlink():
        raise ValueError("wheel directory cannot be a link")
    return app


def transfer(source, destination):
    """Replay is verified against this checkout, never against a key from the cache."""
    app = check(source)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("select a new destination")
    with tempfile.TemporaryDirectory(dir=destination.parent) as stage:
        directory = Path(stage) / "verified"
        directory.mkdir(mode=0o700)
        shutil.copyfile(source / NAME, directory / NAME)
        shutil.copytree(source / "wheelhouse", directory / "wheelhouse", symlinks=True)
        pins = verify_wheels(directory / "wheelhouse")
        write_json(directory / "wheelhouse-provenance.json", {
            "schema": "szm-forge-os-wheelhouse/v1", "requirements_sha256": app["requirements_sha256"],
            "application_archive_sha256": sha256_file(directory / NAME), "wheels": pins,
            "target": "CPython 3.12, Linux x86_64"})
        write_json(directory / "approval.json", release_input())
        write_json(directory / "provenance.json", {
            "schema": "zero-offline/v1", "source": "exact approved portable package and wheel lock",
            "approved": app, "portable_archive_sha256": app["archive_sha256"]})
        check(directory)
        directory.rename(destination)
    return destination / NAME


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="verified application directory")
    parser.add_argument("destination", type=Path, help="new directory on storage selected by the operator")
    args = parser.parse_args()
    print(transfer(args.source, args.destination))
