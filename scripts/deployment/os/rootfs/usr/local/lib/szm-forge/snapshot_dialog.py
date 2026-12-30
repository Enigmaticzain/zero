"""Interactive recovery of exported project files. Never auto-mount or remember a path."""
from pathlib import Path
import shutil
import subprocess

import project_store as store


def storage_status(directory):
    try:
        fs = subprocess.check_output(["findmnt", "-n", "-o", "FSTYPE", "-T", str(directory)],
                                     timeout=2, text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.SubprocessError):
        fs = ""
    if fs in ("overlay", "tmpfs", "ramfs", "aufs"):
        return f"Temporary storage ({fs}). Copy elsewhere before shutdown."
    return f"Persistence unconfirmed ({fs or 'unknown filesystem'}). Check the mounted volume before shutdown."


def show(shell):
    from tkinter import filedialog, messagebox
    selected = filedialog.askdirectory(parent=shell.root, mustexist=True,
                                       title="Select a mounted folder for one project")
    if not selected:
        return
    directory = Path(selected)
    tk, ttk = shell.tk, shell.ttk
    window = tk.Toplevel(shell.root)
    window.title("Project snapshots")
    panel = ttk.Frame(window, padding=18)
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text=str(directory), wraplength=620).pack(anchor="w")
    status = ttk.Label(panel, wraplength=620)
    status.pack(anchor="w", pady=8)
    history = tk.Listbox(panel, height=8, width=60, exportselection=False)
    history.pack(fill="both", expand=True)
    detail = tk.StringVar()
    ttk.Label(panel, textvariable=detail, wraplength=620, justify="left").pack(anchor="w", pady=10)
    path = tk.StringVar()
    ttk.Entry(panel, textvariable=path, state="readonly").pack(fill="x")
    actions = ttk.Frame(panel)
    actions.pack(fill="x", pady=10)
    names = []

    def refresh():
        count, size = store.usage(directory)
        names[:] = [p.name for p in store.snapshots(directory)]
        history.delete(0, "end")
        for name in names:
            history.insert("end", f"Revision {int(name[:12])}    SHA-256 {name[13:29]}...")
        if names:
            history.selection_set(0)
        status.configure(text=f"{storage_status(directory)}\n{count} files | {size:,} bytes | "
                              f"{shutil.disk_usage(directory).free // 1024**2:,} MiB free")

    def run(action):
        path.set("")
        detail.set("Use one folder per project. Select a revision to check its contents.")
        try:
            if action == "Refresh":
                return refresh()
            if action == "Save export":
                source = filedialog.askopenfilename(parent=window, initialdir=str(shell.export_dir),
                                                    title="Select the project exported by Forge")
                if not source:
                    return
                target = store.save(directory, store.read_project(source))
                refresh()
            elif action == "Find latest":
                target, _ = store.recover(directory)
            else:
                if not history.curselection():
                    raise ValueError("Select a revision first.")
                name = names[history.curselection()[0]]
                if action == "Back up":
                    other = filedialog.askdirectory(parent=window, mustexist=True, title="Separate backup folder")
                    if not other:
                        return
                    if not messagebox.askokcancel("Verify backup destination", storage_status(Path(other)) +
                                                  "\nUse a separate volume to survive disk failure.", parent=window):
                        return
                    target = store.backup(directory, name, Path(other))
                else:
                    target, _ = store.recover(directory, name)
            skipped = "Newer files failed verification. " if action == "Find latest" and names and target.name != names[0] else ""
            if action != "Back up" and target.name in names:
                index = names.index(target.name)
                history.selection_clear(0, "end")
                history.selection_set(index)
                history.see(index)
            path.set(str(target))
            detail.set(f"{skipped}Revision {int(target.name[:12])} passed checksum and structure checks. "
                       "Open the file below in Forge to check compatibility. If it fails, choose an earlier revision.")
        except BlockingIOError:
            detail.set("Another save is in progress. Wait, then refresh.")
        except (ValueError, OSError, OverflowError) as error:
            detail.set(f"Could not complete the operation. {error}")

    for index, action in enumerate(("Save export", "Find latest", "Check selected", "Back up", "Refresh")):
        ttk.Button(actions, text=action, command=lambda a=action: run(a)).grid(row=index // 3, column=index % 3,
                                                                             sticky="ew", padx=3, pady=3)
    ttk.Button(actions, text="Close", command=window.destroy).grid(row=1, column=2, sticky="ew", padx=3)
    for column in range(3):
        actions.columnconfigure(column, weight=1)
    window.bind("<Escape>", lambda _: window.destroy())
    history.bind("<Return>", lambda _: run("Check selected"))
    history.bind("<Double-Button-1>", lambda _: run("Check selected"))
    run("Refresh")
    history.focus_set()
