#!/usr/bin/env python3
"""Shared, standard-library-only contracts for the SZM Forge live OS build."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

OS_DIR = Path(__file__).resolve().parent
REPO_ROOT = OS_DIR.parents[2]
BRANDING_PATH = OS_DIR / "branding.json"
RELEASE_PATH = OS_DIR / "release.json"
SHA40 = re.compile(r"^[0-9a-f]{40}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
SEMVER_ALPHA = re.compile(r"^0\.1\.0-alpha$")


def load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object: {path}")
    return value


def branding() -> dict[str, Any]:
    value = load_json(BRANDING_PATH)
    required = {
        "OS_DISPLAY_NAME", "OS_INTERNAL_ID", "OS_VERSION", "OS_LOGO",
        "OS_WALLPAPER", "OS_BOOT_BRANDING", "OS_THEME", "OS_WEBSITE_URL",
        "OS_SUPPORT_URL", "OS_UPDATE_ENDPOINT",
    }
    missing = sorted(required - value.keys())
    if missing:
        raise ValueError(f"branding is missing: {', '.join(missing)}")
    if not SEMVER_ALPHA.fullmatch(str(value["OS_VERSION"])):
        raise ValueError("the initial OS version must be 0.1.0-alpha")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,63}", str(value["OS_INTERNAL_ID"])):
        raise ValueError("OS_INTERNAL_ID must be a lowercase DNS-style identifier")
    for key in ("OS_WEBSITE_URL", "OS_SUPPORT_URL", "OS_UPDATE_ENDPOINT"):
        if not str(value[key]).startswith("https://"):
            raise ValueError(f"{key} must use HTTPS")
    for key in ("OS_LOGO", "OS_WALLPAPER"):
        candidate = REPO_ROOT / str(value[key])
        if not candidate.is_file():
            raise ValueError(f"{key} does not exist: {candidate}")
    theme = value["OS_THEME"]
    if not isinstance(theme, dict) or not {"background", "panel", "text", "accent"} <= theme.keys():
        raise ValueError("OS_THEME must define background, panel, text and accent")
    return value


def release_input() -> dict[str, Any]:
    value = load_json(RELEASE_PATH)
    if value.get("schema") != "zero-os-release-input/v2":
        raise ValueError("unsupported release input schema")
    if value.get("os_version") != branding()["OS_VERSION"]:
        raise ValueError("release and branding OS versions differ")
    app = value.get("application")
    if not isinstance(app, dict):
        raise ValueError("application release input is missing")
    if not isinstance(app.get("run_id"), int) or app["run_id"] <= 0:
        raise ValueError("application run_id must be a positive integer")
    if not SHA40.fullmatch(str(app.get("commit", ""))):
        raise ValueError("application commit must be a full lowercase Git SHA")
    if app.get("artifact_name") != "szm-forge-linux-x86_64":
        raise ValueError("unexpected application artifact name")
    digest = str(app.get("artifact_digest", ""))
    if not digest.startswith("sha256:") or not SHA256.fullmatch(digest[7:]):
        raise ValueError("application artifact_digest must be sha256:<64 hex>")
    for key in ("artifact_id", "run_attempt", "run_id"):
        if type(app.get(key)) is not int or app[key] < 1:
            raise ValueError(f"invalid {key}")
    expected = {"repository": "Enigmaticzain/szm_forge", "repository_id": 1303727651,
                "workflow": ".github/workflows/full-build-release.yml",
                "run_url": f"https://github.com/Enigmaticzain/szm_forge/actions/runs/{app['run_id']}",
                "architecture": "x86_64", "runtime": "noble-cp312"}
    if (any(app.get(k) != v for k, v in expected.items()) or value.get("architecture") != "x86_64"
            or value["base"]["distribution"] != "noble" or value["base"]["mode"] != "ubuntu"):
        raise ValueError("unsupported application source or runtime")
    for key in ("archive_sha256", "ui_sha256", "served_ui_digest", "requirements_sha256", "wheels_sha256"):
        if not SHA256.fullmatch(app.get(key, "")):
            raise ValueError(f"invalid {key}")
    if sha256_file(OS_DIR / "wheels.json") != app["wheels_sha256"]:
        raise ValueError("dependency lock changed")
    cad = app["cad"]
    if (cad.get("name") != "opencascade_via_cadquery" or cad.get("selected_backend") != "opencascade"
            or cad.get("representation") != "exact_brep"
            or not all(re.fullmatch(r"[0-9]+(?:[.][0-9]+)+", version) for version in
                       (app["version"], cad["cadquery_version"], cad["ocp_package_version"], cad["ocp_runtime_version"]))):
        raise ValueError("invalid component version or CAD backend")
    return value


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Replace only the generated destination, never an input or source file.
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2, sort_keys=True)
            stream.write("\n")
        # Evidence is uploaded by the unprivileged Actions runner, including
        # reports written by the root image stage. mkstemp defaults to 0600.
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def safe_relative(path: str) -> Path:
    candidate = Path(path)
    if candidate.is_absolute() or ".." in candidate.parts or not candidate.parts:
        raise ValueError(f"unsafe relative path: {path!r}")
    return candidate
