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
import base64
import hashlib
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

from os_common import OS_DIR, REPO_ROOT, release_input, sha256_file, write_json
from installed import verify_installed
from identity import check_cad, check_status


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


def matches_identity(event, app):
    return bool(event and event.get("commit") == app["commit"]
                and event.get("ui_commit") == app["commit"]
                and event.get("version") == app["version"]
                and event.get("ui_sha256") == app["ui_sha256"])


def firmware_options(output, firmware):
    if firmware == "bios":
        bios = Path("/usr/share/seabios/bios-256k.bin")
        return ["-bios", str(bios)], {"type": firmware, "sha256": sha256_file(bios)}
    code = Path("/usr/share/OVMF/OVMF_CODE_4M.fd")
    template = code.with_name("OVMF_VARS_4M.fd")
    variables = output / "guest-vars.fd"
    shutil.copyfile(template, variables)
    return ["-drive", f"if=pflash,format=raw,unit=0,readonly=on,file={code}",
            "-drive", f"if=pflash,format=raw,unit=1,file={variables}"], {
        "type": firmware, "sha256": sha256_file(code), "variables_sha256": sha256_file(template)}


def process_metrics(pid):
    result = {}
    try:
        base = Path(f"/proc/{pid}")
        for entry in (base / "status").read_text().splitlines():
            if entry.startswith("VmHWM:"):
                result["peak_rss_kib"] = int(entry.split()[1])
        for entry in (base / "io").read_text().splitlines():
            key, value = entry.split(":")
            if key in ("read_bytes", "write_bytes"):
                result[key] = int(value)
        stat = (base / "stat").read_text().rsplit(")", 1)[1].split()
        result["cpu_seconds"] = (int(stat[11]) + int(stat[12])) / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError):
        pass
    return result


def independent_ui(base_url, app):
    status = wait_for_http(base_url + "/api/status", 60)
    if not status:
        raise ValueError("restricted test channel did not reach native API")
    observed = check_status(status, app)
    with urllib.request.urlopen(base_url + "/", timeout=30) as reply:
        if hashlib.sha256(reply.read()).hexdigest() != app["ui_sha256"]:
            raise ValueError("served UI bytes differ from approved build")
    return observed


def guide_project(x_mm):
    """Synthetic guide stop. POS X is in mm, the adjustable body stores metres."""
    return dict(version=1, savedAt=1, members=[], parts=[], customMaterials=[],
                project=dict(projectName="Guide stop", materialId="MAT-STEEL-STRUCT",
                             material="Structural Steel", hasFurniture=False,
                             furnitureType=None, loadKg=0, aiImproved=False),
                bodyParts=[
                    dict(id="plate-001", name="Mounting plate", type="plate", lengthUnit="mm",
                         position=dict(x=0, y=0, z=0), size=dict(x=160, y=8, z=60), materialId="m1"),
                    dict(id="stop-002", name="Adjustable stop", type="box", lengthUnit="m",
                         position=dict(x=x_mm / 1000, y=0.014, z=0),
                         size=dict(x=0.018, y=0.02, z=0.04), materialId="m2")],
                bodyJoints=[dict(id="assembly-link", type="bolt", partAId="plate-001",
                                 partBId="stop-002", position=dict(x=0.026, y=0.004, z=0), size=0.006)])


def guide_parts(raw, x_mm):
    doc = json.loads(raw)
    expected = guide_project(x_mm)
    for field in ("version", "project", "bodyParts", "bodyJoints"):
        if doc.get(field) != expected[field]:
            raise ValueError(f"guide {field} changed at {x_mm} mm")
    return doc["bodyParts"]


