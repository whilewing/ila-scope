#!/usr/bin/env python3
"""Tests for ila_scope.app — standalone server. Offline (ephemeral port).

Covers: health API (9 layers), spectrum status + warnings, plot PNG,
capture start/stop via fake launcher, profile update + persist.
"""
from __future__ import annotations

import csv
import json
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

TMP = Path(tempfile.mkdtemp(prefix="ila_app_test_"))
TMP.mkdir(parents=True, exist_ok=True)

HEADER = ["Sample in Buffer", "a_i[15:0]", "a_q[15:0]", "rdy"]


def write_csv(path: Path, n=256):
    import math
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        w.writerow(["unsigned"] * len(HEADER))
        for k in range(n):
            iv = int(20000 * math.sin(2 * math.pi * k / 32))
            qv = int(20000 * math.cos(2 * math.pi * k / 32))
            w.writerow([k, "%04x" % (iv & 0xFFFF), "%04x" % (qv & 0xFFFF), 1])


class FakeProc:
    killed = False

    def poll(self):
        return None if not self.killed else -9

    def kill(self):
        self.killed = True


class FakeLauncher:
    def __init__(self):
        self.cmds = []

    def __call__(self, cmd, log_path):
        self.cmds.append(cmd)
        return FakeProc()


def make_server():
    import socket as _socket
    from ila_scope.app import AppState, make_handler
    csv_path = TMP / "live.csv"
    write_csv(csv_path)
    # Pre-listen a fake hw_server port: AppState auto-ensure must see it open
    # (offline deterministic; no real hw_server in tests).
    hw_sock = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
    hw_sock.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
    hw_sock.bind(("127.0.0.1", 0))
    hw_sock.listen(1)
    hw_port = hw_sock.getsockname()[1]
    profile = {
        "name": "TEST", "bitstream": "", "ltx": "D:/x/test.ltx",
        "ila_name": "hw_ila_1",
        "probes": {"i": {"column": "a_i[15:0]", "bits": 16},
                   "q": {"column": "a_q[15:0]", "bits": 16}},
        "points": 256, "fs_hz": 61440000.0, "decimation": 1,
        "trigger": {"mode": "immediate"},
        "hw_url": f"127.0.0.1:{hw_port}",
    }
    state = AppState(profile=profile, profile_path=str(TMP / "t.yaml"),
                     csv_path=str(csv_path), workdir=str(TMP / "work"),
                     launcher=FakeLauncher(),
                     vivado_bat=r"C:\fixture\Vivado\bin\vivado.bat")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    httpd.hw_sock = hw_sock  # keep listening for the test lifetime
    return httpd, port


def get(port, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as r:
        return r.status, r.read(), r.headers.get_content_type()


def test_health_api():
    httpd, port = make_server()
    try:
        status, body, _ = get(port, "/api/health")
        assert status == 200, status
        d = json.loads(body)
        assert [layer["id"] for layer in d["layers"]] == [
            "hw_server", "usb_cable", "jtag_target", "device",
            "debug_cores", "ila_trigger", "csv_fresh", "capture_log",
            "columns", "data_quality"], d
        assert d["overall"] in ("ok", "warn", "fail")
        by_id = {layer["id"]: layer for layer in d["layers"]}
        # hw_server layer is live now (pre-listened fake port), not skipped
        assert by_id["hw_server"]["ok"] is True, by_id["hw_server"]
        assert by_id["usb_cable"]["ok"] is None  # still offline-skipped
    finally:
        httpd.shutdown()


def test_spectrum_status_and_plot():
    httpd, port = make_server()
    try:
        status, body, _ = get(port, "/api/status")
        assert status == 200, body[:200]
        d = json.loads(body)
        assert d["sample_count"] == 256, d
        assert "warnings" in d and "jtag" in d, sorted(d.keys())
        status, body, ctype = get(port, "/spectrum.png")
        assert status == 200 and ctype == "image/png", (status, ctype)
        assert len(body) > 10000, len(body)
    finally:
        httpd.shutdown()


def test_capture_start_stop():
    httpd, port = make_server()
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/capture/start", data=b"n=5")
        with urllib.request.urlopen(req, timeout=10) as response:
            d = json.loads(response.read())
        assert d["ok"] and d["state"] == "OURS", d
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/capture/stop", data=b"")
        with urllib.request.urlopen(req, timeout=10) as response:
            d = json.loads(response.read())
        assert d["ok"] and d["state"] == "IDLE", d
    finally:
        httpd.shutdown()


def test_status_page_and_profile_update():
    httpd, port = make_server()
    try:
        status, body, ctype = get(port, "/status")
        assert status == 200 and "text/html" in ctype
        assert "JTAG" in body.decode("utf-8", "replace")
        assert "ila_name" in body.decode("utf-8", "replace")
        data = urllib.parse.urlencode({
            "fs_hz": "30720000", "decimation": "2", "ila_name": "hw_ila_2"
        }).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/profile",
                                     data=data, method="POST")
        with urllib.request.urlopen(req, timeout=10) as r:
            d = json.loads(r.read())
        from ila_scope.profile import effective_fs_hz
        assert d["ok"] and effective_fs_hz(d["profile"]) == 30720000.0, d
        assert d["profile"]["ila_sample_rate_hz"] == 61440000.0, d
        assert d["profile"]["decimation"] == 2, d
        assert d["profile"]["ila_name"] == "hw_ila_2", d
        saved = (TMP / "t.yaml").read_text(encoding="utf-8")
        assert "ila_sample_rate_hz: 61440000" in saved
        assert "ila_name: hw_ila_2" in saved
    finally:
        httpd.shutdown()


if __name__ == "__main__":
    test_health_api()
    test_spectrum_status_and_plot()
    test_capture_start_stop()
    test_status_page_and_profile_update()
    print("APP_TESTS_OK")
