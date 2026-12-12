"""BND-1: the capture opens the JTAG target the Profile's ``jtag_serial`` selects.

Real ``Supervisor.start_capture`` renders the Tcl, and that generated script is executed
under libtcl with every vendor primitive stubbed (``TclFixture``). ``open_hw_target`` /
``refresh_hw_device`` / ``run_hw_ila`` are counted so a refusal can be shown to happen
before any hardware-touching step. No Vivado, JTAG, hw_server or user process is involved.
"""
from __future__ import annotations

import shutil
import unittest

from ila_scope.tests.test_capture_stability import TclFixture
from ila_scope.tests.test_scan_workflow import run_tcl as run_scan_tcl
from ila_scope.tests.test_supervisor import make_sup

TA = "localhost:3121/xilinx_tcf/Digilent/SERA1"
TB = "localhost:3121/xilinx_tcf/Digilent/SERB2"
TA_OTHER_HOST = "otherhost:3121/xilinx_tcf/Digilent/SERA1"

HOOKS = r'''
set ::opened {}
set ::refreshed 0
proc get_hw_targets {args} {return $::targets}
proc open_hw_target {args} {lappend ::opened [lindex $args 0]}
proc refresh_hw_device {args} {incr ::refreshed}
'''


def _tcl_list(items):
    return "{" + " ".join("{" + i + "}" for i in items) + "}"


def capture_run(targets, serial=None):
    """Supervisor-rendered capture Tcl, executed against ``targets``."""
    sup, launcher = make_sup()
    tcl = TclFixture()
    try:
        sup.profile.update(points=3, probes={"i": {"column": "I", "bits": 8}, "q": {"column": "Q", "bits": 8}})
        if serial is not None:
            sup.profile["jtag_serial"] = serial
        started = sup.start_capture(csv_win=str(tcl.csv), max_frames=1)
        assert started["ok"], started
        assert tcl.eval("set ::targets " + _tcl_list(targets) + "\n" + HOOKS)[0] == 0
        rc, text = tcl.eval(sup.tcl_path.read_text(encoding="utf-8"))
        assert text.startswith("__FAKE_EXIT__"), (rc, text)
        return {"exit": int(text[len("__FAKE_EXIT__"):]), "opened": tcl.value("opened"),
                "refreshed": tcl.value("refreshed"), "attempts": tcl.value("attempts"),
                "property_calls": tcl.value("property_calls"), "stdout": tcl.stdout}
    finally:
        try:
            sup.stop_capture()
        finally:
            tcl.close()
            shutil.rmtree(tcl.work, ignore_errors=True)
            shutil.rmtree(sup.workdir, ignore_errors=True)


def scan_run(targets, serial):
    out, exit_code, _calls = run_scan_tcl({"jtag_serial": serial}, {"targets": targets})
    opened = [line.split("|", 2)[2] for line in out.splitlines() if line.startswith("SCAN|TARGET|")]
    return {"exit": int(exit_code or 0), "opened": opened[0] if opened else "", "out": out}


