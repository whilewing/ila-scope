#!/usr/bin/env python3
"""Offline tests: full-frame I/Q waveform and display-only viewport/Y limits."""
from __future__ import annotations

import sys
import unittest
import warnings
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ila_scope import plotting, transient

FS_HZ = 16e6


def make_result(i_data, q_data, fs_hz=FS_HZ, markers=()):
    n_bins = 64
    freq_hz = np.linspace(-fs_hz / 2, fs_hz / 2, n_bins, endpoint=False)
    spectrum = np.full(n_bins, -120.0)
    spectrum[40] = -10.0
    return SimpleNamespace(
        freq_hz=freq_hz, spectrum_dbfs=spectrum, fs_hz=fs_hz,
        i_data=np.asarray(i_data), q_data=np.asarray(q_data),
        sample_count=int(np.asarray(i_data).size), df_hz=fs_hz / n_bins,
        main_freq_hz=float(freq_hz[40]), markers=list(markers))


class RenderedTestCase(unittest.TestCase):
    def render(self, result, **kwargs):
        figs = []
        with mock.patch.object(plotting.plt, "close", figs.append):
            png = plotting.make_plot(result, **kwargs)
        self.addCleanup(lambda: [plotting.plt.close(f) for f in figs])
        return png, figs[-1]

    def waveform(self, fig):
        ax = fig.axes[0]
        by_label = {line.get_label(): line for line in ax.lines}
        return ax, by_label["I"], by_label["Q"]


class FullFrameTest(RenderedTestCase):
    def test_default_includes_late_pulses_after_old_1200_limit(self):
        n = 5000
        i_data = np.zeros(n)
        q_data = np.zeros(n)
        i_data[4000] = 900.0
        q_data[4900] = -700.0
        png, fig = self.render(make_result(i_data, q_data))
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        _, li, lq = self.waveform(fig)
        self.assertEqual(li.get_xdata().size, n)
        self.assertEqual(lq.get_xdata().size, n)
        np.testing.assert_allclose(
            li.get_xdata(), np.arange(n) / FS_HZ * 1e6)
        np.testing.assert_array_equal(li.get_ydata(), i_data)
        np.testing.assert_array_equal(lq.get_ydata(), q_data)


def snapshot(result):
    return {
        "i": result.i_data.copy(), "q": result.q_data.copy(),
        "freq": result.freq_hz.copy(), "spec": result.spectrum_dbfs.copy(),
        "markers": [(m.name, m.freq_hz) for m in result.markers],
        "scalars": (result.fs_hz, result.sample_count, result.df_hz,
                    result.main_freq_hz),
    }


