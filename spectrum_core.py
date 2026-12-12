#!/usr/bin/env python3
"""Core spectrum analysis utilities for Vivado ILA CSV captures.

Key project convention:
- Vivado ILA CSV rows are captured at clk_sys ~= 245.76 MHz.
- rx_decode_data_i/q effective sample rate is 61.44 MSPS.
- Therefore each effective sample appears ~4 times in the CSV; decimate by 4 before FFT.
"""
from __future__ import annotations

import csv
import math
from collections import Counter
from dataclasses import dataclass, asdict, replace
from pathlib import Path
from typing import Iterable, Optional

import numpy as np


I_COL = "rx_decode_data_i_OBUF[15:0]"
Q_COL = "rx_decode_data_q_OBUF[15:0]"
RDY_COL = "rdy"
CLK_COL = "rx_decode_clk_OBUF"

# Prefer common I/Q decode bus probe names;
# ILA probe names can vary across bitstreams;
# if none of these match, load_vivado_ila_csv falls back to the
# first "<prefix>_i[15:0]" / "<prefix>_q[15:0]" pair found in the header.
I_COL_CANDIDATES = (
    "rx_decode_data_i_OBUF[15:0]",
    "rx_decode_data_i[15:0]",
    "iq_ila_i[15:0]",
    "iq_data_i[15:0]",
    "o_dout_i[15:0]",
)
Q_COL_CANDIDATES = (
    "rx_decode_data_q_OBUF[15:0]",
    "rx_decode_data_q[15:0]",
    "iq_ila_q[15:0]",
    "iq_data_q[15:0]",
    "o_dout_q[15:0]",
)


@dataclass
class Marker:
    name: str
    freq_hz: float
    bin_index: int
    power_db_rel: float       # dB relative to peak bin (for backward compat)
    power_dbc: float          # absolute dBFS value (20*log10(|X|/(FS_ADC*N*G1)))
    note: str = ""

    def as_row(self) -> dict:
        d = asdict(self)
        d["freq_mhz"] = self.freq_hz / 1e6
        return d


@dataclass
class SpectrumResult:
    csv_path: str
    fs_hz: float
    raw_rate_hz: float
    raw_rows: int
    sample_count: int
    decimation: int
    hold_rows: float
    hold_ambiguous: bool
    repeat_median: float
    df_hz: float
    main_freq_hz: float
    main_power_db: float
    markers: list[Marker]
    freq_hz: np.ndarray
    spectrum_db_rel: np.ndarray   # dB relative to peak bin
    spectrum_dbfs: np.ndarray     # true dBFS: 20*log10(|X[k]|/(FS_ADC*N*G1))
    i_data: np.ndarray
    q_data: np.ndarray
    # Unnormalised |FFT(x*w)|^2 (fftshift order) and the amplitude that maps it to dBFS
    # (FS_ADC*N*G1). They let a sliding mean be taken in the LINEAR power domain.
    power_linear: Optional[np.ndarray] = None
    dbfs_ref_amplitude: float = 1.0
    exclude_dc_bins: int = 5
    marker_span_bins: int = 2
    num_spurs: int = 1

    def summary(self) -> dict:
        return {
            "csv_path": self.csv_path,
            "fs_hz": self.fs_hz,
            "raw_rate_hz": self.raw_rate_hz,
            "raw_rows": self.raw_rows,
            "sample_count": self.sample_count,
            "decimation": self.decimation,
            "hold_rows": self.hold_rows,
            "hold_ambiguous": self.hold_ambiguous,
            "repeat_median": self.repeat_median,
            "df_hz": self.df_hz,
            "main_freq_hz": self.main_freq_hz,
            "main_freq_mhz": self.main_freq_hz / 1e6,
            "main_power_db": self.main_power_db,
            "markers": [m.as_row() for m in self.markers],
            "i_unique": int(len(np.unique(self.i_data.astype(np.int64)))) if self.i_data.size else 0,
            "q_unique": int(len(np.unique(self.q_data.astype(np.int64)))) if self.q_data.size else 0,
            "i_min": float(np.min(self.i_data)) if self.i_data.size else None,
            "i_max": float(np.max(self.i_data)) if self.i_data.size else None,
            "q_min": float(np.min(self.q_data)) if self.q_data.size else None,
            "q_max": float(np.max(self.q_data)) if self.q_data.size else None,
        }


