"""Device-selection regression: any FPGA model, Zynq/ZynqMP DAPs, multi-FPGA chains.

Runs the real selection block from the rendered capture Tcl under libtcl with
vendor primitives stubbed. No Vivado, JTAG or hardware access.
"""
from __future__ import annotations

import ctypes
import tempfile
import unittest
from pathlib import Path

from ila_scope.capture_tcl import render_capture_tcl

STUBS = r'''
set ::chosen ""
set ::lerr ""
proc get_hw_devices {} {return __DEVICES__}
proc get_property {prop obj} {
    if {$prop eq "PART"} {
        switch -- $obj {
            __PART_RULES__
            default {error "no PART property on $obj"}
        }
    }
    return ""
}
proc current_hw_device {args} {set ::chosen $args}
proc log {msg} {}
proc lerr {msg} {set ::lerr $msg; error __LERR__}
proc exit {rc} {error __EXIT__$rc}
'''


def _render(device: str) -> str:
    return render_capture_tcl({
        "hw_url": "localhost:3121", "ltx_file": "FIXTURE.ltx", "csv_file": "FIXTURE.csv",
        "interval_ms": 500, "max_frames": 0, "points": 1024, "ila_name": "hw_ila_2",
        "device": device,
        "probes": {"i": {"column": "i[15:0]", "bits": 16},
                   "q": {"column": "q[15:0]", "bits": 16}},
        "trigger": {"mode": "immediate"}})


def _selection_block(tcl: str) -> str:
    start = tcl.index("set want_dev")
    end = tcl.index("current_hw_device $dev", start) + len("current_hw_device $dev")
    return tcl[start:end]


class DeviceSelection(unittest.TestCase):
    def setUp(self):
        self.lib = ctypes.CDLL("libtcl8.6.so")
        self.lib.Tcl_FindExecutable.argtypes = [ctypes.c_char_p]
        self.lib.Tcl_FindExecutable(b"/usr/bin/python3.12")
        self.lib.Tcl_CreateInterp.restype = ctypes.c_void_p
        self.lib.Tcl_Init.argtypes = [ctypes.c_void_p]
        self.lib.Tcl_Eval.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        self.lib.Tcl_GetStringResult.argtypes = [ctypes.c_void_p]
        self.lib.Tcl_GetStringResult.restype = ctypes.c_char_p
        self.lib.Tcl_DeleteInterp.argtypes = [ctypes.c_void_p]

    def _run(self, devices, part_rules, device_sel="", ltx_text="part xc7z045"):
        ltx = Path(tempfile.mkdtemp(prefix="ila_ltx_")) / "design.ltx"
        ltx.write_text(ltx_text, encoding="utf-8")
        stubs = (STUBS.replace("__DEVICES__", "{" + devices + "}")
                      .replace("__PART_RULES__", part_rules))
        block = _selection_block(_render(device_sel))
        script = f"set ltx_file {{{ltx}}}\n{stubs}\n{block}"
        interp = self.lib.Tcl_CreateInterp()
        assert self.lib.Tcl_Init(interp) == 0
        try:
            rc = self.lib.Tcl_Eval(interp, script.encode())
            text = self.lib.Tcl_GetStringResult(interp).decode("utf-8", "replace")
            chosen = ""
            if self.lib.Tcl_Eval(interp, b"set ::chosen") == 0:
                chosen = self.lib.Tcl_GetStringResult(interp).decode()
            # lerr raises in the stub, so the diagnostic text lives in ::lerr.
            if self.lib.Tcl_Eval(interp, b"set ::lerr") == 0:
                text = self.lib.Tcl_GetStringResult(interp).decode()
            return rc, text, chosen
        finally:
            self.lib.Tcl_DeleteInterp(interp)

    ZYNQ_RULES = "arm_dap_0 {error \"no PART\"}\n xc7z045_1 {return xc7z045}"
    # Real ZC706: the DAP reports a PART of its own ("arm_dap").
    ZYNQ_DAP_WITH_PART = "arm_dap_0 {return arm_dap}\n xc7z045_1 {return xc7z045}"

    def test_zynq_dap_is_skipped_without_any_profile_setting(self):
        rc, text, chosen = self._run("arm_dap_0 xc7z045_1", self.ZYNQ_RULES)
        self.assertEqual(rc, 0, text)
        self.assertEqual(chosen, "xc7z045_1")

    def test_dap_reporting_its_own_part_is_still_not_an_fpga(self):
        # Regression for the field log: candidates=arm_dap_0 xc7z045_1
        # parts=arm_dap xc7z045 -> used to raise AMBIGUOUS_DEVICE.
        rc, text, chosen = self._run("arm_dap_0 xc7z045_1", self.ZYNQ_DAP_WITH_PART,
                                     ltx_text="part xc7z045")
        self.assertEqual(rc, 0, text)
        self.assertEqual(chosen, "xc7z045_1")

    def test_ultrascale_chain_with_one_fpga_is_auto_selected(self):
        rc, text, chosen = self._run(
            "arm_dap_0 xcku040_1",
            "arm_dap_0 {error \"no PART\"}\n xcku040_1 {return xcku040}")
        self.assertEqual(rc, 0, text)
        self.assertEqual(chosen, "xcku040_1")

    def test_profile_part_and_glob_selectors_are_accepted(self):
        for selector in ("xc7z045", "xc7z045_1", "xc7z*"):
            with self.subTest(selector=selector):
                rc, text, chosen = self._run("arm_dap_0 xc7z045_1", self.ZYNQ_RULES,
                                             device_sel=selector)
                self.assertEqual(rc, 0, text)
                self.assertEqual(chosen, "xc7z045_1")

    def test_unknown_selector_fails_with_candidate_list(self):
        rc, text, _ = self._run("arm_dap_0 xc7z045_1", self.ZYNQ_RULES,
                                device_sel="xc7k325t")
        self.assertNotEqual(rc, 0)
        self.assertIn("not found", text)
        self.assertIn("xc7z045_1", text)

    def test_two_fpgas_are_disambiguated_by_the_ltx_part(self):
        rc, text, chosen = self._run(
            "xc7z045_1 xcku040_1",
            "xc7z045_1 {return xc7z045}\n xcku040_1 {return xcku040}",
            ltx_text="<device part=\"xcku040\" />")
        self.assertEqual(rc, 0, text)
        self.assertEqual(chosen, "xcku040_1")

    def test_two_fpgas_without_ltx_match_refuse_to_guess(self):
        rc, text, _ = self._run(
            "xc7z045_1 xcku040_1",
            "xc7z045_1 {return xc7z045}\n xcku040_1 {return xcku040}",
            ltx_text="no part here")
        self.assertNotEqual(rc, 0)
        self.assertIn("AMBIGUOUS_DEVICE", text)


if __name__ == "__main__":
    unittest.main()
