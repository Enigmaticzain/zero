#!/usr/bin/env python3
"""Small SZM Forge live-session supervisor and recovery UI.

Normal mode is a graphical, unprivileged session. Acceptance mode is enabled
only by the forge_acceptance=1 boot parameter and writes structured evidence;
it never substitutes simulated engineering values for application responses.
"""
from __future__ import annotations

import json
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
    record = {"event": event, "timestamp": time.time(), **fields}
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
        self.expected_app_commit = self.os_release["application_source_commit"]
        self.cad: subprocess.Popen | None = None
        self.forge: subprocess.Popen | None = None
        self.cad_ready = False
        self.forge_ready = False
        self.shutting_down = False
        self.restarts = 0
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
        emit("export_directory", path=str(directory), temporary=not directory.is_mount())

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
        }
        emit("hardware_detected", **self.hardware)

    def start_cad(self) -> None:
        if self.cad and self.cad.poll() is None:
            return
        environment = dict(os.environ)
        environment["PYTHONPATH"] = f"{APP_ROOT}:{APP_ROOT / 'ai_service'}"
        environment["SZM_CAD_DOCUMENT_DIR"] = str(PROFILE / "cad-documents")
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
        build = status.get("build") or {}
        native = build.get("native") or {}
        ui = build.get("ui") or {}
        commit = native.get("git_sha")
        valid = bool(commit == self.expected_app_commit and native.get("dirty") is False
                     and ui.get("same_commit_as_native") is True
                     and ui.get("manifest_matches_served_bytes") is True
                     and not build.get("warning"))
        if not valid:
            raise RuntimeError(f"native/UI identity mismatch: {build}")
        emit("forge_identity_verified", commit=commit, ui_sha256=ui.get("index_html_sha256"))

    def poll_cad(self) -> None:
        if self.shutting_down:
            return
        if not self.cad or self.cad.poll() is not None:
            self.cad_ready = False
            self.start_cad()
            if self.root:
                self.root.after(2000, self.poll_cad)
            return
        try:
            status, value = request_json(CAD_URL + "/cad/health", timeout=2)
            if status == 200:
                self.cad_ready = True
                emit("cad_ready", health=value)
                self.launch_forge()
                return
        except Exception:
            pass
        if self.root:
            self.root.after(500, self.poll_cad)

    def poll_forge(self) -> None:
        if self.shutting_down:
            return
        if not self.forge:
            return
        if self.forge.poll() is not None:
            returncode = self.forge.returncode
            self.forge_ready = False
            self.forge = None
            emit("forge_exited", returncode=returncode)
            self.show_recovery("The engineering workspace stopped. Your last complete recovery snapshot is retained.")
            return
        try:
            status, value = request_json(FORGE_URL + "/api/status", timeout=2)
            if status == 200:
                self.verify_identity(value)
                self.forge_ready = True
                emit("forge_ready", url=FORGE_URL, cad_ready=self.cad_ready)
                if self.root:
                    self.root.withdraw()
                return
        except Exception:
            pass
        if self.root:
            self.root.after(500, self.poll_forge)

    def make_window(self):
        import tkinter as tk
        from tkinter import ttk
        self.tk = tk
        self.ttk = ttk
        self.root = tk.Tk()
        self.root.title(self.branding["OS_DISPLAY_NAME"])
        self.root.geometry("1100x700")
        self.root.configure(bg=self.branding["OS_THEME"]["background"])
        self.root.protocol("WM_DELETE_WINDOW", self.shutdown)
        return self.root

    def build_splash(self) -> None:
        self.make_window()
        root = self.root
        frame = self.ttk.Frame(root, padding=36)
        frame.pack(fill="both", expand=True)
        try:
            logo_path = APP_ROOT / self.branding["OS_LOGO"]
            logo = self.tk.PhotoImage(file=str(logo_path))
            self.tk.Label(frame, image=logo, background=self.branding["OS_THEME"]["background"]).image = logo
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
                                          text="Temporary session storage: export projects explicitly. No internal disk will be partitioned, formatted or mounted.",
                                          foreground=self.branding["OS_THEME"]["text"],
                                          background=self.branding["OS_THEME"]["background"])
        self.detail_label.pack(pady=8)
        buttons = self.ttk.Frame(frame)
        buttons.pack(pady=12)
        self.ttk.Button(buttons, text="Open engineering workspace", command=self.launch_forge).pack(side="left", padx=6)
        self.ttk.Button(buttons, text="Choose export folder", command=self.choose_export_folder).pack(side="left", padx=6)
        self.ttk.Button(buttons, text="Settings / diagnostics", command=self.show_settings).pack(side="left", padx=6)
        self.ttk.Button(buttons, text="Shut down", command=self.shutdown).pack(side="left", padx=6)
        self.root.after(250, self.poll_cad)

    def choose_export_folder(self) -> None:
        from tkinter import filedialog
        selected = filedialog.askdirectory(title="Choose a project export folder",
                                           initialdir=str(self.export_dir))
        if selected:
            self.export_dir = Path(selected)
            self.export_dir.mkdir(parents=True, exist_ok=True)
            self.write_export_config(self.export_dir)
            if self.detail_label:
                self.detail_label.configure(text=f"Project exports will use: {self.export_dir}\nTemporary session data is still lost at shutdown.")

    def show_recovery(self, message: str) -> None:
        if ACCEPTANCE or not self.root:
            return
        self.root.deiconify()
        if self.status_label:
            self.status_label.configure(text=message, foreground="#f87171")
        if self.detail_label:
            self.detail_label.configure(text=f"Forge log: {self.logs / 'forge.log'}\nCAD log: {self.logs / 'cad.log'}")
        if self.restarts < 2:
            self.restarts += 1
            self.root.after(3000, self.launch_forge)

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
        self.ttk.Button(frame, text="Restart workspace", command=self.restart_workspace).pack(anchor="w", pady=4)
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

    def restart_workspace(self) -> None:
        self.stop_process(self.forge)
        self.forge = None
        self.restarts = 0
        self.launch_forge()

    def power(self, action: str) -> None:
        # logind may request authentication; this is an explicit maintenance
        # action, never an automatic disk or partition operation.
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
