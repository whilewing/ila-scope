"""Execute the production I/Q prepublication gate in Tcl; no live hardware."""
from __future__ import annotations

import csv
import io
import shutil
import unittest

from ila_scope.capture_tcl import render_capture_tcl
from ila_scope.supervisor import Supervisor
from ila_scope.tests.test_capture_stability import FakeProc, TclFixture


class TestCaptureIQGate(unittest.TestCase):
    def setUp(self):
        self.tcl = TclFixture()
        self.probes = {"i": {"column": "selected_i[11:0]", "bits": 12},
                       "q": {"column": "selected_q[4:0]", "bits": 5}}
        self.sup = Supervisor(
            {"ltx": "FIXTURE.ltx", "points": 3, "probes": self.probes,
             "trigger": {"mode": "immediate"}},
            self.tcl.work / "supervisor", launcher=lambda *a: FakeProc(),
            vivado_bat=r"C:\OFFLINE_FIXTURE\bin\vivado.bat", fuse_limit=2)
        self.sup.start_tailer = lambda: None

    def tearDown(self):
        self.sup.stop_capture()
        self.tcl.close()
        shutil.rmtree(self.tcl.work)

    def run_capture(self, contents, *, trigger=None, max_frames=1):
        rc, text = self.tcl.eval("set csv_contents {" + contents + "}")
        self.assertEqual(rc, 0, text)
        if trigger is not None:
            self.sup.profile["trigger"] = trigger
        result = self.sup.start_capture(str(self.tcl.csv), max_frames=max_frames)
        self.assertTrue(result["ok"], result)
        rc, text = self.tcl.eval(self.sup.tcl_path.read_text(encoding="utf-8"))
        for line in self.tcl.stdout:
            self.sup.feed_log_line(line)
        return rc, text

    def test_missing_configured_columns_never_publish_or_count(self):
        last_good = b"LAST_GOOD_FRAME\r\n\x00exact bytes"
        self.tcl.csv.write_bytes(last_good)
        contents = ("Sample in Buffer,Sample in Window,TRIGGER,I,Q\n"
                    "0,0,0,001,01\n1,1,1,002,02\n2,2,0,003,03\n")
        rc, text = self.run_capture(contents)
        self.assertEqual(self.tcl.csv.read_bytes(), last_good,
                         (rc, text, self.tcl.stdout))
        self.assertEqual(text, "__FAKE_EXIT__20", self.tcl.stdout)
        self.assertEqual(self.tcl.value("attempts"), "2")
        self.assertEqual(self.tcl.value("success_count"), "0")
        self.assertFalse(any(s.startswith("ILA_SCOPE EVENT=FRAME_PUBLISHED")
                             or s.startswith("RESULT:DONE_FRAMES=")
                             for s in self.tcl.stdout), self.tcl.stdout)
        self.assertEqual(self.sup.frames_seen, 0)
        self.assertEqual(self.sup.stop_reason, "fuse_tripped")
        self.assertEqual(self.sup.last_error_kind, "csv_validation")

    def csv_contents(self, *, i_values=None, q_values=None, radix=False,
                     trigger=True, bom=False, reordered=False):
        i_values = i_values if i_values is not None else ("fff", "aBc", "0x000")
        q_values = q_values if q_values is not None else ("1F", "0X1e", "00")
        columns = ["Sample in Buffer", "Sample in Window",
                   self.probes["i"]["column"], self.probes["q"]["column"],
                   "unrelated_probe"]
        if trigger:
            columns.append("TRIGGER")
        if reordered:
            columns[2:] = reversed(columns[2:])
        stream = io.StringIO(newline="")
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(columns)
        if radix:
            # Metadata must never make selected I/Q decimal instead of HEX.
            writer.writerow(["Radix - UNSIGNED"] + ["UNSIGNED"] * (len(columns) - 1))
        for row in range(3):
            values = {"Sample in Buffer": str(row), "Sample in Window": str(row),
                      self.probes["i"]["column"]: i_values[row],
                      self.probes["q"]["column"]: q_values[row],
                      "unrelated_probe": "", "TRIGGER": "1" if row == 1 else "0"}
            writer.writerow([values[column] for column in columns])
        return ("\ufeff" if bom else "") + stream.getvalue()

    def assert_rejected(self, contents):
        last_good = b"LAST_GOOD_FRAME\r\n\x00exact bytes"
        self.tcl.csv.write_bytes(last_good)
        rc, text = self.run_capture(contents)
        self.assertEqual(text, "__FAKE_EXIT__20", (rc, text, self.tcl.stdout))
        self.assertEqual(self.tcl.csv.read_bytes(), last_good)
        self.assertEqual(self.tcl.value("attempts"), "2")
        self.assertEqual(self.tcl.value("success_count"), "0")
        self.assertEqual(self.sup.frames_seen, 0)
        self.assertEqual(self.sup.stop_reason, "fuse_tripped")
        self.assertTrue(all("stage=csv_validate" in s for s in self.tcl.stdout
                            if s.startswith("[ERROR] CAPTURE")), self.tcl.stdout)
        self.assertFalse(any(s.startswith(("ILA_SCOPE EVENT=FRAME_PUBLISHED",
                                           "RESULT:DONE_FRAMES="))
                             for s in self.tcl.stdout), self.tcl.stdout)

    def test_missing_only_i_column_is_rejected(self):
        self.assert_rejected(self.csv_contents().replace(self.probes["i"]["column"], "I"))

    def test_missing_only_q_column_is_rejected(self):
        self.assert_rejected(self.csv_contents().replace(self.probes["q"]["column"], "Q"))

    def test_glob_neighbor_is_not_the_configured_column(self):
        self.assert_rejected(self.csv_contents().replace(self.probes["i"]["column"], "selected_i1"))

    def test_empty_i_is_rejected(self):
        self.assert_rejected(self.csv_contents(i_values=("", "001", "002")))

    def test_empty_q_is_rejected(self):
        self.assert_rejected(self.csv_contents(q_values=("00", "", "02")))

    def test_nonhex_i_is_rejected(self):
        self.assert_rejected(self.csv_contents(i_values=("00g", "001", "002")))

    def test_nonhex_q_is_rejected(self):
        self.assert_rejected(self.csv_contents(q_values=("00", "01", "garbage")))

    def test_unknown_i_bits_are_rejected(self):
        self.assert_rejected(self.csv_contents(i_values=("xxx", "001", "002"), radix=True))

    def test_signed_hex_is_rejected(self):
        self.assert_rejected(self.csv_contents(q_values=("-1", "01", "02")))

    def test_i_out_of_its_own_width_is_rejected(self):
        self.assert_rejected(self.csv_contents(i_values=("fff", "1000", "001")))

    def test_q_decimal_looking_hex_exceeding_its_own_width_is_rejected(self):
        self.assert_rejected(self.csv_contents(q_values=("00", "01", "20"), radix=True))

    def test_arbitrarily_large_hex_is_rejected_without_integer_wrap(self):
        self.assert_rejected(self.csv_contents(i_values=("f" * 80, "001", "002")))

    def test_quoted_bom_header_without_radix_preserves_first_row_and_empty_other_probe(self):
        self.probes["i"]["column"] = 'top/I,"lane"[11:0]'
        self.probes["q"]["column"] = "top/Q,$lane;[4:0]"
        contents = self.csv_contents(bom=True, reordered=True, trigger=False)
        rc, text = self.run_capture(contents)
        self.assertEqual(text, "__FAKE_EXIT__0", (rc, text, self.tcl.stdout))
        self.assertEqual(self.tcl.csv.read_bytes(), contents.encode("utf-8"))
        self.assertEqual(self.tcl.value("attempts"), "1")
        self.assertEqual(self.tcl.value("success_count"), "1")
        published = [line for line in self.tcl.stdout if line.startswith("ILA_SCOPE EVENT=")]
        timing = [line for line in self.tcl.stdout if line.startswith("ILA_SCOPE TIMING ")]
        self.assertEqual(published, ["ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=1"])
        self.assertEqual(len(timing), 1, self.tcl.stdout)
        self.assertEqual(self.tcl.stdout[-1], "RESULT:DONE_FRAMES=1")
        self.assertEqual(self.tcl.value("run_args"), "fake_ila")

    def test_unsigned_radix_metadata_still_parses_iq_as_hex_with_conditional_trigger(self):
        contents = self.csv_contents(radix=True, reordered=True)
        rc, text = self.run_capture(contents, trigger={"mode": "value", "probe": "ready", "value": "eq1'b1"})
        self.assertEqual(text, "__FAKE_EXIT__0", (rc, text, self.tcl.stdout))
        self.assertEqual(self.tcl.csv.read_bytes(), contents.encode("utf-8"))
        self.assertEqual(self.tcl.value("run_args"), "fake_ila")
        self.assertEqual(self.sup.frames_seen, 1)
        self.assertEqual(self.sup.state, "COMPLETING")

    def test_plain_type_metadata_publishes_without_dropping_first_sample(self):
        contents = self.csv_contents()
        header, records = contents.split("\n", 1)
        contents = header + "\nUNSIGNED,UNSIGNED,HEX,HEX,HEX,BINARY\n" + records
        rc, text = self.run_capture(contents)
        self.assertEqual(text, "__FAKE_EXIT__0", (rc, text, self.tcl.stdout))
        self.assertEqual(self.tcl.csv.read_bytes(), contents.encode("utf-8"))
        self.assertEqual(self.tcl.value("success_count"), "1")
        self.assertEqual(self.sup.frames_seen, 1)

    def test_one_and_32_bit_boundaries_publish(self):
        self.probes["i"]["bits"] = 32
        self.probes["q"]["bits"] = 1
        contents = self.csv_contents(i_values=("FFFFFFFF", "80000000", "0"),
                                     q_values=("1", "0", "1"))
        rc, text = self.run_capture(contents)
        self.assertEqual(text, "__FAKE_EXIT__0", (rc, text, self.tcl.stdout))
        self.assertEqual(self.tcl.csv.read_bytes(), contents.encode("utf-8"))

    def test_bad_then_good_counts_only_one_success_and_keeps_last_good_until_recovery(self):
        last_good = b"LAST_GOOD_FRAME\r\n\x00exact bytes"
        self.tcl.csv.write_bytes(last_good)
        bad = self.csv_contents(q_values=("20", "00", "00"))
        good = self.csv_contents(radix=True)
        rc, text = self.tcl.eval("set bad_csv {" + bad + "}\nset good_csv {" + good + r'''}
rename write_hw_ila_data fixture_write_hw_ila_data
proc write_hw_ila_data {args} {
    if {$::attempts == 1} {
        set ::csv_contents $::bad_csv
    } else {
        set f [open $::csv_file r]
        fconfigure $f -translation binary
        set ::last_good_before_recovery [binary encode hex [read $f]]
        close $f
        set ::csv_contents $::good_csv
    }
    fixture_write_hw_ila_data {*}$args
}
''')
        self.assertEqual(rc, 0, text)
        rc, text = self.run_capture(bad)
        self.assertEqual(text, "__FAKE_EXIT__0", (rc, text, self.tcl.stdout))
        self.assertEqual(self.tcl.value("last_good_before_recovery"), last_good.hex())
        self.assertEqual(self.tcl.csv.read_bytes(), good.encode("utf-8"))
        self.assertEqual(self.tcl.value("attempts"), "2")
        self.assertEqual(self.tcl.value("success_count"), "1")
        self.assertEqual([s for s in self.tcl.stdout if s.startswith("ILA_SCOPE EVENT=")],
                         ["ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=2"])
        self.assertEqual(self.tcl.stdout[-1], "RESULT:DONE_FRAMES=1")
        self.assertEqual(self.sup.frames_seen, 1)
        self.assertEqual(self.sup.consec_failures, 0)
        self.assertEqual(self.sup.state, "COMPLETING")

    def test_bad_after_published_good_preserves_that_csv_without_finishing_success_n(self):
        good = self.csv_contents()
        bad = self.csv_contents(i_values=("fff", "fff", "1000"))
        rc, text = self.tcl.eval("set bad_csv {" + bad + r'''}
rename write_hw_ila_data fixture_write_hw_ila_data
proc write_hw_ila_data {args} {
    if {$::attempts > 1} {set ::csv_contents $::bad_csv}
    fixture_write_hw_ila_data {*}$args
}
''')
        self.assertEqual(rc, 0, text)
        rc, text = self.run_capture(good, max_frames=2)
        self.assertEqual(text, "__FAKE_EXIT__20", (rc, text, self.tcl.stdout))
        self.assertEqual(self.tcl.csv.read_bytes(), good.encode("utf-8"))
        self.assertEqual(self.tcl.value("attempts"), "3")
        self.assertEqual(self.tcl.value("success_count"), "1")
        self.assertEqual(self.sup.frames_seen, 1)
        self.assertEqual(self.sup.stop_reason, "fuse_tripped")
        self.assertEqual([s for s in self.tcl.stdout if s.startswith("ILA_SCOPE EVENT=")],
                         ["ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=1"])
        self.assertFalse(any(s.startswith("RESULT:DONE_FRAMES=") for s in self.tcl.stdout))

    def test_explicit_incomplete_or_empty_iq_configuration_is_rejected(self):
        invalid = (None, {}, {"i": self.probes["i"]}, {"q": self.probes["q"]},
                   {"i": {"column": "", "bits": 12}, "q": self.probes["q"]},
                   {"i": self.probes["i"], "q": {"column": " ", "bits": 5}},
                   {"i": self.probes["i"], "q": self.probes["i"]})
        for probes in invalid:
            with self.subTest(probes=probes), self.assertRaises(ValueError):
                render_capture_tcl({"ltx_file": "FIXTURE.ltx", "csv_file": "FIXTURE.csv", "probes": probes})

    def test_explicit_invalid_iq_width_is_rejected(self):
        for channel in ("i", "q"):
            for bits in (None, 0, -1, 33, True, "12", 1.5):
                probes = {key: dict(value) for key, value in self.probes.items()}
                probes[channel]["bits"] = bits
                with self.subTest(channel=channel, bits=bits), self.assertRaises(ValueError):
                    render_capture_tcl({"ltx_file": "FIXTURE.ltx", "csv_file": "FIXTURE.csv", "probes": probes})

class TestDeviceSelection(unittest.TestCase):
    """A Zynq chain lists arm_dap_0 first; index 0 has no PART and no cores."""

    def _render(self, device=""):
        return render_capture_tcl({
            "hw_url": "localhost:3121", "ltx_file": "E:/x.ltx", "csv_file": "D:/w/rx.csv",
            "interval_ms": 500, "max_frames": 0, "points": 16384, "ila_name": "hw_ila_2",
            "device": device,
            "probes": {"i": {"column": "a[15:0]", "bits": 16},
                       "q": {"column": "b[15:0]", "bits": 16}},
            "trigger": {"mode": "immediate"}})

    def test_never_blindly_takes_device_index_zero(self):
        tcl = self._render()
        self.assertNotIn("[lindex [get_hw_devices] 0]", tcl)
        self.assertIn("get_property PART", tcl)
        self.assertIn("NO_HW_DEVICE", tcl)

    def test_profile_device_selector_is_rendered(self):
        self.assertIn('set want_dev "xc7z045_1"', self._render("xc7z045_1"))

    def test_missing_ila_reports_what_the_board_actually_exposes(self):
        tcl = self._render()
        self.assertIn("ILAS=[get_hw_ilas -quiet]", tcl)
