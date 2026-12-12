"""Self-check summary/colour contract and native-dialog endpoints (offline)."""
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
    def poll(self):
        return None

    def kill(self):
        pass


def _profile(hw_port: int = 1):
    return {"schema_version": 2, "name": "dialog fixture", "ltx": "fixture.ltx",
            "bitstream": "", "ila_name": "hw_ila_1",
            "probes": {"i": {"column": "d_i[15:0]", "bits": 16},
                       "q": {"column": "d_q[15:0]", "bits": 16}},
            "points": 256, "ila_sample_rate_hz": 384e6, "decimation": 1,
            "trigger": {"mode": "immediate"}, "hw_url": f"127.0.0.1:{hw_port}"}


class FakeDialog:
    def __init__(self):
        self.save_calls = []
        self.open_calls = []
        self.save_result = None
        self.open_result = None

    def save_path(self, initial_dir, initial_name):
        self.save_calls.append((initial_dir, initial_name))
        return self.save_result

    def open_path(self, initial_dir):
        self.open_calls.append(initial_dir)
        return self.open_result


@contextmanager
def server_with(dialog=None):
    with tempfile.TemporaryDirectory(prefix="ila_dialog_test_") as temp:
        root = Path(temp)
        import socket as _socket
        hw_sock = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
        hw_sock.bind(("127.0.0.1", 0))
        hw_sock.listen(1)
        hw_port = hw_sock.getsockname()[1]
        profile = _profile(hw_port)
        path = root / "board.yaml"
        path.write_text(yaml.safe_dump(profile), encoding="utf-8")
        capture = root / "live.csv"
        with capture.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["Sample in Buffer", "d_i[15:0]", "d_q[15:0]"])
            for k in range(256):
                angle = 2 * math.pi * k / 32
                writer.writerow([k, "%04x" % (int(9000 * math.cos(angle)) & 0xFFFF),
                                 "%04x" % (int(9000 * math.sin(angle)) & 0xFFFF)])
        logdir = root / "work" / "capture"
        logdir.mkdir(parents=True)
        (logdir / "capture_gen.log").write_text(
            "RESULT:OPENED=xilinx_tcf/Digilent/210319B/0\n"
            "RESULT:JTAG_FREQ=15000000\n"
            "RESULT:VIO=1 RESULT:ILA=1\n"
            "INFO: [Labtools 27-1964] The ILA core 'hw_ila_1' trigger was armed at 2026-Oct-20 10:00:00\n"
            "INFO: [Labtools 27-1966] The ILA core 'hw_ila_1' triggered at 2026-Oct-20 10:00:00\n"
            "ILA_SCOPE EVENT=FRAME_PUBLISHED frames=7 attempt=7\n"
            "ILA_SCOPE TIMING frames=7 run=20 wait=310 upload=8200 write=410 validate=90 publish=30 total=9060\n",
            encoding="utf-8")
        state = AppState(profile, str(path), str(capture), str(root / "work"),
                         launcher=lambda *a: FakeProc(), vivado_bat=r"C:\fixture\vivado.bat",
                         auto_ensure_hw=False, access_log=str(root / "access.log"),
                         dialog_provider=dialog)
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield state, f"http://127.0.0.1:{server.server_port}", root
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            hw_sock.close()


def post(base, path, data):
    request = urllib.request.Request(base + path, data=urllib.parse.urlencode(data).encode())
    try:
        response = urllib.request.urlopen(request, timeout=15)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        return response.status, json.loads(response.read())


def get(base, path):
    with urllib.request.urlopen(base + path, timeout=15) as response:
        return response.status, json.loads(response.read())


def test_health_reports_checked_failed_and_skipped_counts():
    with server_with() as (state, base, _root):
        code, report = get(base, "/api/health")
        assert code == 200, report
        summary = report["summary"]
        assert summary["total"] == len(report["layers"]) == 10, summary
        # A started capture session derives all five hardware layers from its log.
        assert summary["skipped"] == 0, summary
        assert summary["checked"] == summary["total"] - summary["skipped"], summary
        assert summary["failed"] == 0, summary
        assert report["overall"] == "ok", report


def test_capture_log_reports_errors_after_the_last_published_frame():
    import tempfile
    from ila_scope.health import check_capture_log
    tmp_path = Path(tempfile.mkdtemp())
    log = tmp_path / "capture_gen.log"
    log.write_text("ILA_SCOPE EVENT=FRAME_PUBLISHED frames=4 attempt=4\n"
                   "ERROR: [Xicom 50-38] xicom: Unable to connect to debug core(s)\n"
                   "ERROR: [Xicom 50-38] xicom: Unable to connect to debug core(s)\n", encoding="utf-8")
    ok, message, warnings = check_capture_log(log)
    assert ok is False and "Unable to connect" in message, (ok, message)
    assert message.count("Unable to connect") == 1, "duplicate errors must collapse"
    assert warnings == []


