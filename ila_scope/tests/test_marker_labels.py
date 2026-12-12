#!/usr/bin/env python3
"""Offline marker-label placement tests: full text boxes stay inside the axes."""
from __future__ import annotations

import struct
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ila_scope import plotting

OUTPUT_DPI = 140


def make_result(markers, peak_db=0.0, peak_mhz=1.0, n=4096, fs_hz=16e6):
    freq_hz = np.linspace(-fs_hz / 2, fs_hz / 2, n, endpoint=False)
    spectrum = np.full(n, -120.0)
    spectrum[int(np.argmin(np.abs(freq_hz - peak_mhz * 1e6)))] = peak_db
    return SimpleNamespace(
        freq_hz=freq_hz, spectrum_dbfs=spectrum, fs_hz=fs_hz,
        i_data=np.arange(16), q_data=-np.arange(16), sample_count=n,
        df_hz=fs_hz / n, main_freq_hz=peak_mhz * 1e6, markers=markers)


def marker(name, freq_mhz):
    return SimpleNamespace(name=name, freq_hz=freq_mhz * 1e6)


class MarkerLabelBoundsTest(unittest.TestCase):
    def render(self, result, **kwargs):
        figs = []
        with mock.patch.object(plotting.plt, "close", figs.append):
            png = plotting.make_plot(result, **kwargs)
        self.addCleanup(lambda: [plotting.plt.close(f) for f in figs])
        fig = figs[-1]
        fig.set_dpi(OUTPUT_DPI)
        fig.canvas.draw()
        return png, fig, fig.axes[1]

    def label_boxes(self, fig, ax):
        renderer = fig.canvas.get_renderer()
        return {t.get_text(): t.get_window_extent(renderer) for t in ax.texts}

    def assert_inside(self, ax, boxes, tol=0.5):
        axbb = ax.get_window_extent()
        for name, bb in boxes.items():
            self.assertGreaterEqual(bb.x0, axbb.x0 - tol, name)
            self.assertLessEqual(bb.x1, axbb.x1 + tol, name)
            self.assertGreaterEqual(bb.y0, axbb.y0 - tol, name)
            self.assertLessEqual(bb.y1, axbb.y1 + tol, name)

    def marker_lines_px(self, ax, markers):
        """Final-renderer pixel X of each source marker's own line."""
        return [ax.transData.transform((m.freq_hz / 1e6, 0.0))[0]
                for m in markers]

    def assert_clear_of_all_lines(self, boxes, lines_px):
        for name, bb in boxes.items():
            for lx in lines_px:
                self.assertFalse(
                    bb.x0 - 1.0 < lx < bb.x1 + 1.0,
                    f"{name} bbox [{bb.x0:.1f}, {bb.x1:.1f}] "
                    f"crossed by a marker line at x={lx:.1f}px")

    def assert_no_text_overlap(self, boxes):
        items = list(boxes.items())
        for i, (na, a) in enumerate(items):
            for nb, b in items[i + 1:]:
                self.assertFalse(a.overlaps(b), f"{na} overlaps {nb}")

    def assert_labels_adjacent_to_own_line(self, fig, ax, markers, boxes,
                                           first_is_primary=True):
        """Each displayed label hugs the marker line it was built from.

        Identity comes from the source marker list (name -> its own line), not
        from text order. The first marker is the primary label and may drift
        away from its own line when ``first_is_primary``; every other
        displayed label must (a) not cross its own line, (b) have no other
        marker line strictly between that line and its near edge, and (c) sit
        no farther than the label gap (0.03 * dpi) + 1 px from its own line.
        """
        gap = 0.03 * fig.dpi
        lines_px = self.marker_lines_px(ax, markers)
        names = [m.name for m in markers]
        self.assertEqual(len(set(names)), len(names), "names must be unique")
        for index, m in enumerate(markers):
            if m.name not in boxes or (first_is_primary and index == 0):
                continue
            bb, own = boxes[m.name], lines_px[index]
            if bb.x0 >= own:
                near = bb.x0
            elif bb.x1 <= own:
                near = bb.x1
            else:
                self.fail(f"{m.name} bbox [{bb.x0:.1f}, {bb.x1:.1f}] "
                          f"crosses its own line at x={own:.1f}px")
            lo, hi = min(own, near), max(own, near)
            for j, lx in enumerate(lines_px):
                if j != index:
                    self.assertFalse(
                        lo < lx < hi,
                        f"{m.name}: other marker {names[j]} line at "
                        f"x={lx:.1f}px lies between its own line "
                        f"x={own:.1f}px and its near edge x={near:.1f}px")
            self.assertLessEqual(
                abs(near - own), gap + 1.0,
                f"{m.name} near edge x={near:.1f}px is "
                f"{abs(near - own):.1f}px from its own line x={own:.1f}px")

    def assert_marker_artists_intact(self, ax, markers, spectrum):
        """ax.lines = spectrum, then (axvline, point) per marker, in order."""
        self.assertEqual(len(ax.lines), 1 + 2 * len(markers))
        self.assertTrue(np.array_equal(ax.lines[0].get_ydata(), spectrum))
        for i, m in enumerate(markers):
            f_mhz = m.freq_hz / 1e6
            vline, point = ax.lines[1 + 2 * i], ax.lines[2 + 2 * i]
            self.assertEqual(list(vline.get_xdata()), [f_mhz, f_mhz], m.name)
            self.assertEqual(list(point.get_xdata()), [f_mhz], m.name)
            self.assertEqual(len(point.get_ydata()), 1, m.name)

    def test_near_zero_dbfs_main_label_stays_below_axes_top(self):
        result = make_result([marker("Main", 1.0)])
        _, fig, ax = self.render(result)
        boxes = self.label_boxes(fig, ax)
        self.assertIn("Main", boxes)
        self.assert_inside(ax, boxes)

    def test_labels_near_left_and_right_nyquist_edges_stay_inside(self):
        half_bw = 8.0
        for peak_mhz in (-half_bw + 0.01, half_bw - 0.01):
            with self.subTest(peak_mhz=peak_mhz):
                result = make_result([marker("Main", peak_mhz)],
                                     peak_mhz=peak_mhz)
                png, fig, ax = self.render(result)
                boxes = self.label_boxes(fig, ax)
                self.assertIn("Main", boxes)
                self.assert_inside(ax, boxes)
                # Final saved image: 10x5 in at 140 dpi.
                self.assertEqual(fig.dpi, OUTPUT_DPI)
                self.assertEqual(struct.unpack(">II", png[16:24]), (1400, 700))

    def test_manual_y_range_keeps_limits_and_label_inside(self):
        result = make_result([marker("Main", 1.0)], peak_db=-5.0)
        _, fig, ax = self.render(result, y_scale="manual", y_min=-100, y_max=0)
        self.assertEqual(ax.get_ylim(), (-100.0, 0.0))
        boxes = self.label_boxes(fig, ax)
        self.assertIn("Main", boxes)
        self.assert_inside(ax, boxes)

    def test_main_label_does_not_cross_its_own_marker_line(self):
        for peak_mhz in (-7.99, 1.0, 7.99):
            with self.subTest(peak_mhz=peak_mhz):
                result = make_result([marker("Main", peak_mhz)], peak_db=-5.0,
                                     peak_mhz=peak_mhz)
                _, fig, ax = self.render(result, y_scale="manual",
                                         y_min=-100, y_max=0)
                boxes = self.label_boxes(fig, ax)
                self.assertIn("Main", boxes)
                self.assert_inside(ax, boxes)
                line_px = ax.transData.transform((peak_mhz, -50.0))[0]
                bb = boxes["Main"]
                self.assertTrue(bb.x1 <= line_px or bb.x0 >= line_px,
                                f"Main bbox [{bb.x0:.1f}, {bb.x1:.1f}] "
                                f"crosses marker line at x={line_px:.1f}px")

    def test_long_name_is_not_omitted_or_cut_off(self):
        name = "Spur 12.345678 MHz"
        result = make_result([marker(name, 1.0)], peak_db=-40.0)
        _, fig, ax = self.render(result)
        boxes = self.label_boxes(fig, ax)
        self.assertIn(name, boxes)
        self.assert_inside(ax, boxes)

    def test_marker_outside_visible_manual_y_limits_has_no_label(self):
        result = make_result([marker("Main", 1.0)], peak_db=0.0)
        spectrum = result.spectrum_dbfs.copy()
        _, fig, ax = self.render(result, y_scale="manual", y_min=-100,
                                 y_max=-20)
        self.assertEqual(self.label_boxes(fig, ax), {})
        self.assertEqual(ax.get_ylim(), (-100.0, -20.0))
        self.assertTrue(np.array_equal(ax.lines[0].get_ydata(), spectrum))
        self.assertEqual([m.name for m in result.markers], ["Main"])

    def test_dense_markers_never_overlap_or_leave_axes(self):
        markers = [marker(f"H{i}", 1.0 + 0.02 * i) for i in range(12)]
        result = make_result(markers, peak_db=-1.0)
        spectrum = result.spectrum_dbfs.copy()
        _, fig, ax = self.render(result)
        named = self.label_boxes(fig, ax)
        boxes = list(named.values())
        # H0 is the primary label because it is the first marker.
        self.assertIn("H0", named)
        self.assert_inside(ax, named)
        for i, a in enumerate(boxes):
            for b in boxes[i + 1:]:
                self.assertFalse(a.overlaps(b))
        # Optional labels may be omitted, but any shown one hugs its own line.
        self.assert_labels_adjacent_to_own_line(fig, ax, markers, named)
        # Markers themselves (lines/points) and spectrum data are untouched.
        self.assert_marker_artists_intact(ax, markers, spectrum)

    def test_dense_main_cluster_labels_avoid_every_marker_line(self):
        # Synthetic display fixture (not a measured spectrum): Main at 1 MHz
        # with H1..H12 packed at 20 kHz steps on either side (~1.3 px apart).
        fs_hz = 19.2e6
        for direction in (+1, -1):
            with self.subTest(direction=direction):
                markers = [marker("Main", 1.0)] + [
                    marker(f"H{i}", 1.0 + direction * 0.02 * i)
                    for i in range(1, 13)]
                result = make_result(markers, peak_db=-1.0, fs_hz=fs_hz)
                spectrum = result.spectrum_dbfs.copy()
                freq = result.freq_hz.copy()
                _, fig, ax = self.render(result)
                self.assertEqual(fig.dpi, OUTPUT_DPI)
                boxes = self.label_boxes(fig, ax)
                self.assertIn("Main", boxes)
                self.assert_inside(ax, boxes)
                # Every marker's full-height line, not only the label's own.
                self.assert_clear_of_all_lines(
                    boxes, self.marker_lines_px(ax, markers))
                self.assert_no_text_overlap(boxes)
                # Main (first marker) may drift; every displayed optional
                # label must stay beside its own line.
                self.assert_labels_adjacent_to_own_line(
                    fig, ax, markers, boxes)
                # Optional labels may go; marker lines/points and data stay.
                self.assert_marker_artists_intact(ax, markers, spectrum)
                self.assertTrue(np.array_equal(result.freq_hz, freq))
                self.assertEqual([m.name for m in result.markers],
                                 [m.name for m in markers])
                self.assertEqual(ax.get_ylim(),
                                 plotting.choose_ylim(spectrum))

    def test_sparse_multi_marker_keeps_every_label_beside_its_own_line(self):
        # Synthetic display inputs (not real-board sampling): fs=16 MHz with
        # well-separated markers, so no label has a reason to be omitted.
        markers = [marker("Main", 1.0), marker("H2", 3.0), marker("H3", -5.0)]
        result = make_result(markers, peak_db=-1.0, peak_mhz=1.0, fs_hz=16e6)
        spectrum = result.spectrum_dbfs.copy()
        freq = result.freq_hz.copy()
        _, fig, ax = self.render(result)
        self.assertEqual(fig.dpi, OUTPUT_DPI)
        boxes = self.label_boxes(fig, ax)
        self.assertEqual(sorted(boxes), sorted(m.name for m in markers))
        self.assert_inside(ax, boxes)
        self.assert_clear_of_all_lines(
            boxes, self.marker_lines_px(ax, markers))
        self.assert_no_text_overlap(boxes)
        # No primary exemption: all three must sit beside their own line.
        self.assert_labels_adjacent_to_own_line(
            fig, ax, markers, boxes, first_is_primary=False)
        # Real line/point coordinates, spectrum and source data unchanged.
        self.assert_marker_artists_intact(ax, markers, spectrum)
        for i, m in enumerate(markers):
            point = ax.lines[2 + 2 * i]
            self.assertAlmostEqual(
                point.get_ydata()[0],
                float(np.interp(m.freq_hz / 1e6, freq / 1e6, spectrum)))
        self.assertTrue(np.array_equal(result.freq_hz, freq))
        self.assertTrue(np.array_equal(result.spectrum_dbfs, spectrum))
        self.assertEqual([m.name for m in result.markers],
                         ["Main", "H2", "H3"])
        self.assertEqual(ax.get_ylim(), plotting.choose_ylim(spectrum))


if __name__ == "__main__":
    unittest.main()
