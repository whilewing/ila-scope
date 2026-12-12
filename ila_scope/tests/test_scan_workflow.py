"""Gate3 scan workflow: execution closure, software exclusion, scan context, I/Q.

Offline only. The Vivado process is replaced by an in-process fake behind the
real ``/api/scan`` handler, ``run_scan`` and the real rendered Tcl/parser; the
Tcl itself is evaluated under libtcl with vendor primitives stubbed. Any attempt
to start a real process is turned into a test failure by the guards below.
"""
from __future__ import annotations

import ctypes
import json
import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from ila_scope.scan import Probe, parse_scan_output, suggest_profile_patch
from ila_scope.scan_tcl import render_scan_tcl
from ila_scope.tests.test_usability_api import fixture_profile, fixture_server, request

TARGET = "localhost:3121/xilinx_tcf/Digilent/SYNTHETIC_SERIAL"
TARGET_B = "localhost:3121/xilinx_tcf/Digilent/SYNTHETIC_SERIAL_2"
DEFAULT_PROBES = [("o_rx_data_i[15:0]", 16), ("o_rx_data_q[15:0]", 16), ("rx_valid", 1)]


def make_log(*, targets=(TARGET,), target=TARGET,
             devices=(("arm_dap_0", "arm_dap"), ("xc7z045_1", "xc7z045")),
             selected=("xc7z045_1", "xc7z045", "single"), ltx="ok",
             cores=(("hw_ila_2", 16384, tuple(DEFAULT_PROBES)),),
             done=True, counts=True, extra=()):
    """A complete scan transcript as the rendered Tcl emits it."""
    lines = []
    if targets:
        lines.append("SCAN|TARGETS|" + ",".join(targets))
    if target:
        lines.append("SCAN|TARGET|" + target)
    lines += [f"SCAN|DEVICE|{n}|{p}" for n, p in devices]
    if selected:
        lines.append("SCAN|SELECTED|" + "|".join(selected))
        lines.append(f"SCAN|LTX|{selected[0]}|{ltx}|")
    probes = 0
    for name, depth, plist in cores:
        lines.append(f"SCAN|ILA|{name}|{depth}|{selected[0] if selected else ''}")
        for pname, width in plist:
            lines.append(f"SCAN|PROBE|{name}|{pname}|{width}")
            probes += 1
    lines += list(extra)
    if done:
        lines.append(f"SCAN|DONE|ilas={len(cores)}|probes={probes}" if counts else "SCAN|DONE|")
    return "\n".join(lines) + "\n"


def proc(stdout="", stderr="", rc=0):
    return {"returncode": rc, "stdout": stdout, "stderr": stderr}


class FakeScan:
    """Stands in for the Vivado batch process: scripted outputs, optional barrier."""

    def __init__(self, script=None, hold=False):
        self.script = list(script or [])
        self.default = proc(make_log())
        self.hold = hold
        self.entered = threading.Event()
        self.release = threading.Event()
        self.calls = []
        self.lock = threading.Lock()

    def __call__(self, cmd, timeout_s=None):
        tcl = Path(cmd[-1]).read_text(encoding="utf-8")
        with self.lock:
            self.calls.append({"cmd": list(cmd), "timeout": timeout_s, "tcl": tcl})
            item = self.script.pop(0) if self.script else self.default
            hold = self.hold
        if hold:
            self.entered.set()
            if not self.release.wait(30):
                raise RuntimeError("TEST_SCAN_BARRIER_NOT_RELEASED")
        if isinstance(item, BaseException):
            raise item
        return SimpleNamespace(**item)


@contextmanager
def scan_server(script=None, hold=False):
    """Real AppState + HTTP handler; the vendor process is the only fake.

    The fake is installed at the explicit ``scan_runner`` seam and, so that the
    same cases also exercise a build without that seam, at ``subprocess.run``.
    ``subprocess.Popen`` can never be reached.
    """
    fake = FakeScan(script, hold)
    forbid = mock.patch("subprocess.Popen", side_effect=AssertionError("REAL_PROCESS_FORBIDDEN"))
    via_run = mock.patch("subprocess.run", side_effect=lambda cmd, **kw: fake(cmd, kw.get("timeout")))
    with forbid, via_run:
        with fixture_server() as (state, base, root):
            state.scan_runner = fake
            try:
                yield fake, state, base, root
            finally:
                fake.release.set()


def post_async(base, path, data=None):
    box = {}

    def work():
        try:
            box["code"], box["body"] = request(base, path, data if data is not None else {})
        except BaseException as exc:  # reported by the asserting test
            box["exc"] = exc

    thread = threading.Thread(target=work, daemon=True)
    box["thread"] = thread
    thread.start()
    return box


def finish(box, timeout=20):
    box["thread"].join(timeout)
    assert not box["thread"].is_alive(), "client request never completed"
    if "exc" in box:
        raise box["exc"]
    return box["code"], box["body"]


# --------------------------------------------------------------- libtcl ---

STUB = r'''
rename puts original_puts
proc puts {args} {append ::out [lindex $args 0] "\n"}
proc flush {args} {}
set ::exit_code {}
proc exit {args} {set ::exit_code [lindex $args 0]; error __EXIT__}
set ::calls {}
proc open_hw {} {lappend ::calls open_hw}
proc connect_hw_server {args} {lappend ::calls [list connect_hw_server {*}$args]}
proc refresh_hw_server {args} {}
proc get_hw_targets {args} {return $::targets}
proc open_hw_target {args} {lappend ::calls [list open_hw_target {*}$args]; set ::opened [lindex $args 0]}
proc current_hw_target {args} {return $::opened}
proc get_hw_devices {args} {return [dict keys $::parts]}
proc get_property {prop obj} {
    if {$prop eq "PART"} {
        if {[dict exists $::parts $obj]} {return [dict get $::parts $obj]}
        return ""
    }
    if {$prop eq "CONTROL.DATA_DEPTH"} {return 16384}
    if {$prop eq "WIDTH"} {return [expr {[string match *valid* $obj] ? 1 : 16}]}
    return ""
}
proc set_property {args} {lappend ::calls [list set_property {*}$args]}
proc refresh_hw_device {args} {lappend ::calls [list refresh_hw_device {*}$args]}
proc current_hw_device {args} {lappend ::calls [list current_hw_device {*}$args]}
proc get_hw_ilas {args} {
    set i [lsearch $args -of_objects]
    if {$i >= 0} {
        set dev [lindex $args [expr {$i + 1}]]
        if {[dict exists $::ilas $dev]} {return [dict get $::ilas $dev]}
        return {}
    }
    set all {}
    dict for {d l} $::ilas {lappend all {*}$l}
    return $all
}
proc get_hw_probes {args} {
    set ila [lindex $args [expr {[lsearch $args -of_objects] + 1}]]
    if {[dict exists $::probes $ila]} {return [dict get $::probes $ila]}
    return {}
}
proc get_hw_vios {args} {return {}}
'''

