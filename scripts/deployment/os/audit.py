#!/usr/bin/env python3
"""Replay evidence checks against an independently selected ISO digest and OS revision."""
import argparse
import base64
import hashlib
import math
from pathlib import Path

from os_common import SHA40, SHA256, load_json, release_input, sha256_file
from qualify import PROFILES, check_profile
from project_store import SNAPSHOT
from vm_acceptance import check_cad, matches_identity, guide_project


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


def validate_assembly(root, profiles):
    first = profiles["ui"]["workspace"]["assembly"]
    last = profiles["reopen"]["workspace"]["assembly"]
    for name, record in (("ui", first), ("reopen", last)):
        path = root / f"vm-{name}" / "assembly-screen.json"
        if path.stat().st_size > 6 * 1024**2:
            raise ValueError("oversize screenshot record")
        capture = load_json(path)
        png = base64.b64decode(capture["base64"], validate=True)
        if (capture["mime"] != "image/png" or not png.startswith(b"\x89PNG\r\n\x1a\n")
                or hashlib.sha256(png).hexdigest() != record["capture_sha256"]
                or record["storage"] != "host-project-store" or record["parts"] != guide_project(40)["bodyParts"]
                or not SHA256.fullmatch(record["first_sha256"]) or record["seconds"] <= 0):
            raise ValueError("incorrect assembly, capture or storage evidence")
    if (not SHA256.fullmatch(last["second_sha256"]) or last["second_sha256"] == first["first_sha256"]
            or last["second_parts"] != guide_project(55)["bodyParts"]
            or not first["first_sha256"] == last["first_sha256"] == last["fallback_sha256"]):
        raise ValueError("incorrect second edit or damaged-revision fallback")


def validate_cube(ui, reopened):
    first, last = ui["workspace"], reopened["workspace"]
    names = [last[k] for k in ("first", "second", "damaged")]
    if (not all(SNAPSHOT.fullmatch(name) for name in names)
            or [int(name[:12]) for name in names] != [1, 2, 3]
            or first["first"] != names[0] or names[0][12:] == names[1][12:]
            or names[2][12:] != names[1][12:] or last["fallback"] != names[1]):
        raise ValueError("incorrect guest revision history")
    actions = [(e["event"], e.get("name")) for vm in (ui, reopened)
               for e in vm["events"] if e["event"].startswith("snapshot_")]
    if actions != [("snapshot_saved", names[0]), ("snapshot_reopened", names[0]),
                   ("snapshot_resaved", names[1]), ("snapshot_fallback", names[1])]:
        raise ValueError("missing guest recovery sequence")
    parts = first["parts"]
    if (parts != last["parts"] or len(parts) != 2
            or not all(isinstance(p.get("id"), str) and p["id"].strip() for p in parts)
            or parts[0]["id"] == parts[1]["id"]):
        raise ValueError("missing or inconsistent cube identity")
    # Check dimensions independently of workspace.cjs and of agreement between boots.
    # STEP mesh coordinates have single-precision rounding. Allow 0.0001 mm per axis.
    bodies = {p["name"]: p for p in parts}
    for name, unit, edge, x in (("Manual Block 100 mm", "mm", 100, -100),
                                ("Imported Cube 10 mm", "m", 0.010, 0.150)):
        part = bodies.get(name)
        tolerance = 1e-7 if unit == "m" else 1e-4
        if (not part or part["lengthUnit"] != unit or part["position"] != dict(x=x, y=0, z=0)
                or not all(type(part["size"].get(axis)) in (int, float)
                           and math.isclose(part["size"][axis], edge, rel_tol=0, abs_tol=tolerance)
                           for axis in "xyz")):
            raise ValueError("invalid example geometry or units")
    expected = [dict(p, position=dict(x=0.175, y=0, z=0)) if p["name"] == "Imported Cube 10 mm"
                else p for p in parts]
    if last["second_parts"] != expected:
        raise ValueError("incorrect second cube edit or identity")


def audit(root, revision, digest):
    if not SHA40.fullmatch(revision) or not SHA256.fullmatch(digest):
        raise ValueError("full SHA-1 revision and SHA-256 ISO digest required")
    run = load_json(root / "qualification.json")
    image = run["image"]
    app = release_input()["application"]
    # The pre-workstation audit format has no assembly or capture. Never
    # accept it as proof for a newly built workstation.
    legacy = revision == "5c3cdd3aec97b2755c2facb52e135f60f5b0cf01"
    first_run = revision == "f664787e1c11bbf7d1abe0bb6bc5786b074c8e8a"
    schema = "zero-qualification/v1" if legacy else "zero-qualification/v2" if first_run else "zero-qualification/v3"
    if not (run["schema"] == schema and run["status"] == "passed"
            and not run["errors"] and set(run["profiles"]) == set(PROFILES)
            and image["os_source_commit"] == revision and image["iso_sha256"] == digest
            and image["approved_application"] == app and run["release"] == release_input()
            and run["publication"] is False):
        raise ValueError("incomplete or unrelated qualification")
    for key, filename in (("inventory_sha256", "dependencies.json"), ("sbom_sha256", "sbom.cdx.json")):
        if sha256_file(root / filename) != run[key]:
            raise ValueError(f"{filename} changed")
    packed = run["installed"].get("packed_inventory")
    if schema == "zero-qualification/v3" and not packed:
        raise ValueError("missing packed package evidence")
    if packed is not None:
        components = load_json(root / "dependencies.json")["components"]
        if (components != load_json(root / "sbom.cdx.json")["components"]
                or packed != {"dpkg": sum(row.get("purl", "").startswith("pkg:deb/") for row in components),
                              "cad_python": sum(row.get("purl", "").startswith("pkg:pypi/") for row in components),
                              "applications": 1}
                or sum(packed.values()) != len(components)):
            raise ValueError("packed inventory and SBOM disagree")
    for name, profile in run["profiles"].items():
        proof = root / f"vm-{name}/vm-run.json"
        if sha256_file(proof) != profile["report_sha256"]:
            raise ValueError(f"{name} report changed")
        vm = load_json(proof)
        validate_boot(name, vm, app, revision, digest)
        if vm["installed"] != run["installed"]:
            raise ValueError("inconsistent installed filesystem evidence")
        if vm.get("workspace") != profile["workspace"]:
            raise ValueError("inconsistent project results")
    if run["profiles"]["ui"]["workspace"]["parts"] != run["profiles"]["reopen"]["workspace"]["parts"]:
        raise ValueError("persisted geometry or identity changed")
    if not legacy:
        validate_assembly(root, run["profiles"])
    if schema == "zero-qualification/v3":
        ui, reopened = (load_json(root / f"vm-{name}/vm-run.json") for name in ("ui", "reopen"))
        validate_cube(ui, reopened)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--iso-sha256", required=True)
    args = parser.parse_args()
    audit(args.evidence, args.revision, args.iso_sha256)
    print("Evidence is internally consistent with the selected build. Independent boot replay remains separate.")
