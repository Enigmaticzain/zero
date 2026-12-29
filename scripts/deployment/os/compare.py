#!/usr/bin/env python3
"""Compare dimensions with the historical run and retain unknowns as null."""
import argparse
import json
from pathlib import Path

from os_common import OS_DIR, load_json, sha256_file


def comparison(root):
    base = load_json(OS_DIR / "evidence/baseline.json")
    run = load_json(root / "qualification.json")
    image = run["image"]
    result = {"schema": "zero-performance/v1", "baseline": base["iso_sha256"],
              "candidate": image["iso_sha256"], "candidate_status": run["status"],
              "limits": ["Different hosted VMs. CPU, RAM, and I/O have no historical baseline.",
                         "Build step includes more overhead than the internal timer.",
                         "Startup timestamps from guest wall time may drift under TCG.",
                         "RSS is per process. QEMU counters include firmware and guest.",
                         "No speedup or hardware qualification inferred."], "measurements": {}}

    def row(key, prev, now, comparable=False):
        result["measurements"][key] = {
            "baseline": prev, "candidate": now,
            "delta": round(now - prev, 3) if comparable and None not in (prev, now) else None}

    if image["approved_application"]["archive_sha256"] != base["archive_sha256"]:
        result["limits"].append("Different application payloads.")
    for key in ("iso_bytes", "archive_bytes"):
        row(key, base[key], image[key], True)
    row("squashfs_kib", base["squashfs_kib"], round(image["squashfs_bytes"] / 1024, 2), True)
    row("image_build_seconds", base["build_step_seconds"], image["build_seconds"])
    if "bios" in run["profiles"]:
        proof = root / "vm-bios/vm-run.json"
        if sha256_file(proof) != run["profiles"]["bios"]["report_sha256"]:
            raise ValueError("BIOS evidence digest mismatch")
        vm = load_json(proof)
        if vm["iso_sha256"] != image["iso_sha256"] or vm["status"] != "passed":
            raise ValueError("stale BIOS measurements")
        baseline = base["boots"][0]
        def times(boot):
            return {event["event"]: event["timestamp"] for event in boot["events"]}
        for label, start, end in [("cad", "cad_starting", "cad_ready"),
                                  ("native", "forge_starting", "forge_ready"),
                                  ("session", "hardware_detected", "forge_ready")]:
            def elapsed(boot):
                t = times(boot)
                return round(t[end] - t[start], 3)
            row(label + "_guest_seconds", elapsed(baseline), elapsed(vm))
        row("power_on_to_forge_seconds", None, vm["workspace_seconds"])
        row("mean_qemu_cpu_percent_one_core", None, vm.get("mean_qemu_cpu_percent_one_core"))
        for key in ("read_bytes", "write_bytes", "peak_rss_kib", "cpu_seconds"):
            row("qemu_" + key, None, vm["qemu_at_readiness"].get(key))
        events = {e["event"]: e for e in vm["events"]}
        for key, value in events["forge_ready"]["resources"].items():
            row("ready_" + key, None, value)
        for key, value in events.get("idle_sample", {}).get("resources", {}).items():
            row("idle_" + key, None, value)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    print(json.dumps(comparison(parser.parse_args().evidence), indent=2))
