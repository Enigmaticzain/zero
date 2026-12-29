"""Pure checks shared by the supervisor and the host, each with its own trusted inputs."""
import hashlib
from pathlib import Path


def check_status(status, app):
    build = status["build"]
    native, ui = build["native"], build["ui"]
    manifest = ui["manifest"]
    commit = app["commit"]
    if not (status["version"] == app["version"] and native["git_sha"] == commit
            and native["dirty"] is False and native["workshop_identity"] == "SZM_BUILD_ID=" + commit
            and ui["found"] is True and ui["same_commit_as_native"] is True
            and ui["manifest_matches_served_bytes"] is True and manifest["dirty"] is False
            and manifest["git_sha"] == commit and not build.get("warning")
            and ui["index_html_sha256"] == manifest["index_html_sha256"] == app["ui_sha256"]):
        raise ValueError("Native application and workshop do not match the approved build.")
    return {"commit": commit, "ui_commit": manifest["git_sha"],
            "version": status["version"], "ui_sha256": ui["index_html_sha256"]}


def check_cad(health, app):
    kernel = health["kernel_identity"]
    if not (health["status"] == "healthy" and health["service"] == "SZM_CAD_Kernel"
            and health["step_capable"] is True and kernel["exact_brep_available"] is True
            and kernel["step_capable"] is True and kernel["step_round_trip_qualified"] is True
            and all(kernel[k] == v for k, v in app["cad"].items())):
        raise ValueError("Exact CAD kernel or STEP support differs from the approved runtime.")


def inventory(root: Path):
    result = {}
    for p in sorted(root.rglob("*")):
        if p.is_symlink() or not (p.is_dir() or p.is_file()):
            raise ValueError("Unexpected link or special file in application.")
        if p.is_file():
            with p.open("rb") as stream:
                result[p.relative_to(root).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    return result
