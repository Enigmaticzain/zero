#!/usr/bin/env python3
"""Generate website-consumable release metadata without inventing availability."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from os_common import branding, release_input, sha256_file, write_json


def build_metadata(*, iso: Path | None, app_archive: Path | None, os_commit: str,
                   test_results: dict | None = None, application_verified: bool = False,
                   owner_authorized: bool = False, integrated: bool = False,
                   release_url: str | None = None) -> dict:
    brand = branding()
    release = release_input()
    app = release["application"]
    tests = test_results or {"status": "not_run"}
    iso_present = bool(iso and iso.is_file())
    app_present = bool(app_archive and app_archive.is_file())
    application_verified = bool(application_verified and app_present
                                and sha256_file(app_archive) == app["archive_sha256"])
    tested = tests.get("status") == "passed"
    independently_verified = tests.get("independent_verified") is True
    iso_verified = tests.get("iso_verified") is True
    # No URL is synthesized. Publication is a separate owner-authorized step.
    ready = bool(iso_present and app_present and tested and independently_verified
                 and iso_verified and application_verified and owner_authorized and integrated)
    public_url = release_url if ready and release_url and release_url.startswith("https://") else None
    blockers = []
    if not iso_present:
        blockers.append("ISO has not been built")
    if not app_present or not application_verified:
        blockers.append("application identity has not been fully verified")
    if not tested:
        blockers.append("acceptance tests have not passed")
    if not iso_verified:
        blockers.append("ISO integrity has not been verified")
    if not independently_verified:
        blockers.append("independent replay has not verified the candidate")
    if not integrated:
        blockers.append("candidate is not integrated on main")
    if not owner_authorized:
        blockers.append("owner release authorization is missing")
    if ready and not public_url:
        blockers.append("an approved HTTPS release URL is missing")
    return {
        "schema": "szm-forge-os-release/v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "release_date": None,
        "os": {
            "display_name": brand["OS_DISPLAY_NAME"],
            "internal_id": brand["OS_INTERNAL_ID"],
            "version": brand["OS_VERSION"],
            "channel": release["release_channel"],
            "architecture": release["architecture"],
            "base": release["base"],
            "source_commit": os_commit,
        },
        "application": {
            "name": "SZM Forge",
            "version": app["version"],
            "approval": app,
            "source_commit": app["commit"],
            "build_run_id": app["run_id"],
            "build_run_url": app["run_url"],
            "artifact_name": app["artifact_name"] + ".tar.gz",
            "artifact_sha256": sha256_file(app_archive) if app_present else None,
            "identity": "verified" if app_present and application_verified else "not_verified",
        },
        "download": {
            "url": public_url,
            "size_bytes": iso.stat().st_size if iso_present else None,
            "sha256": sha256_file(iso) if iso_present else None,
            "available": bool(public_url),
            "note": "Candidate metadata only. No public download is enabled without owner-authorized publication.",
        },
        "hardware": tests.get("hardware") or {
            "minimum": "NOT_MEASURED", "recommended": "NOT_MEASURED",
            "compatibility": "No physical-hardware compatibility claim is made.",
        },
        "instructions": {
            "boot": "The candidate is intended for x86_64 hybrid ISO boot; use only the mode recorded as verified.",
            "storage": "The live system uses temporary writable storage. Export projects explicitly to user-selected storage; temporary session data is lost on shutdown.",
            "offline": "Forge, React assets and exact CAD are local. External networking is not required by the design; verify the recorded offline boot before claiming support.",
        },
        "release_notes": [
            "Initial live-environment engineering prototype.",
            "No automatic disk installer, partitioning, formatting or mounting is implemented.",
            "Optional AI and external solver services are unavailable unless separately verified and enabled.",
        ],
        "known_limitations": [
            "Snapshots require explicitly selected storage. Automatic installation and whole-system persistence are unavailable.",
            "Physical hardware, VirtualBox and VMware compatibility are not verified.",
            "Debian Stable compatibility is not claimed; Noble is the initial compatibility base.",
            "Independent review and owner release authorization are required.",
        ],
        "verification": tests,
        "states": {
            "implemented": True,
            "built": iso_present,
            "tested": tested,
            "independently_verified": independently_verified,
            "integrated": integrated,
            "ready_for_public_release": ready,
            "blocked": not ready,
        },
        "blockers": blockers,
        "owner_authorized": owner_authorized,
        "business_policy": {
            "current_public_features": "free",
            "payments": False,
            "credit_card_required": False,
            "subscription_required": False,
            "trial_expiration": False,
            "future_pricing": "Not supplied; no prices or billing system are invented.",
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--iso", type=Path)
    parser.add_argument("--app-archive", type=Path)
    parser.add_argument("--os-commit", required=True)
    parser.add_argument("--test-results", type=Path)
    parser.add_argument("--application-verified", action="store_true")
    parser.add_argument("--owner-authorized", action="store_true")
    parser.add_argument("--integrated", action="store_true")
    parser.add_argument("--release-url")
    args = parser.parse_args()
    tests = json.loads(args.test_results.read_text(encoding="utf-8")) if args.test_results else None
    metadata = build_metadata(iso=args.iso, app_archive=args.app_archive,
                              os_commit=args.os_commit, test_results=tests,
                              application_verified=args.application_verified,
                              owner_authorized=args.owner_authorized,
                              integrated=args.integrated, release_url=args.release_url)
    write_json(args.output, metadata)
    print(json.dumps(metadata, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