def _hex_to_signed(value: str, bits: int = 16) -> int:
    value = value.strip()
    # Vivado normally writes HEX without 0x; preserve optional-prefix support.
    digits = value[2:] if value.lower().startswith("0x") else value
    if not digits or any(c not in "0123456789abcdefABCDEF" for c in digits):
        raise ValueError(f"Expected a non-empty HEX sample, got {value!r}")
    v = int(digits, 16)
    sign = 1 << (bits - 1)
    full = 1 << bits
    if v >= full:
        raise ValueError(f"HEX sample {value!r} exceeds {bits}-bit width")
    return v - full if (v & sign) else v


def load_vivado_ila_csv(
    path: str | Path,
    i_col: str | None = None,
    q_col: str | None = None,
    bits: int = 16,
) -> tuple[np.ndarray, np.ndarray, dict[str, np.ndarray]]:
    """Load I/Q pair from Vivado ILA CSV.

    Vivado CSV format:
      row 0: header
      optional next row: radix/type metadata (prefixed or bare type labels)
      remaining rows: data; malformed or missing I/Q samples are rejected

    Column selection (P1 Profile-driven):
      - If i_col/q_col are both given, they are used verbatim and a missing
        column raises ValueError naming the column (feeds the self-check
        "column layer" red light instead of a bare 500).
      - Otherwise the legacy candidate-table + "<prefix>_i[15:0]" fallback
        applies (backward compatible with existing callers/tests).
    """
    path = Path(path)
    with path.open(newline="", encoding="utf-8-sig") as f:
        try:
            rows = list(csv.reader(f, strict=True))
        except csv.Error as exc:
            raise ValueError(f"Malformed CSV {path}: {exc}") from exc
    if len(rows) < 2:
        raise ValueError(f"CSV too short: {path}")
    header = rows[0]
    if i_col is not None or q_col is not None:
        # Explicit (Profile) mode: use verbatim, name the missing column.
        if not i_col or not q_col:
            raise ValueError(
                f"Both i_col and q_col must be given together. Got: {header}"
            )
        for label, col in (("i_col", i_col), ("q_col", q_col)):
            if col not in header:
                raise ValueError(
                    f"CSV missing {label} {col!r}. Found: {header}"
                )
    else:
        i_col = next((c for c in I_COL_CANDIDATES if c in header), None)
        q_col = next((c for c in Q_COL_CANDIDATES if c in header), None)
        if i_col is None or q_col is None:
            # Fallback for ILA probe renames: accept any "<prefix>_i[15:0]" column
            # whose matching "<prefix>_q[15:0]" exists in the same header.
            for name in header:
                if name.endswith("_i[15:0]"):
                    partner = name[: -len("_i[15:0]")] + "_q[15:0]"
                    if partner in header:
                        i_col, q_col = name, partner
                        break
        if i_col is None or q_col is None:
            raise ValueError(
                f"CSV does not contain expected I/Q columns. Found: {header}"
            )
    if not (1 <= int(bits) <= 32):
        raise ValueError(f"bits must be in 1..32, got {bits!r}")
    bits = int(bits)
    # Only skip recognized metadata immediately after the header. In particular,
    # a normal first data row must not be dropped just because it is row 1.
    labels = [cell.strip().lower() for cell in rows[1]]
    radix_names = {"unsigned", "signed", "hex", "binary", "octal", "decimal", "ascii"}
    metadata_row = len(labels) == len(header) and all(
        label == "radix" or label.removeprefix("radix - ").strip() in radix_names
        for label in labels
    )
    data_start = 2 if metadata_row else 1
    if len(rows) <= data_start:
        raise ValueError(f"CSV contains no data samples: {path}")
    records = []
    i_values: list[int] = []
    q_values: list[int] = []
    for row_number, row in enumerate(rows[data_start:], start=data_start + 1):
        if len(row) != len(header):
            raise ValueError(
                f"CSV row {row_number} has {len(row)} fields; expected {len(header)}"
            )
        record = dict(zip(header, row))
        for column, values in ((i_col, i_values), (q_col, q_values)):
            try:
                values.append(_hex_to_signed(record[column], bits))
            except ValueError as exc:
                raise ValueError(f"CSV row {row_number}, column {column!r}: {exc}") from exc
        records.append(record)
    i = np.array(i_values, dtype=np.float64)
    q = np.array(q_values, dtype=np.float64)
    extra: dict[str, np.ndarray] = {}
    if RDY_COL in header:
        extra[RDY_COL] = np.array([int(r[RDY_COL], 16) for r in records], dtype=np.int8)
    if CLK_COL in header:
        extra[CLK_COL] = np.array([int(r[CLK_COL], 16) for r in records], dtype=np.int8)
    return i, q, extra


