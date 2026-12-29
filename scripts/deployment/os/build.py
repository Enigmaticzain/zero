#!/usr/bin/env python3
"""Build and verify the SZM Forge live OS without touching host disks.

The application is always a verified Forge portable bundle. live-build creates
an Ubuntu Noble chroot; this driver installs the bundle and exact CAD runtime,
checks the native executable inside that chroot, and only then assembles a
GRUB BIOS/UEFI hybrid ISO. Generated files stay below build/os/.

Examples:
  python3 scripts/deployment/os/build.py check
  python3 scripts/deployment/os/build.py download-application
  python3 scripts/deployment/os/build.py image --app-archive /path/szm-forge-linux-x86_64.tar.gz
  python3 scripts/deployment/os/build.py test --static-only
  python3 scripts/deployment/os/build.py all --run-vm --ui-test
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
import zipfile
from typing import Iterable

from os_common import REPO_ROOT, OS_DIR, branding, release_input, sha256_file, write_json
from verify_application import extract_tar_safely
from intake import acquire, approved_archive, locked_wheels, verify_wheels

sys.path.insert(0, str(OS_DIR / "rootfs/usr/local/lib/szm-forge"))
from identity import inventory

BUILD_ROOT = REPO_ROOT / "build/os"
ISO_NAME = "szm-forge-live-x86_64-0.1.0-alpha.hybrid.iso"


def run(command: Iterable[str], *, cwd: Path | None = None, env: dict[str, str] | None = None,
        check: bool = True, capture: bool = False, stdout=None, stderr=None) -> subprocess.CompletedProcess:
    command = [str(item) for item in command]
    print("+", " ".join(command), flush=True)
    result = subprocess.run(command, cwd=cwd, env=env, check=False,
                            capture_output=capture, text=True, stdout=stdout, stderr=stderr)
    if capture and result.stdout:
        print(result.stdout, end="")
    if capture and result.stderr:
        print(result.stderr, end="", file=sys.stderr)
    if check and result.returncode:
        raise RuntimeError(f"command failed with exit {result.returncode}: {' '.join(command)}")
    return result


def require(commands: Iterable[str]) -> list[str]:
    missing = [name for name in commands if shutil.which(name) is None]
    if missing:
        raise RuntimeError("missing build prerequisites: " + ", ".join(missing))
    return list(commands)


def require_root() -> None:
    if os.geteuid() != 0:
        raise RuntimeError("the image stage must run as root (live-build/chroot); use build.sh image or build.sh all")


def git_commit(cwd: Path = REPO_ROOT) -> str:
    return run(["git", "rev-parse", "HEAD"], cwd=cwd, capture=True).stdout.strip()


def check_command(args: argparse.Namespace) -> int:
    branding()
    release_input()
    groups = {
        "static": ["python3", "git"],
        "image": ["lb", "debootstrap", "xorriso", "grub-mkrescue", "chroot", "mksquashfs", "unsquashfs", "md5sum"],
        "vm": ["qemu-system-x86_64", "qemu-img"],
    }
    selected = groups[args.group]
    missing = [name for name in selected if shutil.which(name) is None]
    report = {
        "status": "passed" if not missing else "blocked",
        "group": args.group,
        "missing": missing,
        "repository": str(REPO_ROOT),
        "build_root": str(BUILD_ROOT),
        "note": "A prerequisite report is not a build or test result.",
    }
    write_json(BUILD_ROOT / f"prerequisites-{args.group}.json", report)
    print(json.dumps(report, indent=2))
    return 0 if not missing else 1


def _extract_zip_safely(archive: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as bundle:
        for info in bundle.infolist():
            path = Path(info.filename)
            if path.is_absolute() or ".." in path.parts or "\\" in info.filename:
                raise ValueError(f"unsafe ZIP member: {info.filename!r}")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise ValueError(f"ZIP symlinks are forbidden: {info.filename!r}")
        bundle.extractall(destination)


def download_cad_wheelhouse(requirements: Path, archive: Path, output: Path) -> Path:
    """Download target-compatible wheels outside the network-isolated chroot."""
    if not requirements.is_file():
        raise RuntimeError(f"CAD requirements are missing: {requirements}")
    if sys.version_info[:2] != (3, 12) or platform.machine() != "x86_64":
        raise RuntimeError("CAD wheelhouse download requires host CPython 3.12 on x86_64")
    wheelhouse = output / "wheelhouse"
    if wheelhouse.exists():
        shutil.rmtree(wheelhouse)
    wheelhouse.mkdir(parents=True)
    if sha256_file(requirements) != release_input()["application"]["requirements_sha256"]:
        raise ValueError("unexpected CAD requirements")
    lock = output / "cad.lock"
    with lock.open("w") as stream:
        for row in locked_wheels():
            name, version, _ = row["name"].split("-", 2)
            print(f"{name}=={version} --hash=sha256:{row['sha256']}", file=stream)
    run([sys.executable, "-m", "pip", "download", "--disable-pip-version-check",
         "--only-binary=:all:", "--require-hashes", "--dest", str(wheelhouse),
         "--no-deps", "--requirement", str(lock)],
        env={k: v for k, v in os.environ.items() if k not in {"GH_TOKEN", "GITHUB_TOKEN"}})
    wheels = verify_wheels(wheelhouse)

    write_json(output / "wheelhouse-provenance.json", {
        "schema": "szm-forge-os-wheelhouse/v1",
        "application_archive_sha256": sha256_file(archive),
        "requirements_sha256": sha256_file(requirements),
        "target": "CPython 3.12, Linux x86_64",
        "wheels": wheels,
    })
    return wheelhouse


def wheelhouse_for_archive(archive: Path) -> Path:
    """Return only a wheelhouse whose provenance matches this exact archive."""
    wheelhouse = archive.parent / "wheelhouse"
    report = archive.parent / "wheelhouse-provenance.json"
    if not wheelhouse.is_dir() or not report.is_file():
        raise RuntimeError("CAD wheelhouse is missing; run download-application before image")
    record = json.loads(report.read_text(encoding="utf-8"))
    if record.get("application_archive_sha256") != sha256_file(archive):
        raise RuntimeError("CAD wheelhouse does not match the selected application archive")
    if (record.get("requirements_sha256") != release_input()["application"]["requirements_sha256"]
            or record.get("wheels") != verify_wheels(wheelhouse)):
        raise RuntimeError("CAD wheelhouse provenance mismatch")
    return wheelhouse


def download_application(args: argparse.Namespace) -> Path:
    app = release_input()["application"]
    if any(getattr(args, key, None) not in (None, app[key])
           for key in ("run_id", "commit", "artifact_digest")):
        raise ValueError("change release.json by review instead of overriding provenance")
    expected_commit = app["commit"]
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    archive_zip = output / "application-artifact.zip"
    source = acquire(app, archive_zip, getattr(args, "mirror", None))
    # Only the API client needs GitHub credentials. Drop them before verification and pip.
    child_env = {k: v for k, v in os.environ.items() if k not in {"GH_TOKEN", "GITHUB_TOKEN"}}
    with tempfile.TemporaryDirectory(prefix="szm-artifact-", dir=output) as temporary:
        extracted = Path(temporary) / "zip"
        _extract_zip_safely(archive_zip, extracted)
        archives = list(extracted.rglob("szm-forge-linux-x86_64.tar.gz"))
        if len(archives) != 1:
            raise RuntimeError(f"expected one portable application tarball, found {len(archives)}")
        archive = archives[0]
        report = output / "application-verification.json"
        verified_root = Path(temporary) / "verified-payload" / "szm-forge"
        run([sys.executable, "-B", str(OS_DIR / "verify_application.py"),
             "--archive", str(archive), "--expected-commit", expected_commit,
             "--extract-dir", str(Path(temporary) / "verified-payload"), "--report", str(report)], env=child_env)
        download_cad_wheelhouse(verified_root / "cad_service/requirements.txt", archive, output)
        verified = output / "szm-forge-linux-x86_64.tar.gz"
        shutil.copy2(archive, verified)
        sidecar = Path(str(archive) + ".sha256")
        if sidecar.is_file():
            shutil.copy2(sidecar, Path(str(verified) + ".sha256"))
        else:
            Path(str(verified) + ".sha256").write_text(
                f"{sha256_file(verified)}  {verified.name}\n", encoding="utf-8")
    write_json(output / "provenance.json", {
        "source": source, "approved": app, "run_id": app["run_id"], "run_url": app["run_url"],
        "head_sha": app["commit"], "artifact_id": app["artifact_id"], "artifact_digest": app["artifact_digest"],
        "digest_scope": "GitHub Actions ZIP artifact; inner tarball is checked separately",
        "portable_archive": str(verified), "portable_archive_sha256": sha256_file(verified),
        "verification_report": str(output / "application-verification.json"),
        "wheelhouse": str(output / "wheelhouse"),
        "wheelhouse_provenance": str(output / "wheelhouse-provenance.json"),
    })
    print(verified)
    return verified


def build_forge(args: argparse.Namespace) -> Path:
    """Build Forge in a disposable clean worktree at the requested commit."""
    require(["git", "cmake", "ninja", "npm", "node", "python3", "g++"])
    commit = args.commit or release_input()["application"]["commit"]
    if run(["git", "status", "--porcelain"], cwd=REPO_ROOT, capture=True).stdout.strip():
        raise RuntimeError("build-application requires a clean source checkout; the OS driver itself is untracked")
    BUILD_ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="szm-forge-source-", dir=BUILD_ROOT) as temporary:
        source = Path(temporary) / "forge"
        run(["git", "worktree", "add", "--detach", str(source), commit], cwd=REPO_ROOT)
        try:
            run(["git", "submodule", "update", "--init", "--depth", "1", "external/glfw", "external/imgui"], cwd=source)
            run(["npm", "ci"], cwd=source / "new ui")
            run(["npm", "ci"], cwd=source / "webui")
            run(["npm", "run", "build", "--", "--outDir", str(source / "build-final/webui"), "--emptyOutDir"], cwd=source / "webui")
            run(["npm", "run", "build", "--", "--outDir", str(source / "build-final/ui"), "--emptyOutDir"], cwd=source / "new ui")
            run(["cmake", "-S", ".", "-B", "build-final", "-G", "Ninja",
                 "-DCMAKE_BUILD_TYPE=Release", "-DSZM_BUILD_FULL_DESKTOP=ON", "-DSZM_BUILD_WEBUI=ON",
                 "-DSZM_USE_REACT_WEBVIEW=ON", "-DSZM_ENABLE_THREEJS_INTEGRATION=ON",
                 "-DSZM_ENABLE_ENTT_ECS=ON", "-DSZM_ENABLE_FASTAPI_SERVER=ON",
                 "-DSZM_ENABLE_BULLET_BACKEND=OFF", "-DBUILD_TESTING=ON"], cwd=source)
            run(["cmake", "--build", "build-final", "--parallel", "2"], cwd=source)
            run(["bash", "scripts/package_bundle.sh", "--build-dir", "build-final", "--output-dir", "dist"], cwd=source)
            archive = source / "dist/szm-forge-linux-x86_64.tar.gz"
            report = BUILD_ROOT / "application-verification.json"
            run([sys.executable, "-B", str(OS_DIR / "verify_application.py"), "--archive", str(archive),
                 "--expected-commit", commit, "--extract-dir", str(Path(temporary) / "verified"),
                 "--report", str(report)])
            destination = BUILD_ROOT / "szm-forge-linux-x86_64.tar.gz"
            shutil.copy2(archive, destination)
            shutil.copy2(str(archive) + ".sha256", str(destination) + ".sha256")
            print(destination)
            return destination
        finally:
            run(["git", "worktree", "remove", "--force", str(source)], cwd=REPO_ROOT, check=False)


def normalize_casper_uuid(value: str | None = None) -> str:
    """Return the canonical UUID used to bind the live medium to casper."""
    if value is None:
        return str(uuid.uuid4())
    if value != value.strip():
        raise ValueError("casper UUID must not contain surrounding whitespace")
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError) as error:
        raise ValueError(f"invalid casper UUID: {value!r}") from error
    return str(parsed)


def configure_live(live: Path, casper_uuid: str | None = None) -> str:
    casper_uuid = normalize_casper_uuid(casper_uuid)
    if live.exists():
        shutil.rmtree(live)
    live.mkdir(parents=True)
    brand = branding()
    lb_options = [
        "noauto", "--mode", "ubuntu", "--architectures", "amd64",
        "--distribution", "noble", "--parent-distribution", "noble",
        "--archive-areas", "main universe", "--parent-archive-areas", "main universe",
        "--binary-images", "iso-hybrid", "--bootloader", "syslinux",
        "--bootstrap", "debootstrap", "--bootstrap-flavour", "minimal",
        "--debian-installer", "false", "--initramfs", "casper", "--initsystem", "systemd",
        "--linux-flavours", "generic", "--linux-packages", "linux-image",
        # Local config/package-lists/*.list.chroot files are auto-discovered.
        # Ubuntu's lb_config rejects the redundant --package-lists option.
        "--apt-recommends", "false", "--apt-indices", "false",
        "--source", "false", "--memtest", "none", "--checksums", "sha256",
        "--mirror-bootstrap", "http://archive.ubuntu.com/ubuntu/",
        "--parent-mirror-bootstrap", "http://archive.ubuntu.com/ubuntu/",
        "--mirror-chroot", "http://archive.ubuntu.com/ubuntu/",
        "--parent-mirror-chroot", "http://archive.ubuntu.com/ubuntu/",
        "--mirror-binary", "http://archive.ubuntu.com/ubuntu/",
        "--parent-mirror-binary", "http://archive.ubuntu.com/ubuntu/",
        "--mirror-chroot-security", "http://security.ubuntu.com/ubuntu/",
        "--parent-mirror-chroot-security", "http://security.ubuntu.com/ubuntu/",
        "--mirror-binary-security", "http://security.ubuntu.com/ubuntu/",
        "--parent-mirror-binary-security", "http://security.ubuntu.com/ubuntu/",
        "--bootappend-live", f"boot=casper username=forge hostname=szm-forge union=overlay console=tty0 console=ttyS0 uuid={casper_uuid}",
        "--iso-application", brand["OS_BOOT_BRANDING"], "--iso-volume", "SZM_FORGE_LIVE",
        "--iso-publisher", "SZM Forge unapproved live candidate",
    ]
    run(["lb", "config", *lb_options], cwd=live)
    package_dir = live / "config/package-lists"
    package_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(OS_DIR / "config/package-lists/szm-forge.list.chroot", package_dir / "szm-forge.list.chroot")
    return casper_uuid


def enable_vm_network_service(chroot: Path) -> None:
    """Enable the root-boot helper; its script is a no-op without the test flag."""
    link = chroot / "etc/systemd/system/multi-user.target.wants/szm-forge-vm-network.service"
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.exists() or link.is_symlink():
        link.unlink()
    link.symlink_to("../szm-forge-vm-network.service")


def prepare_chroot(chroot: Path, payload_root: Path, app_commit: str, os_commit: str,
                   wheelhouse: Path) -> None:
    require_root()
    require(["chroot"])
    if not (payload_root / "SZM_Forge").is_file():
        raise RuntimeError(f"verified payload root is missing: {payload_root}")
    app_parent = chroot / "opt/szm-forge"
    app_parent.mkdir(parents=True, exist_ok=True)
    target = app_parent / "current"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(payload_root, target, symlinks=False)
    # Archive modes may not make resources writable by the session.
    for resource in (target, *target.rglob("*")):
        resource.chmod(0o755 if resource.is_dir() or resource.stat().st_mode & 0o111 else 0o644)
    shutil.copytree(OS_DIR / "rootfs", chroot, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    enable_vm_network_service(chroot)
    brand = branding()
    write_json(chroot / "etc/szm-forge/branding.json", brand)
    write_json(chroot / "etc/szm-forge/os-release.json", {
        "schema": "szm-forge-os-runtime/v1",
        "os_display_name": brand["OS_DISPLAY_NAME"],
        "os_internal_id": brand["OS_INTERNAL_ID"],
        "os_version": brand["OS_VERSION"],
        "os_source_commit": os_commit,
        "application_source_commit": app_commit,
        "approved_application": release_input()["application"],
        "inventory": inventory(payload_root),
        "application_root": "/opt/szm-forge/current",
        "cad_environment": "/opt/szm-forge/venvs/cad-exact",
        "session_storage": "temporary-overlay",
        "automatic_disk_installer": False,
    })
    target_wheelhouse = chroot / "tmp/szm-forge-wheelhouse"
    if target_wheelhouse.exists():
        shutil.rmtree(target_wheelhouse)
    shutil.copytree(wheelhouse, target_wheelhouse)
    try:
        run(["chroot", str(chroot), "/usr/local/bin/szm-forge-prepare", app_commit])
    finally:
        # Wheels are build inputs, not runtime payload; do not ship them in the ISO.
        shutil.rmtree(target_wheelhouse, ignore_errors=True)


def find_boot_file(directory: Path, stem: str) -> Path:
    exact = directory / stem
    if exact.exists() or exact.is_symlink():
        return exact
    candidates = sorted(path for path in directory.glob(stem + "-*")
                        if path.is_file() or path.is_symlink())
    if len(candidates) != 1:
        raise RuntimeError(f"expected one {stem} kernel/initrd in {directory}, found {candidates}")
    return candidates[0]


def build_live_payload(live: Path) -> None:
    """Build live-build's rootfs payload without its obsolete bootloader stages.

    Noble's live-build still defaults to the long-removed Ubuntu Oneiric
    syslinux theme.  The driver assembles GRUB BIOS/UEFI itself below, so only
    the rootfs, manifest and kernel payload are needed from this stage.  Keep
    the chroot setup/cleanup sequence aligned with live-build's binary stage.
    """
    run(["lb", "binary_chroot"], cwd=live)
    setup = [
        ["lb", "chroot_devpts", "install"],
        ["lb", "chroot_proc", "install"],
        ["lb", "chroot_selinuxfs", "install"],
        ["lb", "chroot_sysfs", "install"],
        ["lb", "chroot_hosts", "install"],
        ["lb", "chroot_resolv", "install"],
        ["lb", "chroot_hostname", "install"],
        ["lb", "chroot_sysv-rc", "install"],
        ["lb", "chroot_upstart", "install"],
        ["lb", "chroot_apt", "install-binary"],
        ["lb", "chroot_archives", "chroot", "install"],
    ]
    cleanup = [
        ["lb", "chroot_apt", "remove"],
        ["lb", "chroot_hostname", "remove"],
        ["lb", "chroot_resolv", "remove"],
        ["lb", "chroot_hosts", "remove"],
        ["lb", "chroot_upstart", "remove"],
        ["lb", "chroot_sysv-rc", "remove"],
        ["lb", "chroot_dpkg", "remove"],
        ["lb", "chroot_debianchroot", "remove"],
        ["lb", "chroot_sysfs", "remove"],
        ["lb", "chroot_selinuxfs", "remove"],
        ["lb", "chroot_proc", "remove"],
        ["lb", "chroot_devpts", "remove"],
    ]
    completed = False
    try:
        for command in setup:
            run(command, cwd=live)
        run(["lb", "binary_rootfs"], cwd=live)
        run(["lb", "binary_manifest"], cwd=live)
        run(["lb", "binary_linux-image"], cwd=live)
        # live-build's disk stage extracts the initramfs casper identity into
        # .disk/casper-uuid-* when available. assemble_hybrid_iso later removes
        # stale values and writes the exact UUID used in every GRUB entry.
        run(["lb", "binary_disk"], cwd=live)
        completed = True
    finally:
        (live / ".stage/chroot_archives").unlink(missing_ok=True)
        for command in cleanup:
            result = run(command, cwd=live, check=False)
            if completed and result.returncode:
                raise RuntimeError(f"live-build chroot cleanup failed: {' '.join(command)}")
            if not completed and result.returncode:
                print(f"warning: cleanup command failed during error handling: {' '.join(command)}",
                      file=sys.stderr)


def assemble_hybrid_iso(live: Path, output: Path, brand: dict,
                        casper_uuid: str | None = None) -> Path:
    casper_uuid = normalize_casper_uuid(casper_uuid)
    require(["grub-mkrescue", "xorriso"])
    binary = live / "binary"
    if not binary.is_dir():
        raise RuntimeError(f"live-build binary directory is missing: {binary}")
    iso_root = live / "iso-root"
    if iso_root.exists():
        shutil.rmtree(iso_root)
    # Reuse only this large, immutable file, never link files edited during assembly.
    def stage_file(src, dst):
        if Path(src).name == "filesystem.squashfs":
            try:
                return os.link(src, dst)
            except OSError:
                pass
        return shutil.copy2(src, dst)
    shutil.copytree(binary, iso_root, symlinks=True, copy_function=stage_file)
    kernel = find_boot_file(binary / "casper", "vmlinuz")
    initrd = find_boot_file(binary / "casper", "initrd.img")
    grub_dir = iso_root / "boot/grub"
    if grub_dir.exists():
        shutil.rmtree(grub_dir)
    grub_dir.mkdir(parents=True)
    (iso_root / "EFI/BOOT").mkdir(parents=True, exist_ok=True)
    disk = iso_root / ".disk"
    disk.mkdir(exist_ok=True)
    # Do not retain a UUID extracted by an earlier live-build stage. Casper
    # accepts a medium when any .disk/casper-uuid-* value matches, so stale
    # identities would make the binding ambiguous.
    for stale in disk.glob("casper-uuid*"):
        stale.unlink()
    (disk / "casper-uuid-generic").write_text(f"{casper_uuid}\n", encoding="utf-8")
    (disk / "info").write_text(f"{brand['OS_INTERNAL_ID']} {brand['OS_VERSION']}\n", encoding="utf-8")
    # casper's uuid= argument overrides conf/uuid.conf in the initramfs. This
    # binds the exact medium without repacking a compressed/multi-segment
    # initramfs, and a missing/mismatched .disk value still fails closed.
    common = f"boot=casper username=forge hostname=szm-forge union=overlay console=tty0 console=ttyS0 uuid={casper_uuid}"
    config = f"""set timeout=5
