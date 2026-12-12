#!/usr/bin/env python3
"""Approved v2 rate/profile/axes API tests. Fake launcher; no hardware."""
from __future__ import annotations

import csv
import json
import math
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ila_scope.app import AppState, make_handler


class FakeProc:
    def __init__(self):
        self.killed = False

    def poll(self):
        return -9 if self.killed else None

    def kill(self):
        self.killed = True


class FakeLauncher:
    def __call__(self, cmd, log):
        return FakeProc()


def fixture_profile():
    return {"schema_version": 2, "name": "fixture", "ltx": "fixture.ltx",
            "bitstream": "", "ila_name": "hw_ila_2",
            "probes": {"i": {"column": "fixture_i[15:0]", "bits": 16},
                       "q": {"column": "fixture_q[15:0]", "bits": 16}},
            "points": 5120, "ila_sample_rate_hz": 384e6, "decimation": 20,
            "trigger": {"mode": "immediate"}, "hw_url": "127.0.0.1:1"}


@contextmanager
def fixture_server():
    with tempfile.TemporaryDirectory(prefix="ila_v2_api_") as temp:
        root = Path(temp)
        profile = fixture_profile()
        path = root / "board fixture.yaml"
        path.write_text(yaml.safe_dump(profile), encoding="utf-8")
        capture = root / "fixture.csv"
        with capture.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["Sample in Buffer", "fixture_i[15:0]", "fixture_q[15:0]"])
            w.writerow(["UNSIGNED", "HEX", "HEX"])
            for k in range(5120):
                angle = 2 * math.pi * (k // 20) / 32
                i, q = int(10000 * math.cos(angle)), int(10000 * math.sin(angle))
                w.writerow([k, f"{i & 65535:04x}", f"{q & 65535:04x}"])
        state = AppState(profile, str(path), str(capture), str(root / "work"),
                         launcher=FakeLauncher(), vivado_bat=r"C:\fixture\bin\vivado.bat",
                         auto_ensure_hw=False, access_log=str(root / "access.log"))
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield state, f"http://127.0.0.1:{server.server_port}", root
        finally:
            state.supervisor.stop_capture()
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


def request(base, path, data=None):
    req = urllib.request.Request(base + path,
        data=urllib.parse.urlencode(data).encode() if data is not None else None)
    try:
        response = urllib.request.urlopen(req, timeout=15)
    except urllib.error.HTTPError as e:
        response = e
    with response:
        content = response.read()
        if response.headers.get_content_type() == "application/json":
            content = json.loads(content)
        return response.status, content


def test_raw_rate_derives_fft_rate_and_independent_override_is_refused():
    with fixture_server() as (state, base, root):
        result = state.analyze()
        assert result.fs_hz == 19.2e6, result.fs_hz
        assert result.sample_count == 256
        code, d = request(base, "/api/status?decimation=20")
        assert code == 200, d
        assert d["ila_sample_rate_hz"] == 384e6, d
        assert d["fs_hz"] == 19.2e6, d
        assert abs(d["main_freq_mhz"] - 0.6) < 1e-9, d
        code, d = request(base, "/api/status?fs_mhz=1")
        assert code == 400 and not d["ok"], d


def test_y_axis_api_rejects_invalid_bounds_and_accepts_deep_floor():
    with fixture_server() as (state, base, root):
        code, d = request(base, "/spectrum.png?yscale=manual&ymin=10&ymax=-180")
        assert code == 400 and not d["ok"], (code, str(d)[:100])
        code, png = request(base, "/spectrum.png?yscale=manual&ymin=-220&ymax=10")
        assert code == 200 and png.startswith(b"\x89PNG\r\n\x1a\n")


def test_profile_paths_save_as_open_import_and_invalid_input_are_transactional():
    with fixture_server() as (state, base, root):
        original = Path(state.profile_path)
        original_bytes = original.read_bytes()
        code, d = request(base, "/api/profile")
        assert d.get("profile_path") == str(original.resolve()), d
        target = root / "中文 board custom.yaml"
        code, d = request(base, "/api/profile/save-as", {"path": str(target), "ila_sample_rate_hz": "384000000"})
        assert code == 200 and d["ok"] and target.is_file(), d
        assert Path(d["profile_path"]) == target.resolve()
        assert original.read_bytes() == original_bytes
        saved = target.read_bytes()
        code, d = request(base, "/api/profile/save-as", {"path": str(target)})
        assert code == 409 and target.read_bytes() == saved, d
        code, d = request(base, "/api/profile/open", {"path": str(original)})
        assert code == 200 and Path(d["profile_path"]) == original.resolve(), d
        code, d = request(base, "/api/profile/import", {"filename": "another custom.yaml", "content": yaml.safe_dump(fixture_profile())})
        assert code == 200 and Path(d["profile_path"]).name == "another custom.yaml", d
        active = state.profile_path
        code, d = request(base, "/api/profile/import", {"filename": "bad.yaml", "content": "name: [broken"})
        assert code == 400 and state.profile_path == active, d
        code, d = request(base, "/api/capture/start", {})
        assert code == 200 and d["ok"], d
        code, d = request(base, "/api/profile/open", {"path": str(original)})
        assert code == 409 and state.profile_path == active, d


def test_frozen_frame_plot_matches_status_and_stale_data_is_explicit():
    import os
    import time
    with fixture_server() as (state, base, root):
        old = time.time() - 3600
        os.utime(state.csv_path, (old, old))
        code, d = request(base, "/api/status")
        assert code == 200 and d.get("frame_token"), d
        assert d.get("csv_stale") is True and d["csv_age_s"] >= 3500, d
        assert any("过期" in w or "stale" in w.lower() for w in d["warnings"]), d
        token = d["frame_token"]
        Path(state.csv_path).unlink()
        code, png = request(base, "/spectrum.png?frame_token=" + token)
        assert code == 200 and png.startswith(b"\x89PNG\r\n\x1a\n")
        code, missing = request(base, "/api/status")
        assert code == 404 and not missing["ok"], missing


def test_capture_controls_require_explicit_post_requests():
    with fixture_server() as (state, base, root):
        code, d = request(base, "/api/capture/start?n=1")
        assert code == 405 and state.supervisor.status()["state"] == "IDLE", d
        code, d = request(base, "/api/capture/stop")
        assert code == 405, d


if __name__ == "__main__":
    test_raw_rate_derives_fft_rate_and_independent_override_is_refused()
    test_y_axis_api_rejects_invalid_bounds_and_accepts_deep_floor()
    test_profile_paths_save_as_open_import_and_invalid_input_are_transactional()
    test_frozen_frame_plot_matches_status_and_stale_data_is_explicit()
    test_capture_controls_require_explicit_post_requests()
    print("USABILITY_API_TESTS_OK")

def test_health_report_is_cached_between_polls():
    import ila_scope.app as app_mod
    calls = {"n": 0}
    real = app_mod.HealthChecker

    class Counting(real):
        def run(self):
            calls["n"] += 1
            return super().run()

    app_mod.HealthChecker = Counting
    try:
        with fixture_server() as (state, base, root):
            code1, d1 = request(base, "/api/health")
            code2, d2 = request(base, "/api/health")
    finally:
        app_mod.HealthChecker = real
    assert code1 == 200 and code2 == 200, (code1, d1, code2, d2)
    assert calls["n"] == 1, f"health probes must run once per cache window, ran {calls['n']}x"
    assert d1["overall"] == d2["overall"]

def test_scan_endpoint_reports_hardware_and_fills_profile():
    """POST /api/scan must return devices/cores and Profile suggestions."""
    from unittest import mock
    from ila_scope.scan import parse_scan_output
    # A trustworthy transcript names its target and selected device and declares
    # what it enumerated (a bare DONE without identity is no longer accepted).
    log = ("SCAN|TARGETS|localhost:3121/xilinx_tcf/Digilent/SYNTHETIC_SERIAL\n"
           "SCAN|TARGET|localhost:3121/xilinx_tcf/Digilent/SYNTHETIC_SERIAL\n"
           "SCAN|DEVICE|arm_dap_0|arm_dap\n"
           "SCAN|DEVICE|xc7z045_1|xc7z045\n"
           "SCAN|SELECTED|xc7z045_1|xc7z045|single\n"
           "SCAN|LTX|xc7z045_1|ok|\n"
           "SCAN|ILA|hw_ila_2|16384|xc7z045_1\n"
           "SCAN|PROBE|hw_ila_2|o_rx_data_i[15:0]|16\n"
           "SCAN|PROBE|hw_ila_2|o_rx_data_q[15:0]|16\n"
           "SCAN|DONE|ilas=1|probes=2\n")
    with mock.patch("ila_scope.scan.run_scan", return_value=parse_scan_output(log)):
        with fixture_server() as (state, base, root):
            code, d = request(base, "/api/scan", data={})
    assert code == 200, d
    assert d["ok"] is True
    assert [x["name"] for x in d["scan"]["devices"]] == ["arm_dap_0", "xc7z045_1"]
    sg = d["suggestions"]
    assert sg["device"] == "xc7z045_1", sg
    assert sg["points"] == 16384
    assert sg["i_col"] == "o_rx_data_i[15:0]"
    assert sg["q_col"] == "o_rx_data_q[15:0]"

