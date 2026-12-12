#!/usr/bin/env python3
"""Tests for the shared analysis cache + fast plot path (2026-10-15 fix).

Field symptom: spur table refreshed but spectrum/transient PNG stayed stale,
and refresh was slower than the legacy viewer. Root cause: every go() cycle
ran 3 full CSV parses + 3 FFTs (status force + png force + health) with no
sharing, so on a slower host the cycle outran the 2s interval, image loads
were perpetually superseded, and requests piled up.

Covers:
- AppState.analyze shares one parse+FFT while CSV+params are unchanged
  (status/png/health all hit the same object), recomputes on new CSV or
  changed params, still raises FileNotFoundError on missing CSV.
- check_data_quality(result=...) reuses the shared product (same info).
- decimate_peak_hold: peak preserved, output <= max_pts, small input passthrough.
"""
from __future__ import annotations

import csv
import math
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import numpy as np

from ila_scope.plotting import decimate_peak_hold

TMP = Path(tempfile.mkdtemp(prefix="ila_cache_test_"))
TMP.mkdir(parents=True, exist_ok=True)

HEADER = ["Sample in Buffer", "a_i[15:0]", "a_q[15:0]", "rdy"]


def write_csv(path: Path, n=256, scale=20000):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        w.writerow(["unsigned"] * len(HEADER))
        for k in range(n):
            iv = int(scale * math.sin(2 * math.pi * k / 32))
            qv = int(scale * math.cos(2 * math.pi * k / 32))
            w.writerow([k, "%04x" % (iv & 0xFFFF), "%04x" % (qv & 0xFFFF), 1])


def make_state(csv_path: Path):
    from ila_scope.app import AppState
    profile = {
        "name": "TEST", "bitstream": "", "ltx": "D:/x/test.ltx",
        "probes": {"i": {"column": "a_i[15:0]", "bits": 16},
                   "q": {"column": "a_q[15:0]", "bits": 16}},
        "points": 256, "fs_hz": 61440000.0, "decimation": 1,
        "trigger": {"mode": "immediate"},
    }
    return AppState(profile=profile, profile_path=str(TMP / "t.yaml"),
                    csv_path=str(csv_path), workdir=str(TMP / "work"),
                    launcher=lambda cmd, log: None)


def test_analyze_cache_shared():
    csv_path = TMP / "live.csv"
    write_csv(csv_path)
    state = make_state(csv_path)
    r1 = state.analyze()
    r2 = state.analyze()
    r3 = state.analyze(fs_hz=61440000.0, decimation=1, num_spurs=3,
                       i_col="a_i[15:0]", q_col="a_q[15:0]", bits=16)
    assert r1 is r2, "same CSV+params must share one analysis"
    assert r1 is r3, "explicit identical params must hit the same key"


def test_analyze_recomputes_on_change():
    csv_path = TMP / "live2.csv"
    write_csv(csv_path)
    state = make_state(csv_path)
    r1 = state.analyze()
    assert state.analyze(decimation=1) is r1
    r_other = state.analyze(decimation=2)
    assert r_other is not r1, "changed params must recompute"
    time.sleep(0.02)
    write_csv(csv_path, scale=10000)  # same rows, new content+mtime
    r_new = state.analyze()
    assert r_new is not r1, "new CSV content must recompute"


def test_analyze_missing_csv():
    state = make_state(TMP / "does_not_exist.csv")
    try:
        state.analyze()
    except FileNotFoundError:
        return
    raise AssertionError("missing CSV must raise FileNotFoundError")


def test_data_quality_reuses_result():
    from ila_scope.health import check_data_quality
    csv_path = TMP / "live3.csv"
    write_csv(csv_path)
    state = make_state(csv_path)
    shared = state.analyze()
    ok1, w1, info1 = check_data_quality(state.profile, csv_path, result=shared)
    ok2, w2, info2 = check_data_quality(state.profile, csv_path)
    assert (ok1, w1, info1) == (ok2, w2, info2), ((ok1, w1, info1), (ok2, w2, info2))
    assert info1["raw_rows"] == 256, info1


def test_decimate_peak_hold():
    n = 65536
    f = np.linspace(-30.72, 30.72, n)
    spec = -100.0 * np.ones(n)
    spec[12345] = -20.0  # a spur must survive decimation
    f2, s2 = decimate_peak_hold(f, spec)
    assert len(s2) <= 8192, len(s2)
    assert float(np.max(s2)) == -20.0, float(np.max(s2))
    assert len(f2) == len(s2)
    # small input passes through untouched
    spec_small = -100.0 * np.ones(1000)
    spec_small[500] = -20.0
    f3, s3 = decimate_peak_hold(f[:1000], spec_small)
    assert len(s3) == 1000 and float(np.max(s3)) == -20.0


if __name__ == "__main__":
    test_analyze_cache_shared()
    test_analyze_recomputes_on_change()
    test_analyze_missing_csv()
    test_data_quality_reuses_result()
    test_decimate_peak_hold()
    print("CACHE_TESTS_OK")