set default=0
insmod all_video
insmod gfxterm
insmod terminal
menuentry '{brand['OS_BOOT_BRANDING']} — live engineering workspace' {{
  linux /casper/{kernel.name} {common} quiet splash --
  initrd /casper/{initrd.name}
}}
menuentry '{brand['OS_BOOT_BRANDING']} — recovery shell' {{
  linux /casper/{kernel.name} {common} forge_recovery=1 --
  initrd /casper/{initrd.name}
}}
menuentry '{brand['OS_BOOT_BRANDING']} — serial diagnostics' {{
  linux /casper/{kernel.name} {common} textonly forge_acceptance=1 --
  initrd /casper/{initrd.name}
}}
"""
    (grub_dir / "grub.cfg").write_text(config, encoding="utf-8")
    # Noble casper-md5check consumes this exact legacy format. The host still
    # checks SHA-256, firmware entries and every installed application file.
    media = [f"./{p.relative_to(iso_root)}" for p in sorted(iso_root.rglob("*"))
             if p.is_file() and not p.is_symlink() and p.name != "md5sum.txt"]
    with (iso_root / "md5sum.txt").open("wb") as stream:
        subprocess.run(["md5sum", "--", *media], cwd=iso_root, stdout=stream, check=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.unlink(missing_ok=True)
    # grub-mkrescue creates the BIOS/UEFI El Torito images and the hybrid
    # disk/pendrive layout when both GRUB platforms are installed. Running
    # isohybrid afterwards is invalid: that tool requires an ISOLINUX image.
    run(["grub-mkrescue", "-o", str(output), str(iso_root)])
    run(["xorriso", "-indev", str(output), "-report_el_torito", "plain"], capture=True)
    return output


def image_command(args: argparse.Namespace) -> Path:
    if os.geteuid() != 0:
        require(["sudo"])
        run(["sudo", "-n", "true"])
        if not args.app_archive:
            raise ValueError("acquire application without sudo, then pass --app-archive")
        os.execvp("sudo", ["sudo", "-n", "env", "GIT_CONFIG_COUNT=1", "GIT_CONFIG_KEY_0=safe.directory",
                           f"GIT_CONFIG_VALUE_0={REPO_ROOT}", sys.executable, "-B",
                           str(Path(__file__).resolve()), "image", *sys.argv[2:]])
    require_root()
    require(["lb", "debootstrap", "chroot", "python3", "mksquashfs"])
    if not args.app_archive:
        raise ValueError("image requires an approved archive acquired without sudo")
    archive = args.app_archive.resolve()
    started = time.monotonic()
    app_commit = args.application_commit or release_input()["application"]["commit"]
    approved_archive(archive, app_commit)
    wheelhouse = wheelhouse_for_archive(archive)
    os_commit = git_commit()
    BUILD_ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="szm-image-payload-", dir=BUILD_ROOT) as temporary:
        payload = Path(temporary) / "payload"
        report = BUILD_ROOT / "application-verification.json"
        run([sys.executable, "-B", str(OS_DIR / "verify_application.py"), "--archive", str(archive),
             "--expected-commit", app_commit, "--extract-dir", str(payload), "--report", str(report),
             "--skip-native-execution"])
        live = BUILD_ROOT / "live"
        casper_uuid = configure_live(live)
        run(["lb", "bootstrap"], cwd=live)
        run(["lb", "chroot"], cwd=live)
        prepare_chroot(live / "chroot", payload / "szm-forge", app_commit, os_commit, wheelhouse)
        verified = json.loads(report.read_text())
        if verified["verdict"] != "verified_static":
            raise RuntimeError("unexpected pre-chroot verification state")
        verified["checks"].append({"name": "target_native_bundle_as_forge", "ok": True})
        verified["verdict"] = "verified"
        write_json(report, verified)
        from inventory_report import record_dependencies
        record_dependencies(live / "chroot", BUILD_ROOT, os_commit)
        build_live_payload(live)
        iso = assemble_hybrid_iso(live, BUILD_ROOT / ISO_NAME, branding(), casper_uuid=casper_uuid)
    verification = json.loads((BUILD_ROOT / "application-verification.json").read_text(encoding="utf-8"))
    write_json(BUILD_ROOT / "image-build.json", {
        "status": "built_not_tested", "iso": str(iso), "iso_sha256": sha256_file(iso),
        "iso_bytes": iso.stat().st_size, "application_commit": app_commit,
        "build_seconds": round(time.monotonic() - started, 2),
        "squashfs_bytes": (live / "binary/casper/filesystem.squashfs").stat().st_size,
        "archive_bytes": archive.stat().st_size, "approved_application": release_input()["application"],
        "application_verification": verification.get("verdict"),
        "casper_uuid": casper_uuid, "casper_uuid_file": ".disk/casper-uuid-generic",
        "os_source_commit": os_commit, "base": release_input()["base"],
    })
    if os.environ.get("SUDO_UID") and os.environ.get("SUDO_GID"):
        run(["chown", "-R", f"{os.environ['SUDO_UID']}:{os.environ['SUDO_GID']}", str(BUILD_ROOT)])
    print(iso)
    return iso


def metadata_command(args: argparse.Namespace) -> Path:
    from release_metadata import build_metadata
    iso = args.iso or BUILD_ROOT / ISO_NAME
    app_archive = args.app_archive
    if app_archive is None:
        candidate = BUILD_ROOT / "application/szm-forge-linux-x86_64.tar.gz"
        alternate = BUILD_ROOT / "szm-forge-linux-x86_64.tar.gz"
        app_archive = candidate if candidate.is_file() else alternate if alternate.is_file() else None
    tests = json.loads(args.test_results.read_text(encoding="utf-8")) if args.test_results else None
    output = args.output or BUILD_ROOT / "release-metadata.json"
    verification_path = BUILD_ROOT / "application-verification.json"
    verification = json.loads(verification_path.read_text(encoding="utf-8")) if verification_path.is_file() else {}
    write_json(output, build_metadata(iso=iso, app_archive=app_archive,
                                      os_commit=git_commit(), test_results=tests,
                                      application_verified=(verification.get("verdict") == "verified"
                                          and verification.get("application_commit") == release_input()["application"]["commit"]
                                          and app_archive is not None and app_archive.is_file()
                                          and verification.get("archive_sha256") == sha256_file(app_archive)),
                                      owner_authorized=getattr(args, "owner_authorized", False),
                                      integrated=getattr(args, "integrated", False),
                                      release_url=getattr(args, "release_url", None)))
    print(output)
    return output


def test_command(args: argparse.Namespace) -> int:
    require(["python3"])
    result = run([sys.executable, "-B", "-m", "unittest", "discover", "-s", str(OS_DIR / "tests"),
                  "-p", "test_*.py", "-v"], cwd=REPO_ROOT, check=False)
    if result.returncode:
        return result.returncode
    if args.static_only:
        return 0
    if not args.vm_iso:
        raise RuntimeError("VM tests require --vm-iso; use --static-only for unit tests only")
    iso_result = run([sys.executable, "-B", str(OS_DIR / "verify_iso.py"), "verify",
                      "--iso", str(args.vm_iso), "--report", str(args.output_dir / "iso-verification.json")], check=False)
    if iso_result.returncode:
        return iso_result.returncode
    from vm_acceptance import main as vm_main
    vm_args = ["--iso", str(args.vm_iso), "--output-dir", str(args.output_dir)]
    if args.ui_test:
        vm_args.append("--ui-test")
    return vm_main(vm_args)


def clean_command(args: argparse.Namespace) -> int:
    target = args.path.resolve() if args.path else BUILD_ROOT.resolve()
    if target != BUILD_ROOT.resolve() and BUILD_ROOT.resolve() not in target.parents:
        raise RuntimeError(f"refusing to clean a path outside {BUILD_ROOT}: {target}")
    if target.exists():
        shutil.rmtree(target)
    print(f"Removed generated build path: {target}")
    return 0


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="check prerequisites and contracts")
    check.add_argument("--group", choices=["static", "image", "vm"], default="static")
    check.set_defaults(function=check_command)
    download = sub.add_parser("download-application", help="download and verify a pinned Actions artifact")
    download.add_argument("--mirror", type=Path, help="local byte-identical approved Actions ZIP")
    download.add_argument("--run-id", type=int)
    download.add_argument("--commit")
    download.add_argument("--artifact-digest")
    download.add_argument("--output-dir", type=Path, default=BUILD_ROOT / "application")
    download.set_defaults(function=lambda args: download_application(args) and 0)
    build = sub.add_parser("build-application", help="build Forge in a clean temporary worktree")
    build.add_argument("--commit")
    build.set_defaults(function=lambda args: build_forge(args) and 0)
    image = sub.add_parser("image", help="build rootfs and hybrid ISO")
    image.add_argument("--app-archive", type=Path)
    image.add_argument("--application-commit")
    image.set_defaults(function=lambda args: image_command(args) and 0)
    metadata = sub.add_parser("metadata", help="generate website release metadata")
    metadata.add_argument("--iso", type=Path)
    metadata.add_argument("--app-archive", type=Path)
    metadata.add_argument("--test-results", type=Path)
    metadata.add_argument("--output", type=Path)
    metadata.add_argument("--owner-authorized", action="store_true")
    metadata.add_argument("--integrated", action="store_true")
    metadata.add_argument("--release-url")
    metadata.set_defaults(function=lambda args: metadata_command(args) and 0)
    test = sub.add_parser("test", help="run static or VM acceptance tests")
    test.add_argument("--static-only", action="store_true")
    test.add_argument("--vm-iso", type=Path)
    test.add_argument("--ui-test", action="store_true")
    test.add_argument("--output-dir", type=Path, default=BUILD_ROOT / "vm")
    test.set_defaults(function=test_command)
    clean = sub.add_parser("clean", help="remove only generated build/os files")
    clean.add_argument("--path", type=Path)
    clean.set_defaults(function=clean_command)
    all_parser = sub.add_parser("all", help="check, obtain application, build ISO and metadata")
    all_parser.add_argument("--app-archive", type=Path)
    all_parser.add_argument("--application-commit")
    all_parser.add_argument("--run-vm", action="store_true")
    all_parser.add_argument("--ui-test", action="store_true")
    return parser


def all_command(args: argparse.Namespace) -> int:
    if os.geteuid() == 0:
        raise RuntimeError("run all as a normal user. Only image construction requires sudo")
    for group in (["static", "image", "vm"] if args.run_vm or args.ui_test else ["static", "image"]):
        if check_command(argparse.Namespace(group=group)):
            return 2
    if test_command(argparse.Namespace(static_only=True)):
        return 1
    archive = args.app_archive.resolve() if args.app_archive else download_application(argparse.Namespace(
        run_id=None, commit=args.application_commit, artifact_digest=None, output_dir=BUILD_ROOT / "application"))
    image_args = [sys.executable, "-B", str(Path(__file__).resolve()), "image", "--app-archive", str(archive)]
    if args.application_commit:
        image_args += ["--application-commit", args.application_commit]
    run(["sudo", "-n", "env", "GIT_CONFIG_COUNT=1", "GIT_CONFIG_KEY_0=safe.directory",
         f"GIT_CONFIG_VALUE_0={REPO_ROOT}", *image_args])
    from verify_iso import verify
    iso = BUILD_ROOT / ISO_NAME
    built = json.loads((BUILD_ROOT / "image-build.json").read_text())
    report = verify(iso, built["iso_sha256"])
    write_json(BUILD_ROOT / "iso-verification.json", report)
    if report["status"] != "passed":
        return 1
    metadata_command(argparse.Namespace(iso=None, app_archive=archive, test_results=None, output=None))
    if args.run_vm or args.ui_test:
        from qualify import main as qualify
        return qualify(archive)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = make_parser()
    args = parser.parse_args(argv)
    if args.command == "all":
        return all_command(args)
    return int(args.function(args) or 0)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"BUILD FAILED: {error}", file=sys.stderr)
        raise SystemExit(1)
