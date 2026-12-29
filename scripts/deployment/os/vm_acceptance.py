#!/usr/bin/env python3
"""Boot the generated ISO in an isolated QEMU VM and capture genuine evidence.

The normal graphical session is used. With --ui-test, the ISO's first GRUB
entry is reused through QEMU direct boot with a test-only API bind; QEMU user
networking is restricted to the host test channel (restrict=on plus one hostfwd),
and the guest cannot reach the internet. Without it, -nic none proves the offline
boot path.
Only a new blank raw file is attached as a writable test disk and its hash is
compared afterward. No host disk, bootloader or partition is accessed.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import shlex
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

from os_common import REPO_ROOT, sha256_file, write_json


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def read_events(log: Path) -> list[dict]:
    if not log.is_file():
        return []
    events = []
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and isinstance(value.get("event"), str):
            events.append(value)
    return events


def latest_event(events: list[dict], name: str) -> dict | None:
    return next((event for event in reversed(events) if event.get("event") == name), None)


def wait_for_event(log: Path, name: str, process: subprocess.Popen, timeout: float) -> dict | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        event = latest_event(read_events(log), name)
        if event is not None:
            return event
        if process.poll() is not None:
            # Give the serial file a final chance to flush before failing.
            time.sleep(0.2)
            event = latest_event(read_events(log), name)
            if event is not None:
                return event
            return None
        time.sleep(0.5)
    return None


def wait_for_http(url: str, timeout: float) -> dict | None:
    deadline = time.monotonic() + timeout
    last = "not responding"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                value = json.loads(response.read().decode("utf-8"))
                if response.status == 200:
                    return value
                last = f"HTTP {response.status}"
        except Exception as error:
            last = str(error)
        time.sleep(0.25)
    print(f"HTTP readiness failed: {url}: {last}", file=sys.stderr)
    return None


def parse_grub_boot_entry(config: str) -> tuple[str, list[str], str]:
    """Return the first entry's kernel, kernel arguments, and initramfs."""
    kernel: str | None = None
    initrd: str | None = None
    arguments: list[str] = []
    in_entry = False
    for line in config.splitlines():
        stripped = line.strip()
        if stripped.startswith("menuentry "):
            if in_entry:
                break
            in_entry = True
            continue
        if not in_entry or not stripped:
            continue
        if stripped == "}":
            break
        fields = shlex.split(stripped)
        if not fields:
            continue
        if fields[0] in {"linux", "linuxefi"} and len(fields) >= 2:
            kernel = fields[1]
            arguments = fields[2:]
        elif fields[0] in {"initrd", "initrdefi"} and len(fields) == 2:
            initrd = fields[1]
    if not kernel or not initrd:
        raise ValueError("the first GRUB entry has no kernel/initramfs pair")
    # GRUB's trailing -- is a menu delimiter, not a kernel argument.
    arguments = [argument for argument in arguments if argument != "--"]
    return kernel, arguments, initrd


def extract_iso_file(iso: Path, source: str, destination: Path) -> None:
    path = PurePosixPath(source)
    if (not source.startswith("/") or ".." in path.parts or path.name != path.parts[-1]
            or not destination.parent.is_dir()):
        raise ValueError(f"unsafe ISO extraction path: {source}")
    destination.unlink(missing_ok=True)
    result = subprocess.run(
        ["xorriso", "-osirrox", "on", "-indev", str(iso), "-extract", source, str(destination)],
        capture_output=True, text=True, check=False,
    )
    if result.returncode or not destination.is_file():
        raise RuntimeError(f"could not extract {source} from ISO: {result.stderr[-2000:]}")


def direct_ui_boot(iso: Path, output: Path) -> tuple[Path, Path, str]:
    """Reuse the ISO's normal entry, adding only the QEMU test bind flag."""
    directory = output / "direct-boot"
    directory.mkdir(parents=True, exist_ok=True)
    config_path = directory / "grub.cfg"
    extract_iso_file(iso, "/boot/grub/grub.cfg", config_path)
    kernel_source, arguments, initrd_source = parse_grub_boot_entry(
        config_path.read_text(encoding="utf-8"))
    for source in (kernel_source, initrd_source):
        if not source.startswith("/casper/") or ".." in PurePosixPath(source).parts:
            raise ValueError(f"unexpected live boot path: {source}")
    kernel = directory / PurePosixPath(kernel_source).name
    initrd = directory / PurePosixPath(initrd_source).name
    extract_iso_file(iso, kernel_source, kernel)
    extract_iso_file(iso, initrd_source, initrd)
    arguments.append("forge_vm_test=1")
    return kernel, initrd, " ".join(arguments)


def workflow_error(message: str) -> None:
    escaped = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::error title=VM acceptance failed::{escaped}", flush=True)


def monitor_command(socket_path: Path, command: str) -> str:
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(5)
    client.connect(str(socket_path))
    try:
        client.recv(4096)
        client.sendall((command + "\n").encode())
        chunks = []
        while True:
            try:
                chunk = client.recv(4096)
            except socket.timeout:
                break
            if not chunk:
                break
            chunks.append(chunk)
            if len(b"".join(chunks)) > 65536:
                break
        return b"".join(chunks).decode("utf-8", "replace")
    finally:
        client.close()