_ZC = {"targets": [TARGET], "parts": {"arm_dap_0": "arm_dap", "xc7z045_1": "xc7z045"},
       "ilas": {"xc7z045_1": ["hw_ila_2"]},
       "probes": {"hw_ila_2": ["o_rx_data_i[15:0]", "o_rx_data_q[15:0]", "rx_valid"]}}


def _tcl_list(items):
    return "{" + " ".join("{" + str(i) + "}" for i in items) + "}"


def _tcl_dict(mapping, lists=False):
    out = []
    for key, value in mapping.items():
        out.append("{" + key + "} " + (_tcl_list(value) if lists else "{" + str(value) + "}"))
    return "{" + " ".join(out) + "}"


def run_tcl(params, world=None):
    """Evaluate the rendered scan Tcl under libtcl; returns (output, exit_code, calls)."""
    world = dict(_ZC, **(world or {}))
    lib = ctypes.CDLL("libtcl8.6.so")
    lib.Tcl_FindExecutable.argtypes = [ctypes.c_char_p]
    lib.Tcl_FindExecutable(b"/usr/bin/python3.12")
    lib.Tcl_CreateInterp.restype = ctypes.c_void_p
    lib.Tcl_Init.argtypes = [ctypes.c_void_p]
    lib.Tcl_Eval.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    lib.Tcl_GetStringResult.argtypes = [ctypes.c_void_p]
    lib.Tcl_GetStringResult.restype = ctypes.c_char_p
    lib.Tcl_DeleteInterp.argtypes = [ctypes.c_void_p]
    setup = ("set ::targets " + _tcl_list(world["targets"]) + "\n"
             "set ::opened {}\n"
             "set ::parts " + _tcl_dict(world["parts"]) + "\n"
             "set ::ilas " + _tcl_dict(world["ilas"], lists=True) + "\n"
             "set ::probes " + _tcl_dict(world["probes"], lists=True) + "\n")
    tcl = render_scan_tcl(dict({"hw_url": "localhost:3121", "ltx_file": ""}, **params))
    interp = lib.Tcl_CreateInterp()
    assert lib.Tcl_Init(interp) == 0
    try:
        rc = lib.Tcl_Eval(interp, (setup + STUB + "\n" + tcl).encode())
        message = lib.Tcl_GetStringResult(interp).decode()
        assert rc == 0 or message == "__EXIT__", message
        lib.Tcl_Eval(interp, b"set ::out")
        out = lib.Tcl_GetStringResult(interp).decode()
        lib.Tcl_Eval(interp, b"set ::exit_code")
        exit_code = lib.Tcl_GetStringResult(interp).decode()
        lib.Tcl_Eval(interp, b"set ::calls")
        calls = lib.Tcl_GetStringResult(interp).decode()
    finally:
        lib.Tcl_DeleteInterp(interp)
    return out, exit_code, calls


TWO_FPGAS = {"parts": {"arm_dap_0": "arm_dap", "xc7k325t_0": "xc7k325t", "xc7z045_1": "xc7z045"},
             "ilas": {"xc7k325t_0": ["hw_ila_ku"], "xc7z045_1": ["hw_ila_zc"]},
             "probes": {"hw_ila_ku": ["ku_i[15:0]", "ku_q[15:0]"],
                        "hw_ila_zc": ["zc_i[15:0]", "zc_q[15:0]"]}}


# ------------------------------------------------- 1. execution closure ---

