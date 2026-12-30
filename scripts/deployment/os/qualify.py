#!/usr/bin/env python3
"""One host readback and a set of isolated cold boots of exactly the same ISO."""
import json
from pathlib import Path
import tempfile

from build import BUILD_ROOT, ISO_NAME
from installed import verify_installed
from os_common import release_input, sha256_file, write_json
import vm_acceptance

PROFILES = {
    "bios": [],
    "uefi": ["--firmware", "uefi"],
    "recovery": ["--interrupt", "--memory-mb", "2048"],
    "ui": ["--ui-test"],
    "reopen": ["--ui-test"],
}


def check_profile(name, report, digest):
    if report.get("status") != "passed" or report.get("iso_sha256") != digest:
        raise ValueError(f"{name} failed or refers to another ISO")
    if name in ("ui", "reopen"):
        if not (report["host_http_identity"]["commit"] == release_input()["application"]["commit"]
                and report["workspace"]["operation"] == ("save" if name == "ui" else "open")
                and report["ui_test"]["status"] == "passed"):
            raise ValueError("missing UI save or reopen")
    else:
        if (report["boot_path"] != "firmware" or "direct_boot" in report
                or report["firmware"]["type"] != ("uefi" if name == "uefi" else "bios")
                or not report["checks"]["offline_boot"]["passed"]
                or not report["test_disk_unchanged"]):
            raise ValueError("missing independent firmware or offline evidence")
        if name == "recovery" and (report["recovery"] != "passed"
                                   or not report["checks"]["hardware_detected"]["hardware"]["software"]):
            raise ValueError("missing software-rendered interrupted recovery")


def main(archive=None):
    iso = BUILD_ROOT / ISO_NAME
    digest = sha256_file(iso)
    image = json.loads((BUILD_ROOT / "image-build.json").read_text())
    report = json.loads((BUILD_ROOT / "iso-verification.json").read_text())
    if not (report["status"] == "passed" and image["iso_sha256"] == report["sha256"] == digest
            and image["approved_application"] == release_input()["application"]):
        raise ValueError("stale or unverified image")
    manifest = {"schema": "zero-qualification/v2", "status": "incomplete", "publication": False,
                "image": image, "release": release_input(), "profiles": {}, "errors": {},
                "inventory_sha256": sha256_file(BUILD_ROOT / "dependencies.json"),
                "sbom_sha256": sha256_file(BUILD_ROOT / "sbom.cdx.json")}
    path = BUILD_ROOT / "qualification.json"
    write_json(path, manifest)
    installed = verify_installed(iso, archive or BUILD_ROOT / "application/szm-forge-linux-x86_64.tar.gz")
    if installed["os_source_commit"] != image["os_source_commit"]:
        raise ValueError("wrong OS source revision")
    manifest["installed"] = installed
    with tempfile.TemporaryDirectory(dir=BUILD_ROOT) as private:
        guide = Path(private) / "guide"
        guide.mkdir(mode=0o700)
        share = Path(private) / "project"
        share.mkdir()
        share.chmod(0o777)  # private parent 0700, synthetic user IDs in the VM
        for name, flags in PROFILES.items():
            dest = BUILD_ROOT / f"vm-{name}"
            try:
                if name == "reopen":
                    if "ui" not in manifest["profiles"]:
                        raise ValueError("blocked by failed first UI boot")
                    (share / "reopen").touch()
                args = ["--iso", str(iso), "--timeout", "480", "--output-dir", str(dest), *flags]
                vm_file = dest / "vm-run.json"
                vm_file.unlink(missing_ok=True)
                code = vm_acceptance.main(args, verified={"sha256": digest, "installed": installed},
                                          workspace=share if "--ui-test" in flags else None,
                                          guide=guide if "--ui-test" in flags else None,
                                          reopen=name == "reopen")
                evidence = json.loads(vm_file.read_text())
                if code:
                    raise ValueError(evidence.get("error", "VM blocked"))
                check_profile(name, evidence, digest)
                if name == "reopen":
                    before = manifest["profiles"]["ui"]["workspace"]["assembly"]
                    after = evidence["workspace"]["assembly"]
                    if before["first_sha256"] != after["first_sha256"] or before["parts"] != after["parts"]:
                        raise ValueError("guide changed across boots")
                manifest["profiles"][name] = {k: evidence.get(k) for k in (
                    "firmware", "workspace_seconds", "qemu_at_readiness", "guest_seconds", "network",
                    "recovery", "workspace", "boot_path", "qemu_version", "mean_qemu_cpu_percent_one_core")}
                manifest["profiles"][name]["report_sha256"] = sha256_file(vm_file)
            except Exception as error:
                manifest["errors"][name] = str(error)
                print(f"Failed {name}: {error}", flush=True)
            finally:
                write_json(path, manifest)
    manifest["status"] = "failed" if manifest["errors"] else "passed"
    write_json(path, manifest)
    return int(bool(manifest["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