class ViewportTest(RenderedTestCase):
    def setUp(self):
        n = 3000
        self.i_data = (np.arange(n) % 97).astype(np.int64) - 40
        self.q_data = (np.arange(n) * 7 % 101).astype(np.int64) - 50
        self.result = make_result(self.i_data, self.q_data)

    def test_zoom_shows_every_selected_sample_with_absolute_time(self):
        before = snapshot(self.result)
        k0, k1 = 1500, 2200
        lo, hi = k0 / FS_HZ * 1e6, k1 / FS_HZ * 1e6
        _, fig = self.render(self.result, time_start_us=lo, time_end_us=hi)
        ax, li, lq = self.waveform(fig)
        ks = np.arange(k0, k1 + 1)
        np.testing.assert_allclose(li.get_xdata(), ks / FS_HZ * 1e6)
        np.testing.assert_array_equal(li.get_xdata(), lq.get_xdata())
        np.testing.assert_array_equal(li.get_ydata(), self.i_data[ks])
        np.testing.assert_array_equal(lq.get_ydata(), self.q_data[ks])
        self.assertEqual(ax.get_xlim(), (lo, hi))
        self.assertIn(f"{ks.size} of 3000", ax.get_title())
        after = snapshot(self.result)
        for key in ("i", "q", "freq", "spec"):
            np.testing.assert_array_equal(before[key], after[key])
        self.assertEqual(before["markers"], after["markers"])
        self.assertEqual(before["scalars"], after["scalars"])

    def test_waveform_y_is_exact_and_independent_of_spectrum_y(self):
        _, fig = self.render(
            self.result, waveform_y_min=-300, waveform_y_max=250,
            y_scale="manual", y_min=-150, y_max=5)
        self.assertEqual(fig.axes[0].get_ylim(), (-300.0, 250.0))
        self.assertEqual(fig.axes[1].get_ylim(), (-150.0, 5.0))
        _, fig = self.render(self.result, y_scale="manual", y_min=-90, y_max=0)
        lo, hi = fig.axes[0].get_ylim()
        self.assertLess(lo, -40)
        self.assertGreater(hi, 56)

    def test_invalid_requests_raise_and_leak_no_figure(self):
        nan, inf = float("nan"), float("inf")
        t_max = 2999 / FS_HZ * 1e6
        bad_time = [
            (1.0, None), (None, 1.0), (2.0, 1.0), (1.0, 1.0), (nan, 1.0),
            (0.0, inf), (True, 2.0), (0.0, True), (-0.1, 1.0),
            (0.0, t_max * 1.01), (t_max + 1, t_max + 2), ("a", 1.0)]
        bad_y = [(1, None), (None, 1), (5, -5), (3, 3), (nan, 1), (0, inf),
                 (False, 10), (0, True)]
        before = len(plotting.plt.get_fignums())
        for lo, hi in bad_time:
            with self.assertRaises(ValueError, msg=(lo, hi)):
                plotting.make_plot(self.result, time_start_us=lo,
                                   time_end_us=hi)
        for lo, hi in bad_y:
            with self.assertRaises(ValueError, msg=(lo, hi)):
                plotting.make_plot(self.result, waveform_y_min=lo,
                                   waveform_y_max=hi)
        self.assertEqual(len(plotting.plt.get_fignums()), before)

    def test_narrow_range_without_source_sample_is_rejected(self):
        mid = 100.5 / FS_HZ * 1e6
        with self.assertRaisesRegex(ValueError, "[Nn]o analyzed sample"):
            plotting.make_plot(self.result, time_start_us=mid - 1e-4,
                               time_end_us=mid + 1e-4)

    def test_one_sample_selection_is_valid(self):
        t = 100 / FS_HZ * 1e6
        _, fig = self.render(self.result, time_start_us=t - 1e-4,
                             time_end_us=t + 1e-4)
        _, li, lq = self.waveform(fig)
        np.testing.assert_allclose(li.get_xdata(), [t])
        np.testing.assert_array_equal(li.get_ydata(), [self.i_data[100]])
        np.testing.assert_array_equal(lq.get_ydata(), [self.q_data[100]])