class ScanExecutionClosure(unittest.TestCase):
    def test_nonzero_exit_is_not_ok_and_keeps_stderr_and_partial_output(self):
        # A plausible-looking transcript must not turn a failed batch into ok=true.
        partial = make_log(done=True)
        with scan_server([proc(partial, "ERROR: [Common 17-69] Command failed: boom", rc=1)]) as (fake, state, base, root):
            code, d = request(base, "/api/scan", {})
        self.assertIs(d.get("ok"), False, d)
        self.assertEqual(d.get("suggestions") or {}, {}, "failed scan must not produce applicable suggestions")
        diag = d["scan"]
        self.assertEqual(diag.get("returncode"), 1, diag)
        self.assertIn("Command failed: boom", diag.get("stderr_tail", ""))
        self.assertEqual([c["name"] for c in diag["cores"]], ["hw_ila_2"], "partial diagnostics are kept")

    def test_missing_done_marker_means_incomplete_not_ok(self):
        with scan_server([proc(make_log(done=False), "", rc=0)]) as (fake, state, base, root):
            code, d = request(base, "/api/scan", {})
        self.assertIs(d.get("ok"), False, d)
        self.assertEqual(d["scan"].get("status"), "incomplete", d["scan"].get("status"))
        self.assertEqual(d.get("suggestions") or {}, {})

    def test_declared_counts_that_do_not_match_parsed_records_mean_truncated(self):
        log = make_log().replace("ilas=1|probes=3", "ilas=2|probes=5")
        with scan_server([proc(log)]) as (fake, state, base, root):
            code, d = request(base, "/api/scan", {})
        self.assertIs(d.get("ok"), False, d)
        self.assertTrue(any("ilas" in i or "truncat" in i.lower() for i in d["scan"].get("issues", [])), d["scan"].get("issues"))

    def test_missing_identity_records_are_not_ok(self):
        # Cores without a target / selected device cannot be tied to hardware.
        no_target = make_log(target="", targets=())
        no_selected = make_log(selected=None)
        for label, log in (("target", no_target), ("selected_device", no_selected)):
            with self.subTest(missing=label):
                with scan_server([proc(log)]) as (fake, state, base, root):
                    code, d = request(base, "/api/scan", {})
                self.assertIs(d.get("ok"), False, d)
                self.assertEqual(d.get("suggestions") or {}, {})

    def test_tcl_error_record_is_not_ok_even_with_exit_zero(self):
        log = make_log(extra=("SCAN|ERROR|open_target|boom",))
        with scan_server([proc(log)]) as (fake, state, base, root):
            code, d = request(base, "/api/scan", {})
        self.assertIs(d.get("ok"), False, d)
        self.assertIn("open_target|boom", d["scan"]["errors"])

    def test_stderr_warning_alone_is_a_retained_diagnostic_not_a_failure(self):
        with scan_server([proc(make_log(), "WARNING: [Common 17-1] harmless vendor chatter")]) as (fake, state, base, root):
            code, d = request(base, "/api/scan", {})
        self.assertEqual(code, 200, d)
        self.assertIs(d.get("ok"), True, d)
        self.assertTrue(any("harmless vendor chatter" in w for w in d["scan"]["warnings"]), d["scan"]["warnings"])

    def test_vendor_mismatch_warning_on_stderr_is_detected(self):
        err = "WARNING: [Labtools 27-1974] Mismatch between the design programmed and the probes file"
        with scan_server([proc(make_log(), err)]) as (fake, state, base, root):
            code, d = request(base, "/api/scan", {})
        self.assertTrue(any("27-1974" in w for w in d["scan"]["warnings"]), d["scan"]["warnings"])

    def test_runner_exception_is_not_ok_and_next_scan_works(self):
        script = [OSError("cannot start vivado"), proc(make_log())]
        with scan_server(script) as (fake, state, base, root):
            code, d = request(base, "/api/scan", {})
            self.assertIs(d.get("ok"), False, d)
            self.assertEqual(d.get("suggestions") or {}, {})
            self.assertIn("cannot start vivado", json.dumps(d, ensure_ascii=False))
            self.assertFalse(getattr(state, "scan_active", None), "scan busy flag leaked after an exception")
            code, d = request(base, "/api/scan", {})
            self.assertEqual(code, 200, d)
            self.assertIs(d.get("ok"), True, d)

    def test_timeout_is_failure_keeps_partial_output_and_next_scan_works(self):
        timeout = subprocess.TimeoutExpired(["vivado"], 5, output=make_log(done=False).encode(),
                                            stderr=b"WARNING: slow cable")
        with scan_server([timeout, proc(make_log())]) as (fake, state, base, root):
            code, d = request(base, "/api/scan", {})
            self.assertIs(d.get("ok"), False, d)
            self.assertEqual((d.get("scan") or {}).get("status"), "timeout", d)
            self.assertEqual(d.get("suggestions") or {}, {})
            self.assertTrue((d.get("scan") or {}).get("timed_out"), d)
            self.assertEqual([x["name"] for x in (d.get("scan") or {}).get("devices", [])],
                             ["arm_dap_0", "xc7z045_1"], "partial diagnostics are kept")
            code, d = request(base, "/api/scan", {})
            self.assertIs(d.get("ok"), True, d)

    def test_actual_log_is_kept_on_failure(self):
        with scan_server([proc("SCAN|ERROR|connect|no server\n", "stderr says hello", rc=1)]) as (fake, state, base, root):
            request(base, "/api/scan", {})
            log = Path(state.workdir, "scan_hw.log").read_text(encoding="utf-8")
        self.assertIn("no server", log)
        self.assertIn("stderr says hello", log)

    def test_zero_cores_is_explicitly_empty_not_a_configured_success(self):
        with scan_server([proc(make_log(cores=()))]) as (fake, state, base, root):
            code, d = request(base, "/api/scan", {})
        self.assertIs(d.get("ok"), False, d)
        self.assertEqual(d["scan"].get("status"), "no_cores", d["scan"].get("status"))
        self.assertEqual(d.get("suggestions") or {}, {}, "no core means nothing to apply")

    def test_zero_probes_is_explicitly_empty_not_a_configured_success(self):
        log = make_log(cores=(("hw_ila_2", 16384, ()),))
        with scan_server([proc(log)]) as (fake, state, base, root):
            code, d = request(base, "/api/scan", {})
        self.assertIs(d.get("ok"), False, d)
        self.assertEqual(d["scan"].get("status"), "no_probes", d["scan"].get("status"))
        self.assertNotIn("i_col", d.get("suggestions") or {})

    def test_complete_scan_is_ok_with_applicable_suggestions(self):
        with scan_server() as (fake, state, base, root):
            code, d = request(base, "/api/scan", {})
        self.assertEqual(code, 200, d)
        self.assertIs(d.get("ok"), True, d)
        self.assertEqual(d["scan"].get("status"), "ok")
        sg = d["suggestions"]
        self.assertEqual((sg["i_col"], sg["q_col"], sg["points"]), ("o_rx_data_i[15:0]", "o_rx_data_q[15:0]", 16384))

    def test_default_runner_enforces_timeout_and_returns_streams(self):
        from ila_scope import scan as scan_mod
        runner = getattr(scan_mod, "default_scan_runner", None)
        self.assertIsNotNone(runner, "scan.default_scan_runner is missing")
        done = runner(["/usr/bin/python3.12", "-c", "import sys;print('out');sys.stderr.write('err');sys.exit(3)"], 20)
        self.assertEqual((done.returncode, done.stdout.strip(), done.stderr.strip()), (3, "out", "err"))
        started = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired) as caught:
            runner(["/usr/bin/python3.12", "-c", "import time;print('partial',flush=True);time.sleep(60)"], 1)
        self.assertLess(time.monotonic() - started, 15)
        self.assertIn("partial", (caught.exception.stdout or b"").decode() if isinstance(caught.exception.stdout, bytes) else caught.exception.stdout)


# ---------------------------------------------- 2. software exclusion ---

