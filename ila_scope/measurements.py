"""Pure measurement backend for markers and noise density (NumPy + stdlib only).

Contract (shared with the analyzer in spectrum_core):
    L_k [dBFS] = 20*log10(|FFT(x*w)[k]| / (FS_ADC * sum(w)))
on the full-resolution, fftshift-ordered, complex I+jQ two-sided spectrum.
Nothing here reads hardware, files or display (decimated / peak-hold) data.
"""
from __future__ import annotations

import math

import numpy as np


def _scalar(value, name):
    """Return value as a finite float; reject bool, str and other non-numbers."""
    if isinstance(value, (bool, np.bool_)):
        raise ValueError(f"{name} must be a number, not bool")
    if not isinstance(value, (int, float, np.integer, np.floating)):
        raise ValueError(f"{name} must be a finite number")
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite")
    return out


def window_enbw_hz(fs_hz, window) -> float:
    """Equivalent noise bandwidth of a window in Hz.

    ENBW = Fs * sum(w*w) / abs(sum(w))**2, computed from the actual window
    array (no fixed Hann 1.5-bin multiplier). Rectangular gives Fs/N.

    Raises ValueError for non-finite / non-positive Fs, a window that is not a
    1D real finite array of length >= 2, or a zero coherent sum.
    """
    fs = _scalar(fs_hz, "fs_hz")
    if fs <= 0.0:
        raise ValueError("fs_hz must be positive")
    w = _real_vector(window, "window")
    coherent = float(np.sum(w))
    if coherent == 0.0:
        raise ValueError("window coherent sum must be nonzero")
    enbw = fs * float(np.sum(w * w)) / abs(coherent) ** 2
    if not math.isfinite(enbw) or enbw <= 0.0:
        raise ValueError("window produces a non-finite ENBW")
    return enbw


def _grid(freq_hz, spectrum_dbfs):
    """Validate a full-resolution spectrum; return (freq, level, df) as float arrays/float."""
    freq = _real_vector(freq_hz, "freq_hz")
    level = _real_vector(spectrum_dbfs, "spectrum_dbfs")
    if freq.size != level.size:
        raise ValueError("freq_hz and spectrum_dbfs must have equal length")
    steps = np.diff(freq)
    if not np.all(steps > 0.0):
        raise ValueError("freq_hz must be strictly increasing")
    df = float((freq[-1] - freq[0]) / (freq.size - 1))
    if not np.allclose(steps, df, rtol=1e-6, atol=0.0):
        raise ValueError("freq_hz must be a uniform grid")
    return freq, level, df


def normal_marker(freq_hz, spectrum_dbfs, requested_freq_hz, *, reference_dbfs=None) -> dict:
    """Read the level of the bin nearest to a requested frequency.

    freq_hz / spectrum_dbfs are the full-resolution (not decimated, not
    peak-held) fftshift-ordered arrays. The requested frequency must lie
    within [first, last] bin centre (inclusive); it is never clamped. On an
    exact tie between two bins the lower-frequency bin wins.

    reference_dbfs is an explicit finite dBFS value; the spectrum itself is
    never re-normalised. Returns a dict with:
        requested_frequency_hz, actual_frequency_hz,
        bin_index (absolute index into the shifted arrays),
        level_dbfs, level_dbc (level - reference_dbfs, or None),
        resolution_hz (bin spacing), frequency_error_hz (actual - requested).
    """
    freq, level, df = _grid(freq_hz, spectrum_dbfs)
    req = _scalar(requested_freq_hz, "requested_freq_hz")
    ref = None if reference_dbfs is None else _scalar(reference_dbfs, "reference_dbfs")
    if req < freq[0] or req > freq[-1]:
        raise ValueError("requested_freq_hz is outside the spectrum bin range")
    hi = int(np.clip(np.searchsorted(freq, req), 1, freq.size - 1))
    lo = hi - 1
    idx = lo if (req - freq[lo]) <= (freq[hi] - req) else hi
    actual = float(freq[idx])
    lvl = float(level[idx])
    return {
        "requested_frequency_hz": req,
        "actual_frequency_hz": actual,
        "bin_index": int(idx),
        "level_dbfs": lvl,
        "level_dbc": None if ref is None else lvl - ref,
        "resolution_hz": df,
        "frequency_error_hz": actual - req,
    }


def _marker_point(marker, name):
    """Return (actual_frequency_hz, level_dbfs) from a normal_marker dict."""
    try:
        freq = marker["actual_frequency_hz"]
        level = marker["level_dbfs"]
    except (TypeError, KeyError, IndexError):
        raise ValueError(f"{name} must be a normal_marker dict") from None
    return (_scalar(freq, f"{name}.actual_frequency_hz"),
            _scalar(level, f"{name}.level_dbfs"))


