#!/usr/bin/env python3
"""Spectrum plot renderer (self-contained; no legacy server dependency)."""
from __future__ import annotations

import io
import json
import math
import struct
import threading

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.transforms import Bbox  # noqa: E402

from .transient import build_waveform_view, parse_bounds  # noqa: E402


def decimate_peak_hold(f: np.ndarray, spec: np.ndarray,
                       max_pts: int = 8192) -> tuple[np.ndarray, np.ndarray]:
    """Downsample a dB spectrum for display; peak-hold keeps spurs visible.

    65536-pt matplotlib polylines dominate render time; 8192 peak-held
    points are visually identical for spur hunting and ~4x faster.
    Marker interpolation still uses the full-resolution arrays.
    """
    n = int(spec.size)
    if n <= max_pts:
        return f, spec
    m = n // max_pts
    cut = (n // m) * m
    fb = f[:cut].reshape(-1, m).mean(axis=1)
    sb = spec[:cut].reshape(-1, m).max(axis=1)
    if cut < n:  # keep the tail verbatim (usually < m points)
        fb = np.concatenate([fb, f[cut:]])
        sb = np.concatenate([sb, spec[cut:]])
    return fb, sb


_PLOT_LOCK = threading.RLock()


def choose_ylim(spectrum: np.ndarray, mode: str = "auto",
                ymin: float | None = None,
                ymax: float | None = None) -> tuple[float, float]:
    """Select display limits only; never normalize or alter spectrum bins."""
    if mode == "manual":
        try:
            lower, upper = float(ymin), float(ymax)
        except (TypeError, ValueError) as exc:
            raise ValueError("Manual Y limits must be finite numbers") from exc
        if not (math.isfinite(lower) and math.isfinite(upper) and lower < upper):
            raise ValueError("Manual Y minimum must be smaller than maximum")
        return lower, upper
    if mode != "auto":
        raise ValueError("Y scale must be auto or manual")
    finite = np.asarray(spectrum, dtype=float)
    finite = finite[np.isfinite(finite)]
    if not finite.size:
        return -160.0, 10.0
    # The low percentile avoids one near-zero FFT bin stretching the whole
    # axis, while leaving the actual noise distribution comfortably visible.
    lower = math.floor((float(np.percentile(finite, 1)) - 10.0) / 10.0) * 10.0
    upper = math.ceil(max(0.0, float(np.max(finite)) + 6.0) / 10.0) * 10.0
    upper = max(upper, 10.0)
    return min(lower, upper - 80.0), upper


OUTPUT_DPI = 140


def _place_marker_labels(fig, ax, labels) -> None:
    """Draw (x, y, name) labels so each full text box stays inside ``ax``.

    Measured in pixels at the figure's (output) dpi: a label sits beside its
    marker line (right, flipping left near the right edge) and above the
    point, flipping below near the top edge. The box must also clear every
    other marker's full-height line, so it takes the free horizontal gap
    nearest its own line. Only the first label (Main) may sit away from its
    own line; other labels must stay adjacent to theirs. Markers outside the
    visible limits, labels that cannot fit and labels overlapping an earlier
    one are omitted (table data is unaffected).
    """
    fig.draw_without_rendering()  # settle constrained layout before measuring
    renderer = fig.canvas.get_renderer()
    axbb = ax.get_window_extent(renderer)
    pad = 0.05 * fig.dpi
    gap = 0.03 * fig.dpi  # label-to-marker-line clearance
    x_lo, x_hi = sorted(ax.get_xlim())
    y_lo, y_hi = sorted(ax.get_ylim())
    # Every drawn marker line (even one whose label is omitted), in pixels.
    lines_px = sorted(ax.transData.transform((x, y_lo))[0]
                      for x, _, _ in labels if x_lo <= x <= x_hi)
    placed = []
    for index, (x, y, name) in enumerate(labels):
        if not (x_lo <= x <= x_hi and y_lo <= y <= y_hi):
            continue
        text = ax.text(x, y, name, rotation=90, va="bottom", ha="center",
                       fontsize=9)
        size = text.get_window_extent(renderer)
        if size.width > axbb.width or size.height > axbb.height:
            text.remove()
            continue
        px, py = ax.transData.transform((x, y))
        # Free horizontal gaps between marker lines / axes edges; in each,
        # the left edge closest to just-right-of-own-line (never on a line).
        edges = [axbb.x0] + [lx for lx in lines_px if axbb.x0 < lx < axbb.x1]
        edges.append(axbb.x1)
        candidates = []
        for a, b in zip(edges, edges[1:]):
            lo = a if a == axbb.x0 else a + gap
            hi = (b if b == axbb.x1 else b - gap) - size.width
            if lo <= hi:
                candidates.append(min(max(px + gap, lo), hi))
        # Nearest first; right of the line wins a tie.
        candidates.sort(key=lambda c: (round(abs(c + size.width / 2 - px), 3),
                                       c < px))
        for left in candidates:
            if index and min(abs(left - (px + gap)),
                             abs(left - (px - gap - size.width))) > 0.5:
                continue  # optional labels never drift from their own line
            cx = left + size.width / 2
            bottom = py + pad
            if bottom + size.height > axbb.y1:
                bottom = py - pad - size.height
            bottom = min(max(bottom, axbb.y0), axbb.y1 - size.height)
            box = Bbox.from_bounds(cx - size.width / 2 - pad / 2,
                                   bottom - pad / 2,
                                   size.width + pad, size.height + pad)
            if any(box.overlaps(other) for other in placed):
                continue
            text.set_position(ax.transData.inverted().transform((cx, bottom)))
            placed.append(box)
            break
        else:
            text.remove()


def _waveform_title(view) -> str:
    if view.explicit:
        shown = (f"selected {view.selected_count} of {view.frame_count} "
                 f"analyzed samples")
    else:
        shown = f"all {view.frame_count} analyzed samples"
    if view.decimated:
        shown += f", min/max decimated to {view.indices.size} points"
    return f"RX I/Q waveform ({shown})"


def make_plot(result, avg_dbfs: np.ndarray | None = None, *,
              y_scale: str = "auto", y_min: float | None = None,
              y_max: float | None = None,
              time_start_us: float | None = None,
              time_end_us: float | None = None,
              waveform_y_min: float | None = None,
              waveform_y_max: float | None = None) -> bytes:
    return make_plot_with_metadata(
        result, avg_dbfs, y_scale=y_scale, y_min=y_min, y_max=y_max,
        time_start_us=time_start_us, time_end_us=time_end_us,
        waveform_y_min=waveform_y_min, waveform_y_max=waveform_y_max)[0]


def make_plot_with_metadata(result, avg_dbfs: np.ndarray | None = None, *,
                            y_scale: str = "auto", y_min: float | None = None,
                            y_max: float | None = None,
                            time_start_us: float | None = None,
                            time_end_us: float | None = None,
                            waveform_y_min: float | None = None,
                            waveform_y_max: float | None = None
                            ) -> tuple[bytes, dict]:
    """PNG bytes plus the waveform-axes geometry of that very Figure."""
    # Matplotlib's process-global state is not safe across HTTP threads.
    with _PLOT_LOCK:
        return _make_plot(result, avg_dbfs, y_scale=y_scale,
                          y_min=y_min, y_max=y_max,
                          time_start_us=time_start_us,
                          time_end_us=time_end_us,
                          waveform_y_min=waveform_y_min,
                          waveform_y_max=waveform_y_max)


def _view_metadata(fig, ax, png: bytes, view, fs_hz: float) -> dict:
    """Read after savefig, so layout and limits are those the PNG was drawn with."""
    width, height = struct.unpack(">II", png[16:24])  # IHDR of the real bytes
    x0, y0, x1, y1 = (float(v) for v in ax.bbox.extents)
    fig_h = float(fig.bbox.height)
    return {
        "image_width": int(width), "image_height": int(height),
        "pixel_origin": "top-left",
        "waveform_axes": {
            "bbox_px": [x0, fig_h - y1, x1, fig_h - y0],
            "xlim_us": [float(v) for v in ax.get_xlim()],
            "ylim_code": [float(v) for v in ax.get_ylim()],
        },
        "frame": {"sample_count": int(view.frame_count),
                  "analysis_fs_hz": fs_hz,
                  "time_range_us": [0.0, float((view.frame_count - 1) / fs_hz * 1e6)]},
        "selection": {
            "first_index": int(view.first_index),
            "last_index": int(view.first_index + view.selected_count - 1),
            "selected_count": int(view.selected_count),
            "displayed_count": int(view.indices.size),
            "minmax_reduced": bool(view.decimated)},
    }


def _make_plot(result, avg_dbfs: np.ndarray | None = None, *,
               y_scale: str = "auto", y_min: float | None = None,
               y_max: float | None = None,
               time_start_us: float | None = None,
               time_end_us: float | None = None,
               waveform_y_min: float | None = None,
               waveform_y_max: float | None = None) -> tuple[bytes, dict]:
    # Validate every waveform request before a Figure exists.
    view = build_waveform_view(result.i_data, result.q_data, result.fs_hz,
                               time_start_us, time_end_us)
    wave_ylim = parse_bounds(waveform_y_min, waveform_y_max, "Waveform Y")
    f_mhz = result.freq_hz / 1e6
    spec = result.spectrum_dbfs if avg_dbfs is None else avg_dbfs
    f_plot, spec_plot = decimate_peak_hold(
        np.asarray(f_mhz), np.asarray(spec))
    averaging = getattr(result, "_averaging", None)
    ylabel = "dBFS (avg N)" if avg_dbfs is not None else "dBFS"
    average_note = ""
    if averaging:
        average_note = f" | power mean {averaging['count']}/{averaging['window']} frames"
        ylabel = f"dBFS (linear-power mean {averaging['count']}/{averaging['window']})"
    ylim = choose_ylim(np.asarray(spec), mode=y_scale, ymin=y_min, ymax=y_max)
    half_bw = float(result.fs_hz) / 2 / 1e6
    fig, axs = plt.subplots(2, 1, figsize=(10, 5), dpi=OUTPUT_DPI,
                            constrained_layout=True)
    try:
        # A lone sample has no line segment, so mark the real point.
        mark = "o" if view.t_us.size == 1 else None
        axs[0].plot(view.t_us, view.i, lw=0.8, marker=mark, label="I")
        axs[0].plot(view.t_us, view.q, lw=0.8, marker=mark, label="Q")
        axs[0].set_xlim(*view.x_limits)
        if wave_ylim is not None:
            axs[0].set_ylim(*wave_ylim)
        axs[0].set_title(_waveform_title(view))
        axs[0].set_xlabel("Time (μs)")
        axs[0].set_ylabel("Code")
        axs[0].grid(True, alpha=0.25)
        axs[0].legend(loc="upper right")

        axs[1].plot(f_plot, spec_plot, lw=0.65, color="#244a7f")
        labels = []
        for m in result.markers:
            y = np.interp(m.freq_hz / 1e6, f_mhz, spec)
            axs[1].axvline(m.freq_hz / 1e6, ls="--", lw=0.9, alpha=0.75)
            axs[1].plot([m.freq_hz / 1e6], [y], "o", ms=5)
            labels.append((m.freq_hz / 1e6, float(y), m.name))
        axs[1].set_title(
            f"Complex FFT | Fs={result.fs_hz/1e6:.3f} MSPS, N={result.sample_count}, "
            f"Δf={result.df_hz:.2f} Hz, main={result.main_freq_hz/1e6:.6f} MHz{average_note}"
        )
        axs[1].set_xlabel("Frequency (MHz)")
        axs[1].set_ylabel(ylabel)
        axs[1].set_ylim(*ylim)
        axs[1].set_xlim(-half_bw, half_bw)
        axs[1].grid(True, alpha=0.25)
        _place_marker_labels(fig, axs[1], labels)

        bio = io.BytesIO()
        fig.savefig(bio, format="png", dpi=OUTPUT_DPI, bbox_inches=fig.bbox_inches)
        png = bio.getvalue()
        metadata = _view_metadata(fig, axs[0], png, view, float(result.fs_hz))
        metadata["averaging"] = (json.loads(json.dumps(averaging)) if averaging
                                 else {"enabled": False, "window": 1, "count": 1,
                                       "method": "single_frame"})
        # Reject non-finite final geometry before either route can cache it.
        json.dumps(metadata, allow_nan=False)
    except (OverflowError, FloatingPointError) as exc:
        raise ValueError("View range is too large to render") from exc
    finally:
        plt.close(fig)
    return png, metadata