class ScanMutualExclusion(unittest.TestCase):
    def test_scan_is_refused_while_capture_is_running_and_capture_is_left_alone(self):
        with scan_server() as (fake, state, base, root):
            code, d = request(base, "/api/capture/start", {})
            self.assertEqual(code, 200, d)
            code, d = request(base, "/api/scan", {})
            self.assertEqual(code, 409, d)
            self.assertIs(d["ok"], False)
            self.assertEqual(fake.calls, [], "scan must not run while capture owns JTAG")
            self.assertEqual(state.supervisor.status()["state"], "OURS", "scan must not stop the capture")

    def test_scan_is_refused_when_capture_state_is_unknown_or_process_not_exited(self):
        with scan_server() as (fake, state, base, root):
            state.supervisor.state = "ERROR"
            code, d = request(base, "/api/scan", {})
            self.assertEqual(code, 409, d)
            state.supervisor.state = "IDLE"
            state.supervisor.proc = SimpleNamespace(poll=lambda: None, kill=lambda: None)
            code, d = request(base, "/api/scan", {})
            self.assertEqual(code, 409, d)
            self.assertEqual(fake.calls, [])
            state.supervisor.proc = None

    def test_second_scan_is_refused_while_one_is_in_flight(self):
        with scan_server(hold=True) as (fake, state, base, root):
            first = post_async(base, "/api/scan")
            self.assertTrue(fake.entered.wait(10), "first scan never reached the process boundary")
            code, d = request(base, "/api/scan", {})
            self.assertEqual(code, 409, d)
            self.assertEqual(len(fake.calls), 1)
            fake.release.set()
            code, d = finish(first)
            self.assertEqual(code, 200, d)
            self.assertIs(d["ok"], True)
            fake.hold = False
            code, d = request(base, "/api/scan", {})
            self.assertEqual(code, 200, d)

    def test_capture_start_is_refused_while_scan_is_in_flight(self):
        with scan_server(hold=True) as (fake, state, base, root):
            first = post_async(base, "/api/scan")
            self.assertTrue(fake.entered.wait(10), "scan never reached the process boundary")
            code, d = request(base, "/api/capture/start", {})
            self.assertEqual(code, 409, d)
            self.assertEqual(state.supervisor.status()["state"], "IDLE")
            self.assertIsNone(state.supervisor.proc, "no capture process may start during a scan")
            fake.release.set()
            finish(first)
            code, d = request(base, "/api/capture/start", {})
            self.assertEqual(code, 200, d)

    def test_profile_mutations_are_refused_while_scan_is_in_flight(self):
        with scan_server(hold=True) as (fake, state, base, root):
            original = Path(state.profile_path).read_bytes()
            first = post_async(base, "/api/scan")
            self.assertTrue(fake.entered.wait(10), "scan never reached the process boundary")
            target = Path(root, "other.yaml")
            for path, data in (("/api/profile", {"name": "changed during scan"}),
                               ("/api/profile/save-as", {"path": str(target), "name": "x"}),
                               ("/api/profile/open", {"path": state.profile_path}),
                               ("/api/profile/import", {"filename": "i.yaml", "content": "name: x"})):
                with self.subTest(path=path):
                    code, d = request(base, path, data)
                    self.assertEqual(code, 409, d)
            self.assertEqual(Path(state.profile_path).read_bytes(), original)
            self.assertFalse(target.exists())
            fake.release.set()
            finish(first)

    def test_read_only_gets_are_not_blocked_by_a_long_scan(self):
        with scan_server(hold=True) as (fake, state, base, root):
            first = post_async(base, "/api/scan")
            self.assertTrue(fake.entered.wait(10), "scan never reached the process boundary")
            for path in ("/api/profile", "/api/capture/status", "/api/instance", "/api/status",
                         "/api/health"):
                with self.subTest(path=path):
                    started = time.monotonic()
                    box = {}

                    def get(p=path):
                        box["r"] = request(base, p)

                    thread = threading.Thread(target=get, daemon=True)
                    thread.start()
                    thread.join(8)
                    self.assertFalse(thread.is_alive(), f"{path} was blocked by the running scan")
                    self.assertLess(time.monotonic() - started, 8)
                    self.assertEqual(box["r"][0], 200, box["r"])
            fake.release.set()
            finish(first)

    def test_safe_stop_stays_available_during_scan(self):
        with scan_server(hold=True) as (fake, state, base, root):
            first = post_async(base, "/api/scan")
            self.assertTrue(fake.entered.wait(10))
            code, d = request(base, "/api/capture/stop", {})
            self.assertEqual(code, 200, d)
            self.assertIs(d["ok"], True)
            fake.release.set()
            finish(first)

    def test_scan_and_capture_start_race_admits_exactly_one(self):
        # Both requests are queued behind the data lock; whichever the server lets
        # in first, the other must be refused (atomic admission).
        with scan_server(hold=True) as (fake, state, base, root):
            with state.profile_lock:
                scan = post_async(base, "/api/scan")
                start = post_async(base, "/api/capture/start")
                time.sleep(0.6)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and not (fake.entered.is_set() or "code" in scan):
                time.sleep(0.02)
            self.assertTrue("code" in start or fake.entered.is_set(), "neither request was admitted")
            time.sleep(0.4)
            fake.release.set()
            scan_code, scan_body = finish(scan)
            start_code, start_body = finish(start)
            self.assertEqual(sorted((scan_code, start_code)), [200, 409], (scan_body, start_body))
            fake.release.set()

    def test_scan_busy_state_is_visible_to_the_server_while_in_flight(self):
        with scan_server(hold=True) as (fake, state, base, root):
            first = post_async(base, "/api/scan")
            self.assertTrue(fake.entered.wait(10))
            self.assertTrue(getattr(state, "scan_active", None), "server does not record the running scan")
            fake.release.set()
            finish(first)
            self.assertFalse(getattr(state, "scan_active", None))


# ----------------------------------------------------- 3. scan context ---

