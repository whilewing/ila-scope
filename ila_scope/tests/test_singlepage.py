#!/usr/bin/env python3
"""Tests for single-page UI + port fallback (delivery requirements). Offline."""
from __future__ import annotations

import socket
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ila_scope.app import INDEX_HTML, bind_server, make_handler


def test_index_has_all_sections():
    assert "通用 ILA 频谱仪" in INDEX_HTML
    assert 'id="healthBadge"' in INDEX_HTML
    assert 'id="jtagBadge"' in INDEX_HTML
    assert 'id="ht"' in INDEX_HTML  # health table body
    assert 'id="prof"' in INDEX_HTML  # profile form container
    assert 'id="plot"' in INDEX_HTML  # spectrum plot
    assert 'id="mt"' in INDEX_HTML  # markers table
    assert 'href="/status"' not in INDEX_HTML, "no links to a separate status page"
    assert "'/status'" not in INDEX_HTML, "no links to a separate status page"


def test_status_redirects_to_index():
    from ila_scope.app import AppState
    import csv
    import math
    tmp = Path(tempfile.mkdtemp(prefix="ila_single_test_"))
    tmp.mkdir(parents=True, exist_ok=True)
    header = ["Sample in Buffer", "a_i[15:0]", "a_q[15:0]"]
    with open(tmp / "live.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerow(["unsigned"] * 3)
        for k in range(256):
            w.writerow([k, "%04x" % (int(1000 * math.sin(k / 8)) & 0xFFFF),
                        "%04x" % (int(1000 * math.cos(k / 8)) & 0xFFFF)])
    profile = {
        "name": "T", "bitstream": "", "ltx": "D:/x.ltx",
        "probes": {"i": {"column": "a_i[15:0]", "bits": 16},
                   "q": {"column": "a_q[15:0]", "bits": 16}},
        "points": 256, "fs_hz": 61440000.0, "decimation": 1,
        "trigger": {"mode": "immediate"},
    }
    state = AppState(profile=profile, profile_path=str(tmp / "t.yaml"),
                     csv_path=str(tmp / "live.csv"), workdir=str(tmp / "w"))

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = urllib.request.build_opener(NoRedirect)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        try:
            opener.open(f"http://127.0.0.1:{port}/status", timeout=10)
            raise AssertionError("expected redirect, got 200")
        except urllib.error.HTTPError as e:
            assert e.code == 302, e.code
            assert e.headers.get("Location") == "/", e.headers.get("Location")
        # index itself serves the merged page
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=10) as r:
            body = r.read().decode("utf-8")
        assert "JTAG 归属" in body and "自检" in body
    finally:
        httpd.shutdown()


def test_bind_server_skips_busy_port():
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    blocker.bind(("127.0.0.1", 0))
    busy = blocker.getsockname()[1]
    blocker.listen(1)
    try:
        httpd, port = bind_server("127.0.0.1", busy, _dummy_handler())
        assert port != busy, "must skip the busy port"
        httpd.server_close()
    finally:
        blocker.close()


def _dummy_handler():
    from http.server import BaseHTTPRequestHandler

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass

    return H


def test_frontend_error_guards():
    # 2026-10-15 field lesson: backend {ok:false} must render as readable
    # text, never as "undefined" + empty widgets.
    assert "d.ok===false" in INDEX_HTML.replace(" ", "")
    assert "d.main_freq_mhz===undefined" in INDEX_HTML.replace(" ", "")
    assert "自检: 异常(" in INDEX_HTML
    assert "!d||!d.overall" in INDEX_HTML.replace(" ", "")


def test_auto_refresh_loop():
    # 2026-10-15 field lesson: page must refresh by itself (legacy parity).
    assert 'id="autoRefresh"' in INDEX_HTML
    assert 'id="refreshMs"' in INDEX_HTML
    assert "setTimeout(loop" in INDEX_HTML
    assert "loadProf().then" in INDEX_HTML
    # A health poll must not reload and overwrite unsaved Profile edits.
    health_body = INDEX_HTML.split("async function health(", 1)[1].split("async function startCapture(", 1)[0]
    assert "loadProf(" not in health_body and "setProfile(" not in health_body
    # 2026-10-15 fix: no request pile-up — skip a cycle while the previous
    # status is still in flight; image failures must say so on the page
    # instead of silently showing a stale plot.
    assert "inFlight" in INDEX_HTML
    assert "AbortController" in INDEX_HTML and "controller.abort()" in INDEX_HTML
    assert "onerror" in INDEX_HTML
    assert "频谱图加载失败" in INDEX_HTML


def test_abnormal_stop_banner():
    # 2026-10-16 field lesson: dead batch must banner with stop_reason +
    # last_error + fix, never look like silent "no response".
    assert "stop_reason" in INDEX_HTML
    assert "采集停止(" in INDEX_HTML
    assert "jtag.last_error" in INDEX_HTML
    assert "不能单凭通用错误认定外部占用" in INDEX_HTML
    assert "需重烧 bit 后再点恢复采集" not in INDEX_HTML


if __name__ == "__main__":
    test_index_has_all_sections()
    test_status_redirects_to_index()
    test_frontend_error_guards()
    test_auto_refresh_loop()
    test_abnormal_stop_banner()
    test_bind_server_skips_busy_port()
    print("SINGLEPAGE_TESTS_OK")