class CaptureTargetSelection(unittest.TestCase):
    def assertRefusedBeforeHardware(self, result, *needles):
        self.assertEqual(result["exit"], 2, result["stdout"])
        self.assertEqual(result["opened"], "", "a target was opened although the selection is not unambiguous")
        self.assertEqual(result["refreshed"], "0")
        self.assertEqual(result["attempts"], "0", "an ILA run was armed")
        self.assertEqual(result["property_calls"], "", "ILA/device properties were written")
        text = "\n".join(result["stdout"])
        for needle in needles:
            self.assertIn(needle, text)

    def test_profile_serial_picks_target_b_not_the_first(self):
        result = capture_run([TA, TB], "SERB2")
        self.assertEqual(result["exit"], 0, result["stdout"])
        self.assertEqual(result["opened"], TB, "the Profile chose B but the capture opened another target")
        self.assertEqual(result["attempts"], "1")

    def test_target_order_does_not_change_the_selection(self):
        for order in ([TA, TB], [TB, TA]):
            for serial, expected in (("SERA1", TA), ("SERB2", TB)):
                with self.subTest(order=order, serial=serial):
                    result = capture_run(order, serial)
                    self.assertEqual((result["exit"], result["opened"]), (0, expected), result["stdout"])

    def test_empty_serial_keeps_the_single_target_auto_selection(self):
        for serial in (None, "", "   "):
            with self.subTest(serial=serial):
                result = capture_run([TA], serial)
                self.assertEqual((result["exit"], result["opened"]), (0, TA), result["stdout"])

    def test_empty_serial_with_several_targets_is_refused_with_candidates(self):
        for serial in (None, ""):
            with self.subTest(serial=serial):
                self.assertRefusedBeforeHardware(capture_run([TA, TB], serial), TA, TB, "jtag_serial")

    def test_serial_without_a_match_is_refused_never_falling_back_to_the_first(self):
        for targets in ([TA, TB], [TA]):
            with self.subTest(targets=targets):
                self.assertRefusedBeforeHardware(capture_run(targets, "NOPE"), "NOPE", targets[0])

    def test_duplicate_serial_is_refused(self):
        self.assertRefusedBeforeHardware(capture_run([TA, TA_OTHER_HOST], "SERA1"), TA, TA_OTHER_HOST)

    def test_no_target_keeps_its_own_diagnostic_and_opens_nothing(self):
        for serial in (None, "SERA1"):
            with self.subTest(serial=serial):
                self.assertRefusedBeforeHardware(capture_run([], serial), "NO_JTAG_TARGET")

    def test_serial_match_is_case_insensitive_and_exact_not_glob_or_substring(self):
        self.assertEqual(capture_run([TA, TB], "serb2")["opened"], TB)
        for serial in ("SER", "ERB2", "SERB", "SER*", "SERB?", "B2"):
            with self.subTest(serial=serial):
                self.assertRefusedBeforeHardware(capture_run([TA, TB], serial), serial)

    def test_serial_is_a_tcl_literal_never_executed(self):
        # Inside braces the substitution is inert text: no match, and exit 9 never runs.
        result = capture_run([TA, TB], "A$[exit 9]")
        self.assertRefusedBeforeHardware(result)

    def test_unsafe_serial_cannot_be_rendered_into_the_script(self):
        for serial in ("A}B", "A{B", "SER\\", "SER\nB"):
            with self.subTest(serial=serial):
                sup, launcher = make_sup()
                try:
                    sup.profile["jtag_serial"] = serial
                    with self.assertRaises(ValueError):
                        sup.start_capture(csv_win="X.csv")
                    self.assertEqual(launcher.cmds, [], "nothing may be launched")
                    self.assertEqual(sup.state, "IDLE")
                finally:
                    shutil.rmtree(sup.workdir, ignore_errors=True)

    def test_supervisor_passes_the_profile_serial_into_the_generated_script(self):
        sup, _ = make_sup()
        try:
            sup.profile["jtag_serial"] = " SERB2 "
            sup.start_capture(csv_win="X.csv")
            self.assertIn("set want_serial {SERB2}", sup.tcl_path.read_text(encoding="utf-8"))
            sup.stop_capture()
            del sup.profile["jtag_serial"]
            sup.start_capture(csv_win="X.csv")
            self.assertIn("set want_serial {}", sup.tcl_path.read_text(encoding="utf-8"))
        finally:
            sup.stop_capture()
            shutil.rmtree(sup.workdir, ignore_errors=True)

    def test_scan_and_capture_make_the_same_choice_in_every_scenario(self):
        scenarios = (([TA], "", TA), ([TA], "SERA1", TA), ([TA], "NOPE", None), ([TA, TB], "SERB2", TB),
                     ([TB, TA], "SERB2", TB), ([TA, TB], "", None), ([TA, TB], "NOPE", None),
                     ([TA, TB], "serb2", TB), ([TA, TB], "SER", None), ([TA, TA_OTHER_HOST], "SERA1", None),
                     ([], "", None), ([], "SERA1", None))
        for targets, serial, expected in scenarios:
            with self.subTest(targets=targets, serial=serial):
                captured = capture_run(targets, serial)
                scanned = scan_run(targets, serial)
                if expected is None:
                    self.assertEqual((captured["exit"], captured["opened"]), (2, ""), captured["stdout"])
                    self.assertEqual((scanned["exit"], scanned["opened"]), (2, ""), scanned["out"])
                else:
                    self.assertEqual((captured["exit"], captured["opened"]), (0, expected), captured["stdout"])
                    self.assertEqual((scanned["exit"], scanned["opened"]), (0, expected), scanned["out"])


if __name__ == "__main__":
    unittest.main()