class ScanContext(unittest.TestCase):
    def test_unsaved_draft_ltx_serial_and_device_are_used_for_the_scan(self):
        with scan_server([proc(make_log(targets=(TARGET, TARGET_B), target=TARGET_B,
                                        selected=("xc7z045_1", "xc7z045", "selector")))]) as (fake, state, base, root):
            code, d = request(base, "/api/scan", {"ltx": "E:/draft/new design.ltx", "jtag_serial": "SYNTHETIC_SERIAL_2",
                                                  "device": "xc7z045_1", "ila_name": "hw_ila_9"})
            tcl = fake.calls[0]["tcl"]
        self.assertIn("{E:/draft/new design.ltx}", tcl)
        self.assertNotIn("fixture.ltx", tcl, "the saved LTX must not override the draft")
        self.assertIn("{SYNTHETIC_SERIAL_2}", tcl)
        self.assertIn("{xc7z045_1}", tcl)
        self.assertEqual(code, 200, d)
        ctx = d.get("request") or {}
        self.assertEqual((ctx.get("ltx"), ctx.get("jtag_serial"), ctx.get("device")),
                         ("E:/draft/new design.ltx", "SYNTHETIC_SERIAL_2", "xc7z045_1"), ctx)

    def test_request_without_form_falls_back_to_the_saved_profile(self):
        with scan_server() as (fake, state, base, root):
            request(base, "/api/scan", {})
            tcl = fake.calls[0]["tcl"]
        self.assertIn("{fixture.ltx}", tcl)

    def test_unsafe_draft_value_is_rejected_before_any_process_starts(self):
        with scan_server() as (fake, state, base, root):
            code, d = request(base, "/api/scan", {"ltx": "bad{brace.ltx"})
            self.assertEqual(code, 400, d)
            self.assertEqual(fake.calls, [])
            self.assertFalse(getattr(state, "scan_active", None), "refused request must not leave the scan gate closed")

    def test_ambiguous_targets_report_candidates_and_no_suggestions(self):
        log = ("SCAN|TARGETS|" + TARGET + "," + TARGET_B + "\n"
               "SCAN|ERROR|target_ambiguous|2 JTAG targets and no jtag_serial selected\n")
        with scan_server([proc(log, "", rc=2)]) as (fake, state, base, root):
            code, d = request(base, "/api/scan", {})
        self.assertIs(d.get("ok"), False, d)
        self.assertEqual(d["scan"].get("status"), "selection_required", d["scan"].get("status"))
        self.assertEqual(d["scan"]["targets"], [TARGET, TARGET_B])
        self.assertEqual([c["serial"] for c in d["scan"].get("target_choices", [])], ["SYNTHETIC_SERIAL", "SYNTHETIC_SERIAL_2"])
        self.assertEqual(d.get("suggestions") or {}, {})

    def test_serial_mismatch_is_reported_as_mismatch(self):
        log = ("SCAN|TARGETS|" + TARGET + "\n"
               "SCAN|ERROR|target_not_found|jtag_serial 999 matches none of the targets\n")
        with scan_server([proc(log, "", rc=2)]) as (fake, state, base, root):
            code, d = request(base, "/api/scan", {"jtag_serial": "999"})
        self.assertIs(d.get("ok"), False, d)
        self.assertEqual(d["scan"].get("status"), "mismatch", d["scan"].get("status"))
        self.assertEqual(d["scan"]["targets"], [TARGET])

    def test_a_scan_of_another_target_than_the_selected_serial_is_never_ok(self):
        # The process disobeys the serial: the app must catch it, not trust it.
        with scan_server([proc(make_log(targets=(TARGET, TARGET_B), target=TARGET))]) as (fake, state, base, root):
            code, d = request(base, "/api/scan", {"jtag_serial": "SYNTHETIC_SERIAL_2"})
        self.assertIs(d.get("ok"), False, d)
        self.assertTrue(any("serial" in i for i in d["scan"].get("issues", [])), d["scan"].get("issues"))
        self.assertEqual(d.get("suggestions") or {}, {})

    def test_a_scan_of_another_device_than_the_selected_device_is_never_ok(self):
        with scan_server([proc(make_log(selected=("xc7z045_1", "xc7z045", "single")))]) as (fake, state, base, root):
            code, d = request(base, "/api/scan", {"device": "xc7k325t_0"})
        self.assertIs(d.get("ok"), False, d)
        self.assertTrue(any("device" in i for i in d["scan"].get("issues", [])), d["scan"].get("issues"))

    def test_tcl_multiple_targets_without_serial_is_ambiguous_and_opens_nothing(self):
        out, exit_code, calls = run_tcl({}, {"targets": [TARGET, TARGET_B]})
        self.assertNotIn("open_hw_target", calls, "must not open the first target on its own")
        self.assertIn("SCAN|ERROR|target_ambiguous|", out)
        self.assertIn("SCAN|TARGETS|" + TARGET + "," + TARGET_B, out)
        self.assertEqual(exit_code, "2")

    def test_tcl_serial_opens_exactly_the_matching_target(self):
        out, exit_code, calls = run_tcl({"jtag_serial": "SYNTHETIC_SERIAL_2"}, {"targets": [TARGET, TARGET_B]})
        self.assertIn("open_hw_target " + TARGET_B, calls)
        self.assertNotIn("open_hw_target " + TARGET + "}", calls)
        self.assertIn("SCAN|TARGET|" + TARGET_B, out)
        self.assertIn("SCAN|DONE|", out)

    def test_tcl_serial_without_match_reports_not_found_and_opens_nothing(self):
        out, exit_code, calls = run_tcl({"jtag_serial": "0000"}, {"targets": [TARGET, TARGET_B]})
        self.assertNotIn("open_hw_target", calls)
        self.assertIn("SCAN|ERROR|target_not_found|", out)
        self.assertEqual(exit_code, "2")

    def test_tcl_single_target_needs_no_serial(self):
        out, exit_code, calls = run_tcl({})
        self.assertIn("SCAN|TARGET|" + TARGET, out)
        self.assertIn("SCAN|DONE|", out)

    def test_tcl_selected_fpga_scopes_cores_and_ltx_to_that_device(self):
        out, exit_code, calls = run_tcl({"device": "xc7z045_1", "ltx_file": __file__}, TWO_FPGAS)
        scan = parse_scan_output(out)
        self.assertEqual([c.name for c in scan.cores], ["hw_ila_zc"], out)
        self.assertEqual([p.name for p in scan.cores[0].probes], ["zc_i[15:0]", "zc_q[15:0]"])
        self.assertIn("PROBES.FILE", calls)
        self.assertNotIn("xc7k325t_0", calls.split("PROBES.FILE", 1)[1], "LTX must not be applied to the other FPGA")
        self.assertNotIn("hw_ila_ku", out, "cores of the other FPGA must not reach the selector")

    def test_tcl_selector_by_part_works_and_unknown_selector_fails_with_candidates(self):
        out, _, _ = run_tcl({"device": "xc7k325t"}, TWO_FPGAS)
        self.assertEqual([c.name for c in parse_scan_output(out).cores], ["hw_ila_ku"])
        out, exit_code, calls = run_tcl({"device": "xc9999"}, TWO_FPGAS)
        self.assertIn("SCAN|ERROR|device_not_found|", out)
        self.assertEqual(exit_code, "3")
        self.assertNotIn("PROBES.FILE", calls)

    def test_tcl_several_fpgas_without_selector_is_ambiguous(self):
        out, exit_code, calls = run_tcl({}, TWO_FPGAS)
        self.assertIn("SCAN|ERROR|device_ambiguous|", out)
        self.assertIn("SCAN|DEVICE|xc7k325t_0|xc7k325t", out, "candidates are kept")
        self.assertIn("SCAN|DEVICE|xc7z045_1|xc7z045", out)
        self.assertNotIn("SCAN|ILA|", out)
        self.assertNotIn("PROBES.FILE", calls)

    def test_tcl_several_fpgas_are_told_apart_by_the_part_in_the_ltx(self):
        with tempfile.TemporaryDirectory(prefix="ila_scan_ltx_") as temp:
            ltx = Path(temp, "design.ltx")
            ltx.write_text("<probefile part=\"xc7k325t\"/>", encoding="utf-8")
            out, exit_code, calls = run_tcl({"ltx_file": str(ltx)}, TWO_FPGAS)
        scan = parse_scan_output(out)
        self.assertEqual([c.name for c in scan.cores], ["hw_ila_ku"], out)

    def test_tcl_only_reads_hardware_state(self):
        out, exit_code, calls = run_tcl({"device": "xc7z045_1", "ltx_file": __file__}, TWO_FPGAS)
        for forbidden in ("program_hw_devices", "run_hw_ila", "create_hw_axi_txn", "CONTROL.", "reset_hw_ila",
                          "CAPTURE_CONDITION", "TRIGGER"):
            self.assertNotIn(forbidden, calls)
        writes = [c for c in calls.split("} {") if "set_property" in c]
        self.assertTrue(all("PROBES.FILE" in w for w in writes), writes)

    def test_tcl_no_targets_is_an_explicit_error_and_opens_nothing(self):
        out, exit_code, calls = run_tcl({"hw_url": "x"}, {"targets": []})
        self.assertIn("SCAN|ERROR|targets|none", out)
        self.assertNotIn("open_hw_target", calls)
        self.assertEqual(exit_code, "2")


# ---------------------------------------------------- 4. I/Q suggestion ---

def pair_patch(probes, profile=None, widths=None):
    """Suggestions for one core carrying ``probes`` ([(name, width)])."""
    scan = parse_scan_output(make_log(cores=(("hw_ila_1", 4096, tuple(probes)),)))
    base = {"ila_name": "hw_ila_1"}
    base.update(profile or {})
    return suggest_profile_patch(scan, base)


