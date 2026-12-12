#!/usr/bin/env python3
"""Tests for ila_scope.supervisor — JTAG tri-state + fuse + N-frame. Offline.

Uses FakeLauncher (no processes, no hardware). Log lines are fed manually.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ila_scope.supervisor import Supervisor

PROFILE = {
    "name": "TEST",
    "bitstream": "",
    "ltx": "D:/x/test.ltx",
    "probes": {"i": {"column": "a_i[15:0]", "bits": 16},
               "q": {"column": "a_q[15:0]", "bits": 16}},
    "points": 1024,
    "fs_hz": 61440000.0,
    "decimation": 1,
    "trigger": {"mode": "immediate"},
    "hw_url": "offline.invalid:1",
}


class FakeProc:
    def __init__(self):
        self.killed = False
        self.exited = False
        self.returncode = None

    def kill(self):
        self.killed = True
        self.exited = True
        self.returncode = -9

    def poll(self):
        return self.returncode if self.exited else None


class FakeLauncher:
    def __init__(self):
        self.cmds = []
        self.proc = FakeProc()

    def __call__(self, cmd, log_path):
        self.cmds.append(cmd)
        self.proc = FakeProc()
        return self.proc


def make_sup(**kw):
    args = {"fuse_limit": 5, "vivado_bat": r"C:\fixture\Vivado\bin\vivado.bat"}
    args.update(kw)
    launcher = FakeLauncher()
    sup = Supervisor(dict(PROFILE), workdir=tempfile.mkdtemp(prefix="ila_test_sup_"), launcher=launcher, **args)
    sup.start_tailer = lambda: None
    return sup, launcher


def test_start_writes_tcl_and_ours():
    sup, launcher = make_sup()
    sup.start_capture(csv_win="D:/x/live.csv")
    assert sup.state == "OURS", sup.state
    assert len(launcher.cmds) == 1
    tcl_path = sup.tcl_path
    text = tcl_path.read_text()
    assert "D:/x/test.ltx" in text
    assert "D:/x/live.csv" in text


def test_profile_ila_name_reaches_capture_tcl():
    sup, _ = make_sup()
    sup.profile["ila_name"] = "hw_ila_2"
    sup.start_capture(csv_win="D:/x/live.csv")
    text = sup.tcl_path.read_text()
    assert "set ila_name {hw_ila_2}" in text
    assert "set ila [get_hw_ilas $ila_name]" in text


def test_done_frames_auto_release():
    sup, _ = make_sup()
    sup.start_capture(csv_win="D:/x/live.csv", max_frames=10)
    for n in range(1, 11):
        sup.feed_log_line(f"ILA_SCOPE EVENT=FRAME_PUBLISHED frames={n} attempt={n}")
    sup.feed_log_line("RESULT:DONE_FRAMES=10")
    assert sup.state == "COMPLETING"
    assert not sup.proc.killed
    sup.proc.exited = True
    sup.proc.returncode = 0
    sup.status()
    assert sup.state == "IDLE", sup.state
    assert sup.stop_reason == "n_frames_done", sup.stop_reason


def test_fuse_trips_after_limit():
    sup, _ = make_sup(fuse_limit=3)
    sup.start_capture(csv_win="D:/x/live.csv")
    sup.feed_log_line("[ERROR] CAPTURE idx=1 FAIL: blah")
    sup.feed_log_line("[ERROR] CAPTURE idx=2 FAIL: blah")
    assert sup.state == "OURS"
    sup.feed_log_line("[ERROR] CAPTURE idx=3 FAIL: blah")
    assert sup.state == "ERROR", sup.state
    assert sup.stop_reason == "fuse_tripped", sup.stop_reason
    assert "3" in (sup.last_error or "")


def test_generic_transport_error_does_not_invent_foreign_owner():
    sup, _ = make_sup()
    sup.start_capture(csv_win="D:/x/live.csv")
    sup.feed_log_line("[ERROR] CAPTURE idx=1 FAIL: ERROR: [Labtools 27-3176] hw_server failed during internal command.")
    assert sup.state == "OURS", sup.state
    assert not sup.proc.killed
    assert sup.last_error_kind == "hardware_transport"


def test_success_resets_fuse_counter():
    sup, _ = make_sup(fuse_limit=3)
    sup.start_capture(csv_win="D:/x/live.csv")
    sup.feed_log_line("[ERROR] CAPTURE idx=1 FAIL: x")
    sup.feed_log_line("[ERROR] CAPTURE idx=2 FAIL: x")
    sup.feed_log_line("ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=3")
    assert sup.consec_failures == 0
    assert sup.state == "OURS"


def test_stop_releases_to_idle():
    sup, _ = make_sup()
    sup.start_capture(csv_win="D:/x/live.csv")
    sup.stop_capture()
    assert sup.state == "IDLE"
    assert sup.proc.killed


def test_double_start_while_running_ignored():
    # 2026-10-16 field lesson: double-clicking 恢复采集 must NOT spawn a
    # second Vivado batch (they fight over JTAG and both 27-3176).
    sup, launcher = make_sup()
    r1 = sup.start_capture(csv_win="D:/x/live.csv")
    assert r1["ok"] is True and sup.state == "OURS"
    r2 = sup.start_capture(csv_win="D:/x/live.csv")
    assert r2["ok"] is True, r2
    assert "duplicate start ignored" in r2.get("note", ""), r2
    assert len(launcher.cmds) == 1, launcher.cmds
    assert sup.state == "OURS"


def test_start_after_stop_launches_again():
    sup, launcher = make_sup()
    sup.start_capture(csv_win="D:/x/live.csv")
    sup.stop_capture()
    r = sup.start_capture(csv_win="D:/x/live.csv")
    assert "note" not in r, r
    assert len(launcher.cmds) == 2, launcher.cmds


if __name__ == "__main__":
    test_start_writes_tcl_and_ours()
    test_profile_ila_name_reaches_capture_tcl()
    test_done_frames_auto_release()
    test_fuse_trips_after_limit()
    test_generic_transport_error_does_not_invent_foreign_owner()
    test_success_resets_fuse_counter()
    test_stop_releases_to_idle()
    test_double_start_while_running_ignored()
    test_start_after_stop_launches_again()
    print("SUPERVISOR_TESTS_OK")