def guide_cycle(base_url, directory, output, reopen):
    """Real guest-served UI, fresh host Chromium profiles and host-side ZERO storage.

    Only qualify.py creates this private synthetic directory. It is never
    guest-writable. Damage is confined to the second test revision we just made.
    """
    from project_store import recover, save
    started = time.monotonic()
    evidence = {"storage": "host-project-store"}

    def through_forge(data, before, after):
        command = ["node", str(OS_DIR / "workspace.cjs"), base_url, "guide", str(before), str(after)]
        result = json.loads(subprocess.check_output(command, input=data, timeout=180))
        raw = base64.b64decode(result["raw"], validate=True)
        guide_parts(raw, after)
        if before != after:
            capture = base64.b64decode(result["png"], validate=True)
            if not capture.startswith(b"\x89PNG\r\n\x1a\n") or len(capture) > 4 * 1024**2:
                raise ValueError("invalid guide capture")
            write_json(output / "assembly-screen.json", {"mime": "image/png", "base64": result["png"]})
            evidence["capture_sha256"] = hashlib.sha256(capture).hexdigest()
        return raw

    if not reopen:
        edited = through_forge(json.dumps(guide_project(26)).encode(), 26, 40)
        save(directory, edited)
    first, original = recover(directory)
    if not reopen and original != edited:
        raise ValueError("guide save changed the exported bytes")
    evidence.update(first_sha256=sha256_file(first), parts=guide_parts(original, 40))
    if reopen:
        edited = through_forge(original, 40, 55)
        second = save(directory, edited)
        if recover(directory) != (second, edited):
            raise ValueError("guide second revision missing")
        reopened = through_forge(second.read_bytes(), 55, 55)
        evidence.update(second_sha256=sha256_file(second), second_parts=guide_parts(reopened, 55))
        # Valid JSON with different bytes must fail the snapshot digest check.
        second.write_bytes(json.dumps(guide_project(26)).encode())
        previous, raw = recover(directory)
        if (previous, raw) != (first, original):
            raise ValueError("guide recovery did not select the last intact save")
        through_forge(raw, 40, 40)
        evidence["fallback_sha256"] = sha256_file(previous)
    evidence["seconds"] = round(time.monotonic() - started, 3)
    return evidence


def send_fixture(folder, name, raw):
    """Publish complete synthetic input only in qualify.py's private shared directory."""
    temporary = folder / ".incoming"
    with temporary.open("xb") as stream:
        stream.write(raw)
        os.fchmod(stream.fileno(), 0o644)  # guest UID differs from host
    temporary.rename(folder / name)


def workspace_cycle(base_url, folder, serial, process, reopen):
    from project_store import recover, read_project

    def browser(operation, data=b""):
        command = ["node", str(OS_DIR / "workspace.cjs"), base_url, operation]
        return json.loads(subprocess.check_output(command, input=data, timeout=180))

    def verify_guest(event, expected):
        report = wait_for_event(serial, event, process, 45)
        recovered, raw = recover(folder)
        if not report or report["name"] != recovered.name or raw != expected:
            raise ValueError(f"guest and host disagree at {event}")
        return recovered.name

    if not reopen:
        result = browser("save")
        edited = base64.b64decode(result.pop("raw"), validate=True)
        send_fixture(folder, "edited.json", edited)
        result["first"] = verify_guest("snapshot_saved", edited)
        exit_event = wait_for_event(serial, "fixture_exit", process, 45)
        if not exit_event or exit_event["code"] != -9:
            raise ValueError("missing unexpected exit proof")
        return result

    original = read_project(folder / "edited.json")
    first = verify_guest("snapshot_reopened", original)
    result = browser("open", original)
    edit = browser("edit", original)
    second = base64.b64decode(edit["raw"], validate=True)
    send_fixture(folder, "again.json", second)
    name = verify_guest("snapshot_resaved", second)
    checked = browser("verify", recover(folder, name)[1])
    if checked["parts"] != edit["parts"] or first == name:
        raise ValueError("second edit did not persist")
    # Add a third revision with intact JSON but the wrong digest. Never
    # truncate or unlink a real save, even on this isolated test share.
    damaged = "000000000003" + name[12:]
    send_fixture(folder, damaged, original)
    (folder / "check-fallback").touch(exist_ok=False)
    fallback = verify_guest("snapshot_fallback", second)
    if fallback != name or browser("verify", recover(folder)[1])["parts"] != checked["parts"]:
        raise ValueError("incorrect recovery from damaged newest cube")
    result.update(first=first, second=name, damaged=damaged, fallback=fallback, second_parts=checked["parts"])
    return result