class DecimationTest(RenderedTestCase):
    def large_result(self, n=200_000):
        rng = np.random.default_rng(1234)
        i_data = rng.integers(-100, 100, n).astype(np.int64)
        q_data = rng.integers(-100, 100, n).astype(np.int64)
        # Isolated spikes of one channel only, one below, one above.
        i_data[123_457] = 2000
        q_data[177_001] = -3000
        q_data[n - 1] = 77
        return make_result(i_data, q_data)

    def test_overview_is_bounded_aligned_and_keeps_extrema(self):
        result = self.large_result()
        before = snapshot(result)
        _, fig = self.render(result)
        ax, li, lq = self.waveform(fig)
        n = result.i_data.size
        x, yi, yq = li.get_xdata(), li.get_ydata(), lq.get_ydata()
        self.assertLessEqual(x.size, 8192)
        self.assertLess(x.size, n)
        np.testing.assert_array_equal(x, lq.get_xdata())
        idx = np.rint(x * FS_HZ / 1e6).astype(np.int64)
        self.assertTrue(np.all(np.diff(idx) > 0))
        np.testing.assert_allclose(x, idx / FS_HZ * 1e6)
        # Displayed values are the real samples at those very indices.
        np.testing.assert_array_equal(yi, result.i_data[idx])
        np.testing.assert_array_equal(yq, result.q_data[idx])
        self.assertEqual((idx[0], idx[-1]), (0, n - 1))
        self.assertIn(2000, yi)
        self.assertIn(-3000, yq)
        self.assertEqual(yi.max(), result.i_data.max())
        self.assertEqual(yq.min(), result.q_data.min())
        self.assertIn("decimated", ax.get_title())
        after = snapshot(result)
        np.testing.assert_array_equal(before["i"], after["i"])
        np.testing.assert_array_equal(before["q"], after["q"])

    def test_every_bucket_keeps_each_channels_extrema(self):
        result = self.large_result()
        picked = transient.minmax_indices(result.i_data, result.q_data)
        self.assertLessEqual(picked.size, 8192)
        buckets = (8192 - 2) // 4
        edges = np.linspace(0, result.i_data.size, buckets + 1).astype(int)
        for a, b in zip(edges[:-1], edges[1:]):
            inside = picked[(picked >= a) & (picked < b)]
            for ch in (result.i_data, result.q_data):
                self.assertEqual(ch[inside].min(), ch[a:b].min())
                self.assertEqual(ch[inside].max(), ch[a:b].max())

    def test_zoom_of_at_most_8192_samples_is_not_decimated(self):
        result = self.large_result()
        k0, k1 = 100_000, 100_000 + 8191
        _, fig = self.render(result, time_start_us=k0 / FS_HZ * 1e6,
                             time_end_us=k1 / FS_HZ * 1e6)
        _, li, lq = self.waveform(fig)
        self.assertEqual(li.get_xdata().size, 8192)
        np.testing.assert_array_equal(li.get_ydata(), result.i_data[k0:k1 + 1])
        np.testing.assert_array_equal(lq.get_ydata(), result.q_data[k0:k1 + 1])

    def test_wide_zoom_is_decimated_inside_the_range_only(self):
        result = self.large_result()
        k0, k1 = 50_000, 150_000
        _, fig = self.render(result, time_start_us=k0 / FS_HZ * 1e6,
                             time_end_us=k1 / FS_HZ * 1e6)
        _, li, _ = self.waveform(fig)
        idx = np.rint(li.get_xdata() * FS_HZ / 1e6).astype(np.int64)
        self.assertLessEqual(idx.size, 8192)
        self.assertEqual((idx[0], idx[-1]), (k0, k1))
        self.assertIn(123_457, idx)


class FrameValidationTest(RenderedTestCase):
    def test_single_sample_default_renders_real_point_without_warning(self):
        result = make_result([321], [-12])
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            png, fig = self.render(result)
        self.assertTrue(png.startswith(b"\x89PNG"))
        ax, li, lq = self.waveform(fig)
        np.testing.assert_array_equal(li.get_xdata(), [0.0])
        np.testing.assert_array_equal(li.get_ydata(), [321])
        np.testing.assert_array_equal(lq.get_ydata(), [-12])
        lo, hi = ax.get_xlim()
        self.assertLess(lo, 0.0)
        self.assertGreater(hi, 0.0)
        self.assertNotEqual(li.get_marker(), "None")

    def test_bad_frames_raise_without_leaking_figures(self):
        good = np.arange(8)
        cases = [
            (make_result(good, good), {"fs_hz": 0.0}),
            (make_result(good, good), {"fs_hz": -1.0}),
            (make_result(good, good), {"fs_hz": float("nan")}),
            (make_result(good, good), {"fs_hz": True}),
            (make_result(good, good), {"fs_hz": None}),
            (make_result([], []), {}),
            (make_result(good, good[:5]), {}),
            (make_result(good.reshape(2, 4), good.reshape(2, 4)), {}),
        ]
        before = len(plotting.plt.get_fignums())
        for result, override in cases:
            for key, value in override.items():
                setattr(result, key, value)
            with self.assertRaises(ValueError, msg=override):
                plotting.make_plot(result)
        self.assertEqual(len(plotting.plt.get_fignums()), before)

    def test_figure_is_closed_when_later_drawing_fails(self):
        result = make_result(np.arange(8), np.arange(8))
        before = len(plotting.plt.get_fignums())
        with mock.patch.object(plotting, "_place_marker_labels",
                               side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                plotting.make_plot(result)
        self.assertEqual(len(plotting.plt.get_fignums()), before)


if __name__ == "__main__":
    unittest.main()
