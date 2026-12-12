#!/usr/bin/env python3
"""Offline tests for the pure B/C measurement backend (ila_scope.measurements)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ila_scope import measurements


class WindowEnbwTests(unittest.TestCase):
    def test_rectangular_enbw_is_fs_over_n(self):
        self.assertAlmostEqual(measurements.window_enbw_hz(1e6, np.ones(8)), 125000.0, places=9)

    def test_symmetric_hann_matches_closed_form(self):
        # np.hanning(N): sum(w)=(N-1)/2, sum(w^2)=3(N-1)/8  ->  ENBW = 1.5*Fs/(N-1)
        for n in (16, 1024, 4096):
            with self.subTest(n=n):
                got = measurements.window_enbw_hz(2.5e6, np.hanning(n))
                self.assertAlmostEqual(got / (1.5 * 2.5e6 / (n - 1)), 1.0, places=12)

    def test_enbw_uses_actual_window_not_fixed_hann_factor(self):
        w = np.blackman(256)
        expected = 1e6 * float(np.sum(w ** 2)) / float(np.sum(w)) ** 2
        self.assertAlmostEqual(measurements.window_enbw_hz(1e6, w) / expected, 1.0, places=12)
        self.assertNotAlmostEqual(measurements.window_enbw_hz(1e6, w) * 256 / 1e6, 1.5, places=2)

    def test_enbw_does_not_mutate_window(self):
        w = np.hanning(32)
        before = w.copy()
        measurements.window_enbw_hz(1e6, w)
        np.testing.assert_array_equal(w, before)

    def test_enbw_rejects_invalid_fs(self):
        for fs in (0, -1.0, float("nan"), float("inf"), True, "1e6", None):
            with self.subTest(fs=fs), self.assertRaises(ValueError):
                measurements.window_enbw_hz(fs, np.ones(8))

    def test_enbw_rejects_invalid_window(self):
        bad = {
            "2d": np.ones((4, 4)),
            "scalar": np.float64(1.0),
            "length1": np.ones(1),
            "empty": np.ones(0),
            "nan": np.array([1.0, np.nan, 1.0]),
            "inf": np.array([1.0, np.inf, 1.0]),
            "zero_sum": np.array([1.0, -1.0, 2.0, -2.0]),
            "complex": np.ones(4, dtype=complex),
            "bool": np.ones(4, dtype=bool),
            "text": ["a", "b"],
        }
        for name, window in bad.items():
            with self.subTest(name=name), self.assertRaises(ValueError):
                measurements.window_enbw_hz(1e6, window)


def grid(n=8, fs=8.0):
    """fftshift-ordered frequency grid (-fs/2 .. fs/2-df) and a distinct level per bin."""
    freq = np.fft.fftshift(np.fft.fftfreq(n, d=1.0 / fs))
    level = -10.0 - 3.0 * np.arange(n)
    return freq, level


class NormalMarkerTests(unittest.TestCase):
    def test_positive_frequency_selects_nearest_bin(self):
        freq, level = grid()
        m = measurements.normal_marker(freq, level, 1.2)
        self.assertEqual(m["requested_frequency_hz"], 1.2)
        self.assertEqual(m["actual_frequency_hz"], 1.0)
        self.assertEqual(m["bin_index"], 5)
        self.assertEqual(m["level_dbfs"], level[5])
        self.assertIsNone(m["level_dbc"])
        self.assertEqual(m["resolution_hz"], 1.0)
        self.assertAlmostEqual(m["frequency_error_hz"], -0.2, places=12)

    def test_exact_keys(self):
        freq, level = grid()
        self.assertEqual(set(measurements.normal_marker(freq, level, 0.0)), {
            "requested_frequency_hz", "actual_frequency_hz", "bin_index", "level_dbfs",
            "level_dbc", "resolution_hz", "frequency_error_hz"})

    def test_negative_frequency_and_absolute_index(self):
        freq, level = grid()
        m = measurements.normal_marker(freq, level, -2.4)
        self.assertEqual((m["actual_frequency_hz"], m["bin_index"]), (-2.0, 2))
        self.assertEqual(m["level_dbfs"], level[2])
        self.assertAlmostEqual(m["frequency_error_hz"], 0.4, places=12)

    def test_dc_bin_index_is_absolute_not_centre_offset(self):
        freq, level = grid()
        m = measurements.normal_marker(freq, level, 0.1)
        self.assertEqual((m["actual_frequency_hz"], m["bin_index"]), (0.0, 4))
        odd_freq, odd_level = grid(n=9, fs=9.0)
        m = measurements.normal_marker(odd_freq, odd_level, 0.0)
        self.assertEqual((m["actual_frequency_hz"], m["bin_index"]), (0.0, 4))

    def test_edges_are_inclusive(self):
        freq, level = grid()
        first = measurements.normal_marker(freq, level, -4.0)
        last = measurements.normal_marker(freq, level, 3.0)
        self.assertEqual((first["bin_index"], first["actual_frequency_hz"]), (0, -4.0))
        self.assertEqual((last["bin_index"], last["actual_frequency_hz"]), (7, 3.0))
        self.assertEqual(measurements.normal_marker(freq, level, -3.6)["bin_index"], 0)
        self.assertEqual(measurements.normal_marker(freq, level, 2.6)["bin_index"], 7)

    def test_outside_bin_range_is_rejected_not_clamped(self):
        freq, level = grid()
        for req in (-4.1, 3.1, -100.0, 100.0):
            with self.subTest(req=req), self.assertRaises(ValueError):
                measurements.normal_marker(freq, level, req)

    def test_exact_tie_selects_lower_frequency(self):
        freq, level = grid()
        for req, idx in ((1.5, 5), (-1.5, 2), (-0.5, 3), (0.5, 4), (-3.5, 0), (2.5, 6)):
            with self.subTest(req=req):
                self.assertEqual(measurements.normal_marker(freq, level, req)["bin_index"], idx)

    def test_explicit_reference_gives_dbc_without_touching_spectrum(self):
        freq, level = grid()
        before = level.copy()
        m = measurements.normal_marker(freq, level, 1.0, reference_dbfs=-4.5)
        self.assertEqual(m["level_dbfs"], level[5])
        self.assertAlmostEqual(m["level_dbc"], level[5] + 4.5, places=12)
        np.testing.assert_array_equal(level, before)
        self.assertIsNone(measurements.normal_marker(freq, level, 1.0)["level_dbc"])
        self.assertEqual(measurements.normal_marker(freq, level, 1.0, reference_dbfs=0)["level_dbc"], level[5])

    def test_inputs_not_mutated(self):
        freq, level = grid()
        f0, l0 = freq.copy(), level.copy()
        measurements.normal_marker(freq, level, 0.3, reference_dbfs=-1.0)
        np.testing.assert_array_equal(freq, f0)
        np.testing.assert_array_equal(level, l0)

    def test_invalid_arrays_rejected(self):
        freq, level = grid()
        nan_level = level.copy(); nan_level[3] = np.nan
        inf_level = level.copy(); inf_level[3] = -np.inf
        nan_freq = freq.copy(); nan_freq[3] = np.nan
        nonuniform = freq.copy(); nonuniform[5] += 0.3
        decreasing = freq[::-1].copy()
        duplicate = freq.copy(); duplicate[4] = duplicate[3]
        cases = {
            "length_mismatch": (freq, level[:-1]),
            "short": (freq[:1], level[:1]),
            "2d": (freq.reshape(2, 4), level.reshape(2, 4)),
            "nan_level": (freq, nan_level),
            "inf_level": (freq, inf_level),
            "nan_freq": (nan_freq, level),
            "nonuniform": (nonuniform, level),
            "decreasing": (decreasing, level),
            "duplicate": (duplicate, level),
            "complex": (freq.astype(complex), level),
        }
        for name, (f, s) in cases.items():
            with self.subTest(name=name), self.assertRaises(ValueError):
                measurements.normal_marker(f, s, 0.0)

    def test_invalid_scalars_rejected(self):
        freq, level = grid()
        for req in (True, np.nan, np.inf, "1", None):
            with self.subTest(req=req), self.assertRaises(ValueError):
                measurements.normal_marker(freq, level, req)
        for ref in (True, np.nan, -np.inf, "0", [0.0]):
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                measurements.normal_marker(freq, level, 1.0, reference_dbfs=ref)


class DeltaMarkerTests(unittest.TestCase):
    def test_delta_is_current_minus_reference(self):
        freq, level = grid()
        ref = measurements.normal_marker(freq, level, -2.0)
        cur = measurements.normal_marker(freq, level, 1.0)
        d = measurements.delta_marker(ref, cur)
        self.assertEqual(d["delta_frequency_hz"], 3.0)
        self.assertEqual(d["delta_level_db"], level[5] - level[2])
        self.assertEqual(set(d), {"delta_frequency_hz", "delta_level_db"})
        back = measurements.delta_marker(cur, ref)
        self.assertEqual(back["delta_frequency_hz"], -3.0)
        self.assertEqual(back["delta_level_db"], level[2] - level[5])

    def test_inputs_not_mutated_and_dbc_ignored(self):
        freq, level = grid()
        ref = measurements.normal_marker(freq, level, -2.0, reference_dbfs=-5.0)
        cur = measurements.normal_marker(freq, level, 1.0, reference_dbfs=-100.0)
        ref_copy, cur_copy = dict(ref), dict(cur)
        d = measurements.delta_marker(ref, cur)
        self.assertEqual(ref, ref_copy)
        self.assertEqual(cur, cur_copy)
        self.assertEqual(d["delta_level_db"], level[5] - level[2])  # not the dBc difference
        ref["level_dbc"] = None
        self.assertEqual(measurements.delta_marker(ref, cur)["delta_level_db"], d["delta_level_db"])

    def test_invalid_markers_rejected(self):
        good = {"actual_frequency_hz": 1.0, "level_dbfs": -20.0}
        bad = [
            None, 3, [], {}, {"actual_frequency_hz": 1.0},
            {"actual_frequency_hz": float("nan"), "level_dbfs": -1.0},
            {"actual_frequency_hz": 1.0, "level_dbfs": float("inf")},
            {"actual_frequency_hz": True, "level_dbfs": -1.0},
            {"actual_frequency_hz": 1.0, "level_dbfs": "x"},
        ]
        for b in bad:
            with self.subTest(bad=b):
                with self.assertRaises(ValueError):
                    measurements.delta_marker(b, good)
                with self.assertRaises(ValueError):
                    measurements.delta_marker(good, b)


class NoiseMarkerTests(unittest.TestCase):
    def test_flat_spectrum_half_open_band(self):
        freq, _ = grid()
        flat = np.full(8, -60.0)
        m = measurements.noise_marker(freq, flat, f_start_hz=-2.0, f_stop_hz=2.0, enbw_hz=1.5)
        density = -60.0 - 10.0 * np.log10(1.5)
        self.assertEqual(m["bin_count"], 4)  # -2,-1,0,1 ; the stop bin (2) is excluded
        self.assertEqual((m["actual_first_frequency_hz"], m["actual_last_frequency_hz"]), (-2.0, 1.0))
        self.assertAlmostEqual(m["density_dbfs_hz"], density, places=12)
        self.assertAlmostEqual(m["band_power_dbfs"], density + 10.0 * np.log10(4.0), places=12)

    def test_exact_keys_and_requested_bounds(self):
        freq, _ = grid()
        m = measurements.noise_marker(freq, np.full(8, -60.0), f_start_hz=-2.5, f_stop_hz=2.5, enbw_hz=1.5)
        self.assertEqual(set(m), {
            "requested_start_hz", "requested_stop_hz", "actual_first_frequency_hz",
            "actual_last_frequency_hz", "bin_count", "resolution_hz", "integrated_bandwidth_hz",
            "enbw_hz", "density_dbfs_hz", "density_dbc_hz", "band_power_dbfs"})
        self.assertEqual((m["requested_start_hz"], m["requested_stop_hz"]), (-2.5, 2.5))
        self.assertEqual((m["actual_first_frequency_hz"], m["actual_last_frequency_hz"]), (-2.0, 2.0))
        self.assertEqual((m["bin_count"], m["resolution_hz"], m["integrated_bandwidth_hz"]), (5, 1.0, 5.0))
        self.assertEqual(m["enbw_hz"], 1.5)
        self.assertIsNone(m["density_dbc_hz"])

    def test_edge_bounds_tolerate_float_rounding_but_not_a_real_overshoot(self):
        freq, _ = grid()
        flat = np.full(8, -60.0)
        # 1e-12 bin of rounding noise on the domain edges / on bin-centre bounds
        full = measurements.noise_marker(freq, flat, f_start_hz=-4.0 - 1e-12, f_stop_hz=4.0 + 1e-12, enbw_hz=1.0)
        self.assertEqual(full["bin_count"], 8)
        cut = measurements.noise_marker(freq, flat, f_start_hz=-2.0 + 1e-12, f_stop_hz=2.0 + 1e-12, enbw_hz=1.0)
        self.assertEqual((cut["actual_first_frequency_hz"], cut["actual_last_frequency_hz"]), (-2.0, 1.0))
        for start, stop in ((-4.01, 0.0), (0.0, 4.01)):
            with self.subTest(start=start, stop=stop), self.assertRaises(ValueError):
                measurements.noise_marker(freq, flat, f_start_hz=start, f_stop_hz=stop, enbw_hz=1.0)

    def test_band_is_half_open_on_bin_centres(self):
        freq, _ = grid()
        flat = np.full(8, -60.0)
        cases = {  # (start, stop) -> (first, last, count)
            (-4.0, 3.0): (-4.0, 2.0, 7),     # start bin included, stop bin excluded
            (-4.0, 4.0): (-4.0, 3.0, 8),     # stop = last centre + df keeps the last bin
            (0.0, 1.0): (0.0, 0.0, 1),       # one bin
            (0.2, 2.0): (1.0, 1.0, 1),       # start between bins -> first centre above it
            (-0.7, 0.7): (0.0, 0.0, 1),
        }
        for (start, stop), (first, last, count) in cases.items():
            with self.subTest(start=start, stop=stop):
                m = measurements.noise_marker(freq, flat, f_start_hz=start, f_stop_hz=stop, enbw_hz=1.0)
                self.assertEqual((m["actual_first_frequency_hz"], m["actual_last_frequency_hz"], m["bin_count"]),
                                 (first, last, count))

    def test_linear_power_mean_not_db_average(self):
        freq, _ = grid()
        level = np.array([0.0, -100.0] * 4)
        m = measurements.noise_marker(freq, level, f_start_hz=-4.0, f_stop_hz=4.0, enbw_hz=1.0)
        self.assertAlmostEqual(m["density_dbfs_hz"], 10.0 * np.log10((1.0 + 1e-10) / 2.0), places=12)
        self.assertGreater(m["density_dbfs_hz"], np.mean(level) + 40.0)  # dB average would be -50

    def test_no_hidden_tone_or_spur_exclusion(self):
        freq, _ = grid()
        level = np.full(8, -80.0)
        quiet = measurements.noise_marker(freq, level, f_start_hz=-4.0, f_stop_hz=4.0, enbw_hz=1.0)
        level[6] = -10.0
        tone = measurements.noise_marker(freq, level, f_start_hz=-4.0, f_stop_hz=4.0, enbw_hz=1.0)
        self.assertAlmostEqual(tone["density_dbfs_hz"], 10.0 * np.log10((7e-8 + 1e-1) / 8.0), places=12)
        self.assertGreater(tone["density_dbfs_hz"], quiet["density_dbfs_hz"] + 50.0)

    def test_extreme_levels_use_stable_log_sum(self):
        freq, _ = grid()
        kw = dict(f_start_hz=-4.0, f_stop_hz=4.0, enbw_hz=2.0)
        low = measurements.noise_marker(freq, np.full(8, -5000.0), **kw)  # 10**-500 underflows
        high = measurements.noise_marker(freq, np.full(8, 5000.0), **kw)  # 10**500 overflows
        self.assertAlmostEqual(low["density_dbfs_hz"], -5000.0 - 10.0 * np.log10(2.0), places=9)
        self.assertAlmostEqual(high["density_dbfs_hz"], 5000.0 - 10.0 * np.log10(2.0), places=9)
        mixed = measurements.noise_marker(freq, np.array([0.0] + [-5000.0] * 7), **kw)
        self.assertAlmostEqual(mixed["density_dbfs_hz"], 10.0 * np.log10(1.0 / 8.0) - 10.0 * np.log10(2.0), places=9)
        for m in (low, high, mixed):
            self.assertTrue(all(np.isfinite(m[k]) for k in ("density_dbfs_hz", "band_power_dbfs")))

    def test_band_power_adds_integrated_bandwidth(self):
        freq, level = grid(n=16, fs=32.0)  # df = 2 Hz
        m = measurements.noise_marker(freq, level, f_start_hz=-8.0, f_stop_hz=8.0, enbw_hz=3.0)
        self.assertEqual((m["bin_count"], m["resolution_hz"], m["integrated_bandwidth_hz"]), (8, 2.0, 16.0))
        self.assertAlmostEqual(m["band_power_dbfs"] - m["density_dbfs_hz"], 10.0 * np.log10(16.0), places=12)

    def test_explicit_reference_gives_dbc_density(self):
        freq, level = grid()
        base = measurements.noise_marker(freq, level, f_start_hz=-4.0, f_stop_hz=4.0, enbw_hz=1.5)
        ref = measurements.noise_marker(freq, level, f_start_hz=-4.0, f_stop_hz=4.0, enbw_hz=1.5,
                                        reference_dbfs=-12.5)
        self.assertIsNone(base["density_dbc_hz"])
        self.assertAlmostEqual(ref["density_dbc_hz"], base["density_dbfs_hz"] + 12.5, places=12)
        self.assertEqual(ref["density_dbfs_hz"], base["density_dbfs_hz"])
        self.assertEqual(ref["band_power_dbfs"], base["band_power_dbfs"])

    def test_inputs_not_mutated(self):
        freq, level = grid()
        f0, l0 = freq.copy(), level.copy()
        measurements.noise_marker(freq, level, f_start_hz=-3.0, f_stop_hz=3.0, enbw_hz=1.5, reference_dbfs=-1.0)
        np.testing.assert_array_equal(freq, f0)
        np.testing.assert_array_equal(level, l0)

    def test_invalid_band_and_settings_rejected(self):
        freq, level = grid()
        base = dict(f_start_hz=-2.0, f_stop_hz=2.0, enbw_hz=1.5)
        overrides = {
            "start_equals_stop": dict(f_start_hz=1.0, f_stop_hz=1.0),
            "start_after_stop": dict(f_start_hz=2.0, f_stop_hz=-2.0),
            "start_below_domain": dict(f_start_hz=-4.5),
            "stop_above_domain": dict(f_stop_hz=4.5),
            "no_bin_inside": dict(f_start_hz=0.2, f_stop_hz=0.8),
            "nan_start": dict(f_start_hz=np.nan),
            "inf_stop": dict(f_stop_hz=np.inf),
            "bool_start": dict(f_start_hz=True),
            "str_stop": dict(f_stop_hz="2"),
            "enbw_zero": dict(enbw_hz=0.0),
            "enbw_negative": dict(enbw_hz=-1.0),
            "enbw_nan": dict(enbw_hz=np.nan),
            "enbw_inf": dict(enbw_hz=np.inf),
            "enbw_bool": dict(enbw_hz=True),
            "ref_nan": dict(reference_dbfs=np.nan),
            "ref_bool": dict(reference_dbfs=True),
            "ref_str": dict(reference_dbfs="0"),
        }
        for name, change in overrides.items():
            with self.subTest(name=name), self.assertRaises(ValueError):
                measurements.noise_marker(freq, level, **{**base, **change})
        bad = level.copy(); bad[1] = np.nan
        with self.assertRaises(ValueError):
            measurements.noise_marker(freq, bad, **base)
        with self.assertRaises(ValueError):
            measurements.noise_marker(freq, level[:-1], **base)
        nonuniform = freq.copy(); nonuniform[2] += 0.2
        with self.assertRaises(ValueError):
            measurements.noise_marker(nonuniform, level, **base)

    def test_formula_constants_are_plain_display_text(self):
        for text in (measurements.NOISE_DENSITY_FORMULA, measurements.NOISE_BAND_POWER_FORMULA,
                     measurements.NOISE_DENSITY_DBC_FORMULA, measurements.NOISE_SCOPE_NOTE):
            self.assertIsInstance(text, str)
        self.assertIn("ENBW", measurements.NOISE_DENSITY_FORMULA)
        self.assertIn("10^(L_k/10)", measurements.NOISE_DENSITY_FORMULA)
        self.assertIn("bin_count*df", measurements.NOISE_BAND_POWER_FORMULA)
        self.assertIn("two-sided", measurements.NOISE_SCOPE_NOTE)
        self.assertIn("not dBm/Hz", measurements.NOISE_SCOPE_NOTE)


def contract_dbfs(x, w, fs_adc):
    """Analyzer contract: 20*log10(|FFT(x*w)| / (FS_ADC*sum(w))), fftshift order."""
    return 20.0 * np.log10(np.abs(np.fft.fftshift(np.fft.fft(x * w))) / (fs_adc * np.sum(w)))


def shifted_freq(n, fs):
    return np.fft.fftshift(np.fft.fftfreq(n, d=1.0 / fs))


def white_complex(rng, n, power):
    """Complex Gaussian white noise with E|x|^2 = power."""
    scale = np.sqrt(power / 2.0)
    return scale * (rng.standard_normal(n) + 1j * rng.standard_normal(n))


class NumericalOracleTests(unittest.TestCase):
    FS = 3.7e6      # arbitrary clock: nothing may depend on a 'default' sample rate
    FS_ADC = 2.0

    def structured_signal(self, n, seed):
        rng = np.random.default_rng(seed)
        k = np.arange(n)
        return (0.3 * np.exp(2j * np.pi * 37 * k / n) + 0.02 + white_complex(rng, n, 1e-4)
                + 0.05 * np.exp(-2j * np.pi * 101.3 * k / n))

    def test_matches_scipy_two_sided_periodogram(self):
        from scipy import signal  # test-runtime oracle only; the app module never imports SciPy
        n = 1024
        x = self.structured_signal(n, seed=11)
        for name, w in (("hann", np.hanning(n)), ("rect", np.ones(n))):
            with self.subTest(window=name):
                f, p = signal.periodogram(x, fs=self.FS, window=w, detrend=False,
                                          return_onesided=False, scaling="density")
                f, p = np.fft.fftshift(f), np.fft.fftshift(p)
                freq = shifted_freq(n, self.FS)
                np.testing.assert_allclose(freq, f, rtol=0, atol=1e-6)
                level = contract_dbfs(x, w, self.FS_ADC)
                enbw = measurements.window_enbw_hz(self.FS, w)
                for lo, hi in ((-0.3 * self.FS, 0.1 * self.FS), (-self.FS / 2, self.FS / 2), (0.05 * self.FS, 0.4 * self.FS)):
                    sel = (f >= lo) & (f < hi)
                    m = measurements.noise_marker(freq, level, f_start_hz=lo, f_stop_hz=hi, enbw_hz=enbw)
                    self.assertEqual(m["bin_count"], int(np.count_nonzero(sel)))
                    mean_psd = np.mean(p[sel]) / self.FS_ADC ** 2            # W/Hz, full-scale normalised
                    self.assertAlmostEqual(m["density_dbfs_hz"], 10 * np.log10(mean_psd), places=9)
                    band_power = np.sum(p[sel]) * (self.FS / n) / self.FS_ADC ** 2
                    self.assertAlmostEqual(m["band_power_dbfs"], 10 * np.log10(band_power), places=9)

    def test_full_band_power_is_parseval_windowed_mean_power(self):
        n = 2048
        x = self.structured_signal(n, seed=5)
        for name, w in (("hann", np.hanning(n)), ("rect", np.ones(n))):
            with self.subTest(window=name):
                freq = shifted_freq(n, self.FS)
                level = contract_dbfs(x, w, self.FS_ADC)
                m = measurements.noise_marker(freq, level, f_start_hz=freq[0], f_stop_hz=freq[-1] + self.FS / n,
                                              enbw_hz=measurements.window_enbw_hz(self.FS, w))
                self.assertEqual(m["bin_count"], n)
                self.assertAlmostEqual(m["integrated_bandwidth_hz"] / self.FS, 1.0, places=12)
                time_domain = np.sum(np.abs(x * w) ** 2) / np.sum(w * w) / self.FS_ADC ** 2
                self.assertAlmostEqual(m["band_power_dbfs"], 10 * np.log10(time_domain), places=9)

    def test_full_band_white_noise_density_is_sigma2_over_fs(self):
        sigma2 = 0.04
        expected = 10 * np.log10(sigma2 / (self.FS_ADC ** 2 * self.FS))
        n = 65536
        for name, w in (("hann", np.hanning(n)), ("rect", np.ones(n))):
            with self.subTest(window=name):
                x = white_complex(np.random.default_rng(2024), n, sigma2)
                freq = shifted_freq(n, self.FS)
                m = measurements.noise_marker(freq, contract_dbfs(x, w, self.FS_ADC), f_start_hz=freq[0],
                                              f_stop_hz=freq[-1] + self.FS / n,
                                              enbw_hz=measurements.window_enbw_hz(self.FS, w))
                # Full-band mean of |X_k|^2 is sum|x w|^2: relative std = sqrt(sum w^4)/sum w^2
                rel_std = np.sqrt(np.sum(w ** 4)) / np.sum(w ** 2)
                tol_db = 5.0 * (10 / np.log(10)) * rel_std
                self.assertLess(tol_db, 0.15)
                self.assertLess(abs(m["density_dbfs_hz"] - expected), tol_db)
                self.assertLess(abs(m["band_power_dbfs"] - (expected + 10 * np.log10(self.FS))), tol_db)

    def test_sub_band_density_is_consistent_across_n_and_window(self):
        sigma2 = 0.02
        expected = sigma2 / (self.FS_ADC ** 2 * self.FS)  # linear dBFS-power per Hz
        for n in (512, 2048):
            for name, wfun in (("hann", np.hanning), ("rect", np.ones)):
                with self.subTest(n=n, window=name):
                    w = wfun(n)
                    rng = np.random.default_rng(1000 + n)
                    freq = shifted_freq(n, self.FS)
                    enbw = measurements.window_enbw_hz(self.FS, w)
                    frames = 120
                    lin = np.empty(frames)
                    for i in range(frames):
                        level = contract_dbfs(white_complex(rng, n, sigma2), w, self.FS_ADC)
                        m = measurements.noise_marker(freq, level, f_start_hz=-self.FS / 8, f_stop_hz=self.FS / 4,
                                                      enbw_hz=enbw)
                        lin[i] = 10 ** (m["density_dbfs_hz"] / 10)
                    sem = np.std(lin, ddof=1) / np.sqrt(frames)
                    self.assertLess(sem / expected, 0.02)  # averaging is adequate: tolerance <= ~0.09 dB
                    self.assertLess(abs(np.mean(lin) - expected), 5 * sem)

    def test_bin_centred_tone_reads_amplitude_over_full_scale(self):
        n = 1024
        amp = 0.5
        x = amp * np.exp(2j * np.pi * 100 * np.arange(n) / n)
        freq = shifted_freq(n, self.FS)
        for w in (np.hanning(n), np.ones(n)):
            level = contract_dbfs(x, w, self.FS_ADC)
            m = measurements.normal_marker(freq, level, 100 * self.FS / n)
            self.assertEqual(m["bin_index"], n // 2 + 100)
            self.assertAlmostEqual(m["level_dbfs"], 20 * np.log10(amp / self.FS_ADC), places=9)
            self.assertAlmostEqual(
                measurements.normal_marker(freq, level, 100 * self.FS / n, reference_dbfs=m["level_dbfs"])["level_dbc"],
                0.0, places=12)


class ModuleBoundaryTests(unittest.TestCase):
    def test_module_has_no_scipy_or_dynamic_evaluation(self):
        import ast
        tree = ast.parse(Path(measurements.__file__).read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add((node.module or "").split(".")[0])
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                self.assertNotIn(node.func.id, {"eval", "exec", "compile", "__import__"})
        self.assertEqual(imported - {"__future__"}, {"math", "numpy"})


if __name__ == "__main__":
    unittest.main()
