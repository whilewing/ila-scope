"""Real-browser offline fixture. Never launches Vivado or touches JTAG.

Run: python -u -m ila_scope.tests.browser_fixture
Only this fixture exposes /_fixture/* diagnostics; production does not.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from collections import Counter
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from ila_scope.app import AppState, make_handler
from ila_scope.tests.test_usability_api import fixture_profile
import yaml
import csv
import math


class FixtureProcess:
    def __init__(self):
        self.rc = None
        self.deny_stop = False

    def poll(self):
        return self.rc

    def kill(self):
        if self.deny_stop:
            raise PermissionError("OFFLINE injected stop denial")
        self.rc = -9


class FixtureDialog:
    """Stands in for the native Windows dialog; the browser cannot open one."""

    def __init__(self):
        self.save_result = None
        self.open_result = None
        self.calls = []

    def save_path(self, initial_dir, initial_name):
        self.calls.append(("save", initial_dir, initial_name))
        return self.save_result

    def open_path(self, initial_dir):
        self.calls.append(("open", initial_dir))
        return self.open_result


DEFAULT_SCAN_LOG = (
    "SCAN|TARGETS|localhost:3121/xilinx_tcf/Digilent/SYNTHETIC_SERIAL\n"
    "SCAN|TARGET|localhost:3121/xilinx_tcf/Digilent/SYNTHETIC_SERIAL\n"
    "SCAN|DEVICE|arm_dap_0|arm_dap\nSCAN|DEVICE|xc7z045_1|xc7z045\n"
    "SCAN|SELECTED|xc7z045_1|xc7z045|single\nSCAN|LTX|xc7z045_1|ok|\n"
    "SCAN|ILA|hw_ila_2|5120|xc7z045_1\n"
    "SCAN|PROBE|hw_ila_2|fixture_i[15:0]|16\nSCAN|PROBE|hw_ila_2|fixture_q[15:0]|16\n"
    "SCAN|PROBE|hw_ila_2|rx_valid|1\nSCAN|DONE|ilas=1|probes=3\n")


class FixtureScan:
    """The offline stand-in for the Vivado scan batch (installed as AppState.scan_runner).

    No process is ever started: results are scripted through /_fixture/action and an
    optional barrier holds the scan "in flight" until the test releases it.
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.queue = []
        self.calls = []
        self.hold = False
        self.entered = threading.Event()
        self.release = threading.Event()
        self.tree_gone = threading.Event()  # answer of the fake "is the scan's process tree gone?" re-check

    def __call__(self, cmd, timeout_s=None):
        tcl = Path(cmd[-1]).read_text(encoding="utf-8")
        with self.lock:
            self.calls.append(tcl)
            item = self.queue.pop(0) if self.queue else {"stdout": DEFAULT_SCAN_LOG, "stderr": "", "returncode": 0}
            hold = self.hold
        if hold:
            self.entered.set()
            self.release.wait(60)
        if item.get("unconfirmed"):
            from ila_scope.scan import ScanTimeout
            self.tree_gone.clear()
            raise ScanTimeout(cmd, timeout_s, output=item["stdout"], stderr=item["stderr"],
                              exited=self.tree_gone.is_set, detail="fixture: kill not confirmed")
        return SimpleNamespace(**{k: v for k, v in item.items() if k != "unconfirmed"})


def main():
    root = Path(tempfile.mkdtemp(prefix="ila_browser_fixture_"))
    profile_path = root / "board fixture.yaml"
    profile_path.write_text(yaml.safe_dump(fixture_profile()), encoding="utf-8")
    capture = root / "fixture.csv"
    with capture.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Sample in Buffer", "fixture_i[15:0]", "fixture_q[15:0]"])
        w.writerow(["UNSIGNED", "HEX", "HEX"])
        for k in range(5120):
            angle = 2 * math.pi * (k // 20) / 32
            w.writerow([k, f"{int(10000*math.cos(angle)) & 65535:04x}",
                        f"{int(10000*math.sin(angle)) & 65535:04x}"])
    logdir = root / "work" / "capture"
    logdir.mkdir(parents=True, exist_ok=True)
    (logdir / "capture_gen.log").write_text(
        "TRIGGER immediate\n"
        "INFO: [Labtools 27-1966] The ILA core 'hw_ila_1' triggered at 2026-Oct-20 10:00:00\n"
        "ILA_SCOPE EVENT=FRAME_PUBLISHED frames=12 attempt=12\n"
        "ILA_SCOPE TIMING frames=12 run=20 wait=310 upload=8200 write=410 validate=90 publish=30 total=9060\n",
        encoding="utf-8")
    state = AppState(fixture_profile(), str(profile_path), str(capture), str(root / "work"),
                     launcher=lambda *a: FixtureProcess(),
                     vivado_bat=r"C:\OFFLINE_FIXTURE\bin\vivado.bat",
                     auto_ensure_hw=False, access_log=str(root / "access.log"),
                     dialog_provider=FixtureDialog())
    dialog = state.dialog_provider
    scan = FixtureScan()
    state.scan_runner = scan  # explicit boundary: /api/scan never reaches the production process launcher
    state.supervisor.start_tailer = lambda: None
    requests = Counter()
    base_handler = make_handler(state)

    class Handler(base_handler):
        def do_GET(self):
            path = urlparse(self.path).path
            requests[path] += 1
            if path == "/_fixture/info":
                self._json({"root": str(root), "requests": dict(requests),
                            "capture": state.supervisor.status(),
                            "scan": {"calls": len(scan.calls), "last_tcl": scan.calls[-1] if scan.calls else "",
                                     "active": state.scan_active, "held": scan.hold}})
            else:
                super().do_GET()

        def do_POST(self):
            if urlparse(self.path).path != "/_fixture/action":
                return super().do_POST()
            form = parse_qs(self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode())
            action = form.get("action", [""])[0]
            sup = state.supervisor
            if action == "completion_pending":
                sup.frames_seen = sup.target_frames = sup._done_frames = 1
                sup.state = "COMPLETING"
            elif action == "completion_exit":
                sup.proc.rc = 0
            elif action == "deny_stop":
                sup.proc.deny_stop = True
            elif action == "allow_stop":
                sup.proc.deny_stop = False
            elif action == "scan_script":
                scan.queue.append({"stdout": form.get("stdout", [DEFAULT_SCAN_LOG])[0],
                                   "stderr": form.get("stderr", [""])[0],
                                   "returncode": int(form.get("returncode", ["0"])[0]),
                                   "unconfirmed": form.get("unconfirmed", ["0"])[0] == "1"})
            elif action == "scan_tree_gone":
                scan.tree_gone.set()
            elif action == "scan_hold":
                scan.hold = True
                scan.release.clear()
                scan.entered.clear()
            elif action == "scan_entered":
                return self._json({"ok": True, "entered": scan.entered.is_set()})
            elif action == "scan_release":
                scan.hold = False
                scan.release.set()
            elif action == "stale":
                old = time.time() - 3600
                os.utime(capture, (old, old))
            elif action in ("dialog_save", "dialog_open"):
                target = form.get("path", [""])[0]
                if action == "dialog_save":
                    dialog.save_result = target
                else:
                    dialog.open_result = target
            else:
                return self._json({"ok": False, "error": "Unknown offline fixture action"}, 400)
            self._json({"ok": True, "capture": sup.status()})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    print(json.dumps({"url": f"http://127.0.0.1:{server.server_port}", "root": str(root)}), flush=True)
    try:
        server.serve_forever()
    finally:
        scan.release.set()  # never leave a held scan thread behind
        server.server_close()


if __name__ == "__main__":
    main()
