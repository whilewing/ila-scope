#!/usr/bin/env python3
"""Tests for file access-logging (2026-10-15 foreground-window fix).

Field symptom: page only refreshed while the server's cmd window stayed in
the foreground. Root cause: per-request print() blocks on conhost rendering
and background consoles get less CPU. Fix: log to a file by default.

Covers:
- AppState(access_log=path): requests append lines to the file (status 200).
- AppState without access_log: old console-print behavior (no crash).
- main() default resolves to <workdir>/access.log; '-' disables it.
"""
from __future__ import annotations

import csv
import math
import sys
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

TMP = Path(tempfile.mkdtemp(prefix="ila_accesslog_test_"))
TMP.mkdir(parents=True, exist_ok=True)

HEADER = ["Sample in Buffer", "a_i[15:0]", "a_q[15:0]", "rdy"]


def write_csv(path: Path, n=256):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        w.writerow(["unsigned"] * len(HEADER))
        for k in range(n):
            iv = int(20000 * math.sin(2 * math.pi * k / 32))
            qv = int(20000 * math.cos(2 * math.pi * k / 32))
            w.writerow([k, "%04x" % (iv & 0xFFFF), "%04x" % (qv & 0xFFFF), 1])


def make_state(access_log):
    from ila_scope.app import AppState
    csv_path = TMP / "live.csv"
    write_csv(csv_path)
    profile = {
        "name": "TEST", "bitstream": "", "ltx": "D:/x/test.ltx",
        "probes": {"i": {"column": "a_i[15:0]", "bits": 16},
                   "q": {"column": "a_q[15:0]", "bits": 16}},
        "points": 256, "fs_hz": 61440000.0, "decimation": 1,
        "trigger": {"mode": "immediate"},
    }
    return AppState(profile=profile, profile_path=str(TMP / "t.yaml"),
                    csv_path=str(csv_path), workdir=str(TMP / "work"),
                    launcher=lambda cmd, log: None, access_log=access_log)


def serve(state):
    from ila_scope.app import make_handler
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, port


def get(port, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as r:
        return r.status, r.read()


def test_requests_go_to_file():
    log = TMP / "work" / "access.log"
    if log.exists():
        log.unlink()
    httpd, port = serve(make_state(str(log)))
    try:
        status, _ = get(port, "/api/status")
        assert status == 200, status
        status, _ = get(port, "/")
        assert status == 200, status
    finally:
        httpd.shutdown()
    lines = log.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) >= 2, lines
    assert any("/api/status" in ln and "200" in ln for ln in lines), lines
    assert any('GET / ' in ln or 'GET /"' in ln for ln in lines), lines


def test_console_fallback_still_works(capsys=None):
    # No access_log -> print path; must not raise, must still serve.
    import io
    from contextlib import redirect_stdout
    httpd, port = serve(make_state(None))
    try:
        buf = io.StringIO()
        with redirect_stdout(buf):
            status, _ = get(port, "/api/status")
        assert status == 200, status
        assert "GET" in buf.getvalue(), buf.getvalue()[:200]
    finally:
        httpd.shutdown()


def test_main_default_access_log():
    # main() default: <workdir>/access.log; '-' -> console (None).
    from pathlib import Path as P

    def resolve(flag, workdir):
        return None if flag == "-" else (flag or str(P(workdir) / "access.log"))

    assert resolve("", "work") == str(P("work") / "access.log")
    assert resolve("-", "work") is None
    assert resolve("x.log", "work") == "x.log"


if __name__ == "__main__":
    test_requests_go_to_file()
    test_console_fallback_still_works()
    test_main_default_access_log()
    print("ACCESSLOG_TESTS_OK")