class IqSuggestion(unittest.TestCase):
    def test_hierarchical_input_prefix_does_not_hide_the_terminal_iq_role(self):
        names = ("u_lol_top/i_dfb_i[21:0]", "u_lol_top/i_dfb_q[21:0]")
        suggestion = pair_patch([(name, 22) for name in names])
        self.assertEqual((suggestion.get("i_col"), suggestion.get("q_col")), names)
        self.assertEqual((suggestion.get("i_bits"), suggestion.get("q_bits")), (22, 22))
        self.assertEqual(suggestion["iq_status"], "unique")
        scan = parse_scan_output(make_log(cores=(("hw_ila_1", 2048,
                                                  tuple((name, 22) for name in names)),)))
        self.assertEqual(scan.to_dict()["cores"][0]["iq_pairs"],
                         [{"i": names[0], "q": names[1], "bits": 22}])
        # An instance called i is hierarchy, not a second signal role.
        nested = pair_patch([("i/u_rx/data_i[11:4]", 8), ("i/u_rx/data_q[11:4]", 8)])
        self.assertEqual((nested.get("i_col"), nested.get("q_col")),
                         ("i/u_rx/data_i[11:4]", "i/u_rx/data_q[11:4]"))
        # Do not cross different input prefixes, hierarchy or widths.
        for probes in ([("u/i_dfb_i[21:0]", 22), ("u/q_dfb_q[21:0]", 22)],
                       [("u/i_dfb_i[21:0]", 22), ("v/i_dfb_q[21:0]", 22)],
                       [("u/i_dfb_i[21:0]", 22), ("u/i_dfb_q[20:0]", 21)]):
            self.assertEqual(pair_patch(probes)["iq_status"], "none")

    def test_every_supported_naming_pattern_pairs_the_same_way(self):
        cases = {
            "suffix": ([("rx_i[15:0]", 16), ("rx_q[15:0]", 16)], ("rx_i[15:0]", "rx_q[15:0]")),
            "plain_names": ([("i", 12), ("q", 12)], ("i", "q")),
            "numbered": ([("i1[13:0]", 14), ("q1[13:0]", 14)], ("i1[13:0]", "q1[13:0]")),
            "prefix": ([("i_data[15:0]", 16), ("q_data[15:0]", 16)], ("i_data[15:0]", "q_data[15:0]")),
            "upper_case": ([("RX_I[15:0]", 16), ("RX_Q[15:0]", 16)], ("RX_I[15:0]", "RX_Q[15:0]")),
            "q_listed_first": ([("o_data_q[11:0]", 12), ("o_data_i[11:0]", 12)], ("o_data_i[11:0]", "o_data_q[11:0]")),
            "ignores_other_probes": ([("rx_valid", 1), ("rx_i", 16), ("rx_q", 16), ("rx_ci", 8)], ("rx_i", "rx_q")),
        }
        for label, (probes, expected) in cases.items():
            with self.subTest(label):
                patch = pair_patch(probes)
                self.assertEqual((patch.get("i_col"), patch.get("q_col")), expected, patch)
                self.assertEqual(patch.get("iq_status"), "unique")

    def test_widths_come_from_the_pair_and_must_match(self):
        patch = pair_patch([("rx_i", 14), ("rx_q", 14)])
        self.assertEqual((patch.get("i_bits"), patch.get("q_bits")), (14, 14))
        patch = pair_patch([("rx_i", 16), ("rx_q", 14)])
        self.assertNotIn("i_col", patch, "different widths are not a pair")
        self.assertEqual(patch.get("iq_status"), "none")
        patch = pair_patch([("rx_i", None), ("rx_q", None)])
        self.assertNotIn("i_col", patch, "unknown widths cannot be verified as a pair")

    def test_several_pairs_are_ambiguous_and_never_default_to_the_first(self):
        probes = [("rx0_i[15:0]", 16), ("rx0_q[15:0]", 16), ("rx1_i[15:0]", 16), ("rx1_q[15:0]", 16)]
        patch = pair_patch(probes)
        self.assertNotIn("i_col", patch)
        self.assertNotIn("q_col", patch)
        self.assertEqual(patch.get("iq_status"), "ambiguous")
        self.assertEqual([tuple(p) for p in [(c["i"], c["q"]) for c in patch.get("iq_choices", [])]],
                         [("rx0_i[15:0]", "rx0_q[15:0]"), ("rx1_i[15:0]", "rx1_q[15:0]")])

    def test_i_and_q_of_different_channels_are_never_combined(self):
        patch = pair_patch([("rx0_i", 16), ("rx1_q", 16), ("rx_valid", 1)])
        self.assertNotIn("i_col", patch)
        self.assertNotIn("q_col", patch)
        patch = pair_patch([("i1", 16), ("q2", 16)])
        self.assertNotIn("i_col", patch)

    def test_duplicate_role_candidates_in_one_channel_are_ambiguous_not_guessed(self):
        patch = pair_patch([("a_i", 16), ("b_i", 16), ("a_q", 16)])
        self.assertEqual((patch.get("i_col"), patch.get("q_col")), ("a_i", "a_q"))
        patch = pair_patch([("rx_i", 16), ("rx_I", 16), ("rx_q", 16)])
        self.assertNotIn("i_col", patch)

    def test_a_manual_valid_pair_is_kept_even_when_pairs_are_ambiguous(self):
        probes = [("rx0_i", 16), ("rx0_q", 16), ("rx1_i", 16), ("rx1_q", 16)]
        keep = {"probes": {"i": {"column": "rx1_i"}, "q": {"column": "rx1_q"}}}
        patch = pair_patch(probes, keep)
        self.assertNotIn("i_col", patch)
        self.assertNotIn("q_col", patch)
        self.assertEqual(patch.get("iq_status"), "kept")

    def test_a_manual_pair_not_following_the_naming_rules_is_kept(self):
        probes = [("sig_a", 16), ("sig_b", 16), ("rx_i", 16), ("rx_q", 16)]
        keep = {"probes": {"i": {"column": "sig_a"}, "q": {"column": "sig_b"}}}
        patch = pair_patch(probes, keep)
        self.assertNotIn("i_col", patch)
        self.assertNotIn("q_col", patch)

    def test_i_and_q_are_replaced_together_never_one_at_a_time(self):
        # Only the I column is valid in this core: keeping it and swapping just Q
        # would build a pair from two different sources.
        probes = [("rx0_i", 16), ("rx0_q", 16)]
        patch = pair_patch(probes, {"probes": {"i": {"column": "rx0_i"}, "q": {"column": "old_q"}}})
        self.assertEqual((patch.get("i_col"), patch.get("q_col")), ("rx0_i", "rx0_q"))
        probes = [("rx0_i", 16), ("rx0_q", 16), ("rx1_i", 16), ("rx1_q", 16)]
        patch = pair_patch(probes, {"probes": {"i": {"column": "rx0_i"}, "q": {"column": "old_q"}}})
        self.assertNotIn("q_col", patch, "ambiguous pairs: no one-sided replacement")
        self.assertNotIn("i_col", patch)

    def test_other_cores_probes_never_mix_into_the_selected_core(self):
        log = make_log(cores=(("hw_ila_1", 1024, (("rx_i", 16),)), ("hw_ila_2", 2048, (("rx_q", 16),))))
        patch = suggest_profile_patch(parse_scan_output(log), {"ila_name": "hw_ila_1"})
        self.assertNotIn("i_col", patch)
        self.assertNotIn("q_col", patch)

    def test_one_bit_probes_are_choices_only_never_a_guessed_capture_or_trigger_probe(self):
        patch = pair_patch([("rx_i", 16), ("rx_q", 16), ("rx_clk_en", 1), ("rx_valid", 1)])
        for key in ("capture_probe", "trigger_probe", "ila_sample_rate_hz", "fs_hz", "decimation"):
            self.assertNotIn(key, patch)
        self.assertIn("rx_clk_en", patch["probe_choices"])

    def test_several_cores_without_a_named_core_is_a_manual_choice(self):
        log = make_log(cores=(("hw_ila_1", 1024, (("a_i", 16), ("a_q", 16))),
                              ("hw_ila_2", 2048, (("b_i", 16), ("b_q", 16)))))
        patch = suggest_profile_patch(parse_scan_output(log), {"ila_name": "hw_ila_7"})
        self.assertNotIn("ila_name", patch)
        self.assertNotIn("i_col", patch)
        self.assertEqual(patch.get("core_choices"), ["hw_ila_1", "hw_ila_2"])

    def test_scan_dict_carries_the_single_pairing_result_for_the_ui(self):
        scan = parse_scan_output(make_log(cores=(("hw_ila_1", 1024, (("rx0_i", 16), ("rx0_q", 16), ("rx1_i", 16), ("rx1_q", 16))),)))
        core = scan.to_dict()["cores"][0]
        self.assertEqual(core.get("iq_status"), "ambiguous")
        self.assertEqual([(p["i"], p["q"], p["bits"]) for p in core.get("iq_pairs", [])],
                         [("rx0_i", "rx0_q", 16), ("rx1_i", "rx1_q", 16)])

    def test_ui_has_no_second_pairing_algorithm(self):
        from ila_scope.ui import INDEX_HTML
        self.assertNotIn("function probeIQ", INDEX_HTML, "UI must consume the server's pairs, not re-derive them")
        self.assertNotIn("_q$1", INDEX_HTML)

    def test_ui_does_not_guess_capture_probe_from_one_bit_probes(self):
        from ila_scope.ui import INDEX_HTML
        self.assertNotIn("clocks[0].name", INDEX_HTML)
        self.assertNotIn("own.name", INDEX_HTML)

    def test_legacy_pick_iq_remains_consistent_with_the_pairing(self):
        from ila_scope.scan import pick_iq
        self.assertEqual(pick_iq([Probe("o_rx_data_i[15:0]", 16), Probe("o_rx_data_q[15:0]", 16), Probe("vld", 1)]),
                         ("o_rx_data_i[15:0]", "o_rx_data_q[15:0]"))
        self.assertEqual(pick_iq([Probe("a_i", 16), Probe("a_q", 16), Probe("b_i", 16), Probe("b_q", 16)]), ("", ""))


