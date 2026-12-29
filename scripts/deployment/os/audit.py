#!/usr/bin/env python3
"""Replay evidence checks against an independently selected ISO digest and OS revision."""
import argparse
from pathlib import Path

from os_common import SHA40, SHA256, load_json, release_input, sha256_file
from qualify import PROFILES, check_profile
from vm_acceptance import check_cad, matches_identity


def validate_boot(name, vm, app, revision, digest):
    check_profile(name, vm, digest)
    cmd = vm["qemu_command"]
    if vm["installed"]["approved_application"] != app or vm["installed"]["os_source_commit"] != revision:
        raise ValueError("wrong installed application or OS")
    if not SHA256.fullmatch(vm["firmware"]["sha256"]) or "-drive" not in cmd:
        raise ValueError("missing firmware or optical media")
    if not any("media=cdrom,readonly=on" in item for item in cmd):
        raise ValueError("missing read-only ISO")
    if name in ("bios", "uefi", "recovery"):
        if "-kernel" in cmd or "-append" in cmd or "-netdev" in cmd or cmd[cmd.index("-nic")+1] != "none":
            raise ValueError("invalid offline firmware boot")
        if name == "uefi" and not any("if=pflash,format=raw,unit=0,readonly=on" in field for field in cmd):
            raise ValueError("no OVMF flash")
        if name != "uefi" and "-bios" not in cmd:
            raise ValueError("missing explicit BIOS")
    else:
        if not matches_identity(vm["host_http_identity"], app) or not any(
                "restrict=on,hostfwd=tcp:127.0.0.1:" in value for value in cmd):
            raise ValueError("bad live HTTP evidence")
    if not (vm["test_disk_unchanged"] is True and vm["test_disk_sha256_before"] == vm["test_disk_sha256_after"]
            and SHA256.fullmatch(vm["test_disk_sha256_after"])):
        raise ValueError("unrelated data disk modified")
    required = ["hardware_detected", "cad_starting", "cad_ready", "forge_starting",
                "forge_identity_verified", "forge_ready"]
    events = [e for e in vm["events"] if e["event"] in required]
    if [e["event"] for e in events] != required:
        raise ValueError("duplicate, missing or unordered events")
    hardware, _, cad, _, identity, ready = events
    if not (matches_identity(identity, app) and ready["cad_ready"] is True
            and hardware["os_commit"] == revision and hardware["firmware"] == vm["firmware"]["type"]
            and hardware["architecture"] == app["architecture"] and hardware["uid"] > 0):
        raise ValueError("guest identity or startup mismatch")
    check_cad(cad["health"], app)
    if name == "ui":
        if not any(e["event"] == "fixture_exit" and e["code"] == -9 for e in vm["events"]):
            raise ValueError("no application interruption")
    if name == "reopen" and not any(e["event"] == "snapshot_reopened" for e in vm["events"]):
        raise ValueError("no guest reopen")


def audit(root, revision, digest):
    if not SHA40.fullmatch(revision) or not SHA256.fullmatch(digest):
        raise ValueError("full SHA-1 revision and SHA-256 ISO digest required")
    run = load_json(root / "qualification.json")
    image = run["image"]
    app = release_input()["application"]
    if not (run["schema"] == "zero-qualification/v1" and run["status"] == "passed"
            and not run["errors"] and set(run["profiles"]) == set(PROFILES)
            and image["os_source_commit"] == revision and image["iso_sha256"] == digest
            and image["approved_application"] == app and run["release"] == release_input()
            and run["publication"] is False):
        raise ValueError("incomplete or unrelated qualification")
    for key, filename in (("inventory_sha256", "dependencies.json"), ("sbom_sha256", "sbom.cdx.json")):
        if sha256_file(root / filename) != run[key]:
            raise ValueError(f"{filename} changed")
    for name, profile in run["profiles"].items():
        proof = root / f"vm-{name}/vm-run.json"
        if sha256_file(proof) != profile["report_sha256"]:
            raise ValueError(f"{name} report changed")
        vm = load_json(proof)
        validate_boot(name, vm, app, revision, digest)
        if vm.get("workspace") != profile["workspace"]:
            raise ValueError("inconsistent project results")
    if run["profiles"]["ui"]["workspace"]["parts"] != run["profiles"]["reopen"]["workspace"]["parts"]:
        raise ValueError("persisted geometry or identity changed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--iso-sha256", required=True)
    args = parser.parse_args()
    audit(args.evidence, args.revision, args.iso_sha256)
    print("Evidence is internally consistent with the selected build. Independent boot replay remains separate.")