def run_ui_test(output: Path, base_url: str) -> tuple[int, dict]:
    playwright = REPO_ROOT / "new ui/node_modules/.bin/playwright"
    if not playwright.is_file():
        return 2, {"status": "blocked", "error": f"pinned Playwright is not installed: {playwright}"}
    environment = dict(os.environ)
    environment.update({
        "SZM_PLAYWRIGHT_BASE_URL": base_url,
        "CI": "1",
        "SZM_PLAYWRIGHT_REQUIRE_NATIVE_IDENTITY": "1",
    })
    command = [str(playwright), "test", "tests/e2e/open-example.spec.ts",
               "--retries=0", "--reporter=json"]
    try:
        result = subprocess.run(command, cwd=REPO_ROOT / "new ui", env=environment,
                                capture_output=True, text=True, timeout=300, check=False)
        (output / "ui-playwright.json").write_text(result.stdout, encoding="utf-8")
        (output / "ui-playwright.stderr.log").write_text(result.stderr, encoding="utf-8")
        return result.returncode, {"status": "passed" if result.returncode == 0 else "failed",
                                   "command": command, "returncode": result.returncode,
                                   "base_url": base_url,
                                   "scope": "real React UI in the VM-hosted native Forge server; open/example/edit/save/reopen and corrupt-sample preservation"}
    except subprocess.TimeoutExpired as error:
        (output / "ui-playwright.stderr.log").write_text(str(error), encoding="utf-8")
        return 1, {"status": "failed", "error": "Playwright UI workflow timed out", "command": command}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iso", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--memory-mb", type=int, default=3072)
    parser.add_argument("--ui-test", action="store_true")
    parser.add_argument("--accel", choices=["tcg", "kvm"], default="tcg")
    args = parser.parse_args(argv)
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    iso = args.iso.resolve()
    report: dict[str, object] = {
        "schema": "szm-forge-vm-run/v1", "status": "blocked",
        "iso": str(iso), "iso_sha256": sha256_file(iso) if iso.is_file() else None,
        "virtualization": f"QEMU {args.accel}", "physical_hardware_verified": False,
        "full_acceptance": "incomplete",
    }
    if not iso.is_file():
        report["error"] = "ISO not found"
        write_json(output / "vm-run.json", report)
        return 2
    qemu = shutil.which("qemu-system-x86_64")
    if not qemu:
        report["error"] = "qemu-system-x86_64 is unavailable; VM test not run"
        write_json(output / "vm-run.json", report)
        print(json.dumps(report, indent=2))
        return 2
    if args.ui_test and not (REPO_ROOT / "new ui/node_modules/.bin/playwright").is_file():
        report["error"] = "UI test requested but pinned Playwright is not installed; run npm ci in 'new ui'"
        write_json(output / "vm-run.json", report)
        return 2
    if args.accel == "kvm" and not Path("/dev/kvm").exists():
        report["error"] = "KVM was requested but /dev/kvm is unavailable"
        write_json(output / "vm-run.json", report)
        return 2

    boot_override = None
    if args.ui_test:
        if not shutil.which("xorriso"):
            report["error"] = "xorriso is required to reuse the ISO boot entry for the UI test"
            write_json(output / "vm-run.json", report)
            return 2
        try:
            boot_override = direct_ui_boot(iso, output)
        except Exception as error:
            report["error"] = f"could not prepare the ISO direct-boot UI test: {error}"
            write_json(output / "vm-run.json", report)
            return 2

    qemu_img = shutil.which("qemu-img")
    disk = output / "blank-test-disk.raw"
    if disk.exists():
        disk.unlink()
    if qemu_img:
        subprocess.run([qemu_img, "create", "-f", "raw", str(disk), "64M"], check=True,
                       stdout=subprocess.DEVNULL)
    else:
        with disk.open("wb") as stream:
            stream.truncate(64 * 1024 * 1024)
    disk_before = sha256_file(disk)
    serial = output / "serial.log"
    qemu_log = output / "qemu.log"
    monitor = output / "qemu-monitor.sock"
    for path in (serial, qemu_log, monitor):
        if path.exists():
            path.unlink()
    host_port = free_port() if args.ui_test else None
    command = [
        qemu, "-machine", f"q35,accel={args.accel}", "-cpu", "max",
        "-m", str(args.memory_mb), "-smp", "2", "-boot", "d", "-no-reboot",
    ]
    if boot_override:
        kernel, initrd, append = boot_override
        command += ["-kernel", str(kernel), "-initrd", str(initrd), "-append", append]
    command += [
        "-drive", f"file={iso},media=cdrom,readonly=on,format=raw",
        "-drive", f"file={disk},format=raw,if=virtio",
        "-serial", f"file:{serial}", "-monitor", f"unix:{monitor},server=on,wait=off",
        "-display", "none",
    ]
    if args.ui_test:
        command += [
            "-netdev", f"user,id=net0,restrict=on,hostfwd=tcp:127.0.0.1:{host_port}-10.0.2.15:8000",
            "-device", "e1000,netdev=net0",
        ]
    else:
        command += ["-nic", "none"]
    report["qemu_command"] = command
    report["network"] = ("restricted host test channel only; guest internet restricted"
                         if args.ui_test else "disabled (-nic none)")
    if boot_override:
        kernel, initrd, append = boot_override
        report["direct_boot"] = {
            "source": "first normal GRUB entry extracted from the candidate ISO",
            "kernel": kernel.name, "kernel_sha256": sha256_file(kernel),
            "initrd": initrd.name, "initrd_sha256": sha256_file(initrd),
            "append": append,
        }
    report["attached_test_disk"] = str(disk)
    with qemu_log.open("wb") as log_stream:
        process = subprocess.Popen(command, stdout=log_stream, stderr=subprocess.STDOUT)
    boot_event = None
    ui_result: dict | None = None
    try:
        boot_event = wait_for_event(serial, "forge_ready", process, args.timeout)
        if boot_event is None:
            report["error"] = f"normal Forge launch did not become ready within {args.timeout}s"
            report["serial_tail"] = serial.read_text(encoding="utf-8", errors="replace")[-16000:] if serial.exists() else ""
        elif args.ui_test:
            base_url = f"http://127.0.0.1:{host_port}"
            status = wait_for_http(base_url + "/api/status", 60)
            if status is None:
                report["error"] = "restricted host test channel did not reach the native API"
            else:
                ui_rc, ui_result = run_ui_test(output, base_url)
                report["ui_test"] = ui_result
                if ui_rc != 0:
                    report["error"] = "real UI workflow failed"
    finally:
        screenshot = output / "workspace-screen.ppm"
        if monitor.exists() and process.poll() is None:
            try:
                monitor_command(monitor, f"screendump {screenshot}")
                report["screenshot"] = str(screenshot)
            except OSError as error:
                report["screenshot_error"] = str(error)
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        events = read_events(serial)
        report.setdefault(
            "serial_tail",
            serial.read_text(encoding="utf-8", errors="replace")[-16000:] if serial.exists() else "",
        )
        report["qemu_tail"] = qemu_log.read_text(encoding="utf-8", errors="replace")[-8000:]
        cad_event = latest_event(events, "cad_ready")
        hardware_event = latest_event(events, "hardware_detected")
        identity_event = latest_event(events, "forge_identity_verified")
        identity_commit = identity_event.get("commit") if identity_event else None
        cad_ready = bool(cad_event and cad_event.get("health", {}).get("step_capable") is True)
        hardware_ready = bool(hardware_event and hardware_event.get("architecture") == "x86_64")
        identity_ready = bool(
            identity_event and isinstance(identity_commit, str) and len(identity_commit) == 40
            and all(character in "0123456789abcdef" for character in identity_commit)
        )
        ui_passed = (ui_result or {}).get("status") == "passed"
        disk_after = sha256_file(disk)
        unchanged = disk_before == disk_after
        report["test_disk_unchanged"] = unchanged
        report["test_disk_sha256_before"] = disk_before
        report["test_disk_sha256_after"] = disk_after
        report["events"] = events
        ui_check = dict(ui_result or {"status": "not_run"})
        ui_check["passed"] = ui_passed
        report["checks"] = {
            "automatic_forge_launch": {"passed": boot_event is not None},
            "exact_cad_ready": {"passed": cad_ready,
                                "health": cad_event.get("health") if cad_event else None},
            "hardware_detected": {"passed": hardware_ready, "hardware": hardware_event},
            "native_ui_identity": {"passed": identity_ready, "commit": identity_commit},
            "offline_boot": {"passed": boot_event is not None and not args.ui_test,
                             "mode": "no network interface" if not args.ui_test else "restricted test channel"},
            "real_ui_open_edit_save_reopen": ui_check,
            "attached_disk_unchanged": {"passed": unchanged},
        }
        passed = all((boot_event is not None, unchanged, cad_ready, hardware_ready,
                      identity_ready, not args.ui_test or ui_passed))
        if not passed and not report.get("error"):
            report["error"] = "required CAD, hardware, identity, or UI evidence is missing"
        report["status"] = "passed" if passed else "failed"
        # QEMU is not physical hardware; never turn this run into a full claim.
        report["full_acceptance"] = "incomplete"
        write_json(output / "vm-run.json", report)
        write_json(output / "acceptance.json", {
            "schema": "szm-forge-vm-acceptance/v1", "status": report["status"],
            "full_acceptance": report["full_acceptance"], "checks": report["checks"],
            "events": events, "physical_hardware_verified": False,
        })
    if report["status"] != "passed":
        detail = str(report.get("error", "VM acceptance failed"))
        if report.get("serial_tail"):
            detail += "\nSerial tail:\n" + str(report["serial_tail"])
        if report.get("qemu_tail"):
            detail += "\nQEMU tail:\n" + str(report["qemu_tail"])
        workflow_error(detail[-12000:])
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