def main(argv: list[str] | None = None, *, verified=None, workspace=None, guide=None, reopen=False) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iso", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--memory-mb", type=int, default=3072)
    parser.add_argument("--ui-test", action="store_true")
    parser.add_argument("--accel", choices=["tcg", "kvm"], default="tcg")
    parser.add_argument("--firmware", choices=["bios", "uefi"], default="bios")
    parser.add_argument("--interrupt", action="store_true")
    parser.add_argument("--app-archive", type=Path)
    args = parser.parse_args(argv)
    if args.ui_test and (args.firmware != "bios" or args.interrupt):
        parser.error("direct UI diagnostics cannot stand in for firmware or recovery")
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

    app = release_input()["application"]
    try:
        if verified is None:
            archive = args.app_archive or iso.parent / "application/szm-forge-linux-x86_64.tar.gz"
            verified = {"sha256": report["iso_sha256"], "installed": verify_installed(iso, archive)}
        if verified["sha256"] != report["iso_sha256"] or verified["installed"]["approved_application"] != app:
            raise ValueError("host verification is for a different candidate")
        report["installed"] = verified["installed"]
        fw_args, report["firmware"] = firmware_options(output, args.firmware)
    except Exception as error:
        report["error"] = f"host verification or firmware unavailable: {error}"
        write_json(output / "vm-run.json", report)
        return 2
    report["boot_path"] = "direct-diagnostic" if args.ui_test else "firmware"
    report["qemu_version"] = subprocess.check_output([qemu, "--version"], text=True).splitlines()[0]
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
    command += fw_args + ["-vga", "std"]
    if boot_override:
        kernel, initrd, append = boot_override
        if workspace:
            append += " forge_workspace_test=1"
            command += ["-virtfs", f"local,path={workspace},mount_tag=zero-test,security_model=mapped-xattr,id=project"]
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
    report["recovery"] = "not requested"
    if args.interrupt:
        first_start = time.monotonic()
        with (output / "interrupted.log").open("wb") as first_log:
            first = subprocess.Popen(command, stdout=first_log, stderr=subprocess.STDOUT)
            try:
                event = wait_for_event(serial, "cad_starting", first, args.timeout)
            finally:
                first.kill()
                first.wait(timeout=15)
        if not event or latest_event(read_events(serial), "forge_ready"):
            report.update(status="failed", error="could not interrupt during CAD startup")
            write_json(output / "vm-run.json", report)
            return 1
        serial.rename(output / "interrupted-serial.log")
        report["interrupted_at_seconds"] = time.monotonic() - first_start
        report["recovery"] = "interrupted; restart attempted"
    started = time.monotonic()
    with qemu_log.open("wb") as log_stream:
        process = subprocess.Popen(command, stdout=log_stream, stderr=subprocess.STDOUT)
    boot_event = None
    ui_result: dict | None = None
    try:
        boot_event = wait_for_event(serial, "forge_ready", process, args.timeout)
        report["workspace_seconds"] = round(time.monotonic() - started, 3) if boot_event else None
        report["qemu_at_readiness"] = process_metrics(process.pid)
        if boot_event is None:
            report["error"] = f"normal Forge launch did not become ready within {args.timeout}s"
            report["serial_tail"] = serial.read_text(encoding="utf-8", errors="replace")[-16000:] if serial.exists() else ""
        elif args.ui_test:
            base_url = f"http://127.0.0.1:{host_port}"
            report["host_http_identity"] = independent_ui(base_url, app)
            if reopen:
                ui_rc, ui_result = 0, {"status": "passed", "scope": "persistent recovery UI"}
            else:
                ui_rc, ui_result = run_ui_test(output, base_url)
            report["ui_test"] = ui_result
            if ui_rc != 0:
                report["error"] = "real UI workflow failed"
            elif workspace:
                # The first cube save intentionally kills Forge, so export the guide first.
                if guide and not reopen:
                    assembly = guide_cycle(base_url, guide, output, False)
                report["workspace"] = workspace_cycle(base_url, workspace, serial, process, reopen)
                if guide:
                    if reopen:
                        assembly = guide_cycle(base_url, guide, output, True)
                    report["workspace"]["assembly"] = assembly
        if boot_event:
            if not args.ui_test:
                if not wait_for_event(serial, "idle_sample", process, 30):
                    report["error"] = "no post-launch idle sample"
            else:
                time.sleep(3)
            report["qemu_end"] = process_metrics(process.pid)
            elapsed = time.monotonic() - started
            if "cpu_seconds" in report["qemu_end"]:
                report["mean_qemu_cpu_percent_one_core"] = round(report["qemu_end"]["cpu_seconds"] * 100 / elapsed, 2)
    except Exception as error:
        report["error"] = str(error)
    finally:
        screenshot = output / "workspace-screen.ppm"
        if monitor.exists() and process.poll() is None:
            try:
                monitor_command(monitor, f"screendump {screenshot}")
                report["screenshot"] = str(screenshot)
            except OSError as error:
                report["screenshot_error"] = str(error)
        if process.poll() is not None:
            report["error"] = f"QEMU exited prematurely with status {process.returncode}"
        else:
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
        try:
            check_cad(cad_event["health"], app)
            cad_ready = True
        except (KeyError, TypeError, ValueError):
            cad_ready = False
        hardware_ready = bool(hardware_event and hardware_event.get("architecture") == "x86_64"
                              and hardware_event.get("firmware") == args.firmware
                              and hardware_event.get("os_commit") == verified["installed"]["os_source_commit"]
                              and isinstance(hardware_event.get("uid"), int) and hardware_event["uid"] > 0
                              and hardware_event.get("display", "unset") != "unset")
        identities = [event for event in events if event["event"] == "forge_identity_verified"]
        identity_ready = len(identities) == 1 and matches_identity(identity_event, app)
        sequence = ("hardware_detected", "cad_starting", "cad_ready", "forge_starting",
                    "forge_identity_verified", "forge_ready")
        ordered = [e["event"] for e in events if e["event"] in sequence] == list(sequence)
        if ordered:
            def duration(a, b):
                return round(latest_event(events, b)["uptime"] - latest_event(events, a)["uptime"], 3)
            report["guest_seconds"] = {"boot_to_session": hardware_event["uptime"],
                                       "cad_startup": duration("cad_starting", "cad_ready"),
                                       "application_startup": duration("forge_starting", "forge_ready")}
        healthy = bool(ordered and boot_event and boot_event.get("cad_ready") is True
                       and (not latest_event(events, "recovery")
                            or (workspace and not reopen and report.get("workspace"))))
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
            "automatic_forge_launch": {"passed": healthy},
            "exact_cad_ready": {"passed": cad_ready,
                                "health": cad_event.get("health") if cad_event else None},
            "hardware_detected": {"passed": hardware_ready, "hardware": hardware_event},
            "native_ui_identity": {"passed": identity_ready, "commit": identity_commit},
            "offline_boot": {"passed": boot_event is not None and not args.ui_test,
                             "mode": "no network interface" if not args.ui_test else "restricted test channel"},
            "real_ui_open_edit_save_reopen": ui_check,
            "attached_disk_unchanged": {"passed": unchanged},
        }
        passed = all((healthy, not report.get("error"), unchanged, cad_ready, hardware_ready,
                      identity_ready, not args.ui_test or ui_passed))
        if not passed and not report.get("error"):
            report["error"] = "required CAD, hardware, identity, or UI evidence is missing"
        if args.interrupt and passed:
            report["recovery"] = "passed"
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