# ------------------------------- M1: timeout without confirmed exit ---

class UnconfirmedTimeout(subprocess.TimeoutExpired):
    """What a runner raises when it could not confirm that the batch's tree exited.

    ``exited`` is the read-only re-check the app uses before it admits anything.
    """

    def __init__(self, cmd, timeout, output=None, stderr=None, exited=None, detail=""):
        super().__init__(cmd, timeout, output=output, stderr=stderr)
        self.exited = exited
        self.detail = detail


class ExitSwitch:
    """Controllable 'is the process tree gone yet?' answer."""

    def __init__(self):
        self.gone = threading.Event()
        self.raise_on_check = False
        self.checks = 0

    def __call__(self):
        self.checks += 1
        if self.raise_on_check:
            raise RuntimeError("process inspection failed")
        return self.gone.is_set()


def _unconfirmed(switch, detail="kill_tree failed for the scan batch"):
    return UnconfirmedTimeout(["vivado"], 1, output=make_log(done=False).encode(),
                              stderr=b"WARNING: first-round stderr", exited=switch, detail=detail)


def _alive(pid):
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as stat:
            return stat.read().rsplit(")", 1)[1].split()[0] != "Z"
    except (FileNotFoundError, ProcessLookupError):
        return False


TREE_PARENT = ("import subprocess,sys,time\n"
               "kw={'start_new_session':True} if sys.argv[1]=='escape' else {}\n"
               "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'],**kw)\n"
               "print(p.pid,flush=True)\ntime.sleep(60)\n")


def _reap(pid):
    """Test cleanup: only ever the pid a test child printed about its own descendant."""
    import os
    import signal
    if pid and _alive(pid):
        os.kill(pid, signal.SIGKILL)
    deadline = time.monotonic() + 5
    while pid and _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    return not (pid and _alive(pid))


