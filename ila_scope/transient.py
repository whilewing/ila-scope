#!/usr/bin/env python3
"""Display-only viewport selection for the analyzed I/Q waveform.

Everything here picks which *real* analyzed samples are drawn and where the
axes sit. Analysis arrays are only read; no sample is interpolated,
synthesized, averaged or resampled.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

MAX_DISPLAY_POINTS = 8192


def _finite(value, name: str) -> float:
    if isinstance(value, (bool, np.bool_)):
        raise ValueError(f"{name} must be a finite number, not a boolean")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def parse_bounds(lower, upper, what: str) -> tuple[float, float] | None:
    """Both absent -> None; otherwise a finite, strictly increasing pair."""
    if lower is None and upper is None:
        return None
    if lower is None or upper is None:
        raise ValueError(f"{what} needs both a minimum and a maximum")
    lo, hi = _finite(lower, f"{what} minimum"), _finite(upper, f"{what} maximum")
    if not lo < hi:
        raise ValueError(f"{what} minimum must be smaller than maximum")
    return lo, hi


def minmax_indices(i_data: np.ndarray, q_data: np.ndarray,
                   max_points: int = MAX_DISPLAY_POINTS) -> np.ndarray:
    """Chronological source indices (shared by I and Q) to draw.

    Up to ``max_points`` samples are shown exactly. Beyond that the range is
    split into index buckets and each bucket keeps the position of its I
    minimum/maximum and its Q minimum/maximum, plus the first and last
    sample, so isolated spikes of either channel survive.
    """
    if max_points < 6:
        raise ValueError("max_points must be at least 6")
    count = int(i_data.size)
    if count <= max_points:
        return np.arange(count)
    buckets = (max_points - 2) // 4
    edges = np.linspace(0, count, buckets + 1).astype(np.int64)
    keep = [0, count - 1]
    for start, stop in zip(edges[:-1], edges[1:]):
        for channel in (i_data, q_data):
            part = channel[start:stop]
            keep.append(start + int(np.argmin(part)))
            keep.append(start + int(np.argmax(part)))
    return np.unique(np.asarray(keep, dtype=np.int64))


@dataclass(frozen=True)
class WaveformView:
    indices: np.ndarray        # displayed source sample indices, ascending
    t_us: np.ndarray           # absolute time of each: index / fs * 1e6
    i: np.ndarray
    q: np.ndarray
    frame_count: int           # whole analyzed frame
    selected_count: int        # real samples inside the requested range
    first_index: int           # selected source range is [first, first+count)
    x_limits: tuple[float, float]
    explicit: bool             # True when a time range was requested

    @property
    def decimated(self) -> bool:
        return self.indices.size < self.selected_count


def build_waveform_view(i_data, q_data, fs_hz, time_start_us=None,
                        time_end_us=None,
                        max_points: int = MAX_DISPLAY_POINTS) -> WaveformView:
    i_arr, q_arr = np.asarray(i_data), np.asarray(q_data)
    if i_arr.ndim != 1 or q_arr.ndim != 1:
        raise ValueError("I/Q data must be one-dimensional")
    if i_arr.size == 0 or q_arr.size == 0:
        raise ValueError("I/Q data must not be empty")
    if i_arr.size != q_arr.size:
        raise ValueError("I and Q must have the same length")
    fs = _finite(fs_hz, "Analysis Fs")
    if fs <= 0:
        raise ValueError("Analysis Fs must be positive")
    count = int(i_arr.size)
    period_us = 1e6 / fs
    t_all = np.arange(count) / fs * 1e6
    window = parse_bounds(time_start_us, time_end_us, "Time range")

    if window is None:
        first, stop = 0, count
        if count > 1:
            x_limits = (0.0, float(t_all[-1]))
        else:  # a lone real sample: centre it in one sample period
            x_limits = (-0.5 * period_us, 0.5 * period_us)
    else:
        lo, hi = window
        if lo < 0 or hi > float(t_all[-1]):
            raise ValueError(
                f"Time range must lie within 0..{float(t_all[-1]):.6g} us")
        first = int(np.searchsorted(t_all, lo, side="left"))
        stop = int(np.searchsorted(t_all, hi, side="right"))
        if stop <= first:
            raise ValueError("No analyzed sample lies inside the time range")
        x_limits = (lo, hi)

    sel_i, sel_q = i_arr[first:stop], q_arr[first:stop]
    picked = minmax_indices(sel_i, sel_q, max_points) + first
    return WaveformView(
        indices=picked, t_us=t_all[picked], i=i_arr[picked], q=q_arr[picked],
        frame_count=count, selected_count=stop - first, first_index=first,
        x_limits=x_limits, explicit=window is not None)
