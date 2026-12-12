"""Native Windows file dialogs for the local Viewer (server side).

The Viewer is a local web app: a browser cannot hand a real filesystem path to
the server, so "Save as…"/"Open…" must be answered by a dialog on the machine
that runs the service. tkinter is imported lazily so headless/dev environments
can import this module without a display.
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

_DIALOG_LOCK = threading.Lock()


def available() -> bool:
    """True only where a desktop dialog can actually be shown."""
    if os.name != "nt":
        return False
    try:
        import tkinter  # noqa: F401
    except Exception:
        return False
    return True


def _run(kind: str, initial_dir: str, initial_name: str, title: str) -> str | None:
    if os.name != "nt":
        raise RuntimeError(
            "本机文件对话框只在 Windows 桌面上可用；请在“路径”框里直接填写完整路径。")
    try:
        import tkinter as tk
        from tkinter import filedialog
    except Exception as exc:  # pragma: no cover - depends on the local Python build
        raise RuntimeError(
            "当前 Python 没有 tkinter，无法弹出文件对话框；请在“路径”框里直接填写完整路径。") from exc
    if not _DIALOG_LOCK.acquire(blocking=False):
        raise RuntimeError("另一个文件对话框还开着，请先处理它。")
    root = None
    try:
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        root.update_idletasks()
        options = dict(
            parent=root, title=title, initialdir=initial_dir or str(Path.home()),
            filetypes=[("Profile YAML", "*.yaml *.yml"), ("All files", "*.*")],
        )
        if kind == "save":
            options["defaultextension"] = ".yaml"
            options["initialfile"] = initial_name or "profile.yaml"
            chosen = filedialog.asksaveasfilename(**options)
        else:
            chosen = filedialog.askopenfilename(**options)
        return str(Path(chosen)) if chosen else None
    finally:
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass
        _DIALOG_LOCK.release()


def save_path(initial_dir: str = "", initial_name: str = "") -> str | None:
    """Ask for a destination path; None means the user cancelled."""
    return _run("save", initial_dir, initial_name, "Profile 另存为")


def open_path(initial_dir: str = "") -> str | None:
    """Ask for an existing Profile path; None means the user cancelled."""
    return _run("open", initial_dir, "", "打开 Profile")
