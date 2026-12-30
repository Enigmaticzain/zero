"""Read back the candidate SquashFS on the host before accepting runtime evidence."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from os_common import OS_DIR, REPO_ROOT, release_input, sha256_file
from intake import approved_archive
from inventory_report import CAD_SITE, check_packed
from verify_application import extract_tar_safely
from verify_iso import extract_iso_file

sys.path.insert(0, str(OS_DIR / "rootfs/usr/local/lib/szm-forge"))
from identity import inventory


def verify_installed(iso, archive):
    app = release_input()["application"]
    approved_archive(archive, app["commit"])
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True).strip()
    with tempfile.TemporaryDirectory(dir=iso.parent) as temp:
        work = Path(temp)
        squash = work / "filesystem.squashfs"
        extract_iso_file(iso, "/casper/filesystem.squashfs", squash)
        fs = work / "readback"
        subprocess.run(["unsquashfs", "-no-xattrs", "-no-progress", "-d", str(fs), str(squash),
                        "opt/szm-forge/current", "etc/szm-forge/os-release.json",
                        "usr/local/lib/szm-forge", "usr/local/bin/szm-forge-*",
                        "var/lib/dpkg/status", f"{CAD_SITE}/*.dist-info/METADATA"], check=True)
        packed = check_packed(fs, iso.parent, revision)
        record = json.loads((fs / "etc/szm-forge/os-release.json").read_text())
        expected = inventory(extract_tar_safely(archive, work / "approved"))
        if (record["approved_application"] != app or record["os_source_commit"] != revision
                or record["application_source_commit"] != app["commit"]
                or record["inventory"] != expected or inventory(fs / "opt/szm-forge/current") != expected):
            raise ValueError("installed application differs from approved archive or OS revision")
        for source in (OS_DIR / "rootfs/usr/local").rglob("*"):
            if source.is_file() and "__pycache__" not in source.parts and (
                    source.suffix == ".py" or source.name.startswith("szm-forge-")):
                if sha256_file(source) != sha256_file(fs / source.relative_to(OS_DIR / "rootfs")):
                    raise ValueError("installed supervisor mismatch")
        return {"packed_inventory": packed, "os_source_commit": revision, "approved_application": app, "payload_files": len(expected),
                "squashfs_sha256": sha256_file(squash), "native_sha256": expected["SZM_Forge"]}
