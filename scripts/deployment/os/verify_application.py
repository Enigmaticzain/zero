#!/usr/bin/env python3
"""Verify the exact portable Forge artifact before it enters an OS image.

The GitHub Actions artifact digest authenticates the downloaded ZIP. This
script then verifies the inner tarball, its internal file inventory, the
native executable, the served React bytes and the in-package identity manifest.
It never treats a successful extraction alone as application verification.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tarfile
import tempfile

from intake import approved_archive
from os_common import REPO_ROOT, SHA40, sha256_file, write_json

FORBIDDEN_PARTS = {"tests", "test", "__pycache__", "geometry_output", "training"}
FORBIDDEN_SUFFIXES = {".pt", ".pth", ".safetensors", ".onnx", ".gguf", ".ckpt"}
EXPECTED_SAMPLE_SHA256 = "469cef0c6f3aa8de66b481ce9cd7c20ace90c61b1f970d9fdf49200fb9bf7e8a"


def extract_tar_safely(archive: Path, destination: Path) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    if any(destination.iterdir()):
        raise ValueError(f"extraction directory must be empty: {destination}")
    seen: set[str] = set()
    with tarfile.open(archive, "r:gz") as bundle:
        members = bundle.getmembers()
        if not members:
            raise ValueError("application archive is empty")
        for member in members:
            name = member.name.rstrip("/")
            path = PurePosixPath(name)
            if (path.is_absolute() or not path.parts or path.parts[0] != "szm-forge"
                    or any(part in {"", ".", ".."} for part in path.parts)
                    or "\\" in name or str(path) in seen):
                raise ValueError(f"unsafe or duplicate archive path: {member.name!r}")
            seen.add(str(path))
            if not (member.isdir() or member.isfile()):
                raise ValueError(f"links and special files are forbidden: {member.name!r}")
            if member.mode & 0o6000:
                raise ValueError(f"setuid/setgid payload is forbidden: {member.name!r}")
        bundle.extractall(destination, filter="data")
    root = destination / "szm-forge"
    if not root.is_dir():
        raise ValueError("szm-forge/ root is missing")
    return root


def check_payload(root: Path, expected_commit: str) -> dict:
    required = [
        "SZM_Forge", "run-desktop.sh", "BUILD-IDENTITY.txt", "SHA256SUMS",
        "RUNTIME-FILES.txt", "ui/index.html", "ui/build-info.json",
        "identity/manifest.json", "cad_service/main.py", "cad_service/capability.py",
        "cad_service/requirements.txt", "ai_service/main.py",
        "machine_data/sample_cnc_mill.json", "machine_data/sample_cnc_mill_compact.json",
        "machine_data/sample_robot_arm.json", "ui/examples/szm-cube.step",
    ]
    missing = [name for name in required if not (root / name).is_file()]
    if missing:
        raise ValueError(f"application payload is incomplete: {missing}")
    if not os.access(root / "SZM_Forge", os.X_OK):
        raise ValueError("SZM_Forge is not executable")
    for line in (root / "RUNTIME-FILES.txt").read_text(encoding="utf-8").splitlines():
        path = PurePosixPath(line)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError(f"unsafe runtime manifest path: {line}")
        if any(part in FORBIDDEN_PARTS for part in path.parts) or path.suffix in FORBIDDEN_SUFFIXES:
            raise ValueError(f"forbidden development/model payload: {line}")
        if path.name.startswith(".env") or path.name in {"credentials.json", "service-account.json"}:
            raise ValueError(f"credential payload is forbidden: {line}")
    if any(path.is_symlink() for path in root.rglob("*")):
        raise ValueError("symlinks are not allowed in the verified payload")
    actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    manifest = (root / "RUNTIME-FILES.txt").read_text().splitlines()
    if sorted(manifest) != sorted(actual - {"RUNTIME-FILES.txt", "SHA256SUMS"}):
        raise ValueError("runtime inventory is incomplete or duplicated")
    sums = (root / "SHA256SUMS").read_text().splitlines()
    if (not all(re.fullmatch(r"[a-f0-9]{64}  [.]/.+", line) for line in sums)
            or sorted(line[68:] for line in sums) != sorted(actual - {"SHA256SUMS"})):
        raise ValueError("checksum inventory mismatch")
    result = subprocess.run(
        ["sha256sum", "-c", "SHA256SUMS"], cwd=root,
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
    )
    if result.returncode:
        raise ValueError(f"internal payload checksum failure: {result.stderr.strip()}")

    identity_text = (root / "BUILD-IDENTITY.txt").read_text(encoding="utf-8")
    identity = dict(line.split("=", 1) for line in identity_text.splitlines() if "=" in line)
    if identity.get("source_git_sha") != expected_commit or identity.get("native_git_sha") != expected_commit:
        raise ValueError("BUILD-IDENTITY.txt does not match the expected native commit")
    if identity.get("ui_git_sha") != expected_commit or identity.get("source_dirty") != "0":
        raise ValueError("BUILD-IDENTITY.txt has a dirty or mismatched UI build")
    build_info = json.loads((root / "ui/build-info.json").read_text(encoding="utf-8"))
    index_bytes = (root / "ui/index.html").read_bytes()
    index_sha = hashlib.sha256(index_bytes).hexdigest()
    if build_info.get("git_sha") != expected_commit or build_info.get("dirty") is not False:
        raise ValueError("React build-info.json has a stale or dirty commit")
    if build_info.get("index_html_sha256") != index_sha or identity.get("ui_index_sha256") != index_sha:
        raise ValueError("React index.html does not match its build identity")
    sample_sha = sha256_file(root / "ui/examples/szm-cube.step")
    if sample_sha != EXPECTED_SAMPLE_SHA256:
        raise ValueError(f"packaged STEP sample digest mismatch: {sample_sha}")
    return {"native_ui_commit": expected_commit, "ui_index_sha256": index_sha,
            "sample_sha256": sample_sha, "payload_files": sum(1 for p in root.rglob("*") if p.is_file())}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--expected-commit", required=True)
    parser.add_argument("--extract-dir", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--skip-native-execution", action="store_true",
                        help="cross-build only: retain static checks but do not execute the binary")
    args = parser.parse_args(argv)
    report: dict[str, object] = {"verdict": "incomplete", "checks": []}
    try:
        if not SHA40.fullmatch(args.expected_commit):
            raise ValueError("expected commit must be a full lowercase Git SHA")
        archive = args.archive.resolve()
        if not archive.is_file():
            raise ValueError(f"archive not found: {archive}")
        app = approved_archive(archive, args.expected_commit)
        sidecar = Path(str(archive) + ".sha256")
        if sidecar.is_file():
            fields = sidecar.read_text(encoding="utf-8").split()
            if not fields or not re.fullmatch(r"[0-9a-fA-F]{64}", fields[0]):
                raise ValueError("malformed application SHA-256 sidecar")
            if fields[0].lower() != sha256_file(archive):
                raise ValueError("application archive does not match its SHA-256 sidecar")
            report["checks"].append({"name": "archive_sidecar", "ok": True})
        root = extract_tar_safely(archive, args.extract_dir.resolve())
        payload = check_payload(root, args.expected_commit)
        report["payload"] = payload
        report["checks"].append({"name": "payload_inventory_checksums_and_identity", "ok": True})
        workshop = json.loads((root / "identity/manifest.json").read_text(encoding="utf-8"))
        served = workshop["served_ui"]
        if workshop.get("candidate_sha") != args.expected_commit or workshop.get("build_id") != args.expected_commit:
            raise ValueError("identity manifest candidate commit mismatch")
        declared = served["digest"]
        if (declared != app["served_ui_digest"] or payload["ui_index_sha256"] != app["ui_sha256"]
                or sha256_file(root / "cad_service/requirements.txt") != app["requirements_sha256"]):
            raise ValueError("unapproved UI or CAD dependency manifest")
        if not re.fullmatch(r"[0-9a-f]{64}", declared):
            raise ValueError("invalid served UI digest")
        with tempfile.TemporaryDirectory(prefix="szm-workshop-identity-") as temporary:
            verify_extract = Path(temporary) / "package"
            command = [
                sys.executable, "-B", str(REPO_ROOT / "scripts/verify_workshop_identity.py"),
                "--candidate-sha", args.expected_commit, "--build-id", args.expected_commit,
                "--declared-ui-digest", declared, "--package", str(archive),
                "--extract-dir", str(verify_extract), "--json",
            ]
            verified = subprocess.run(command, cwd=REPO_ROOT, capture_output=True, text=True)
            args.report.parent.mkdir(parents=True, exist_ok=True)
            (args.report.parent / "workshop-identity.json").write_text(verified.stdout, encoding="utf-8")
            if verified.returncode:
                raise ValueError(f"workshop identity verification failed: {verified.stderr.strip()} {verified.stdout[-1000:]}")
        report["checks"].append({"name": "native_ui_identity", "ok": True})
        if not args.skip_native_execution:
            environment = {key: value for key, value in os.environ.items()
                           if key in {"PATH", "LANG", "LC_ALL", "HOME"}}
            environment["SZM_UI_DIST"] = str(root / "ui")
            native = subprocess.run(
                [str(root / "SZM_Forge"), "--verify-bundle", args.expected_commit],
                cwd=root, env=environment, capture_output=True, text=True,
            )
            if native.returncode:
                raise ValueError(f"native --verify-bundle failed: {native.stderr.strip()} {native.stdout[-1000:]}")
            report["checks"].append({"name": "native_bundle_execution", "ok": True})
        else:
            report["checks"].append({"name": "native_bundle_execution", "skipped": True,
                                     "reason": "static cross-build check; target chroot execution is still required"})
        report.update({
            "verdict": "verified_static" if args.skip_native_execution else "verified",
            "archive": str(archive), "archive_sha256": sha256_file(archive),
            "application_commit": args.expected_commit, "served_ui_digest": declared,
            "bytes": archive.stat().st_size,
        })
        write_json(args.report, report)
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    except Exception as error:
        report.update({"verdict": "failed", "error": str(error)})
        write_json(args.report, report)
        print(f"REJECT: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
