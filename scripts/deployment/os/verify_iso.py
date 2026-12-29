#!/usr/bin/env python3
"""Verify ISO structure, boot records and corruption rejection."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid

from os_common import sha256_file, write_json


def xorriso(iso: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["xorriso", "-indev", str(iso), *args],
                          capture_output=True, text=True, check=False)


def validate_firmware_entries(output):
    platforms = set(re.findall(r"El Torito boot img\s*:\s*\d+\s+(BIOS|UEFI)\s+y\s+", output))
    if platforms != {"BIOS", "UEFI"}:
        raise ValueError("missing bootable BIOS or UEFI El Torito entry")


def validate_casper_uuid_binding(config: str, disk_uuid: str) -> str:
    """Validate the medium identity shared by GRUB and the ISO's .disk."""
    if not disk_uuid or disk_uuid != disk_uuid.strip() or "\n" in disk_uuid or "\r" in disk_uuid:
        raise ValueError(".disk/casper-uuid-generic must contain one UUID line")
    try:
        parsed = uuid.UUID(disk_uuid)
    except ValueError as error:
        raise ValueError(f"invalid .disk/casper-uuid-generic value: {disk_uuid!r}") from error
    if disk_uuid != str(parsed):
        raise ValueError(".disk/casper-uuid-generic must use canonical lowercase UUID form")

    linux_lines = [line.strip() for line in config.splitlines()
                   if line.strip().startswith(("linux ", "linuxefi "))]
    if not linux_lines:
        raise ValueError("GRUB configuration has no kernel entries")
    for line in linux_lines:
        fields = line.split()
        if [field for field in fields if field.startswith("boot=")] != ["boot=casper"]:
            raise ValueError("every GRUB kernel entry must select boot=casper exactly once")
        if "ignore_uuid" in fields:
            raise ValueError("ignore_uuid is forbidden; the live medium must be bound by UUID")
        values = [field[5:] for field in fields if field.startswith("uuid=")]
        if len(values) != 1 or values[0] != disk_uuid:
            raise ValueError("every GRUB kernel entry must have the .disk casper UUID exactly once")
    return disk_uuid


def extract_iso_file(iso: Path, source: str, destination: Path) -> None:
    result = subprocess.run(
        ["xorriso", "-osirrox", "on", "-indev", str(iso), "-extract", source, str(destination)],
        capture_output=True, text=True, check=False,
    )
    if result.returncode or not destination.is_file():
        detail = (result.stderr or result.stdout)[-1000:]
        raise ValueError(f"could not extract {source} for UUID verification: {detail}")


def verify_casper_uuid_binding(iso: Path) -> str:
    with tempfile.TemporaryDirectory(prefix="szm-casper-uuid-") as temporary:
        root = Path(temporary)
        config = root / "grub.cfg"
        disk_uuid = root / "casper-uuid"
        extract_iso_file(iso, "/boot/grub/grub.cfg", config)
        extract_iso_file(iso, "/.disk/casper-uuid-generic", disk_uuid)
        disk_text = disk_uuid.read_text(encoding="utf-8")
        if disk_text != disk_text.strip() + "\n" or "\n" in disk_text.strip():
            raise ValueError(".disk/casper-uuid-generic must contain exactly one newline-terminated UUID")
        return validate_casper_uuid_binding(
            config.read_text(encoding="utf-8"), disk_text.strip())


def verify(iso: Path, expected_sha256: str | None = None) -> dict:
    result: dict[str, object] = {"iso": str(iso), "status": "failed", "checks": []}
    try:
        if not iso.is_file() or iso.stat().st_size == 0:
            raise ValueError("ISO is missing or empty")
        actual = sha256_file(iso)
        result["sha256"] = actual
        result["bytes"] = iso.stat().st_size
        if expected_sha256 and actual != expected_sha256.lower():
            raise ValueError(f"SHA-256 mismatch: expected {expected_sha256}, got {actual}")
        result["checks"].append({"name": "sha256", "passed": True})
        boot = xorriso(iso, "-report_el_torito", "plain")
        listing = xorriso(iso, "-ls", "/casper")
        output = boot.stdout + boot.stderr + listing.stdout + listing.stderr
        if boot.returncode or listing.returncode:
            raise ValueError(f"xorriso could not inspect ISO: {output[-2000:]}")
        for token in ("filesystem.squashfs", "vmlinuz", "initrd"):
            if token not in output:
                raise ValueError(f"ISO is missing casper/{token}")
        validate_firmware_entries(boot.stdout + boot.stderr)
        result["checks"].append({"name": "casper_and_el_torito", "passed": True})
        casper_uuid = verify_casper_uuid_binding(iso)
        result["checks"].append({"name": "casper_uuid_binding", "passed": True})
        result["casper_uuid"] = casper_uuid
        result["boot_report"] = boot.stdout + boot.stderr
        result["status"] = "passed"
        return result
    except Exception as error:
        result["error"] = str(error)
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["verify", "corrupt-control"])
    parser.add_argument("--iso", type=Path, required=True)
    parser.add_argument("--expected-sha256")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "verify":
        expected = args.expected_sha256
        if not expected:
            sidecar = Path(str(args.iso) + ".sha256")
            if sidecar.is_file():
                expected = sidecar.read_text(encoding="utf-8").split()[0]
        result = verify(args.iso, expected)
        write_json(args.report, result)
        print(json.dumps(result, indent=2))
        return 0 if result["status"] == "passed" else 1
    if not args.expected_sha256:
        parser.error("corrupt-control requires --expected-sha256")
    with tempfile.TemporaryDirectory(prefix="szm-iso-corrupt-") as temporary:
        damaged = Path(temporary) / args.iso.name
        shutil.copy2(args.iso, damaged)
        with damaged.open("r+b") as stream:
            stream.seek(-1, 2)
            last = stream.read(1)
            stream.seek(-1, 2)
            stream.write(bytes([last[0] ^ 1]))
        result = verify(damaged, args.expected_sha256)
        control = {"status": "passed" if result["status"] == "failed" else "failed",
                   "description": "A one-byte changed ISO must be rejected", "damaged_result": result}
        write_json(args.report, control)
        print(json.dumps(control, indent=2))
        return 0 if control["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
