#!/usr/bin/env python3
"""Small SZM Forge live-session supervisor and recovery UI.

Normal mode is a graphical, unprivileged session. Acceptance mode is enabled
only by the forge_acceptance=1 boot parameter and writes structured evidence;
it never substitutes simulated engineering values for application responses.
"""
from __future__ import annotations

import json
import tempfile
import project_store
import snapshot_dialog
from identity import check_cad, check_status, inventory
import os
from pathlib import Path
import platform
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

APP_ROOT = Path(os.environ.get("SZM_FORGE_ROOT", "/opt/szm-forge/current"))
PROFILE = Path(os.environ.get("SZM_FORGE_PROFILE_DIR", str(Path.home() / ".local/share/szm-forge-live")))
BRANDING_PATH = Path("/etc/szm-forge/branding.json")
OS_RELEASE_PATH = Path("/etc/szm-forge/os-release.json")
CAD_URL = "http://127.0.0.1:8010"
FORGE_URL = "http://127.0.0.1:8000"
ACCEPTANCE = os.environ.get("SZM_FORGE_ACCEPTANCE") == "1"


def emit(event: str, **fields: object) -> None:
    record = {"uptime": time.monotonic(), "event": event, "timestamp": time.time(), **fields}
    line = json.dumps(record, sort_keys=True)
    print(line, flush=True)
    # Serial output is diagnostics only; it does not open a user terminal.
    if Path("/dev/ttyS0").exists():
        try:
            fd = os.open("/dev/ttyS0", os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK)
            try:
                os.write(fd, (line + "\n").encode("utf-8", "replace"))
            finally:
                os.close(fd)
        except OSError:
            pass


def request_json(url: str, *, method: str = "GET", payload: dict | None = None,
                 timeout: float = 5) -> tuple[int, object]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read().decode("utf-8"))
        except Exception:
            return error.code, {"error": str(error)}


def request_bytes(url: str, timeout: float = 10) -> bytes:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return response.read()


def wait_for_url(url: str, process: subprocess.Popen, timeout: float) -> tuple[bool, object]:
    deadline = time.monotonic() + timeout
    last: object = "not responding"
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return False, f"process exited with {process.returncode}"
        try:
            status, value = request_json(url, timeout=2)
            if status == 200:
                return True, value
            last = f"HTTP {status}: {value}"
        except Exception as error:
            last = str(error)
        time.sleep(0.25)
    return False, last


