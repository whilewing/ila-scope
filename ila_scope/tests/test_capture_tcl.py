#!/usr/bin/env python3
"""Tests for ila_scope.capture_tcl — parameterized capture TCL renderer.

Offline only: no Vivado, no hardware. Validates rendered TCL text.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ila_scope.capture_tcl import render_capture_tcl


def test_immediate_trigger_renders():
    tcl = render_capture_tcl({
        "hw_url": "localhost:3121",
        "ltx_file": "D:/x/test.ltx",
        "csv_file": "D:/x/live.csv",
        "interval_ms": 500,
        "max_frames": 0,
        "trigger": {"mode": "immediate"},
    })
    assert "connect_hw_server -url $hw_url" in tcl or "localhost:3121" in tcl
    assert "D:/x/test.ltx" in tcl
    assert "run_hw_ila" in tcl
    assert "ila_capture_loop" in tcl  # generic template marker
    assert "max_frames=0" in tcl  # infinite-run marker comment


def test_configured_ila_name_renders():
    tcl = render_capture_tcl({
        "hw_url": "localhost:3121",
        "ltx_file": "D:/x/test.ltx",
        "csv_file": "D:/x/live.csv",
        "ila_name": "hw_ila_2",
        "interval_ms": 500,
        "max_frames": 1,
        "trigger": {"mode": "immediate"},
    })
    assert "set ila_name {hw_ila_2}" in tcl
    assert "set ila [get_hw_ilas $ila_name]" in tcl


def test_value_trigger_renders_compare():
    tcl = render_capture_tcl({
        "hw_url": "localhost:3121",
        "ltx_file": "D:/x/test.ltx",
        "csv_file": "D:/x/live.csv",
        "interval_ms": 500,
        "max_frames": 10,
        "trigger": {"mode": "value", "probe": "rdy", "value": "eq1'b1"},
    })
    assert "TRIGGER_COMPARE_VALUE" in tcl
    assert "rdy" in tcl
    assert "eq1'b1" in tcl


def test_max_frames_exit_present():
    tcl = render_capture_tcl({
        "hw_url": "localhost:3121",
        "ltx_file": "D:/x/test.ltx",
        "csv_file": "D:/x/live.csv",
        "interval_ms": 500,
        "max_frames": 10,
        "trigger": {"mode": "immediate"},
    })
    # finite run must terminate itself so JTAG is released cleanly
    assert "max_frames" in tcl or "MAX_FRAMES" in tcl or "DONE_FRAMES" in tcl


def test_missing_ltx_raises():
    try:
        render_capture_tcl({
            "hw_url": "localhost:3121",
            "ltx_file": "",
            "csv_file": "D:/x/live.csv",
            "trigger": {"mode": "immediate"},
        })
    except ValueError:
        return
    raise AssertionError("expected ValueError for empty ltx_file")


def test_bad_trigger_mode_raises():
    try:
        render_capture_tcl({
            "hw_url": "localhost:3121",
            "ltx_file": "D:/x/test.ltx",
            "csv_file": "D:/x/live.csv",
            "trigger": {"mode": "complicated-state-machine"},
        })
    except ValueError:
        return
    raise AssertionError("expected ValueError for unknown trigger mode")


def test_value_trigger_needs_probe():
    try:
        render_capture_tcl({
            "hw_url": "localhost:3121",
            "ltx_file": "D:/x/test.ltx",
            "csv_file": "D:/x/live.csv",
            "trigger": {"mode": "value"},
        })
    except ValueError:
        return
    raise AssertionError("expected ValueError for value trigger without probe")


if __name__ == "__main__":
    test_immediate_trigger_renders()
    test_configured_ila_name_renders()
    test_value_trigger_renders_compare()
    test_max_frames_exit_present()
    test_missing_ltx_raises()
    test_bad_trigger_mode_raises()
    test_value_trigger_needs_probe()
    print("CAPTURE_TCL_TESTS_OK")
