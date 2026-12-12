"""Read-only scan: parsing, I/Q inference and Profile suggestions (no hardware)."""
from __future__ import annotations

import ctypes
import unittest

from ila_scope.scan import (is_fpga_part, parse_scan_output, pick_iq,
                            suggest_profile_patch, Probe)
from ila_scope.scan_tcl import render_scan_tcl

ZC706_LOG = """Vivado% 
SCAN|TARGET|localhost:3121/xilinx_tcf/Digilent/SYNTHETIC_SERIAL
SCAN|TARGETS|localhost:3121/xilinx_tcf/Digilent/SYNTHETIC_SERIAL
SCAN|DEVICE|arm_dap_0|arm_dap
SCAN|DEVICE|xc7z045_1|xc7z045
SCAN|LTX|xc7z045_1|ok|
SCAN|ILA|hw_ila_1|
SCAN|ILA|hw_ila_2|16384
SCAN|PROBE|hw_ila_2|o_rx_data_i[15:0]|16
SCAN|PROBE|hw_ila_2|o_rx_data_q[15:0]|16
SCAN|PROBE|hw_ila_2|rx_valid|1
SCAN|ILA|hw_ila_3|
SCAN|VIO|hw_vio_1
SCAN|DONE|
"""


class ScanParsing(unittest.TestCase):
    def test_fpga_part_rule_excludes_daps(self):
        self.assertTrue(is_fpga_part("xc7z045"))
        self.assertTrue(is_fpga_part("xcku040"))
        self.assertTrue(is_fpga_part("xczu9eg"))
        self.assertFalse(is_fpga_part("arm_dap"))
        self.assertFalse(is_fpga_part(""))
        self.assertFalse(is_fpga_part("xc7z045_dap"))

    def test_zc706_scan_is_parsed(self):
        scan = parse_scan_output(ZC706_LOG)
        self.assertEqual(scan.target, "localhost:3121/xilinx_tcf/Digilent/SYNTHETIC_SERIAL")
        self.assertEqual([d["name"] for d in scan.devices], ["arm_dap_0", "xc7z045_1"])
        self.assertEqual([d["name"] for d in scan.fpga_devices], ["xc7z045_1"])
        self.assertEqual([c.name for c in scan.cores], ["hw_ila_1", "hw_ila_2", "hw_ila_3"])
        core = scan.core("hw_ila_2")
        self.assertIsNotNone(core)
        self.assertEqual(core.depth, 16384)
        self.assertEqual([p.name for p in core.probes],
                         ["o_rx_data_i[15:0]", "o_rx_data_q[15:0]", "rx_valid"])
        self.assertEqual(core.probes[0].width, 16)
        self.assertEqual(scan.vios, ["hw_vio_1"])

    def test_errors_are_collected_not_raised(self):
        scan = parse_scan_output("SCAN|ERROR|connect|no server\nSCAN|DONE|\n")
        self.assertEqual(scan.errors, ["connect|no server"])

    def test_iq_pair_is_inferred_from_names_and_widths(self):
        probes = [Probe("o_rx_data_i[15:0]", 16), Probe("o_rx_data_q[15:0]", 16), Probe("vld", 1)]
        self.assertEqual(pick_iq(probes), ("o_rx_data_i[15:0]", "o_rx_data_q[15:0]"))

    def test_suggestions_fill_device_depth_and_probe_columns(self):
        scan = parse_scan_output(ZC706_LOG)
        profile = {"ila_name": "hw_ila_2", "probes": {"i": {"column": "old_i[15:0]"},
                                                      "q": {"column": "old_q[15:0]"}}}
        patch = suggest_profile_patch(scan, profile)
        self.assertEqual(patch["device"], "xc7z045_1")
        self.assertEqual(patch["points"], 16384)
        self.assertEqual(patch["i_col"], "o_rx_data_i[15:0]")
        self.assertEqual(patch["q_col"], "o_rx_data_q[15:0]")
        self.assertEqual(patch["i_bits"], 16)
        self.assertIn("rx_valid", patch["probe_choices"])

    def test_correct_existing_columns_are_left_alone(self):
        scan = parse_scan_output(ZC706_LOG)
        profile = {"ila_name": "hw_ila_2",
                   "probes": {"i": {"column": "o_rx_data_i[15:0]"},
                              "q": {"column": "o_rx_data_q[15:0]"}}}
        patch = suggest_profile_patch(scan, profile)
        self.assertNotIn("i_col", patch)
        self.assertNotIn("q_col", patch)

    def test_scan_tcl_only_reads(self):
        tcl = render_scan_tcl({"hw_url": "localhost:3121", "ltx_file": "E:/x.ltx"})
        for forbidden in ("program_hw_devices", "create_hw_axi_txn", "run_hw_axi",
                          "set_property CONTROL", "reset_hw_ila"):
            self.assertNotIn(forbidden, tcl)
        self.assertIn('emit "DEVICE|$d|$part"', tcl)
        self.assertIn("get_hw_probes -of_objects", tcl)


