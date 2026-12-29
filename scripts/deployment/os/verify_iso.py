#!/usr/bin/env python3
"""Verify ISO structure, boot records and corruption rejection."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from os_common import sha256_file, write_json


def xorriso(iso: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["xorriso", "-indev", str(iso), *args],
                          capture_output=True, text=True, check=False)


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
        if "El Torito" not in output and "boot" not in output.lower():
            raise ValueError("ISO has no detectable El Torito boot record")
        result["checks"].append({"name": "casper_and_el_torito", "passed": True})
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