def estimate_hold_rows(
    i_raw: np.ndarray, q_raw: np.ndarray, max_rows: int = 20000
) -> tuple[float, bool]:
    """Modal exact run length of identical (I,Q) rows, i.e. the data period.

    A continuous ILA capture runs at the core clock while the decoded I/Q only
    updates once per data period (e.g. 120 rows at 384 MHz = 3.2 MSPS). Taking
    every 20th row of a 120-row hold still yields *six* samples per data point,
    so an FFT on a 19.2 MSPS axis shows the zero-order-hold images of the
    3.2 MSPS stream as -22 dBFS "spurs" at 3.2 MHz ± f. Deriving the decimation
    (and therefore Fs) from the measured hold removes them.

    Returns (hold, ambiguous). ambiguous=True when the two most common run
    lengths are close in count (e.g. an alternating 20/100 pattern), which means
    the stream is not uniformly held and no single D can be trusted.
    """
    n = min(max_rows, i_raw.size)
    if n < 2:
        return 1.0, False
    runs: list[int] = []
    last_i = i_raw[0]
    last_q = q_raw[0]
    count = 1
    for k in range(1, n):
        if i_raw[k] == last_i and q_raw[k] == last_q:
            count += 1
        else:
            runs.append(count)
            count = 1
            last_i = i_raw[k]
            last_q = q_raw[k]
    runs.append(count)
    if not runs:
        return 1.0, False
    counts = Counter(runs)
    ranked = counts.most_common(2)
    hold = float(ranked[0][0])
    ambiguous = len(ranked) > 1 and ranked[1][1] >= 0.5 * ranked[0][1]
    return hold, ambiguous


def estimate_repeat_factor(z: np.ndarray, max_rows: int = 10000) -> float:
    """Estimate exact run-length repetition in ILA rows (legacy helper)."""
    if z.size < 2:
        return 1.0
    x = z[: min(max_rows, z.size)]
    runs: list[int] = []
    last = x[0]
    count = 1
    for v in x[1:]:
        if v == last:
            count += 1
        else:
            runs.append(count)
            last = v
            count = 1
    runs.append(count)
    return float(np.median(runs)) if runs else 1.0


def decimate_repeated_samples(
    i_raw: np.ndarray,
    q_raw: np.ndarray,
    decimation: int | str = 4,
    phase: int = 0,
) -> tuple[np.ndarray, np.ndarray, int, float]:
    """Convert clk_sys-rate ILA rows to effective data-rate samples.

    decimation='auto' rounds the median exact run length to the nearest integer.
    """
    z_raw = i_raw + 1j * q_raw
    repeat_median = estimate_repeat_factor(z_raw)
    if decimation == "auto":
        dec = max(1, int(round(repeat_median)))
    else:
        dec = int(decimation)
    phase = int(phase) % max(dec, 1)
    return i_raw[phase::dec], q_raw[phase::dec], dec, repeat_median


def _power_db(power: float) -> float:
    return 10.0 * math.log10(max(float(power), 1e-300))


def _integrated_power(power: np.ndarray, idx: int, span_bins: int) -> float:
    lo = max(0, idx - span_bins)
    hi = min(power.size, idx + span_bins + 1)
    return float(np.sum(power[lo:hi]))


