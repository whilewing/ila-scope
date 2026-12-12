#!/usr/bin/env python3
"""Regression: missing CSV must degrade gracefully (no 500s).

Covers the 2026-10-15 field failure: fresh install with work/live.csv
absent returned 500 on /spectrum.png, /api/status and /api/health.
Expected now: health 200/overall=fail, status/spectrum 404 with fix hint.
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ila_scope.app import AppState, make_handler
from ila_scope.health import HealthChecker

PROFILE = {
    "name": "T", "bitstream": "", "ltx": "D:/x.ltx",
    "probes": {"i": {"column": "a_i[15:0]", "bits": 16},
               "q": {"column": "a_q[15:0]", "bits": 16}},
    "points": 256, "fs_hz": 61440000.0, "decimation": 1,
    "trigger": {"mode": "immediate"},
}
MISSING = str(Path(tempfile.mkdtemp(prefix="ila_missing_csv_")) / "absent" / "live.csv")


def test_health_missing_csv_is_fail_not_crash():
    hc = HealthChecker(dict(PROFILE), MISSING)
    report = hc.run()  # must not raise
    assert report["overall"] == "fail", report
    by_id = {layer["id"]: layer for layer in report["layers"]}
    assert by_id["csv_fresh"]["ok"] is False
    assert "missing" in by_id["csv_fresh"]["message"].lower()


def test_http_missing_csv():
    tmp = Path(tempfile.mkdtemp(prefix="ila_missing_http_"))
    tmp.mkdir(parents=True, exist_ok=True)
    state = AppState(profile=dict(PROFILE), profile_path=str(tmp / "t.yaml"),
                     csv_path=MISSING, workdir=str(tmp / "w"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=10) as r:
            assert r.status == 200, r.status
            d = json.loads(r.read())
            assert d["overall"] == "fail", d
        for path in ("/api/status", "/spectrum.png"):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10)
                raise AssertionError(f"{path} should not be 200 with missing CSV")
            except urllib.error.HTTPError as e:
                assert e.code == 404, (path, e.code)
                body = json.loads(e.read())
                assert body.get("ok") is False and "fix" in body, body
    finally:
        httpd.shutdown()


if __name__ == "__main__":
    test_health_missing_csv_is_fail_not_crash()
    test_http_missing_csv()
    print("MISSING_CSV_TESTS_OK")