def delta_marker(reference_marker, current_marker) -> dict:
    """Difference between two normal_marker results (current - reference).

    Uses only actual_frequency_hz and level_dbfs (never level_dbc) and does not
    modify its inputs. Returns {delta_frequency_hz, delta_level_db}.
    """
    ref_f, ref_l = _marker_point(reference_marker, "reference_marker")
    cur_f, cur_l = _marker_point(current_marker, "current_marker")
    return {"delta_frequency_hz": cur_f - ref_f, "delta_level_db": cur_l - ref_l}


# Band bounds are compared with this fraction of a bin of slack so that a bound
# typed as an exact bin centre (or Fs/2) is not lost to 1-ulp rounding.
_EDGE_TOL = 1e-6

# Display-only text for the UI; never evaluated.
NOISE_DENSITY_FORMULA = "density_dbfs_hz = 10*log10(mean_k(10^(L_k/10))) - 10*log10(ENBW/1Hz)"
NOISE_BAND_POWER_FORMULA = "band_power_dbfs = density_dbfs_hz + 10*log10(bin_count*df/1Hz)"
NOISE_DENSITY_DBC_FORMULA = "density_dbc_hz = density_dbfs_hz - reference_dbfs"
NOISE_SCOPE_NOTE = ("complex two-sided PSD in dBFS/Hz (no one-sided x2, no log-detector "
                    "correction); not dBm/Hz without calibration")


def noise_marker(freq_hz, spectrum_dbfs, *, f_start_hz, f_stop_hz, enbw_hz,
                 reference_dbfs=None) -> dict:
    """Noise power spectral density over the half-open band [f_start_hz, f_stop_hz).

    Uses the full-resolution spectrum (same validation as normal_marker). All
    bin centres c with f_start <= c < f_stop are used; no tone/spur is excluded.
    f_start must be >= the first bin centre and f_stop <= last centre + df.

    The bin levels are coherent-gain normalised amplitudes, so the PSD is the
    LINEAR-power mean divided by the window ENBW (see NOISE_DENSITY_FORMULA):
        density_dbfs_hz = 10*log10(mean(10^(L_k/10))) - 10*log10(enbw_hz/1Hz)
        band_power_dbfs = density_dbfs_hz + 10*log10(bin_count*df/1Hz)
    The mean is evaluated as a max-shifted log-sum (stable for very low or
    very high levels) and is never a dB average. This is a complex two-sided
    PSD in dBFS/Hz: no one-sided factor 2, no 3 dB term, no log-detector
    correction, and no dBm/Hz without calibration.

    enbw_hz must be finite and > 0 (see window_enbw_hz); reference_dbfs is an
    explicit finite value or None. Returns a dict with:
        requested_start_hz, requested_stop_hz, actual_first_frequency_hz,
        actual_last_frequency_hz, bin_count, resolution_hz,
        integrated_bandwidth_hz (= bin_count*df), enbw_hz, density_dbfs_hz,
        density_dbc_hz (density - reference, or None), band_power_dbfs.
    """
    freq, level, df = _grid(freq_hz, spectrum_dbfs)
    start = _scalar(f_start_hz, "f_start_hz")
    stop = _scalar(f_stop_hz, "f_stop_hz")
    enbw = _scalar(enbw_hz, "enbw_hz")
    ref = None if reference_dbfs is None else _scalar(reference_dbfs, "reference_dbfs")
    if enbw <= 0.0:
        raise ValueError("enbw_hz must be positive")
    if not start < stop:
        raise ValueError("f_start_hz must be less than f_stop_hz")
    tol = _EDGE_TOL * df  # float rounding only: bounds on a bin centre / the domain edge
    if start < freq[0] - tol or stop > freq[-1] + df + tol:
        raise ValueError("noise band is outside the spectrum domain")
    picked = np.nonzero((freq >= start - tol) & (freq < stop - tol))[0]
    if picked.size == 0:
        raise ValueError("noise band contains no spectrum bins")
    band = level[picked]
    peak = float(np.max(band))
    mean_db = peak + 10.0 * math.log10(float(np.mean(10.0 ** ((band - peak) / 10.0))))
    density = mean_db - 10.0 * math.log10(enbw)
    count = int(picked.size)
    width = count * df
    return {
        "requested_start_hz": start,
        "requested_stop_hz": stop,
        "actual_first_frequency_hz": float(freq[picked[0]]),
        "actual_last_frequency_hz": float(freq[picked[-1]]),
        "bin_count": count,
        "resolution_hz": df,
        "integrated_bandwidth_hz": width,
        "enbw_hz": enbw,
        "density_dbfs_hz": density,
        "density_dbc_hz": None if ref is None else density - ref,
        "band_power_dbfs": density + 10.0 * math.log10(width),
    }


def _real_vector(values, name):
    """Return values as a 1D finite float64 array with length >= 2."""
    try:
        arr = np.asarray(values)
    except Exception:
        raise ValueError(f"{name} must be a 1D real array") from None
    if arr.dtype.kind not in "iuf":
        raise ValueError(f"{name} must be a real numeric array")
    arr = arr.astype(float)
    if arr.ndim != 1 or arr.size < 2:
        raise ValueError(f"{name} must be 1D with length >= 2")
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} must be finite")
    return arr
