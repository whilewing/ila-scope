#!/usr/bin/env python3
"""Supervisor tailer regression tests. Every launched process is a PID-less fake."""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ila_scope.supervisor import Supervisor, kill_tree


class FakeProc:
    def __init__(self):
        self.killed = False
        self.rc = None

    def kill(self):
        self.killed = True
        self.rc = -9

    def poll(self):
        return self.rc


class FakeLauncher:
    def __init__(self):
        self.cmds = []

    def __call__(self, cmd, log_path):
        self.cmds.append(cmd)
        Path(log_path).touch(exist_ok=True)
        self.proc = FakeProc()
        return self.proc


def make_sup(**kw):
    launcher = FakeLauncher()
    profile = {"ltx": "FIXTURE.ltx", "points": 3, "fs_hz": 19200000.0,
               "hw_url": "offline.invalid:1", "trigger": {"mode": "immediate"}}
    sup = Supervisor(profile, tempfile.mkdtemp(prefix="ila_tailer_"), launcher=launcher,
                     vivado_bat=r"C:\fixture\bin\vivado.bat", **kw)
    return sup, launcher


def wait_for(pred, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.02)
    return False


def start_ready(sup):
    sup.start_capture(csv_win="FIXTURE.csv")
    assert sup.tail_ready.wait(1), "tailer never became ready"


def append(sup, text):
    with sup.log_path.open("a") as f:
        f.write(text)


def test_tailer_feeds_capture_lines():
    sup, launcher = make_sup()
    start_ready(sup)
    append(sup, "ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=10\n")
    assert wait_for(lambda: sup.frames_seen == 1), sup.status()
    assert sup.state == "OURS"
    sup.stop_capture()


def test_tailer_trips_fuse_from_log():
    sup, launcher = make_sup(fuse_limit=3)
    start_ready(sup)
    append(sup, "".join(f"[ERROR] CAPTURE idx={n} FAIL: stage=run injected\n" for n in (1, 2, 3)))
    assert wait_for(lambda: sup.state == "ERROR"), sup.status()
    assert sup.stop_reason == "fuse_tripped", sup.status()
    assert launcher.proc.killed


def test_tailer_preserves_native_error_without_inventing_owner():
    sup, launcher = make_sup()
    start_ready(sup)
    raw = "ERROR: [Labtools 27-3176] hw_server failed during internal command."
    append(sup, raw + "\n")
    assert wait_for(lambda: sup.last_error == raw), sup.status()
    assert sup.state == "OURS" and not launcher.proc.killed, sup.status()
    sup.stop_capture()


def test_tailer_reports_batch_exit():
    sup, launcher = make_sup()
    start_ready(sup)
    append(sup, "[ERROR] hw_ila_1 not found\n")
    launcher.proc.rc = 12
    assert wait_for(lambda: sup.state == "ERROR"), sup.status()
    assert sup.stop_reason == "batch_exit", sup.status()
    assert "hw_ila_1 not found" in sup.last_error, sup.status()


def test_kill_tree_command_uses_scoped_pid_not_image_name():
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return type("Result", (), {"returncode": 0})()

    # Only this fake function can receive taskkill. No OS command is executed.
    with patch("ila_scope.supervisor.subprocess.run", fake_run):
        assert kill_tree(424242) is True
        assert kill_tree("notapid") is False
        assert kill_tree(None) is False
    assert len(calls) == 1, calls
    text = " ".join(calls[0])
    assert "/T" in text and "/F" in text and "/PID" in text and "424242" in text
    assert "/IM" not in text


def test_kill_tree_nonzero_exit_is_not_success():
    with patch("ila_scope.supervisor.subprocess.run",
               lambda *a, **k: type("Result", (), {"returncode": 128})()):
        assert kill_tree(424242) is False


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("TAILER_TESTS_OK")
