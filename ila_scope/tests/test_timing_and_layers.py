"""Capture-stage timing, cable frequency and log-derived hardware layers."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ila_scope.capture_tcl import render_capture_tcl
from ila_scope.health import HealthChecker, hw_layers_from_log
from ila_scope.supervisor import Supervisor

PROFILE = {
    "schema_version": 2, "name": "timing fixture", "ltx": "C:/x/board.ltx",
    "ila_name": "hw_ila_1", "points": 16384, "ila_sample_rate_hz": 384e6,
    "decimation": 20, "trigger": {"mode": "immediate"},
    "probes": {"i": {"column": "iq_data_i[15:0]", "bits": 16},
               "q": {"column": "iq_data_q[15:0]", "bits": 16}},
}

GOOD_LOG = """RESULT:OPENED=xilinx_tcf/Digilent/210319B/0
RESULT:JTAG_FREQ=15000000
RESULT:VIO=1 RESULT:ILA=2
TRIGGER immediate
INFO: [Labtools 27-1964] The ILA core 'hw_ila_1' trigger was armed at 2026-Oct-20 10:00:00
INFO: [Labtools 27-1966] The ILA core 'hw_ila_1' triggered at 2026-Oct-20 10:00:00
ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=1
ILA_SCOPE TIMING frames=1 run=20 wait=310 upload=8200 write=410 validate=90 publish=30 total=9060
"""


def _tcl(**params):
    base = {"hw_url": "localhost:3121", "ltx_file": "C:/x/board.ltx",
            "csv_file": "C:/w/live.csv", "interval_ms": 500,
            "max_frames": 0, "points": 16384, "ila_name": "hw_ila_1",
            "probes": PROFILE["probes"], "trigger": {"mode": "immediate"}}
    base.update(params)
    return render_capture_tcl(base)


def test_tcl_times_every_stage_and_logs_it():
    text = _tcl()
    for stage in ("run", "wait", "upload", "write", "validate", "publish"):
        assert f"set t_{stage} [expr {{[clock milliseconds] - $t_prev}}]" in text, stage
    assert 'puts "ILA_SCOPE TIMING frames=$success_count' in text
    assert "total=[expr {[clock milliseconds] - $t_start}]" in text


def test_tcl_applies_optional_cable_frequency_and_reports_it():
    text = _tcl(jtag_freq_hz=15_000_000)
    assert "set jtag_freq 15000000" in text
    assert "set_property PARAM.FREQUENCY $jtag_freq [current_hw_target]" in text
    assert 'puts "RESULT:JTAG_FREQ=$freq_now"' in text
    quiet = _tcl()
    assert "set jtag_freq 0" in quiet


def test_bad_cable_frequency_is_rejected():
    for bad in (-1, 300_000_000):
        try:
            _tcl(jtag_freq_hz=bad)
        except ValueError as exc:
            assert "jtag_freq_hz" in str(exc)
        else:
            raise AssertionError(f"jtag_freq_hz={bad} must be rejected")


def test_supervisor_records_stage_timings_and_cable_frequency():
    with tempfile.TemporaryDirectory() as temp:
        sup = Supervisor(PROFILE, Path(temp), launcher=lambda *a: None,
                         vivado_bat=r"C:\Xilinx\Vivado\2019.1\bin\vivado.bat")
        sup.state = "OURS"
        for line in GOOD_LOG.splitlines():
            sup.feed_log_line(line)
        assert sup.jtag_freq_hz == 15_000_000, sup.jtag_freq_hz
        assert sup.last_timing["upload_ms"] == 8200, sup.last_timing
        assert sup.last_timing["total_ms"] == 9060, sup.last_timing
        assert sup.frames_seen == 1
        status = sup.status()
        assert status["last_timing"]["wait_ms"] == 310
        assert status["jtag_freq_hz"] == 15_000_000


def test_hardware_layers_come_from_the_capture_log():
    with tempfile.TemporaryDirectory() as temp:
        log = Path(temp) / "capture_gen.log"
        log.write_text(GOOD_LOG, encoding="utf-8")
        layers = hw_layers_from_log(log)
        assert set(layers) == {"usb_cable", "jtag_target", "device", "debug_cores", "ila_trigger"}
        for layer_id, layer in layers.items():
            assert layer["ok"] is True, (layer_id, layer)
            assert layer["source"] == "capture_log"
        assert layers["debug_cores"]["message"].endswith("2 个 ILA 核")


def test_missing_target_fails_cable_and_jtag_layers():
    with tempfile.TemporaryDirectory() as temp:
        log = Path(temp) / "capture_gen.log"
        log.write_text("[ERROR] NO_JTAG_TARGET\n", encoding="utf-8")
        layers = hw_layers_from_log(log)
        assert layers["usb_cable"]["ok"] is False
        assert layers["jtag_target"]["ok"] is False
        assert layers["device"]["ok"] is None


def test_absent_log_leaves_hardware_layers_skipped_not_passed():
    with tempfile.TemporaryDirectory() as temp:
        csv_path = Path(temp) / "live.csv"
        csv_path.write_text("Sample in Buffer,iq_data_i[15:0],iq_data_q[15:0]\n"
                            "0,1,2\n", encoding="utf-8")
        checker = HealthChecker(PROFILE, csv_path, capture_log=Path(temp) / "absent.log")
        report = checker.run()
        by_id = {layer["id"]: layer for layer in report["layers"]}
        for layer_id in ("usb_cable", "jtag_target", "device", "debug_cores", "ila_trigger"):
            assert by_id[layer_id]["ok"] is None, (layer_id, by_id[layer_id])
        assert report["summary"]["skipped"] >= 5, report["summary"]


def test_started_capture_turns_all_hardware_layers_into_real_checks():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        csv_path = root / "live.csv"
        csv_path.write_text("Sample in Buffer,iq_data_i[15:0],iq_data_q[15:0]\n"
                            "0,1,2\n", encoding="utf-8")
        log = root / "capture_gen.log"
        log.write_text(GOOD_LOG, encoding="utf-8")
        report = HealthChecker(PROFILE, csv_path, capture_log=log).run()
        by_id = {layer["id"]: layer for layer in report["layers"]}
        for layer_id in ("usb_cable", "jtag_target", "device", "debug_cores", "ila_trigger"):
            assert by_id[layer_id]["ok"] is True, (layer_id, by_id[layer_id])
        # hw_server needs the socket probe the app wires; without it, only that one is skipped.
        assert report["summary"]["skipped"] == 1, report["summary"]


def test_echoed_tcl_source_is_not_mistaken_for_runtime_failures():
    """Vivado echoes the script; its lerr strings must not be read as errors."""
    tcl = _tcl()
    echo = "\n".join("# " + line for line in tcl.splitlines())
    log_text = ("=== ila_capture_loop (generic, read-only) ===\n"
                + echo + "\n"
                + "RESULT:OPENED=xilinx_tcf/Digilent/SYNTHETIC_SERIAL\n"
                + "RESULT:VIO=0 RESULT:ILA=4\n"
                + "TRIGGER immediate\n"
                + "ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=1\n"
                + "ILA_SCOPE TIMING frames=1 run=20 wait=310 upload=1200 write=410 validate=90 publish=30 total=2100\n")
    with tempfile.TemporaryDirectory() as temp:
        log = Path(temp) / "capture_gen.log"
        log.write_text(log_text, encoding="utf-8")
        layers = hw_layers_from_log(log)
        assert set(layers) == {"usb_cable", "jtag_target", "device", "debug_cores", "ila_trigger"}
        for layer_id, layer in layers.items():
            assert layer["ok"] is True, (layer_id, layer)


def test_previous_failed_session_does_not_paint_the_current_one_red():
    with tempfile.TemporaryDirectory() as temp:
        log = Path(temp) / "capture_gen.log"
        log.write_text(
            "=== ila_capture_loop (generic, read-only) ===\n"
            "[ERROR] NO_JTAG_TARGET\n"
            "[ERROR] open_target FAIL: cable unplugged\n"
            "=== ila_capture_loop (generic, read-only) ===\n"
            "RESULT:OPENED=xilinx_tcf/Digilent/SYNTHETIC_SERIAL\n"
            "RESULT:VIO=0 RESULT:ILA=4\n"
            "TRIGGER immediate\n"
            "ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=1\n", encoding="utf-8")
        layers = hw_layers_from_log(log)
        assert layers["usb_cable"]["ok"] is True, layers["usb_cable"]
        assert layers["jtag_target"]["ok"] is True, layers["jtag_target"]
        assert layers["debug_cores"]["ok"] is True, layers["debug_cores"]


def test_validation_stays_per_frame_but_takes_the_fast_path():
    text = _tcl()
    assert text.count("validate_csv $csv_tmp") == 1
    assert 'if {[file size $csv_tmp] < 64} { error "CSV_EMPTY' in text
    # plain split when no quote is present; the slow char loop stays as fallback
    assert 'if {[string first "\"" $line] < 0}' in text.replace('\\"', '\"')
    assert "foreach f [split $line ","]" in text


def test_immediate_trigger_uses_the_plain_run_unless_force_now_is_opted_in():
    assert "run_hw_ila $ila" in _tcl()
    assert "-trigger_now" not in _tcl(), "plain run must be the default (fast path)"
    forced = _tcl(force_now=True, trigger={"mode": "immediate"})
    assert "run_hw_ila -trigger_now $ila" in forced


if __name__ == "__main__":
    test_tcl_times_every_stage_and_logs_it()
    test_tcl_applies_optional_cable_frequency_and_reports_it()
    test_bad_cable_frequency_is_rejected()
    test_supervisor_records_stage_timings_and_cable_frequency()
    test_hardware_layers_come_from_the_capture_log()
    test_missing_target_fails_cable_and_jtag_layers()
    test_absent_log_leaves_hardware_layers_skipped_not_passed()
    test_started_capture_turns_all_hardware_layers_into_real_checks()
    test_echoed_tcl_source_is_not_mistaken_for_runtime_failures()
    test_previous_failed_session_does_not_paint_the_current_one_red()
    test_validation_runs_once_not_every_frame()
    test_immediate_trigger_uses_the_plain_run_unless_force_now_is_opted_in()
    print("TIMING_AND_LAYER_TESTS_OK")