class ScanTclExecution(unittest.TestCase):
    """Run the rendered scan under libtcl with vendor primitives stubbed."""

    def test_scan_tcl_emits_expected_records(self):
        lib = ctypes.CDLL("libtcl8.6.so")
        lib.Tcl_FindExecutable.argtypes = [ctypes.c_char_p]
        lib.Tcl_FindExecutable(b"/usr/bin/python3.12")
        lib.Tcl_CreateInterp.restype = ctypes.c_void_p
        lib.Tcl_Init.argtypes = [ctypes.c_void_p]
        lib.Tcl_Eval.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        lib.Tcl_GetStringResult.argtypes = [ctypes.c_void_p]
        lib.Tcl_GetStringResult.restype = ctypes.c_char_p
        lib.Tcl_DeleteInterp.argtypes = [ctypes.c_void_p]

        tcl = render_scan_tcl({"hw_url": "localhost:3121", "ltx_file": ""})
        stub = r'''
rename puts original_puts
proc puts {args} {append ::out [lindex $args 0] "\n"}
proc flush {args} {}
proc exit {args} {error __EXIT__}
proc open_hw {} {}
proc connect_hw_server {args} {}
proc refresh_hw_server {args} {}
proc get_hw_targets {args} {return fake_target}
proc open_hw_target {args} {}
proc current_hw_target {args} {return fake_target}
proc get_hw_devices {} {return {arm_dap_0 xc7z045_1}}
proc get_property {prop obj} {
    if {$prop eq "PART"} {
        if {$obj eq "arm_dap_0"} {return arm_dap}
        return xc7z045
    }
    if {$prop eq "CONTROL.DATA_DEPTH"} {return 16384}
    if {$prop eq "WIDTH"} {return 16}
    return ""
}
proc get_hw_ilas {args} {return hw_ila_2}
proc get_hw_probes {args} {return {o_rx_data_i[15:0] o_rx_data_q[15:0]}}
proc get_hw_vios {args} {return {}}
'''
        interp = lib.Tcl_CreateInterp()
        assert lib.Tcl_Init(interp) == 0
        try:
            rc = lib.Tcl_Eval(interp, (stub + "\n" + tcl).encode())
            self.assertEqual(rc, 0, lib.Tcl_GetStringResult(interp).decode())
            lib.Tcl_Eval(interp, b"set ::out")
            out = lib.Tcl_GetStringResult(interp).decode()
        finally:
            lib.Tcl_DeleteInterp(interp)
        scan = parse_scan_output(out)
        self.assertEqual([d["name"] for d in scan.devices], ["arm_dap_0", "xc7z045_1"])
        self.assertEqual([c.name for c in scan.cores], ["hw_ila_2"])
        self.assertEqual(scan.cores[0].depth, 16384)
        self.assertEqual(len(scan.cores[0].probes), 2)
        self.assertEqual(scan.errors, [])



class ScanDiagnostics(unittest.TestCase):
    def test_ltx_mismatch_is_reported_instead_of_silent_empty_probes(self):
        log = ("SCAN|DEVICE|xc7k325t_0|xc7k325t\n"
               "SCAN|ILA|hw_ila_2|16384\n"
               "SCAN|DONE|\n"
               "WARNING: [Labtools 27-1974] Mismatch between the design programmed "
               "into the device xc7k325t_0 and the probes file(s) x.ltx\n")
        scan = parse_scan_output(log)
        self.assertEqual(scan.cores[0].depth, 16384)
        self.assertEqual(scan.cores[0].probes, [])
        self.assertTrue(any("27-1974" in w for w in scan.warnings), scan.warnings)

    def test_windows_ltx_path_is_accepted(self):
        tcl = render_scan_tcl({"hw_url": "localhost:3121",
                               "ltx_file": r"D:\\Project\\x\\debug_nets.ltx"})
        self.assertIn(r"D:\\Project\\x\\debug_nets.ltx", tcl)


if __name__ == "__main__":
    unittest.main()
