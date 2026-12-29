"""Only accept one reviewed run and one exact payload, including offline replay."""
import json
import shutil
import subprocess
from pathlib import Path

from os_common import OS_DIR, release_input, sha256_file


def validate_run(app, run, artifact):
    repo = {"full_name": app["repository"], "id": app["repository_id"]}
    def matches(record, expected):
        return all(record.get(k) == v for k, v in expected.items())

    if not (matches(run, {"id": app["run_id"], "head_sha": app["commit"], "status": "completed",
                          "path": app["workflow"], "run_attempt": app["run_attempt"], "conclusion": "success"})
            and all(matches(run.get(key) or {}, repo) for key in ("repository", "head_repository"))):
        raise ValueError("wrong Forge build, source repository, attempt or conclusion")
    if (not matches(artifact, {"id": app["artifact_id"], "name": app["artifact_name"],
                               "digest": app["artifact_digest"]}) or artifact.get("expired") is not False
            or not matches(artifact.get("workflow_run") or {}, {
                "id": app["run_id"], "head_sha": app["commit"], "repository_id": repo["id"],
                "head_repository_id": repo["id"]})):
        raise ValueError("wrong or expired artifact; use a verified mirror or review a new release input")


def acquire(app, target: Path, mirror: Path | None):
    """A mirror is an exact ZIP escrow, never a resolver or a second source of trust."""
    if mirror:
        if mirror.resolve() != target.resolve():
            shutil.copyfile(mirror, target)
        source = "offline approved ZIP"
    else:
        base = f"repos/{app['repository']}/actions"
        def api(resource):
            return json.loads(subprocess.check_output(["gh", "api", f"{base}/{resource}"]))
        artifact = f"artifacts/{app['artifact_id']}"
        validate_run(app, api(f"runs/{app['run_id']}"), api(artifact))
        with target.open("wb") as stream:
            subprocess.run(["gh", "api", f"{base}/{artifact}/zip"], stdout=stream,
                           stderr=subprocess.DEVNULL, check=True)
        source = "verified GitHub run"
    if "sha256:" + sha256_file(target) != app["artifact_digest"]:
        raise ValueError("downloaded ZIP digest mismatch")
    return source


def approved_archive(path, commit):
    app = release_input()["application"]
    if commit != app["commit"] or sha256_file(path) != app["archive_sha256"]:
        raise ValueError("unapproved application archive or commit")
    return app


def locked_wheels():
    release_input()
    return json.loads((OS_DIR / "wheels.json").read_text())


def verify_wheels(directory):
    files = sorted(directory.iterdir())
    if not files or any(p.is_symlink() or not p.is_file() for p in files):
        raise RuntimeError("unsafe or empty wheelhouse")
    actual = [{"name": p.name, "sha256": sha256_file(p), "bytes": p.stat().st_size} for p in files]
    if actual != locked_wheels():
        raise RuntimeError("wheelhouse differs from the reviewed lock")
    return actual