class ForgeShell:
    def __init__(self) -> None:
        self.branding = json.loads(BRANDING_PATH.read_text(encoding="utf-8"))
        self.os_release = json.loads(OS_RELEASE_PATH.read_text(encoding="utf-8"))
        self.app = self.os_release["approved_application"]
        self.deadline = 0.0
        self.expected_app_commit = self.os_release["application_source_commit"]
        self.cad: subprocess.Popen | None = None
        self.forge: subprocess.Popen | None = None
        self.cad_ready = False
        self.forge_ready = False
        self.shutting_down = False
        self.root = None
        self.status_label = None
        self.detail_label = None
        self.hardware: dict[str, object] = {}
        self.logs = PROFILE / "logs"
        self.logs.mkdir(parents=True, exist_ok=True)
        self.export_dir = Path(os.environ.get("SZM_EXPORT_DIR", str(PROFILE / "exports")))
        self.export_dir.mkdir(parents=True, exist_ok=True)
        self.write_export_config(self.export_dir)

    def write_export_config(self, directory: Path) -> None:
        # WebKitGTK uses the XDG user-dirs file for browser downloads. The
        # directory is selected explicitly in the welcome/settings UI; the
        # default is temporary and the UI says that its contents are lost.
        config = PROFILE / "config"
        config.mkdir(parents=True, exist_ok=True)
        value = str(directory.resolve()).replace("\\", "\\\\").replace('"', '\\"')
        (config / "user-dirs.dirs").write_text(
            f'XDG_DOWNLOAD_DIR="{value}"\nXDG_DOCUMENTS_DIR="{value}"\n', encoding="utf-8")
        emit("export_directory", default=directory == PROFILE / "exports")

    def detect_hardware(self) -> None:
        cpu = "unknown"
        try:
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
                if line.startswith("model name"):
                    cpu = line.split(":", 1)[1].strip()
                    break
        except OSError:
            pass
        memory = "unknown"
        try:
            for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
                if line.startswith("MemTotal:"):
                    memory = line.split(":", 1)[1].strip()
                    break
        except OSError:
            pass
        self.hardware = {
            "cpu": cpu, "memory": memory, "kernel": platform.release(),
            "architecture": platform.machine(), "dri_devices": sorted(
                path.name for path in Path("/dev/dri").glob("*")) if Path("/dev/dri").exists() else [],
            "display": os.environ.get("DISPLAY", "unset"),
            "firmware": "uefi" if Path("/sys/firmware/efi").exists() else "bios",
            "uid": os.getuid(), "software": os.getenv("LIBGL_ALWAYS_SOFTWARE") == "1",
            "os_commit": self.os_release["os_source_commit"],
            "free_bytes": shutil.disk_usage(PROFILE).free,
            "optional_ai": (APP_ROOT.parent / "venvs/ai/bin/python").is_file(),
        }
        emit("hardware_detected", **self.hardware)

    def start_cad(self) -> None:
        if self.cad and self.cad.poll() is None:
            return
        environment = dict(os.environ)
        environment["PYTHONPATH"] = f"{APP_ROOT}:{APP_ROOT / 'ai_service'}"
        environment["SZM_CAD_DOCUMENT_DIR"] = str(PROFILE / "cad-documents")
        self.deadline = time.monotonic() + 240
        log = (self.logs / "cad.log").open("ab")
        self.cad = subprocess.Popen([
            str(APP_ROOT.parent / "venvs/cad-exact/bin/uvicorn"),
            "cad_service.main:app", "--host", "127.0.0.1", "--port", "8010",
        ], cwd=PROFILE, env=environment, stdout=log, stderr=subprocess.STDOUT,
           start_new_session=True)
        emit("cad_starting", pid=self.cad.pid)

    def launch_forge(self) -> None:
        if self.forge and self.forge.poll() is None:
            return
        if not self.cad_ready:
            self.show_recovery("Exact CAD is unavailable. Restart local services to retry.")
            return
        self.deadline = time.monotonic() + 120
        environment = dict(os.environ)
        environment.pop("SZM_UI_DEV", None)
        environment["SZM_UI_DIST"] = str(APP_ROOT / "ui")
        environment.setdefault("SZM_API_HOST", "127.0.0.1")
        environment.setdefault("SZM_API_PORT", "8000")
        log = (self.logs / "forge.log").open("ab")
        self.forge = subprocess.Popen([str(APP_ROOT / "run-desktop.sh")], cwd=PROFILE,
                                      env=environment, stdout=log, stderr=subprocess.STDOUT,
                                      start_new_session=True)
        self.forge_ready = False
        emit("forge_starting", pid=self.forge.pid)
        if ACCEPTANCE:
            ready, value = wait_for_url(FORGE_URL + "/api/status", self.forge, 90)
            if not ready:
                raise RuntimeError(f"Forge did not become ready: {value}")
            self.forge_ready = True
            self.verify_identity(value)
        elif self.root:
            self.root.after(250, self.poll_forge)

    def verify_identity(self, status: dict) -> None:
        fields = check_status(status, self.app)
        emit("forge_identity_verified", **fields)

    def begin(self):
        self.cad_ready = self.forge_ready = False
        try:
            if os.geteuid() == 0 or self.hardware["architecture"] != "x86_64":
                raise ValueError("A non-root x86_64 session is required.")
            if shutil.disk_usage(PROFILE).free < 64 * 1024**2:
                raise ValueError("Free at least 64 MiB in the session before restarting.")
            if self.expected_app_commit != self.app["commit"] or inventory(APP_ROOT) != self.os_release["inventory"]:
                raise ValueError("Application files changed. Restart from a verified image.")
            self.status_label.configure(text="Starting the local exact CAD service…", foreground="#e5e7eb")
            self.start_cad()
            self.root.after(500, self.poll_cad)
        except (OSError, ValueError, KeyError) as error:
            self.show_recovery(str(error))

    def poll_cad(self):
        if self.shutting_down or self.cad_ready:
            return
        if not self.cad or self.cad.poll() is not None or time.monotonic() > self.deadline:
            self.show_recovery("Local CAD stopped or timed out. Check diagnostics and restart services.")
            return
        try:
            status, health = request_json(CAD_URL + "/cad/health", timeout=2)
            if status == 200:
                check_cad(health, self.app)
                self.cad_ready = True
                emit("cad_ready", health=health)
                self.status_label.configure(text="Opening the verified engineering workspace…")
                self.launch_forge()
                return
        except (ValueError, TypeError, KeyError, AttributeError):
            self.show_recovery("CAD identity check failed. Boot a verified image.")
            return
        except OSError:
            if self.cad_ready:
                self.show_recovery("Could not launch Forge. Check the application files.")
                return
        self.root.after(500, self.poll_cad)

    def poll_forge(self):
        if self.shutting_down or not self.forge or self.forge_ready:
            return
        if self.forge.poll() is not None or time.monotonic() > self.deadline:
            self.show_recovery("Forge stopped or timed out. Check diagnostics and restart services.")
            return
        try:
            status, value = request_json(FORGE_URL + "/api/status", timeout=2)
            if status == 200:
                self.verify_identity(value)
                self.forge_ready = True
                emit("forge_ready", url=FORGE_URL, cad_ready=self.cad_ready,
                     resources=self.resources())
                self.status_label.configure(text="Exact CAD and Forge are ready.")
                # Keep recovery reachable through the window switcher after startup.
                self.root.lower()
                self.root.after(2000, self.monitor)
                self.root.after(5000, self.idle_sample)
                if "forge_workspace_test=1" in Path("/proc/cmdline").read_text().split():
                    self.root.after(250, self.fixture)
                return
        except (ValueError, TypeError, KeyError, AttributeError):
            self.stop_process(self.forge)
            self.show_recovery("Forge or UI identity check failed. Restart from verified media.")
            return
        except OSError:
            pass
        self.root.after(500, self.poll_forge)

    def idle_sample(self):
        if self.forge_ready and self.cad_ready:
            emit("idle_sample", resources=self.resources())

    def resources(self):
        def field(path, name):
            try:
                for line in Path(path).read_text().splitlines():
                    if line.startswith(name + ":"):
                        return int(line.split()[1])
            except OSError:
                return None
        return {"cad_rss_kib": field(f"/proc/{self.cad.pid}/status", "VmRSS"),
                "forge_rss_kib": field(f"/proc/{self.forge.pid}/status", "VmRSS"),
                "available_kib": field("/proc/meminfo", "MemAvailable")}

    def monitor(self):
        if self.shutting_down or not self.forge_ready:
            return
        for proc, label in ((self.cad, "CAD"), (self.forge, "Forge")):
            if proc.poll() is not None:
                self.show_recovery(f"{label} stopped. Export any open work before restarting services.")
                return
        self.root.after(2000, self.monitor)

    def make_window(self):
        import tkinter as tk
        from tkinter import ttk
        self.tk = tk
        self.ttk = ttk
        self.root = tk.Tk()
        self.root.title(self.branding["OS_DISPLAY_NAME"])
        self.root.geometry("1100x700")
        self.root.configure(bg=self.branding["OS_THEME"]["background"])
        self.root.protocol("WM_DELETE_WINDOW", self.request_exit)
        return self.root

    def build_splash(self) -> None:
        self.make_window()
        root = self.root
        frame = self.ttk.Frame(root, padding=36)
        frame.pack(fill="both", expand=True)
        try:
            logo_path = APP_ROOT / self.branding["OS_LOGO"]
            logo = self.tk.PhotoImage(file=str(logo_path))
            self.logo = logo
            self.tk.Label(frame, image=logo, background=self.branding["OS_THEME"]["background"]).pack()
        except Exception:
            pass
        self.tk.Label(frame, text=self.branding["OS_DISPLAY_NAME"],
                      foreground=self.branding["OS_THEME"]["accent"],
                      background=self.branding["OS_THEME"]["background"],
                      font=("Sans", 28, "bold")).pack(pady=(18, 4))
        self.tk.Label(frame, text=f"Live engineering environment · {self.branding['OS_VERSION']}",
                      foreground=self.branding["OS_THEME"]["text"],
                      background=self.branding["OS_THEME"]["background"]).pack()
        self.status_label = self.tk.Label(frame, text="Detecting hardware and preparing local services…",
                                          foreground=self.branding["OS_THEME"]["text"],
                                          background=self.branding["OS_THEME"]["background"])
        self.status_label.pack(pady=18)
        self.detail_label = self.tk.Label(frame, justify="left", wraplength=950,
                                          text="Temporary session. Export work before shutdown. No internal disk is mounted.\nOptional AI and remote solvers are unavailable in this offline image.",
                                          foreground=self.branding["OS_THEME"]["text"],
                                          background=self.branding["OS_THEME"]["background"])
        self.detail_label.pack(pady=8)
        buttons = self.ttk.Frame(frame)
        buttons.pack(pady=12)
        self.retry = self.ttk.Button(buttons, text="Restart services", command=self.restart_workspace)
        self.retry.pack(side="left", padx=6)
        self.ttk.Button(buttons, text="Export diagnostics", command=self.export_diagnostics).pack(side="left", padx=6)
        self.ttk.Button(buttons, text="Project snapshots", command=self.snapshots).pack(side="left", padx=6)
        root.bind("<Control-Shift-S>", lambda _: self.snapshots())
        self.ttk.Button(buttons, text="Choose export folder", command=self.choose_export_folder).pack(side="left", padx=6)
        self.ttk.Button(buttons, text="Settings / diagnostics", command=self.show_settings).pack(side="left", padx=6)
        self.ttk.Button(buttons, text="End session", command=self.request_exit).pack(side="left", padx=6)
        self.retry.configure(state="disabled")
        if os.environ.get("SZM_FORGE_RECOVERY") == "1":
            self.show_recovery("Recovery mode. Export diagnostics or restart services when ready.")
        else:
            self.root.after(250, self.begin)

    def fixture(self, step="initial"):
        """Exchange only a fixed test file on an opt-in QEMU share, as the live user."""
        folder = Path("/run/zero-fixture")
        try:
            if not folder.is_mount():
                raise ValueError("Missing test share")
            if (folder / "reopen").exists():
                if step == "initial":
                    name, _ = project_store.recover(folder)
                    emit("snapshot_reopened", name=name.name)
                    step = "second"
                elif step == "second" and (folder / "again.json").exists():
                    name = project_store.save(folder, project_store.read_project(folder / "again.json"))
                    emit("snapshot_resaved", name=name.name)
                    step = "fallback"
                elif step == "fallback" and (folder / "check-fallback").exists():
                    name, _ = project_store.recover(folder)
                    emit("snapshot_fallback", name=name.name)
                    return
                self.root.after(500, self.fixture, step)
                return
            incoming = folder / "edited.json"
            if incoming.exists():
                name = project_store.save(folder, project_store.read_project(incoming))
                emit("snapshot_saved", name=name.name)
                # Only this disposable test boot deliberately crashes its own child.
                self.forge.kill()
                self.forge.wait(timeout=10)
                emit("fixture_exit", code=self.forge.returncode)
                return
            self.root.after(500, self.fixture)
        except Exception as exc:
            emit("fixture_failed", reason=str(exc))

    def snapshots(self):
        snapshot_dialog.show(self)

    def choose_export_folder(self) -> None:
        from tkinter import filedialog
        selected = filedialog.askdirectory(title="Choose a project export folder",
                                           initialdir=str(self.export_dir))
        if selected:
            candidate = Path(selected)
            if not candidate.is_dir() or not os.access(candidate, os.W_OK):
                self.detail_label.configure(text="Choose a writable directory that is still mounted.")
                return
            self.write_export_config(candidate)
            self.export_dir = candidate
            if self.detail_label:
                self.detail_label.configure(text=f"Project exports will use: {self.export_dir}\n{snapshot_dialog.storage_status(candidate)}")

    def show_recovery(self, message: str) -> None:
        if ACCEPTANCE or not self.root:
            return
        self.root.deiconify()
        if self.status_label:
            self.status_label.configure(text=message, foreground="#f87171")
        if self.detail_label:
            self.detail_label.configure(text=f"Forge log: {self.logs / 'forge.log'}\nCAD log: {self.logs / 'cad.log'}")
        self.cad_ready = self.forge_ready = False
        self.retry.configure(state="normal")
        emit("recovery", cad_running=bool(self.cad and self.cad.poll() is None))

    def export_diagnostics(self):
        try:
            fd, path = tempfile.mkstemp(dir=self.export_dir, prefix="zero-diagnostics-", suffix=".json")
            with os.fdopen(fd, "w") as stream:
                safe = {key: self.hardware[key] for key in (
                    "architecture", "memory", "kernel", "firmware", "software", "os_commit",
                    "free_bytes", "optional_ai") if key in self.hardware}
                json.dump({"hardware": safe, "application": self.expected_app_commit,
                           "cad_ready": self.cad_ready, "forge_ready": self.forge_ready}, stream, indent=2)
            self.detail_label.configure(text=f"Diagnostics saved to {path}. Project data and raw logs excluded.")
        except OSError:
            self.detail_label.configure(text="Cannot write diagnostics. Choose a writable export folder.")

    def show_settings(self) -> None:
        if not self.root:
            return
        window = self.tk.Toplevel(self.root)
        window.title("System settings and diagnostics")
        window.geometry("760x560")
        frame = self.ttk.Frame(window, padding=18)
        frame.pack(fill="both", expand=True)
        self.ttk.Label(frame, text="Display (X11 / Mesa)").pack(anchor="w")
        display = self.tk.Text(frame, height=7, width=80)
        display.pack(fill="x", pady=4)
        try:
            display.insert("1.0", subprocess.run(["xrandr", "--query"], capture_output=True, text=True).stdout)
        except OSError as error:
            display.insert("1.0", str(error))
        self.ttk.Label(frame, text="Keyboard layout (for example us, de, in)").pack(anchor="w", pady=(8, 0))
        layout = self.ttk.Entry(frame)
        layout.pack(fill="x")
        self.ttk.Button(frame, text="Apply keyboard layout", command=lambda: self.apply_keyboard(layout.get())).pack(anchor="w", pady=4)
        self.ttk.Button(frame, text="Apply mouse acceleration", command=lambda: self.apply_mouse()).pack(anchor="w")
        self.ttk.Button(frame, text="Choose project export folder", command=self.choose_export_folder).pack(anchor="w", pady=4)
        self.ttk.Label(frame, text="Build and resources").pack(anchor="w", pady=(8, 0))
        info = self.tk.Text(frame, height=12, width=80)
        info.pack(fill="both", expand=True)
        identity = (APP_ROOT / "BUILD-IDENTITY.txt").read_text(encoding="utf-8") if (APP_ROOT / "BUILD-IDENTITY.txt").exists() else "unavailable"
        info.insert("1.0", json.dumps(self.hardware, indent=2) + "\n" + identity)

        self.ttk.Button(frame, text="Restart computer", command=lambda: self.power("reboot")).pack(anchor="w")
        self.ttk.Button(frame, text="Shut down computer", command=lambda: self.power("poweroff")).pack(anchor="w", pady=4)

    def apply_keyboard(self, layout: str) -> None:
        if not layout.strip():
            return
        subprocess.run(["setxkbmap", layout.strip()], check=False)
        emit("keyboard_layout_applied", layout=layout.strip())

    def apply_mouse(self) -> None:
        subprocess.run(["xset", "m", "2", "4"], check=False)
        emit("mouse_acceleration_applied")

    def confirm_exit(self):
        if not self.forge or self.forge.poll() is not None:
            return True
        from tkinter import messagebox
        return messagebox.askokcancel("Stop Forge?", "Export unsaved work before continuing. "
                                      "Continuing closes Forge and may lose changes.",
                                      default="cancel", parent=self.root)

    def request_exit(self):
        if self.confirm_exit():
            self.shutdown()

    def restart_workspace(self) -> None:
        if not self.confirm_exit():
            return
        self.stop_process(self.forge)
        self.stop_process(self.cad)
        self.forge = self.cad = None
        self.retry.configure(state="disabled")
        self.begin()

    def power(self, action: str) -> None:
        # logind may request authentication; this is an explicit maintenance
        # action, never an automatic disk or partition operation.
        if not self.confirm_exit():
            return
        result = subprocess.run(["loginctl", action], check=False)
        emit("power_request", action=action, returncode=result.returncode)

    @staticmethod
    def stop_process(process: subprocess.Popen | None) -> None:
        if not process or process.poll() is not None:
            return
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def shutdown(self) -> None:
        self.shutting_down = True
        self.stop_process(self.forge)
        self.stop_process(self.cad)
        if self.root:
            self.root.destroy()
            self.root = None

    def run_acceptance(self) -> int:
        result: dict[str, object] = {
            "schema": "szm-forge-vm-acceptance/v1",
            "status": "incomplete", "full_acceptance": "incomplete",
            "network": "disabled-by-qemu-test-command",
            "checks": {},
        }
        try:
            self.detect_hardware()
            self.start_cad()
            ready, health = wait_for_url(CAD_URL + "/cad/health", self.cad, 90)
            if not ready:
                raise RuntimeError(f"CAD did not become ready: {health}")
            if not isinstance(health, dict) or health.get("step_capable") is not True:
                raise RuntimeError(f"exact CAD is unavailable: {health}")
            result["checks"]["cad_exact"] = {"passed": True, "health": health}
            check_cad(health, self.app)
            self.cad_ready = True
            self.launch_forge()
            status, value = request_json(FORGE_URL + "/api/status")
            self.verify_identity(value)
            result["checks"]["native_ui_identity"] = {"passed": True, "build": value.get("build")}
            ui = request_bytes(FORGE_URL + "/")
            sample = request_bytes(FORGE_URL + "/examples/szm-cube.step")
            import hashlib
            sample_hash = hashlib.sha256(sample).hexdigest()
            if sample_hash != "469cef0c6f3aa8de66b481ce9cd7c20ace90c61b1f970d9fdf49200fb9bf7e8a":
                raise RuntimeError(f"sample STEP digest mismatch: {sample_hash}")
            result["checks"]["react_and_sample"] = {"passed": True, "ui_bytes": len(ui), "sample_sha256": sample_hash}
            _, created = request_json(FORGE_URL + "/api/project/new", method="POST", payload={"name": "VM offline engineering task"})
            _, table = request_json(FORGE_URL + "/api/project/table", method="POST", payload={"loadKg": 200, "materialId": "MAT-STEEL-STRUCT"})
            _, changed = request_json(FORGE_URL + "/api/project/load", method="POST", payload={"loadKg": 350})
            _, limits = request_json(FORGE_URL + "/api/project/limits", method="POST", payload={})
            if not isinstance(table, dict) or not isinstance(changed, dict) or changed.get("loadKg") != 350:
                raise RuntimeError(f"real load parameter did not change: {table} -> {changed}")
            result["checks"]["real_parameter_modification"] = {
                "passed": True, "before_load_kg": table.get("loadKg"),
                "after_load_kg": changed.get("loadKg"), "limits_response": limits,
            }
            result["checks"]["optional_services"] = {"external_engine_bridge": (value.get("services") or {}).get("external_engine_bridge", "unavailable")}
            result["checks"]["project_file_round_trip"] = {"status": "not_run", "reason": "Requires browser/UI automation; API smoke does not claim it."}
            result["checks"]["browser_ui_workflow"] = {"status": "not_run", "reason": "Requires a separate UI automation run."}
            result["status"] = "passed"
            result["full_acceptance"] = "incomplete"
            emit("acceptance_result", result=result)
            return 0
        except Exception as error:
            result["status"] = "failed"
            result["error"] = str(error)
            emit("acceptance_result", result=result)
            return 1

    def run(self) -> int:
        self.detect_hardware()
        if ACCEPTANCE:
            return self.run_acceptance()
        self.build_splash()
        self.root.mainloop()
        return 0


def main() -> int:
    shell = ForgeShell()
    try:
        return shell.run()
    finally:
        shell.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
