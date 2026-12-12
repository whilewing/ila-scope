"""Capture Setup (storage qualification) rendering and Profile validation.

Field-confirmed on FPGA / hw_ila_2 (2026-10-21):
  CONTROL.CAPTURE_CONDITION / CONTROL.CAPTURE_MODE / probe CAPTURE_COMPARE_VALUE
decide WHICH samples are stored; CONTROL.TRIGGER_* only decides where the frame
starts.  With capture condition rx1_decode_clk==R, 16384 stored points cover
16384 data clocks (~853 us at 19.2 MSPS) instead of 42.7 us at 384 MHz with 20x
sample repeats.  The customer chooses; the software must not guess.
"""
from __future__ import annotations

import unittest

from ila_scope import profile as profile_mod
from ila_scope.capture_tcl import render_capture_tcl


BASE = dict(
    hw_url="localhost:3121",
    ltx_file="E:/fixture.ltx",
    csv_file="D:/work/live.csv",
    interval_ms=500,
    max_frames=0,
    points=16384,
    ila_name="hw_ila_2",
    device="xc7z045_0",
    probes={"i": {"column": "iq_data_i[15:0]", "bits": 16},
            "q": {"column": "iq_data_q[15:0]", "bits": 16}},
)


def render(**overrides) -> str:
    params = dict(BASE)
    params.update(overrides)
    return render_capture_tcl(params)


class TestCaptureConditionTcl(unittest.TestCase):
    def test_conditional_capture_sets_capture_properties(self):
        tcl = render(capture={"mode": "conditional", "probe": "rx1_decode_clk", "value": "eq1'bR"})
        self.assertIn("list_property_value CONTROL.CAPTURE_MODE $ila", tcl)
        self.assertIn("configure_capture $ila conditional $capture_probe $capture_value AND", tcl)
        self.assertIn("set capture_probe {rx1_decode_clk}", tcl)
        self.assertIn("capture_set_verified CAPTURE_COMPARE_VALUE $value $candidate", tcl)
        self.assertIn("CAPTURE_PROBE_NOT_UNIQUE", tcl)
        # Capture condition must not be implemented through the trigger.
        self.assertNotIn("TRIGGER_COMPARE_VALUE", tcl)
        self.assertIn("log \"CAPTURE conditional", tcl)

    def test_conditional_capture_honours_or_condition(self):
        tcl = render(capture={"mode": "conditional", "probe": "rx1_decode_clk",
                              "value": "eq1'bR", "condition": "or"})
        self.assertIn("configure_capture $ila conditional $capture_probe $capture_value OR", tcl)

    def test_continuous_capture_clears_qualification(self):
        tcl = render(capture={"mode": "continuous"})
        self.assertIn("configure_capture $ila continuous", tcl)
        self.assertIn("CAPTURE_COMPARE_VALUE {eq1'bX}", tcl)
        self.assertNotIn("CAPTURE_COMPARE_VALUE $capture_value", tcl)
        self.assertIn("log \"CAPTURE continuous\"", tcl)

    def test_missing_capture_block_defaults_to_continuous(self):
        tcl = render()
        self.assertIn("log \"CAPTURE continuous\"", tcl)
        self.assertIn("configure_capture $ila continuous", tcl)

    def test_capture_and_trigger_are_independent(self):
        tcl = render(
            trigger={"mode": "value", "probe": "rx0_frame_start", "value": "eq1'bR"},
            capture={"mode": "conditional", "probe": "rx1_decode_clk", "value": "eq1'bR"},
        )
        self.assertIn("CONTROL.TRIGGER_CONDITION AND", tcl)
        self.assertIn("TRIGGER_COMPARE_VALUE $trigger_value $trig", tcl)
        self.assertIn("configure_capture $ila conditional $capture_probe $capture_value AND", tcl)
        self.assertIn("capture_set_verified CAPTURE_COMPARE_VALUE $value $candidate", tcl)
        # Trigger block is stamped before the capture block, so a reset cannot
        # wipe the capture qualification that follows it.
        self.assertLess(tcl.index("TRIGGER_COMPARE_VALUE $trigger_value $trig"),
                        tcl.index("configure_capture $ila conditional"))

    def test_conditional_capture_requires_probe(self):
        with self.assertRaises(ValueError):
            render(capture={"mode": "conditional"})

    def test_unknown_capture_mode_rejected(self):
        with self.assertRaises(ValueError):
            render(capture={"mode": "sometimes"})

    def test_bad_capture_condition_rejected(self):
        with self.assertRaises(ValueError):
            render(capture={"mode": "conditional", "probe": "rx1_decode_clk",
                            "value": "eq1'bR", "condition": "XOR"})


class TestCaptureProfileValidation(unittest.TestCase):
    def base(self):
        return {
            "schema_version": 2,
            "name": "t",
            "ltx": "E:/fixture.ltx",
            "ila_name": "hw_ila_2",
            "points": 16384,
            "ila_sample_rate_hz": 19.2e6,
            "decimation": 1,
            "probes": {"i": {"column": "iq_data_i[15:0]", "bits": 16},
                       "q": {"column": "iq_data_q[15:0]", "bits": 16}},
            "trigger": {"mode": "immediate"},
        }

    def test_absent_capture_is_valid(self):
        self.assertEqual(profile_mod.validate_profile(self.base()), [])

    def test_conditional_capture_needs_probe(self):
        p = self.base()
        p["capture"] = {"mode": "conditional"}
        self.assertTrue(any("capture.probe" in e for e in profile_mod.validate_profile(p)))

    def test_bad_mode_and_condition(self):
        p = self.base()
        p["capture"] = {"mode": "burst"}
        self.assertTrue(any("capture.mode" in e for e in profile_mod.validate_profile(p)))
        p["capture"] = {"mode": "conditional", "probe": "rx1_decode_clk", "condition": "XOR"}
        self.assertTrue(any("capture.condition" in e for e in profile_mod.validate_profile(p)))

    def test_normalize_keeps_capture(self):
        p = self.base()
        p["capture"] = {"mode": "conditional", "probe": "rx1_decode_clk", "value": "eq1'bR"}
        out = profile_mod.normalize_profile(p)
        self.assertEqual(out["capture"], p["capture"])


class TestCaptureFormMapping(unittest.TestCase):
    def test_form_maps_capture_fields(self):
        from ila_scope.app import apply_profile_form

        base = TestCaptureProfileValidation().base()
        form = {"capture_mode": ["conditional"], "capture_probe": ["rx1_decode_clk"],
                "capture_value": ["eq1'bR"]}
        new, errors = apply_profile_form(base, form)
        self.assertEqual(errors, [])
        self.assertEqual(new["capture"], {"mode": "conditional",
                                          "probe": "rx1_decode_clk",
                                          "value": "eq1'bR"})

    def test_form_can_switch_back_to_continuous(self):
        from ila_scope.app import apply_profile_form

        base = TestCaptureProfileValidation().base()
        base["capture"] = {"mode": "conditional", "probe": "rx1_decode_clk", "value": "eq1'bR"}
        new, errors = apply_profile_form(base, {"capture_mode": ["continuous"]})
        self.assertEqual(errors, [])
        self.assertEqual(new["capture"]["mode"], "continuous")


if __name__ == "__main__":
    unittest.main()