def build_markers(
    freq: np.ndarray,
    power: np.ndarray,
    dbfs: np.ndarray,
    exclude_dc_bins: int = 5,
    marker_span_bins: int = 2,
    num_spurs: int = 1,
) -> tuple[int, list[Marker], float]:
    """Main/Image/DC/Spur markers of one (possibly averaged) linear-power spectrum.

    ``power`` is |X|^2 per bin and ``dbfs`` the matching absolute dBFS; both are
    fftshift-ordered. Returns (main bin index, markers, integrated main power in dB).
    """
    n = int(power.size)
    center = n // 2
    mask = np.ones(n, dtype=bool)
    lo = max(0, center - exclude_dc_bins)
    hi = min(n, center + exclude_dc_bins + 1)
    mask[lo:hi] = False
    main_idx = int(np.where(mask)[0][np.argmax(power[mask])])

    main_power = _integrated_power(power, main_idx, marker_span_bins)
    main_power_db = _power_db(main_power)

    # Image is the bin nearest to -f_main.
    image_idx = int(np.argmin(np.abs(freq + freq[main_idx])))
    image_power = _integrated_power(power, image_idx, marker_span_bins)
    image_power_db = _power_db(image_power)

    dc_power = _integrated_power(power, center, marker_span_bins)
    dc_power_db = _power_db(dc_power)

    # Top N spurs excluding main/image/DC neighborhoods.
    spur_exclude_span = marker_span_bins * 2
    spur_mask = np.ones(n, dtype=bool)
    for idx in (center, main_idx, image_idx):
        lo = max(0, idx - spur_exclude_span)
        hi = min(n, idx + spur_exclude_span + 1)
        spur_mask[lo:hi] = False
    spur_markers: list[Marker] = []
    for spur_rank in range(num_spurs):
        candidates = np.where(spur_mask)[0]
        if candidates.size == 0:
            break
        best = int(candidates[np.argmax(power[candidates])])
        sp = _integrated_power(power, best, marker_span_bins)
        sp_db = _power_db(sp)
        sname = f"Spur {spur_rank+1}" if num_spurs > 1 else "Largest Spur"
        spur_markers.append(Marker(
            sname, float(freq[best]), best - center,
            sp_db - main_power_db, float(dbfs[best]),
            f"#{spur_rank+1} spur" if num_spurs > 1 else "excludes main/image/DC"
        ))
        # Exclude this spur's neighborhood so subsequent spurs are distinct.
        lo = max(0, best - spur_exclude_span)
        hi = min(n, best + spur_exclude_span + 1)
        spur_mask[lo:hi] = False

    # Absolute dBFS at each marker bin (peak bin, not integrated power)
    main_dbfs  = float(dbfs[main_idx])
    image_dbfs = float(dbfs[image_idx])
    dc_dbfs    = float(dbfs[center])

    markers = [
        Marker("Main",         float(freq[main_idx]),  main_idx  - center, main_dbfs,                   main_dbfs,  "largest non-DC tone"),
        Marker("Image",        float(freq[image_idx]), image_idx - center, image_power_db - main_power_db, image_dbfs, "mirror of main"),
        Marker("DC",           0.0,                    0,                  dc_power_db    - main_power_db, dc_dbfs,    "integrated around DC"),
    ] + spur_markers
    return main_idx, markers, main_power_db


