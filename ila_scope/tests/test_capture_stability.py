"""Offline regression tests. No Vivado, JTAG, network or OS process kill.

Tcl tests execute the rendered source using libtcl with fake vendor commands.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

from ila_scope.supervisor import Supervisor, ProcessTreeAdapter
from ila_scope.capture_tcl import render_capture_tcl


class TclFixture:
    """Execute real Tcl locally, replacing every Vivado primitive."""
    def __init__(self):
        self.lib = ctypes.CDLL("libtcl8.6.so")
        lib = self.lib
        lib.Tcl_FindExecutable.argtypes = [ctypes.c_char_p]
        lib.Tcl_FindExecutable(b"/usr/bin/python3.12")
        lib.Tcl_CreateInterp.restype = ctypes.c_void_p
        lib.Tcl_Init.argtypes = [ctypes.c_void_p]
        lib.Tcl_Eval.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        lib.Tcl_GetStringResult.argtypes = [ctypes.c_void_p]
        lib.Tcl_GetStringResult.restype = ctypes.c_char_p
        lib.Tcl_DeleteInterp.argtypes = [ctypes.c_void_p]
        self.interp = lib.Tcl_CreateInterp()
        assert lib.Tcl_Init(self.interp) == 0
        self.work = Path(tempfile.mkdtemp(prefix="ila_tcl_fixture_"))
        self.csv = self.work / "live.csv"
        rc, text = self.eval(r'''
set captured_stdout {}
set run_args {}
set property_calls {}
set attempts 0
set fail_attempts {}
set probe_result fake_probe
set property_error 0
set capture_properties(fake_ila,CONTROL.CAPTURE_MODE) ALWAYS
set capture_properties(fake_ila,CONTROL.CAPTURE_CONDITION) AND
set capture_properties(fake_ila,CONTROL.DATA_DEPTH) 3
rename exit original_exit
proc exit {rc} {set ::exit_requested $rc; error __FAKE_EXIT__$rc}
rename puts original_puts
proc puts {args} {
    if {[llength $args] == 1} {lappend ::captured_stdout [lindex $args 0]} else {original_puts {*}$args}
}
rename after original_after
proc after {args} {if {$::attempts > 30} {error OFFLINE_LOOP_GUARD}}
rename exec original_exec
proc exec {args} {error FORBIDDEN_EXEC}
proc open_hw {args} {}
proc connect_hw_server {args} {}
proc refresh_hw_server {args} {}
proc get_hw_targets {args} {return fake_target}
proc open_hw_target {args} {}
proc current_hw_target {args} {return fake_target}
proc get_hw_devices {args} {return fake_device}
proc current_hw_device {args} {}
proc set_property {args} {
    lappend ::property_calls $args
    if {$::property_error && [lindex $args 0] eq "TRIGGER_COMPARE_VALUE"} {error INJECTED_COMPARE_FAILURE}
    set ::capture_properties([lindex $args 2],[lindex $args 0]) [lindex $args 1]
}
proc reset_hw_ila {args} {lappend ::property_calls [linsert $args 0 RESET]}
proc refresh_hw_device {args} {}
proc get_hw_vios {args} {return {}}
proc get_hw_ilas {args} {return fake_ila}
proc get_hw_probes {args} {return $::probe_result}
proc list_property {object} {
    if {$object eq "fake_ila"} {return {CONTROL.CAPTURE_MODE CONTROL.CAPTURE_CONDITION CONTROL.DATA_DEPTH}}
    return {NAME CAPTURE_COMPARE_VALUE}
}
proc list_property_value {property object} {return {ALWAYS BASIC}}
proc get_property {property object} {
    if {[info exists ::capture_properties($object,$property)]} {return $::capture_properties($object,$property)}
    if {$property eq "CAPTURE_COMPARE_VALUE"} {return {eq1'bX}}
    if {$property eq "NAME" && [info exists ::trigger_probe]} {return $::trigger_probe}
    if {$property eq "NAME"} {return $object}
    return ""
}
proc run_hw_ila {args} {
    incr ::attempts
    lappend ::run_args $args
    if {[lsearch -exact $::fail_attempts $::attempts] >= 0} {error INJECTED_TRANSFER_FAILURE}
}
proc wait_on_hw_ila {args} {set ::wait_args $args}
proc upload_hw_ila_data {args} {return fake_data}
set csv_contents "Sample in Buffer,Sample in Window,TRIGGER,I,Q\nRadix - UNSIGNED,UNSIGNED,UNSIGNED,HEX,HEX\n0,0,0,01,02\n1,1,1,02,03\n2,2,0,03,04\n"
proc write_hw_ila_data {args} {
    set idx [lsearch -exact $args -csv_file]
    set f [open [lindex $args [expr {$idx+1}]] w]
    original_puts -nonewline $f $::csv_contents
    close $f
}
''')
        assert rc == 0, text

    def eval(self, source):
        rc = self.lib.Tcl_Eval(self.interp, source.encode())
        text = self.lib.Tcl_GetStringResult(self.interp).decode("utf-8", "replace")
        return rc, text

    def value(self, name):
        return self.eval(f"set ::{name}")[1]

    def run(self, **params):
        args = {"ltx_file": "FIXTURE.ltx", "csv_file": str(self.csv),
                "hw_url": "offline.invalid:1", "max_frames": 1,
                "trigger": {"mode": "immediate"}}
        args.update(params)
        return self.eval(render_capture_tcl(args))

    @property
    def stdout(self):
        return self.eval('join $::captured_stdout "\\n"')[1].splitlines()

    def close(self):
        self.lib.Tcl_DeleteInterp(self.interp)


def test_immediate_trigger_fires_without_comparator_wait():
    tcl = TclFixture()
    try:
        rc, text = tcl.run()
        assert text == "__FAKE_EXIT__0", (rc, text)
        assert tcl.value("run_args") == "fake_ila", tcl.value("run_args")
        assert tcl.value("wait_args") == "-timeout 1 fake_ila"
    finally:
        tcl.close()


def test_value_compare_failure_prevents_capture():
    tcl = TclFixture()
    try:
        tcl.eval("set property_error 1")
        rc, text = tcl.run(trigger={"mode": "value", "probe": "ready_19m2", "value": "eq1'b1"})
        assert rc != 0 and text == "INJECTED_COMPARE_FAILURE", (rc, text, tcl.stdout)
        assert tcl.value("attempts") == "0"
    finally:
        tcl.close()


def test_value_trigger_requires_unique_probe():
    tcl = TclFixture()
    try:
        tcl.eval("set probe_result {probe_A probe_B}")
        rc, text = tcl.run(trigger={"mode": "value", "probe": "ready*", "value": "eq1'b1"})
        assert tcl.value("attempts") == "0", (rc, text, tcl.stdout)
        assert any("TRIGGER_PROBE_NOT_UNIQUE" in s for s in tcl.stdout), tcl.stdout
    finally:
        tcl.close()


def test_value_trigger_resets_stale_comparators_in_basic_mode():
    tcl = TclFixture()
    try:
        rc, text = tcl.run(trigger={"mode": "value", "probe": "ready_19m2", "value": "eq1'b1"})
        assert text == "__FAKE_EXIT__0", (rc, text)
        calls = tcl.value("property_calls")
        assert "{RESET fake_ila}" in calls, calls
        assert "{CONTROL.TRIGGER_MODE BASIC_ONLY fake_ila}" in calls, calls
        assert "{CONTROL.TRIGGER_CONDITION AND fake_ila}" in calls, calls
        assert calls.index("RESET") < calls.index("TRIGGER_COMPARE_VALUE"), calls
        assert tcl.value("run_args") == "fake_ila"
    finally:
        tcl.close()


def test_finite_capture_publishes_n_successes_not_n_attempts():
    tcl = TclFixture()
    try:
        tcl.eval("set fail_attempts {1}")
        rc, text = tcl.run(max_frames=3)
        assert text == "__FAKE_EXIT__0", (rc, text, tcl.stdout)
        assert tcl.value("attempts") == "4", tcl.stdout
        assert [s for s in tcl.stdout if s.startswith("ILA_SCOPE EVENT=FRAME_PUBLISHED")] == [
            "ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=2",
            "ILA_SCOPE EVENT=FRAME_PUBLISHED frames=2 attempt=3",
            "ILA_SCOPE EVENT=FRAME_PUBLISHED frames=3 attempt=4"], tcl.stdout
        assert tcl.stdout[-1] == "RESULT:DONE_FRAMES=3", tcl.stdout
    finally:
        tcl.close()


def test_each_published_success_resets_failure_streak():
    sup = make_sup(fuse_limit=3)
    sup.start_capture("FIXTURE.csv")
    for n in range(1, 7):
        sup.feed_log_line(f"[ERROR] CAPTURE idx={2*n-1} FAIL: injected transient")
        event = f"ILA_SCOPE EVENT=FRAME_PUBLISHED frames={n} attempt={2*n}"
        sup.feed_log_line(event)
        sup.feed_log_line(event)  # A repeated log line is not another CSV.
        assert sup.state == "OURS", sup.status()
        assert sup.frames_seen == n, sup.status()
        assert sup.consec_failures == 0, sup.status()
    sup.stop_capture()


def test_native_transport_error_is_visible_without_claiming_foreign_owner():
    sup = make_sup()
    sup.start_capture("FIXTURE.csv")
    raw = "ERROR: [Labtools 27-3176] hw_server failed during internal command."
    sup.feed_log_line(raw)
    assert sup.last_error == raw, sup.status()
    assert sup.status()["last_error_kind"] == "hardware_transport", sup.status()
    sup.feed_log_line("[ERROR] CAPTURE idx=1 FAIL: " + raw)
    assert sup.state == "OURS" and not sup.proc.killed, sup.status()
    assert sup.consec_failures == 1, sup.status()
    sup.stop_capture()


def test_tcl_failure_retry_is_bounded_even_without_supervisor():
    tcl = TclFixture()
    try:
        tcl.eval("set fail_attempts {1 2 3 4 5 6 7 8 9 10}")
        rc, text = tcl.run(fuse_limit=3)
        assert text == "__FAKE_EXIT__20", (rc, text, tcl.stdout)
        assert tcl.value("attempts") == "3", tcl.stdout
        assert not tcl.csv.exists()
    finally:
        tcl.close()


def test_invalid_temporary_csv_never_replaces_last_good_frame():
    cases = {
        "header": "Wrong,I,Q\n0,1,2\n",
        "column_count": "Sample in Buffer,Sample in Window,I,Q\n0,0,01\n1,1,02,03\n2,2,03,04\n",
        "index_gap": "Sample in Buffer,Sample in Window,I,Q\n0,0,01,02\n2,2,02,03\n3,3,03,04\n",
        "point_count": "Sample in Buffer,Sample in Window,I,Q\n0,0,01,02\n1,1,02,03\n",
        "illegal_trigger": "Sample in Buffer,Sample in Window,TRIGGER,I\n0,0,x,01\n1,1,1,02\n2,2,0,03\n",
        "duplicate_trigger": "Sample in Buffer,Sample in Window,TRIGGER,I\n0,0,1,01\n1,1,1,02\n2,2,0,03\n",
        "missing_trigger": "Sample in Buffer,Sample in Window,TRIGGER,I\n0,0,0,01\n1,1,0,02\n2,2,0,03\n",
    }
    for kind, contents in cases.items():
        tcl = TclFixture()
        try:
            tcl.csv.write_text("LAST_GOOD_FRAME")
            tcl.eval("set csv_contents {" + contents + "}")
            rc, text = tcl.run(points=3, fuse_limit=1)
            assert tcl.csv.read_text() == "LAST_GOOD_FRAME", (kind, rc, text, tcl.stdout)
            assert text == "__FAKE_EXIT__20", (kind, text)
            assert not any(s.startswith("ILA_SCOPE EVENT=FRAME_PUBLISHED") for s in tcl.stdout)
        finally:
            tcl.close()


def test_capture_error_reports_phase_and_untruncated_vendor_detail():
    cases = [
        ("upload_hw_ila_data", "corrupt ILA waveform data " + "DETAIL" * 150, "upload", "waveform_readback"),
        ("upload_hw_ila_data", "unexpected trigger mark in ILA waveform", "upload", "trigger_readback"),
        ("write_hw_ila_data", "unable to write CSV", "csv_write", "csv_publish"),
        ("run_hw_ila", "ERROR: [Labtools 27-3176] internal command failed", "run", "hardware_transport"),
    ]
    for command, original, stage, kind in cases:
        tcl = TclFixture()
        sup = make_sup()
        try:
            tcl.eval(f"proc {command} {{args}} {{error {{{original}}}}}")
            rc, text = tcl.run(fuse_limit=1)
            error = next(s for s in tcl.stdout if s.startswith("[ERROR] CAPTURE"))
            assert f"stage={stage}" in error and original in error, (rc, text, error)
            sup.start_capture("FIXTURE.csv")
            sup.feed_log_line(error)
            assert sup.last_error == error, sup.status()
            assert sup.status()["last_error_kind"] == kind, sup.status()
        finally:
            sup.stop_capture()
            tcl.close()


def test_concurrent_start_launches_only_one_owned_process():
    entered = threading.Event()
    release = threading.Event()
    launched = []
    results = []
    errors = []

    def launcher(*args):
        proc = FakeProc()
        launched.append(proc)
        entered.set()
        assert release.wait(2)
        return proc

    sup = make_sup(launcher=launcher)

    def start():
        try:
            results.append(sup.start_capture("FIXTURE.csv"))
        except Exception as exc:
            errors.append(exc)

    first = threading.Thread(target=start)
    second = threading.Thread(target=start)
    first.start()
    assert entered.wait(1)
    second.start()
    # Let the second request enter the non-atomic old check while launch waits.
    time.sleep(0.08)
    release.set()
    first.join(2)
    second.join(2)
    assert not errors and len(results) == 2, (errors, results)
    assert len(launched) == 1, len(launched)
    assert all(r["ok"] for r in results), results
    sup.stop_capture()


def test_failed_stop_stays_visible_and_blocks_a_replacement_capture():
    launches = []

    def launcher(*args):
        proc = FakeProc(deny_kill=True)
        launches.append(proc)
        return proc

    sup = make_sup(launcher=launcher)
    sup.start_capture("FIXTURE.csv")
    response = sup.stop_capture()
    assert response["ok"] is False, response
    assert sup.state in {"STOPPING", "ERROR"}, sup.status()
    assert sup.proc.poll() is None
    retry = sup.start_capture("FIXTURE.csv")
    assert retry["ok"] is False and len(launches) == 1, (retry, len(launches))


class FakeTreeAdapter:
    def __init__(self):
        self.child_alive = True
        self.events = []

    def track(self, proc):
        self.events.append("track")

    def exited(self, proc):
        self.events.append("verify_tree")
        return proc.poll() is not None and not self.child_alive

    def terminate(self, proc):
        self.events.append("tree_before_wrapper")
        proc.kill()


def test_wrapper_exit_is_not_confirmation_that_owned_child_exited():
    adapter = FakeTreeAdapter()
    sup = make_sup(process_adapter=adapter, stop_timeout_s=0)
    sup.start_capture("FIXTURE.csv")
    response = sup.stop_capture()
    assert response["ok"] is False and sup.state == "STOPPING", response
    assert sup.proc.poll() is not None and adapter.child_alive
    assert sup.start_capture("FIXTURE.csv")["ok"] is False
    assert adapter.events.index("track") < adapter.events.index("tree_before_wrapper")
    adapter.child_alive = False
    assert sup.stop_capture()["ok"] is True
    assert sup.state == "IDLE"


def test_native_tree_adapter_tracks_children_before_killing_wrapper():
    proc = FakeProc()
    proc.pid = 1001
    proc._ila_scope_owned = True
    root_birth = "2026-10-29T09:33:36Z"
    rows = {1001: (0, root_birth), 1002: (1001, "2026-10-29T09:33:37Z"),
            1003: (1002, "2026-10-29T09:33:37.500Z"), 9999: (0, "2026-10-28T08:00:00Z")}
    killed = []

    def terminate(pid):
        killed.append(pid)
        del rows[pid]
        if pid == 1001:
            proc.rc = -9
        return True

    adapter = ProcessTreeAdapter(snapshot=lambda: dict(rows), tree_killer=terminate,
                                 identity_reader=lambda p: (root_birth, "2026-10-29T09:33:38Z" if p.poll() is not None else None))
    adapter.track(proc)
    assert adapter.exited(proc) is False
    adapter.terminate(proc)
    assert killed == [1003, 1002, 1001], killed
    assert adapter.exited(proc) is True
    assert set(rows) == {9999}, rows
    assert proc.kill_calls == 0, "OS adapter must not kill wrapper first"


def test_windows_process_snapshot_parses_creation_identities_offline():
    import ila_scope.supervisor as sv
    commands = []

    def runner(cmd, **kwargs):
        commands.append(cmd)
        return type("Result", (), {"returncode": 0,
                    "stdout": b'[{"ProcessId":1001,"ParentProcessId":0,"Created":"birth-a"},{"ProcessId":1002,"ParentProcessId":1001,"Created":"birth-b"}]',
                    "stderr": b""})()

    rows = sv.windows_process_snapshot(runner=runner)
    assert rows == {1001: (0, "birth-a"), 1002: (1001, "birth-b")}, rows
    assert len(commands) == 1 and "CreationDate" in " ".join(commands[0]), commands
    assert not any("taskkill" in str(cmd) for cmd in commands)


def test_production_launcher_marks_only_its_process_as_os_owned():
    import ila_scope.supervisor as sv
    proc = FakeProc()
    handles = []

    def popen(cmd, **kwargs):
        handles.append(kwargs["stdout"])
        assert not handles[-1].closed
        return proc

    path = Path(tempfile.mkdtemp(prefix="ila_launcher_fixture_")) / "capture.log"
    with patch.object(sv.subprocess, "Popen", popen):
        result = sv.default_launcher(["OFFLINE_FIXTURE.bat"], str(path))
    assert getattr(result, "_ila_scope_owned", False) is True
    assert handles[0].closed, "parent must close its duplicated log descriptor"


def test_done_event_waits_for_natural_owned_tree_exit():
    sup = make_sup()
    sup.start_capture("FIXTURE.csv", max_frames=2)
    sup.feed_log_line("ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=2")
    sup.feed_log_line("ILA_SCOPE EVENT=FRAME_PUBLISHED frames=2 attempt=4")
    response = sup.feed_log_line("RESULT:DONE_FRAMES=2")
    assert response["state"] == "COMPLETING", response
    assert sup.proc.poll() is None and sup.proc.kill_calls == 0
    assert sup.stop_reason != "n_frames_done"
    sup.proc.rc = 0
    status = sup.status()
    assert status["state"] == "IDLE" and status["stop_reason"] == "n_frames_done", status
    assert status["frames_seen"] == 2 and sup.proc.kill_calls == 0


def test_tailer_reads_fast_completion_from_this_launch_start_not_eof():
    def launcher(cmd, log_path):
        with open(log_path, "a") as f:
            f.write("ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=2\nRESULT:DONE_FRAMES=1\n")
        return FakeProc(rc=0)

    sup = make_sup(launcher=launcher)
    sup.log_path.write_text("[ERROR] CAPTURE idx=999 FAIL: PREVIOUS_SESSION\n")
    del sup.start_tailer  # Use the real follower only with the fake launcher.
    sup.start_capture("FIXTURE.csv", max_frames=1)
    assert sup.tail_ready.wait(1)
    sup._tailer.join(2)
    status = sup.status()
    assert status["frames_seen"] == 1, status
    assert status["state"] == "IDLE" and status["stop_reason"] == "n_frames_done", status
    assert status["last_error"] is None and not sup.proc.killed, status


def test_tailer_drains_publication_written_during_exit_inspection():
    # The reader has seen EOF, but Windows tree inspection can take long
    # enough for the writer to publish and exit before inspection returns.
    for prefix in (b"", b"ILA_SCOPE EVENT=FRAME_"):
        class ExitAfterFinalWrite(FakeTreeAdapter):
            def exited(self, proc):
                if proc.rc is None:
                    line = b"ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=1\nRESULT:DONE_FRAMES=1\n"
                    with sup.log_path.open("ab") as log:
                        log.write(line[len(prefix):])
                    proc.rc = 0
                return True

        sup = make_sup(process_adapter=ExitAfterFinalWrite())
        sup.log_path.write_bytes(b"")
        sup.start_capture("FIXTURE.csv", max_frames=1)
        sup.log_path.write_bytes(prefix)
        # Real follower/parser/completion logic, no processes or time sleeps.
        sup._tail_loop(sup._session_id, sup._log_start, threading.Event())
        status = sup.status()
        assert status["frames_seen"] == status["done_frames"] == 1, status
        assert status["state"] == "IDLE" and status["stop_reason"] == "n_frames_done", status
        assert status["last_error"] is None and sup.proc.kill_calls == 0, status


def test_exit_inspection_tail_does_not_bypass_completion_guards():
    for done, rc in ((None, 0), (2, 0), (1, 1)):
        class FailedCompletion(FakeTreeAdapter):
            def exited(self, proc):
                if proc.rc is None:
                    with sup.log_path.open("ab") as log:
                        log.write(b"ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=1\n")
                        if done is not None:
                            log.write(f"RESULT:DONE_FRAMES={done}".encode())
                    proc.rc = rc
                return True

        sup = make_sup(process_adapter=FailedCompletion())
        sup.log_path.write_bytes(b"")
        sup.start_capture("FIXTURE.csv", max_frames=1)
        sup._tail_loop(sup._session_id, sup._log_start, threading.Event())
        status = sup.status()
        assert status["frames_seen"] == 1 and status["done_frames"] == done, status
        assert status["state"] == "ERROR" and status["last_error"], status
        assert status["stop_reason"] != "n_frames_done" and sup.proc.kill_calls == 0, status


def test_fuse_never_claims_idle_when_capture_or_release_failed():
    for deny in (False, True):
        sup = make_sup(fuse_limit=1, launcher=lambda *args: FakeProc(deny_kill=deny))
        sup.start_capture("FIXTURE.csv")
        response = sup.feed_log_line("[ERROR] CAPTURE idx=1 FAIL: stage=upload corrupt ILA waveform")
        assert response["state"] == ("STOPPING" if deny else "ERROR"), response
        assert response["stop_reason"] == "fuse_tripped", response
        assert response["frames_seen"] == 0, response
        if deny:
            assert response["release_error"] and sup.proc.poll() is None


def test_profile_point_count_reaches_prepublication_validation():
    sup = make_sup()
    sup.start_capture("FIXTURE.csv")
    assert "validate_csv $csv_tmp 3" in sup.tcl_path.read_text(), sup.tcl_path.read_text()[-2200:]
    sup.stop_capture()


def test_launch_and_tracking_failures_return_visible_error_without_losing_process():
    def broken_launcher(*args):
        raise OSError("INJECTED_LAUNCH_FAILURE")

    sup = make_sup(launcher=broken_launcher)
    result = sup.start_capture("FIXTURE.csv")
    assert result["ok"] is False and result["state"] == "ERROR", result
    assert "INJECTED_LAUNCH_FAILURE" in result["last_error"], result

    class BrokenTracking(FakeTreeAdapter):
        def track(self, proc):
            raise RuntimeError("INJECTED_TRACKING_FAILURE")

    sup = make_sup(process_adapter=BrokenTracking())
    result = sup.start_capture("FIXTURE.csv")
    assert result["ok"] is False and result["state"] == "ERROR", result
    assert sup.proc is not None and sup.proc.poll() is None
    assert sup.start_capture("FIXTURE.csv")["ok"] is False


def test_released_or_failed_session_ignores_late_completion_protocol():
    for fuse in (False, True):
        sup = make_sup(fuse_limit=1)
        sup.start_capture("FIXTURE.csv", max_frames=1)
        if fuse:
            sup.feed_log_line("[ERROR] CAPTURE idx=1 FAIL: injected")
        else:
            sup.stop_capture()
        before = sup.status()
        for line in ("ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=2",
                     "RESULT:DONE_FRAMES=1", "[ERROR] CAPTURE idx=3 FAIL: late"):
            sup.feed_log_line(line)
        assert sup.status() == before, (before, sup.status())


def test_multiline_vendor_error_cannot_inject_success_protocol():
    tcl = TclFixture()
    try:
        detail = "vendor failure\nILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=1"
        tcl.eval("proc upload_hw_ila_data {args} {error {" + detail + "}}")
        rc, text = tcl.run(fuse_limit=1)
        assert text == "__FAKE_EXIT__20", (rc, text)
        assert not any(s.startswith("ILA_SCOPE EVENT=FRAME_PUBLISHED") for s in tcl.stdout), tcl.stdout
        error = next(s for s in tcl.stdout if s.startswith("[ERROR] CAPTURE"))
        assert r"vendor failure\nILA_SCOPE" in error, tcl.stdout
    finally:
        tcl.close()


def test_value_probe_name_is_literal_not_tcl_code():
    tcl = TclFixture()
    try:
        rc, text = tcl.run(trigger={"mode": "value", "probe": "top/ready_19m2[0]", "value": "eq1'b1"})
        assert text == "__FAKE_EXIT__0", (rc, text, tcl.stdout)
        assert "[INFO] TRIGGER value probe=top/ready_19m2[0] value=eq1'b1" in tcl.stdout
    finally:
        tcl.close()


def test_value_trigger_selects_exact_probe_name_not_glob_neighbor():
    tcl = TclFixture()
    try:
        tcl.eval(r'''
set probe_result {probe_A probe_B}
rename get_property fixture_default_get_property
proc get_property {property object} {
    if {$property eq "NAME"} {return [dict get {probe_A {top/ready[0]} probe_B top/ready0} $object]}
    return [fixture_default_get_property $property $object]
}
''')
        rc, text = tcl.run(trigger={"mode": "value", "probe": "top/ready[0]", "value": "eq1'b1"})
        assert text == "__FAKE_EXIT__0", (rc, text, tcl.stdout)
        assert "{TRIGGER_COMPARE_VALUE eq1'b1 probe_A}" in tcl.value("property_calls")
    finally:
        tcl.close()


def test_unsafe_tcl_literal_is_rejected_before_launch():
    for value in ("bad{path", "bad}path", "line\nbreak", "nul\x00value", "ending\\"):
        try:
            render_capture_tcl({"ltx_file": value, "csv_file": "FIXTURE.csv"})
        except ValueError:
            continue
        raise AssertionError(f"unsafe Tcl literal accepted: {value!r}")


def test_explicit_point_count_must_be_positive():
    for points in (0, -1):
        try:
            render_capture_tcl({"ltx_file": "FIXTURE.ltx", "csv_file": "FIXTURE.csv", "points": points})
        except ValueError:
            continue
        raise AssertionError(f"invalid points accepted: {points}")


def test_csv_validation_does_not_require_tcl_86_try_command():
    tcl = TclFixture()
    try:
        tcl.eval("rename try unavailable_try")
        rc, text = tcl.run(points=3)
        assert text == "__FAKE_EXIT__0", (rc, text, tcl.stdout)
        assert tcl.csv.exists()
    finally:
        tcl.close()


def test_valid_csv_without_trigger_column_and_quoted_signal_is_published():
    tcl = TclFixture()
    try:
        contents = 'Sample in Buffer,Sample in Window,"I,channel",Q\n0,0,01,02\n1,1,02,03\n2,2,03,04\n'
        tcl.eval("set csv_contents {" + contents + "}")
        rc, text = tcl.run(points=3)
        assert text == "__FAKE_EXIT__0", (rc, text, tcl.stdout)
        assert tcl.csv.read_text() == contents
    finally:
        tcl.close()


def test_csv_publish_share_lock_retry_is_bounded_and_keeps_good_file():
    tcl = TclFixture()
    try:
        tcl.csv.write_text("LAST_GOOD_FRAME")
        tcl.eval(r'''
set rename_attempts 0
rename file native_file
proc file {args} {
    if {[lindex $args 0] eq "rename"} {incr ::rename_attempts; error INJECTED_SHARE_LOCK}
    return [native_file {*}$args]
}
''')
        rc, text = tcl.run(points=3, fuse_limit=1)
        assert text == "__FAKE_EXIT__20", (rc, text)
        assert tcl.value("rename_attempts") == "20"
        assert tcl.csv.read_text() == "LAST_GOOD_FRAME"
        assert any("stage=csv_publish" in s and "INJECTED_SHARE_LOCK" in s for s in tcl.stdout)
    finally:
        tcl.close()


def test_generated_alternating_failures_recover_without_fusing():
    tcl = TclFixture()
    sup = make_sup(fuse_limit=2)
    try:
        tcl.eval("set fail_attempts {1 3 5}")
        rc, text = tcl.run(points=3, fuse_limit=2, max_frames=3)
        assert text == "__FAKE_EXIT__0" and tcl.value("attempts") == "6", (rc, text, tcl.stdout)
        sup.start_capture("FIXTURE.csv", max_frames=3)
        for line in tcl.stdout:
            sup.feed_log_line(line)
        assert sup.frames_seen == 3 and sup.consec_failures == 0, sup.status()
        assert sup.state == "COMPLETING" and not sup.proc.killed
        sup.proc.rc = 0
        assert sup.status()["stop_reason"] == "n_frames_done"
    finally:
        tcl.close()
        sup.stop_capture()


def test_native_adapter_never_terminates_reused_unowned_pid():
    proc = FakeProc()
    proc.pid = 1001
    proc._ila_scope_owned = True
    root_birth = "2026-10-29T09:33:36Z"
    rows = {1001: (0, root_birth), 1002: (1001, "2026-10-29T09:33:37Z")}
    killed = []
    adapter = ProcessTreeAdapter(snapshot=lambda: dict(rows), tree_killer=lambda pid: killed.append(pid) or True,
                                 identity_reader=lambda p: (root_birth, "2026-10-29T09:33:38Z" if p.poll() is not None else None))
    adapter.track(proc)
    # The old wrapper exited; its PID was reused by an unrelated process.
    proc.rc = 0
    rows[1001] = (0, "2026-10-29T09:33:39Z")
    rows[9999] = (1001, "2026-10-29T09:33:40Z")
    assert not adapter.exited(proc), "original owned child is still running"
    adapter.terminate(proc)
    assert killed == [1002], killed
    del rows[1002]
    assert adapter.exited(proc)


def test_completion_summary_cannot_invent_missing_successes():
    sup = make_sup()
    sup.start_capture("FIXTURE.csv", max_frames=3)
    sup.feed_log_line("[INFO] CAPTURE idx=300 done")  # deprecated attempt log
    sup.feed_log_line("RESULT:DONE_FRAMES=3")
    assert sup.frames_seen == 0 and sup.state == "COMPLETING", sup.status()
    sup.proc.rc = 0
    status = sup.status()
    assert status["state"] == "ERROR" and status["stop_reason"] == "completion_protocol_error", status
    assert status["frames_seen"] == 0 and not sup.proc.killed


def test_completion_waits_for_child_even_after_wrapper_naturally_exits():
    adapter = FakeTreeAdapter()
    sup = make_sup(process_adapter=adapter)
    sup.start_capture("FIXTURE.csv", max_frames=1)
    sup.feed_log_line("ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=1")
    sup.proc.rc = 0
    sup.feed_log_line("RESULT:DONE_FRAMES=1")
    assert sup.status()["state"] == "COMPLETING", sup.status()
    adapter.child_alive = False
    assert sup.status()["state"] == "IDLE", sup.status()
    assert sup.proc.kill_calls == 0


class FakeProc:
    """No PID: this fake must never enter an OS process adapter."""
    def __init__(self, rc=None, deny_kill=False):
        self.rc = rc
        self.deny_kill = deny_kill
        self.killed = False
        self.kill_calls = 0

    def poll(self):
        return self.rc

    def kill(self):
        self.kill_calls += 1
        if self.deny_kill:
            raise PermissionError("injected kill failure")
        self.killed = True
        self.rc = -9


def make_sup(**kwargs):
    profile = {"ltx": "FIXTURE.ltx", "ila_name": "hw_ila_2", "points": 3,
               "trigger": {"mode": "immediate"}, "hw_url": "offline.invalid:1"}
    launcher = kwargs.pop("launcher", lambda *a: FakeProc())
    sup = Supervisor(profile, tempfile.mkdtemp(prefix="ila_stability_"),
                     launcher=launcher,
                     vivado_bat=r"C:\OFFLINE_FIXTURE\bin\vivado.bat", **kwargs)
    # These tests feed the same public parser without a racing tailer.
    sup.start_tailer = lambda: None
    return sup


def test_tcl_echo_never_counts_as_runtime_failure():
    sup = make_sup(fuse_limit=3)
    sup.start_capture("FIXTURE.csv")
    for line in ('# if {[catch {connect_hw_server} err]} {lerr "connect FAIL: $err"}',
                 '# lerr "CAPTURE idx=$cap_idx FAIL: $err"',
                 'puts "[ERROR] FAIL: script source, not stdout"',
                 '# [ERROR] CAPTURE idx=1 FAIL: source comment'):
        sup.feed_log_line(line)
    assert sup.consec_failures == 0, sup.status()
    assert sup.last_error is None, sup.status()
    assert sup.state == "OURS", sup.status()
    sup.stop_capture()
