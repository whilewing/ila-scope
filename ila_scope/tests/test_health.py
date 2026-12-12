#!/usr/bin/env python3
"""Tests for ila_scope.health — layered self-check. Offline (synthetic CSVs)."""
from __future__ import annotations

import csv
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ila_scope.health import (
    HealthChecker,
    check_columns,
    check_csv_fresh,
    check_data_quality,
)

TMP = Path(tempfile.mkdtemp(prefix="ila_health_test_"))
TMP.mkdir(parents=True, exist_ok=True)

PROFILE = {
    "name": "TEST",
    "bitstream": "",
    "ltx": "D:/x/test.ltx",
    "probes": {"i": {"column": "a_i[15:0]", "bits": 16},
               "q": {"column": "a_q[15:0]", "bits": 16}},
    "points": 64,
    "fs_hz": 61440000.0,
    "decimation": 1,
    "trigger": {"mode": "immediate"},
}
HEADER = ["Sample in Buffer", "a_i[15:0]", "a_q[15:0]", "rdy"]


def write_csv(path: Path, i_vals, q_vals):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        w.writerow(["unsigned"] * len(HEADER))
        for iv, qv in zip(i_vals, q_vals):
            w.writerow([0, "%04x" % (iv & 0xFFFF), "%04x" % (qv & 0xFFFF), 1])


def test_fresh_and_columns_ok():
    p = TMP / "good.csv"
    write_csv(p, list(range(64)), list(range(64)))
    ok, msg = check_csv_fresh(str(p), max_age_s=60)
    assert ok, msg
    assert check_columns(dict(PROFILE), HEADER) == []


def test_stale_csv_fails():
    p = TMP / "stale.csv"
    write_csv(p, list(range(64)), list(range(64)))
    old = time.time() - 3600
    os.utime(p, (old, old))
    ok, msg = check_csv_fresh(str(p), max_age_s=60)
    assert not ok, "expected stale failure"
    assert "stale" in msg.lower() or "age" in msg.lower()


def test_missing_column_reported():
    errs = check_columns(dict(PROFILE), ["Sample in Buffer", "rdy"])
    assert len(errs) == 2, errs


def test_constant_data_warns():
    p = TMP / "const.csv"
    write_csv(p, [7] * 64, [7] * 64)
    ok, warnings, info = check_data_quality(dict(PROFILE), str(p))
    assert any("const" in w.lower() or "恒" in w for w in warnings), warnings


def test_repeat_data_warns_with_dec1():
    p = TMP / "repeat.csv"
    vals = [v for v in range(32) for _ in (0, 1)]  # each sample twice
    write_csv(p, vals, vals)
    prof = dict(PROFILE)
    prof["decimation"] = 1
    ok, warnings, info = check_data_quality(prof, str(p))
    assert any("repeat" in w.lower() or "重复" in w for w in warnings), warnings


def test_row_count_mismatch_errors():
    p = TMP / "short.csv"
    write_csv(p, list(range(10)), list(range(10)))
    ok, warnings, info = check_data_quality(dict(PROFILE), str(p))
    assert not ok, "expected error on row-count mismatch"


def test_full_run_layers():
    p = TMP / "good.csv"
    hc = HealthChecker(dict(PROFILE), str(p))
    report = hc.run()
    ids = [layer["id"] for layer in report["layers"]]
    assert ids == ["hw_server", "usb_cable", "jtag_target", "device",
                   "debug_cores", "ila_trigger", "csv_fresh", "capture_log",
                   "columns", "data_quality"], ids
    by_id = {layer["id"]: layer for layer in report["layers"]}
    assert by_id["csv_fresh"]["ok"] is True
    assert by_id["columns"]["ok"] is True
    # hardware layers default to skipped offline
    assert by_id["hw_server"]["ok"] is None
    assert report["overall"] in ("ok", "warn", "fail")


class CurrentCaptureLog(unittest.TestCase):
    def test_wrapped_capture_error_after_publication_is_not_green(self):
        from ila_scope.health import check_capture_log
        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "capture.log"
            detail = "CAPTURE_DEPTH_WRITE expected=16384 actual=65536 " + "detail=" * 30
            log.write_text("ILA_SCOPE EVENT=FRAME_PUBLISHED frames=3 attempt=3\n"
                           "[ERROR] CAPTURE_SETUP requested=conditional FAIL: " + detail + "\n")
            ok, message, _ = check_capture_log(log)
            self.assertFalse(ok, message)
            self.assertIn(detail, message)

    def test_new_session_does_not_inherit_success_or_mismatch_from_old_session(self):
        from ila_scope.health import check_capture_log
        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "capture.log"
            log.write_text("=== ila_capture_loop (generic, read-only) ===\n"
                           "WARNING: [Labtools 27-1972] old mismatch\n"
                           "ILA_SCOPE EVENT=FRAME_PUBLISHED frames=3 attempt=3\n"
                           "=== ila_capture_loop (generic, read-only) ===\n"
                           "[INFO] Connecting hw_server: fixture\n"
                           "# [ERROR] CAPTURE FAIL: echoed source, not runtime\n")
            ok, message, warnings = check_capture_log(log)
            self.assertIsNone(ok, message)
            self.assertNotIn("#3", message)
            self.assertEqual(warnings, [])

    def test_explicit_session_start_excludes_old_log_before_new_header_exists(self):
        from ila_scope.health import check_capture_log, hw_layers_from_log
        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "capture.log"
            log.write_text("RESULT:OPENED=old_target\nRESULT:VIO=1 RESULT:ILA=1\n"
                           "ILA_SCOPE EVENT=FRAME_PUBLISHED frames=7 attempt=7\n")
            offset = log.stat().st_size
            with log.open("a") as f:
                f.write("[INFO] initializing new session\n")
            ok, message, _ = check_capture_log(log, log_start=offset)
            self.assertIsNone(ok, message)
            self.assertNotIn("#7", message)
            layers = hw_layers_from_log(log, log_start=offset)
            self.assertFalse(any(layer["ok"] is True for layer in layers.values()), layers)

    def test_error_in_earlier_session_or_before_recovery_does_not_poison_current_success(self):
        from ila_scope.health import check_capture_log
        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "capture.log"
            log.write_text("=== ila_capture_loop (generic, read-only) ===\n"
                           "[ERROR] CAPTURE_SETUP requested=conditional FAIL: old failure\n"
                           "=== ila_capture_loop (generic, read-only) ===\n"
                           "[ERROR] CAPTURE idx=1 FAIL: transient\n"
                           "# puts {ILA_SCOPE EVENT=FRAME_PUBLISHED frames=100 attempt=100}\n"
                           "ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=2\n")
            ok, message, _ = check_capture_log(log)
            self.assertTrue(ok, message)
            self.assertIn("#1", message)
            self.assertNotIn("old failure", message)


if __name__ == "__main__":
    test_fresh_and_columns_ok()
    test_stale_csv_fails()
    test_missing_column_reported()
    test_constant_data_warns()
    test_repeat_data_warns_with_dec1()
    test_row_count_mismatch_errors()
    test_full_run_layers()
    print("HEALTH_TESTS_OK")