def analyze_csv(
    csv_path: str | Path,
    fs_hz: float = 61.44e6,
    decimation: int | str = 4,
    phase: int = 0,
    window: str = "hann",
    exclude_dc_bins: int = 5,
    marker_span_bins: int = 2,
    max_fft_points: Optional[int] = None,
    num_spurs: int = 1,
    i_col: str | None = None,
    q_col: str | None = None,
    bits: int = 16,
    raw_rate_hz: float | None = None,
) -> SpectrumResult:
    i_raw, q_raw, _extra = load_vivado_ila_csv(csv_path, i_col=i_col, q_col=q_col, bits=bits)
    hold_rows, hold_ambiguous = estimate_hold_rows(i_raw, q_raw)
    if str(decimation).strip().lower() == "auto":
        # Fs follows the measured data period; see estimate_hold_rows docstring.
        dec = max(1, int(round(hold_rows)))
        if raw_rate_hz:
            fs_hz = float(raw_rate_hz) / dec
    else:
        dec = int(decimation)
    raw_rate = float(raw_rate_hz) if raw_rate_hz else float(fs_hz) * max(dec, 1)
    i, q, dec, repeat_median = decimate_repeated_samples(i_raw, q_raw, dec, phase)
    z = i + 1j * q
    if max_fft_points is not None and z.size > max_fft_points:
        z = z[:max_fft_points]
        i = i[:max_fft_points]
        q = q[:max_fft_points]
    if z.size < 16:
        raise ValueError("Not enough samples after decimation")

    x = z.copy()  # preserve DC component
    n = x.size
    if window.lower() in {"hann", "hanning"}:
        w = np.hanning(n)
    elif window.lower() in {"rect", "rectangular", "none"}:
        w = np.ones(n)
    else:
        raise ValueError(f"Unsupported window: {window}")

    xw = x * w
    fft = np.fft.fftshift(np.fft.fft(xw))
    freq = np.fft.fftshift(np.fft.fftfreq(n, d=1.0 / fs_hz))
    power = np.abs(fft) ** 2
    spectrum_db = 10.0 * np.log10(power + 1e-300)

    # --- True dBFS (dB relative to full scale) ---
    # Full-scale complex sine uses the configured signed positive endpoint.
    # A signed 1-bit code has only {-1, 0}; use its unit negative magnitude.
    # FFT coherent gain for the Hann window: G1 = sum(w)/N ≈ 0.5
    # dBFS[k] = 20*log10(|X[k]| / (FS_ADC * N * G1))
    G1 = float(np.sum(w)) / n  # Hann coherent gain ≈ 0.5
    FS_ADC = float(max(1, (1 << (int(bits) - 1)) - 1))
    dbfs = 20.0 * np.log10(np.abs(fft) / (FS_ADC * n * G1) + 1e-30)

    main_idx, markers, main_power_db = build_markers(
        freq, power, dbfs, exclude_dc_bins=exclude_dc_bins,
        marker_span_bins=marker_span_bins, num_spurs=num_spurs)

    spectrum_db_rel = spectrum_db - np.max(spectrum_db)
    return SpectrumResult(
        csv_path=str(csv_path),
        fs_hz=float(fs_hz),
        raw_rate_hz=float(raw_rate),
        raw_rows=int(i_raw.size),
        sample_count=int(n),
        decimation=int(dec),
        hold_rows=float(hold_rows),
        hold_ambiguous=bool(hold_ambiguous),
        repeat_median=float(repeat_median),
        df_hz=float(fs_hz / n),
        main_freq_hz=float(freq[main_idx]),
        main_power_db=float(main_power_db),
        markers=markers,
        freq_hz=freq,
        spectrum_db_rel=spectrum_db_rel,
        spectrum_dbfs=dbfs,
        i_data=i,
        q_data=q,
        power_linear=power,
        dbfs_ref_amplitude=float(FS_ADC * n * G1),
        exclude_dc_bins=int(exclude_dc_bins),
        marker_span_bins=int(marker_span_bins),
        num_spurs=int(num_spurs),
    )


def averaged_result(base: SpectrumResult, mean_power: np.ndarray) -> SpectrumResult:
    """A new result whose spectrum is ``mean_power`` (mean of per-bin LINEAR powers) in dBFS.

    Everything that is not a spectrum quantity (I/Q, Fs, N, decimation, hold, paths) is taken
    unchanged from the newest single frame ``base``. No array of ``base`` is modified or shared
    with the returned spectrum.
    """
    if base.power_linear is None or mean_power.shape != base.power_linear.shape:
        raise ValueError("averaged power does not match the frame's FFT grid")
    power = np.array(mean_power, dtype=np.float64, copy=True)
    dbfs = 20.0 * np.log10(np.sqrt(power) / base.dbfs_ref_amplitude + 1e-30)
    spectrum_db = 10.0 * np.log10(power + 1e-300)
    main_idx, markers, main_power_db = build_markers(
        base.freq_hz, power, dbfs, exclude_dc_bins=base.exclude_dc_bins,
        marker_span_bins=base.marker_span_bins, num_spurs=base.num_spurs)
    return replace(
        base,
        main_freq_hz=float(base.freq_hz[main_idx]),
        main_power_db=float(main_power_db),
        markers=markers,
        spectrum_db_rel=spectrum_db - np.max(spectrum_db),
        spectrum_dbfs=dbfs,
        power_linear=power,
    )


if __name__ == "__main__":
    import argparse
    import json

    ap = argparse.ArgumentParser(description="Analyze Vivado ILA CSV spectrum")
    ap.add_argument("csv")
    ap.add_argument("--fs", type=float, default=61.44e6)
    ap.add_argument("--decimation", default="4")
    ap.add_argument("--phase", type=int, default=0)
    args = ap.parse_args()
    dec: int | str = "auto" if args.decimation == "auto" else int(args.decimation)
    res = analyze_csv(args.csv, fs_hz=args.fs, decimation=dec, phase=args.phase)
    print(json.dumps(res.summary(), indent=2, ensure_ascii=False))
