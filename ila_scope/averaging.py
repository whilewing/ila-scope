"""Spectrum sliding mean over distinct source frames, in the LINEAR power domain.

mean_k = (1/k) * sum_{j in latest k frames} |FFT(x_j * w)[k]|^2,   k <= M
level  = 20*log10(sqrt(mean_k) / (FS_ADC * N * G1))                 (dBFS, absolute)

Not a dB mean, not a complex-IQ mean, no frequency smoothing. The accumulator only advances for a
new SOURCE frame (CSV mtime/size/content identity); polling, re-rendering or re-analysing the same
file never counts twice. Any change of what a bin means (Profile, I/Q columns, bit width, Fs,
decimation/phase, FFT size) or an explicit clear / window / mode change restarts it.

Every published average is a NEW result object built from copied arrays: clearing or reconfiguring
the accumulator never mutates a snapshot that is cached, rendered or on screen.
"""
from __future__ import annotations

import math
import re
from collections import deque
from dataclasses import dataclass
from typing import Any

import numpy as np

from spectrum_core import averaged_result

MAX_WINDOW = 100
DEFAULT_WINDOW = 5
METHOD = "linear_power_mean"
LATENCY_NOTE = ("Average of the latest k of M distinct new frames in linear power, then dBFS: the "
                "display lags a changing signal by up to M frames and dilutes transient or "
                "intermittent spurs. It steadies the estimate of the noise floor; it does not "
                "lower the true noise power.")
_INT = re.compile(r"[0-9]{1,3}")


@dataclass(frozen=True)
class AverageRequest:
    enabled: bool
    window: int


def parse_average(query: dict) -> AverageRequest | None:
    """Strict ``avg`` / ``avg_window`` query parsing. ``None``: the caller did not ask.

    Raises ValueError for anything else invalid, before any state is touched.
    """
    names = [n for n in ("avg", "avg_window") if n in query]
    if not names:
        return None
    for name in names:
        if len(query[name]) != 1:
            raise ValueError(f"{name} must be given exactly once")
    if "avg" not in query:
        raise ValueError("avg_window requires avg")
    flag = query["avg"][0]
    if flag not in ("0", "1"):
        raise ValueError("avg must be 0 or 1")
    window = DEFAULT_WINDOW
    if "avg_window" in query:
        text = query["avg_window"][0]
        if not _INT.fullmatch(text):
            raise ValueError(f"avg_window must be a whole number from 1 to {MAX_WINDOW}")
        window = int(text)
        if not 1 <= window <= MAX_WINDOW:
            raise ValueError(f"avg_window must be a whole number from 1 to {MAX_WINDOW}")
    elif flag == "1":
        raise ValueError("avg=1 requires avg_window")
    return AverageRequest(flag == "1", window)


def disabled_block() -> dict[str, Any]:
    # No null values anywhere in the block: a null would not survive some clients' JSON round trips.
    return {"enabled": False, "window": 1, "count": 1, "method": "single_frame",
            "source_frame_ids": [], "reset_reason": "", "clear_generation": 0}


class SpectrumAverager:
    """Owned by AppState and only touched under its profile_lock."""

    def __init__(self):
        self.frames: deque[tuple[str, np.ndarray]] = deque()
        self.window: int | None = None
        self.config: tuple | None = None
        self.clear_generation = 0
        self.reset_reason: str | None = None
        self.published: tuple | None = None   # (key, result)

    def reset(self, reason: str) -> None:
        self.frames.clear()
        self.config = None
        self.published = None
        self.reset_reason = reason

    def clear(self) -> int:
        self.clear_generation += 1
        self.reset("cleared by user")
        return self.clear_generation

    @staticmethod
    def _what_changed(old: tuple, new: tuple, names: tuple[str, ...]) -> str:
        changed = [n for n, a, b in zip(names, old, new) if a != b]
        return "configuration changed: " + ", ".join(changed)

    CONFIG_FIELDS = ("profile", "csv", "i_col", "q_col", "bits", "fs_hz", "decimation", "phase", "fft_n")

    def observe(self, raw, request: AverageRequest, config: tuple):
        """Return the averaged result for ``raw`` (the newest single frame)."""
        if self.window != request.window:
            self.reset("averaging started" if self.window is None else "window changed")
            self.window = request.window
        if self.config is not None and self.config != config:
            self.reset(self._what_changed(self.config, config, self.CONFIG_FIELDS))
        self.config = config
        key = (raw._frame_token, request.window, self.clear_generation)
        if self.published is not None and self.published[0] == key:
            return self.published[1]
        source_id = raw._source_frame_id
        counted = self.frames and self.frames[-1][0] == source_id
        if raw.power_linear is None:
            raise ValueError("frame has no linear power spectrum")
        candidate = list(self.frames)
        if not counted:
            power = np.array(raw.power_linear, dtype=np.float64, copy=True)
            power.setflags(write=False)
            candidate.append((source_id, power))
            candidate = candidate[-request.window:]
        mean = np.zeros_like(candidate[0][1])
        for _sid, power in candidate:
            mean += power
        mean /= len(candidate)
        if not np.isfinite(mean).all():
            raise ValueError("averaged power is not finite")
        result = averaged_result(raw, mean)
        # Commit only after everything above succeeded.
        self.frames = deque(candidate)
        block = {"enabled": True, "window": request.window, "count": len(candidate),
                 "method": METHOD, "source_frame_ids": [sid for sid, _ in candidate],
                 "reset_reason": self.reset_reason or "", "clear_generation": self.clear_generation,
                 "latency_note": LATENCY_NOTE}
        result._averaging = block
        self.published = (key, result)
        return result
