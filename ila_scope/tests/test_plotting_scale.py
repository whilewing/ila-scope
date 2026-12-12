#!/usr/bin/env python3
"""Offline display-only Y-axis tests: no acquisition or hardware."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ila_scope import plotting


def test_auto_includes_noise_below_old_fixed_floor():
    spectrum = np.array([-174.0, -168.0, -171.0, -18.0, -172.0])
    lower, upper = plotting.choose_ylim(spectrum)
    assert lower < -174.0, (lower, upper)
    assert upper >= 0.0, (lower, upper)
    assert upper - lower >= 80.0


def test_manual_limits_are_exact_and_invalid_limits_rejected():
    spectrum = np.array([-170.0, -20.0])
    assert plotting.choose_ylim(spectrum, mode="manual", ymin=-200, ymax=10) == (-200.0, 10.0)
    for lo, hi in [(0, -100), (0, 0), (float("nan"), 0), (-100, float("inf"))]:
        try:
            plotting.choose_ylim(spectrum, mode="manual", ymin=lo, ymax=hi)
        except ValueError:
            pass
        else:
            raise AssertionError(f"invalid limits accepted: {lo}, {hi}")
    try:
        plotting.choose_ylim(spectrum, mode="unknown")
    except ValueError:
        pass
    else:
        raise AssertionError("unknown scale mode accepted")


def test_render_changes_limits_not_spectrum_or_marker_values():
    spectrum = np.array([-170.0, -163.0, -30.0, -169.0] * 4)
    result = SimpleNamespace(
        freq_hz=np.linspace(-8e6, 7e6, 16), spectrum_dbfs=spectrum.copy(),
        fs_hz=16e6, i_data=np.arange(16), q_data=-np.arange(16),
        sample_count=16, df_hz=1e6, main_freq_hz=-6e6, markers=[])
    captured = []
    close = plotting.plt.close
    plotting.plt.close = lambda fig: captured.append(fig)
    try:
        png = plotting.make_plot(result, y_scale="manual", y_min=-200, y_max=10)
        assert png.startswith(b"\x89PNG\r\n\x1a\n")
        fig = captured[-1]
        ax = fig.axes[1]
        assert ax.get_ylim() == (-200.0, 10.0)
        assert np.array_equal(ax.lines[0].get_ydata(), spectrum)
        assert np.array_equal(result.spectrum_dbfs, spectrum)
    finally:
        plotting.plt.close = close
        for fig in captured:
            close(fig)


if __name__ == "__main__":
    test_auto_includes_noise_below_old_fixed_floor()
    test_manual_limits_are_exact_and_invalid_limits_rejected()
    test_render_changes_limits_not_spectrum_or_marker_values()
    print("PLOTTING_SCALE_TESTS_OK")