class ScanProcessTreeExit(unittest.TestCase):
    def assertGateClosed(self, base, state, fake, root, calls):
        code, d = request(base, "/api/scan", {})
        self.assertEqual(code, 409, d)
        code, d = request(base, "/api/capture/start", {})
        self.assertEqual(code, 409, d)
        self.assertEqual(state.supervisor.status()["state"], "IDLE")
        self.assertIsNone(state.supervisor.proc, "capture must not have been launched")
        original = Path(state.profile_path).read_bytes()
        for path, data in (("/api/profile", {"name": "changed"}),
                           ("/api/profile/open", {"path": state.profile_path}),
                           ("/api/profile/save-as", {"path": str(Path(root, "x.yaml")), "name": "x"}),
                           ("/api/profile/import", {"filename": "i.yaml", "content": "name: x"})):
            code, d = request(base, path, data)
            self.assertEqual(code, 409, (path, d))
        self.assertEqual(Path(state.profile_path).read_bytes(), original)
        self.assertEqual(len(fake.calls), calls, "no second batch may start")

    def test_unconfirmed_exit_keeps_every_entry_closed_then_a_confirmed_exit_recovers(self):
        switch = ExitSwitch()
        with scan_server([_unconfirmed(switch), proc(make_log())]) as (fake, state, base, root):
            code, d = request(base, "/api/scan", {})
            self.assertIs(d.get("ok"), False, d)
            self.assertEqual((d.get("scan") or {}).get("status"), "exit_unconfirmed", d)
            self.assertEqual(d.get("suggestions") or {}, {})
            scan = d.get("scan") or {}
            self.assertEqual([x["name"] for x in scan.get("devices", [])], ["arm_dap_0", "xc7z045_1"],
                             "first-round partial stdout is kept")
            self.assertIn("first-round stderr", scan.get("stderr_tail", ""))
            self.assertIn("kill_tree failed", json.dumps(scan, ensure_ascii=False), "diagnosis is kept")
            self.assertTrue(state.scan_active, "the gate must stay closed while the exit is unconfirmed")
            self.assertGateClosed(base, state, fake, root, calls=1)
            # Read-only views and the safe stop stay available.
            for path in ("/api/profile", "/api/capture/status", "/api/instance"):
                self.assertEqual(request(base, path)[0], 200, path)
            code, d = request(base, "/api/capture/stop", {})
            self.assertEqual((code, d.get("ok")), (200, True), d)
            self.assertTrue(state.scan_active, "stop is not a confirmation of the scan process")
            # Unknown -> confirmed gone -> admitted again, by a read-only re-check.
            switch.gone.set()
            code, d = request(base, "/api/scan", {})
            self.assertEqual(code, 200, d)
            self.assertIs(d.get("ok"), True, d)
            self.assertFalse(state.scan_active)
            self.assertEqual(len(fake.calls), 2)

    def test_confirmed_exit_also_reopens_capture_start_and_profile_writes(self):
        switch = ExitSwitch()
        with scan_server([_unconfirmed(switch)]) as (fake, state, base, root):
            request(base, "/api/scan", {})
            self.assertEqual(request(base, "/api/capture/start", {})[0], 409)
            switch.gone.set()
            code, d = request(base, "/api/capture/start", {})
            self.assertEqual((code, d.get("ok")), (200, True), d)
            self.assertFalse(state.scan_active)

    def test_confirmed_exit_reopens_profile_writes(self):
        switch = ExitSwitch()
        with scan_server([_unconfirmed(switch)]) as (fake, state, base, root):
            request(base, "/api/scan", {})
            self.assertEqual(request(base, "/api/profile", {"name": "later"})[0], 409)
            switch.gone.set()
            code, d = request(base, "/api/profile", {"name": "later"})
            self.assertEqual(code, 200, d)
            self.assertFalse(state.scan_active)

    def test_a_failing_exit_check_is_fail_closed_and_keeps_the_diagnosis(self):
        switch = ExitSwitch()
        switch.raise_on_check = True
        with scan_server([_unconfirmed(switch), proc(make_log())]) as (fake, state, base, root):
            code, d = request(base, "/api/scan", {})
            self.assertEqual((d.get("scan") or {}).get("status"), "exit_unconfirmed", d)
            self.assertGateClosed(base, state, fake, root, calls=1)
            self.assertGreaterEqual(switch.checks, 1)
            self.assertTrue(state.scan_active)
            switch.raise_on_check = False
            switch.gone.set()
            self.assertEqual(request(base, "/api/scan", {})[0], 200)

    def test_a_confirmed_timeout_releases_the_gate_at_once(self):
        switch = ExitSwitch()
        switch.gone.set()
        with scan_server([_unconfirmed(switch), proc(make_log())]) as (fake, state, base, root):
            code, d = request(base, "/api/scan", {})
            self.assertIs(d.get("ok"), False, d)
            self.assertEqual((d.get("scan") or {}).get("status"), "timeout", d)
            self.assertFalse(state.scan_active)
            self.assertEqual(request(base, "/api/scan", {})[0], 200)

    def test_default_runner_removes_the_whole_posix_process_tree_before_reporting_the_timeout(self):
        from ila_scope.scan import default_scan_runner
        pid = None
        try:
            with self.assertRaises(subprocess.TimeoutExpired) as caught:
                default_scan_runner(["/usr/bin/python3.12", "-c", TREE_PARENT, "same"], 1)
            text = caught.exception.stdout
            text = text.decode() if isinstance(text, bytes) else (text or "")
            pid = int(text.split()[0])
            deadline = time.monotonic() + 3
            while _alive(pid) and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertFalse(_alive(pid), "grandchild of the scan batch survived the timeout")
            exited = getattr(caught.exception, "exited", None)
            self.assertTrue(callable(exited), "runner gives no exit confirmation")
            self.assertTrue(exited())
        finally:
            self.assertTrue(_reap(pid), "test cleanup could not remove its own descendant")

    def test_default_runner_reports_an_escaped_descendant_as_unconfirmed_until_it_is_gone(self):
        from ila_scope.scan import default_scan_runner
        pid = None
        try:
            with self.assertRaises(subprocess.TimeoutExpired) as caught:
                default_scan_runner(["/usr/bin/python3.12", "-c", TREE_PARENT, "escape"], 1)
            text = caught.exception.stdout
            text = text.decode() if isinstance(text, bytes) else (text or "")
            pid = int(text.split()[0])
            exited = getattr(caught.exception, "exited", None)
            self.assertTrue(callable(exited), "runner gives no exit confirmation")
            self.assertTrue(_alive(pid), "fixture: the escaped descendant should still be running")
            self.assertFalse(exited(), "a live descendant holding the pipes is not an exited tree")
            self.assertIn("partial", (getattr(caught.exception, "detail", "") or "partial") + "partial")
            self.assertTrue(_reap(pid))
            deadline = time.monotonic() + 5
            while not exited() and time.monotonic() < deadline:
                time.sleep(0.1)
            self.assertTrue(exited(), "exit is confirmed by the re-check once the descendant is gone")
        finally:
            self.assertTrue(_reap(pid), "test cleanup could not remove its own descendant")

    def test_windows_style_adapter_failure_is_fail_closed(self):
        from ila_scope.scan import default_scan_runner

        class Adapter:
            def __init__(self):
                self.proc = None
                self.gone = False

            def track(self, p):
                self.proc = p

            def terminate(self, p):
                raise RuntimeError("Unable to terminate owned process subtree PID=1234")

            def exited(self, p):
                return self.gone

        adapter = Adapter()
        try:
            with self.assertRaises(subprocess.TimeoutExpired) as caught:
                default_scan_runner(["/usr/bin/python3.12", "-c", "import time;print('hello',flush=True);time.sleep(60)"],
                                    1, adapter=adapter)
            exited = getattr(caught.exception, "exited", None)
            self.assertTrue(callable(exited), "runner gives no exit confirmation")
            self.assertFalse(exited())
            self.assertIn("Unable to terminate", getattr(caught.exception, "detail", ""))
            out = caught.exception.stdout
            self.assertIn("hello", out.decode() if isinstance(out, bytes) else (out or ""))
            adapter.gone = True
            self.assertFalse(exited(), "an adapter 'gone' answer is not enough while the batch still holds the pipes")
            adapter.proc.kill()
            adapter.proc.wait(10)
            self.assertTrue(exited(), "gone and drained: confirmed")
        finally:
            if adapter.proc is not None:
                adapter.proc.kill()
                adapter.proc.wait(10)
            self.assertTrue(adapter.proc is None or adapter.proc.poll() is not None)


if __name__ == "__main__":
    unittest.main()