def test_capture_log_mismatch_warns_but_stays_ok():
    import tempfile
    from ila_scope.health import check_capture_log
    tmp_path = Path(tempfile.mkdtemp())
    log = tmp_path / "capture_gen.log"
    log.write_text("WARNING: [Labtools 27-1972] Mismatch between the design programmed into the device\n"
                   "ILA_SCOPE EVENT=FRAME_PUBLISHED frames=9 attempt=9\n", encoding="utf-8")
    ok, message, warnings = check_capture_log(log)
    assert ok is True and "27-1972" in warnings[0], (ok, warnings)
    assert "#9" in message, message


def test_capture_log_absent_is_skipped_not_failed():
    import tempfile
    from ila_scope.health import check_capture_log
    tmp_path = Path(tempfile.mkdtemp())
    ok, message, warnings = check_capture_log(tmp_path / "missing.log")
    assert ok is None and "未找到" in message, (ok, message)


def test_csv_freshness_limit_follows_observed_publish_cadence():
    with server_with() as (state, base, root):
        # 30 s apart: a fixed 30 s threshold would call every frame stale.
        import os
        import time
        now = time.time()
        for offset in (90, 60, 30, 0):
            os.utime(root / "live.csv", (now - offset, now - offset))
            state.analyze(force=True)
        assert state.freshness_limit_s >= 90.0, state.freshness_limit_s
        code, status = get(base, "/api/status")
        assert code == 200, status
        assert status["csv_limit_s"] == state.freshness_limit_s
        assert status["csv_stale"] is False, status


def test_save_as_uses_native_dialog_when_path_is_blank():
    dialog = FakeDialog()
    with server_with(dialog) as (state, base, root):
        target = root / "chosen by dialog.yaml"
        dialog.save_result = str(target)
        code, payload = post(base, "/api/profile/save-as", {"name": "renamed"})
        assert code == 200, payload
        assert dialog.save_calls and dialog.save_calls[0][0] == str(root), dialog.save_calls
        assert payload["profile_path"] == str(target), payload
        assert target.is_file() and yaml.safe_load(target.read_text(encoding="utf-8"))["name"] == "renamed"


def test_cancelled_save_dialog_is_not_success():
    dialog = FakeDialog()
    with server_with(dialog) as (state, base, root):
        dialog.save_result = None
        code, payload = post(base, "/api/profile/save-as", {"name": "x"})
        assert code == 409 and payload["ok"] is False, payload
        assert state.profile_path == str(root / "board.yaml")


def test_open_dialog_activates_the_selected_file_in_place():
    dialog = FakeDialog()
    with server_with(dialog) as (state, base, root):
        other = root / "other board.yaml"
        other.write_text(yaml.safe_dump(_profile()), encoding="utf-8")
        dialog.open_result = str(other)
        code, payload = post(base, "/api/profile/open", {"path": ""})
        assert code == 200, payload
        assert payload["profile_path"] == str(other), payload
        assert dialog.open_calls, "native open dialog was not used"
        assert not (root / "profiles").exists(), "opening must not copy into profiles/"


def test_cancelled_open_dialog_keeps_current_profile():
    dialog = FakeDialog()
    with server_with(dialog) as (state, base, root):
        dialog.open_result = None
        before = state.profile_path
        code, payload = post(base, "/api/profile/open", {"path": ""})
        assert code == 409 and payload["ok"] is False, payload
        assert state.profile_path == before


def test_page_has_merged_open_save_dialog_and_health_controls():
    from ila_scope.app import INDEX_HTML
    assert 'id="openProfileBtn"' in INDEX_HTML and "openProfDialog()" in INDEX_HTML
    assert 'id="saveAsBtn"' in INDEX_HTML and "saveProfAsDialog()" in INDEX_HTML
    assert 'id="importProfileFile"' not in INDEX_HTML, "file import must merge into open"
    assert 'id="showSkipped"' in INDEX_HTML
    assert 'id="healthSummary"' in INDEX_HTML
    assert 'id="resumeAutoBtn"' in INDEX_HTML
    assert "#ht tr.ok td" in INDEX_HTML and "#ht tr.fail td" in INDEX_HTML


if __name__ == "__main__":
    test_health_reports_checked_failed_and_skipped_counts()
    test_capture_log_reports_errors_after_the_last_published_frame()
    test_csv_freshness_limit_follows_observed_publish_cadence()
    test_save_as_uses_native_dialog_when_path_is_blank()
    test_cancelled_save_dialog_is_not_success()
    test_open_dialog_activates_the_selected_file_in_place()
    test_cancelled_open_dialog_keeps_current_profile()
    test_page_has_merged_open_save_dialog_and_health_controls()
    print("DIALOG_HEALTH_TESTS_OK")
