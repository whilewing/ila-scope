"""Analysis rate must follow the *measured* data hold, not a fixed guess.

Field regression (2026-10-21). Observed page showed, for a 16384-row continuous
capture on `rx1`:

    Spur 1  -2.974 MHz  -22.7 dBFS
    Spur 2  +3.442 MHz  -24.1 dBFS
    Spur 3  -6.158 MHz  -28.1 dBFS
    Image   -0.234 MHz -103.5 dBFS

Those "spurs" are the zero-order-hold images of a 3.2 MSPS stream displayed on a
19.2 MSPS axis: 3.2-f, 3.2+f, 2*3.2-f. The capture itself is fine — the rx1 data
only updates every 120 ILA rows at 384 MHz (D=120), so D=20 keeps six samples per
data point. With D=auto the same data has no spur above -68 dBFS.

Rule: D="auto" -> D = modal hold of identical (I,Q) rows, Fs = raw_rate / D.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from ila_scope.app import profile_analyze_kwargs
from ila_scope.profile import analysis_params, is_auto_decimation
from spectrum_core import analyze_csv, estimate_hold_rows


def base(**capture):
    p = {
        "schema_version": 2, "name": "t", "ltx": "E:/x.ltx", "ila_name": "hw_ila_2",
        "points": 16384, "ila_sample_rate_hz": 384e6, "decimation": "auto",
        "probes": {"i": {"column": "iq_data_i[15:0]", "bits": 16},
                   "q": {"column": "iq_data_q[15:0]", "bits": 16}},
        "trigger": {"mode": "immediate"},
    }
    if capture:
        p["capture"] = capture
    return p


def write_held_csv(path: Path, hold: int = 120, fs_data: float = 3.2e6,
                   n_rows: int = 16384, f_tone: float = 0.234e6) -> None:
    """One 3.2 MSPS tone, zero-order held `hold` times at the ILA clock."""
    n_data = n_rows // hold
    t = np.arange(n_data) / fs_data
    amp = 16000.0
    i = np.round(amp * np.cos(2 * np.pi * f_tone * t)).astype(int)
    q = np.round(amp * np.sin(2 * np.pi * f_tone * t)).astype(int)
    i = np.repeat(i, hold)[:n_rows]
    q = np.repeat(q, hold)[:n_rows]
    with path.open("w", encoding="utf-8") as fh:
        fh.write("Sample in Buffer,Sample in Window,iq_data_i[15:0],iq_data_q[15:0]\n")
        for k, (a, b) in enumerate(zip(i, q)):
            fh.write(f"{k},{k},{int(a) & 0xFFFF:04x},{int(b) & 0xFFFF:04x}\n")


class TestHoldMeasurement(unittest.TestCase):
    def test_modal_hold_of_held_stream(self):
        i = np.repeat(np.arange(40, dtype=float), 120)
        q = np.zeros_like(i)
        hold, ambiguous = estimate_hold_rows(i, q)
        self.assertEqual(hold, 120.0)
        self.assertFalse(ambiguous)

    def test_alternating_runs_are_ambiguous(self):
        # rx0-style 20/100 alternation: no single D is trustworthy.
        runs = ([20] * 6) + ([100] * 6)
        i = np.repeat(np.arange(len(runs), dtype=float), runs)
        hold, ambiguous = estimate_hold_rows(i, np.zeros_like(i))
        self.assertTrue(ambiguous)

    def test_auto_decimation_and_fs_from_hold(self):
        with tempfile.TemporaryDirectory() as td:
            csv_path = Path(td) / "held.csv"
            write_held_csv(csv_path)
            res = analyze_csv(csv_path, fs_hz=384e6, decimation="auto",
                              raw_rate_hz=384e6, num_spurs=3,
                              i_col="iq_data_i[15:0]",
                              q_col="iq_data_q[15:0]")
        self.assertEqual(res.decimation, 120)
        self.assertEqual(res.hold_rows, 120.0)
        self.assertAlmostEqual(res.fs_hz, 3.2e6)
        self.assertEqual(res.sample_count, 16384 // 120)
        self.assertAlmostEqual(res.main_freq_hz, 0.234e6, delta=res.df_hz)

    def test_fixed_wrong_d_creates_zoh_spurs(self):
        """D=20 on a 120-hold stream paints images at 3.2 MHz +/- f."""
        with tempfile.TemporaryDirectory() as td:
            csv_path = Path(td) / "held.csv"
            write_held_csv(csv_path)
            bad = analyze_csv(csv_path, fs_hz=19.2e6, decimation=20, num_spurs=3,
                              i_col="iq_data_i[15:0]",
                              q_col="iq_data_q[15:0]")
            good = analyze_csv(csv_path, fs_hz=384e6, decimation="auto",
                               raw_rate_hz=384e6, num_spurs=3,
                               i_col="iq_data_i[15:0]",
                               q_col="iq_data_q[15:0]")
        spur_freqs = [abs(m.freq_hz) / 1e6 for m in bad.markers if m.name.startswith("Spur")]
        self.assertTrue(any(2.8 < f < 3.1 for f in spur_freqs), spur_freqs)
        self.assertGreater(bad.markers[3].power_dbc, -40.0)
        worst_good = max((m.power_dbc for m in good.markers if m.name.startswith("Spur")),
                         default=-999.0)
        self.assertLess(worst_good, -60.0)


class TestAnalysisParams(unittest.TestCase):
    def test_auto_is_the_default_and_defers_fs(self):
        fs, dec, notes = analysis_params(base())
        self.assertIsNone(fs)
        self.assertEqual(dec, "auto")
        self.assertTrue(any("auto" in n for n in notes))
        self.assertTrue(is_auto_decimation("AUTO"))

    def test_manual_decimation_still_supported(self):
        p = base()
        p["decimation"] = 20
        fs, dec, _ = analysis_params(p)
        self.assertEqual(dec, 20)
        self.assertAlmostEqual(fs, 19.2e6)
        self.assertEqual(profile_analyze_kwargs(p)["decimation"], 20)

    def test_capture_mode_does_not_override_measured_hold(self):
        # Both modes now follow the measured hold; conditional just records longer.
        cond = analysis_params(base(mode="conditional", probe="rx1_decode_clk", value="eq1'bR"))
        cont = analysis_params(base(mode="continuous"))
        self.assertEqual(cond[1], "auto")
        self.assertEqual(cont[1], "auto")


if __name__ == "__main__":
    unittest.main()
