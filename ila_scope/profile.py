#!/usr/bin/env python3
"""Profile load + validate + header check (P1: pure data, no hardware).

A Profile is one YAML file per chip/setup. The software knows nothing about
chips — everything variable lives here. P1 fields (all user-editable via UI):

  name, bitstream (record-only in P1), ltx, jtag_serial, device, ila_name,
  expect_vio, expect_ila, probes{i:{column,bits}, q:{column,bits}},
  schema_version=2, points, ila_sample_rate_hz (raw ILA/CSV row rate),
  decimation, trigger{mode[, probe, value]}

Legacy fs_hz is the post-decimation analysis rate, not the raw row rate.
"""
from __future__ import annotations

from copy import deepcopy
import math
from pathlib import Path
from typing import Any

import yaml

TRIGGER_MODES = ("immediate", "value")
# Capture Setup (storage qualification) is independent of the trigger: with
# "conditional" the ILA stores only samples where the capture condition holds
# (e.g. rx1_decode_clk rising), so 16384 stored points can span 853 us instead
# of 42.7 us. "continuous" stores every ILA clock sample (20x repeats at 384M
# for a 19.2M data stream). The customer chooses; the software never guesses.
CAPTURE_MODES = ("continuous", "conditional")
MAX_PROFILE_BYTES = 1024 * 1024
MAX_PROFILE_DEPTH = 64


def _finite_positive(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value) and value > 0
    except OverflowError:
        return False


def _positive_int(value: Any) -> bool:
    return type(value) is int and value >= 1


def _check_profile_tree(profile: dict[str, Any]) -> None:
    """Reject recursive aliases/deep graphs without expanding shared aliases."""
    active: set[int] = set()
    visited: set[int] = set()

    def visit(value: Any, depth: int) -> None:
        if depth > MAX_PROFILE_DEPTH:
            raise ValueError("profile nesting exceeds 64 levels")
        if not isinstance(value, (dict, list, tuple, set)):
            return
        identity = id(value)
        if identity in active:
            raise ValueError("profile must not contain recursive YAML aliases")
        if identity in visited:
            return
        active.add(identity)
        children = value.values() if isinstance(value, dict) else value
        for child in children:
            visit(child, depth + 1)
        active.remove(identity)
        visited.add(identity)

    visit(profile, 0)


def normalize_profile(profile: dict[str, Any]) -> dict[str, Any]:
    """Return a deep-copied v2 profile; legacy fs_hz was the analysis rate."""
    if not isinstance(profile, dict):
        raise ValueError("profile must be a mapping")
    if profile.get("schema_version") == 4:
        from .scope_profile import normalize_scope
        return normalize_scope(profile)
    version = profile.get("schema_version", 1)
    if type(version) is not int or version not in (1, 2):
        raise ValueError("schema_version must be 1 (legacy) or 2")
    _check_profile_tree(profile)
    normalized = deepcopy(profile)
    normalized["schema_version"] = 2
    if "ila_name" not in normalized:
        normalized["ila_name"] = "hw_ila_1"
    elif isinstance(normalized["ila_name"], str):
        normalized["ila_name"] = normalized["ila_name"].strip() or "hw_ila_1"
    if version == 1 and "ila_sample_rate_hz" not in normalized and "fs_hz" in normalized:
        legacy_fs = normalized["fs_hz"]
        dec = normalized.get("decimation")
        if not _finite_positive(legacy_fs):
            raise ValueError("fs_hz (legacy analysis rate) must be a finite positive number")
        if not _positive_int(dec):
            raise ValueError("decimation must be int >= 1")
        try:
            raw_fs = legacy_fs * dec
        except OverflowError as exc:
            raise ValueError("ila_sample_rate_hz migration overflow") from exc
        if not _finite_positive(raw_fs):
            raise ValueError("ila_sample_rate_hz migration must be finite and positive")
        normalized["ila_sample_rate_hz"] = raw_fs
        normalized["_rate_migration_warning"] = (
            "Legacy fs_hz was the post-decimation analysis rate; migrated "
            "ila_sample_rate_hz = fs_hz * decimation. Confirm the raw ILA/CSV "
            "row rate and explicitly save this profile."
        )
    normalized.pop("fs_hz", None)
    return normalized


def _effective_rate(raw_fs: Any, dec: Any) -> float:
    if not _finite_positive(raw_fs):
        raise ValueError("ila_sample_rate_hz must be a finite positive number")
    if not _positive_int(dec):
        raise ValueError("decimation must be int >= 1")
    try:
        result = raw_fs / dec
    except OverflowError as exc:
        raise ValueError("effective_fs_hz cannot be represented as a finite positive number") from exc
    if not _finite_positive(result):
        raise ValueError("effective_fs_hz must be a finite positive number")
    return result


def effective_fs_hz(profile: dict[str, Any], decimation: int | None = None) -> float:
    """Return the analysis rate (raw ILA/CSV row rate divided by D)."""
    normalized = normalize_profile(profile)
    dec = normalized.get("decimation") if decimation is None else decimation
    return _effective_rate(normalized.get("ila_sample_rate_hz"), dec)


def capture_mode(profile: dict[str, Any]) -> str:
    cap = profile.get("capture")
    if not isinstance(cap, dict):
        return "continuous"
    mode = str(cap.get("mode", "continuous")).strip().lower()
    return mode if mode in CAPTURE_MODES else "continuous"


def data_rate_hz(profile: dict[str, Any]) -> float | None:
    """Signal sample rate (one sample per data clock).

    Explicit capture.data_rate_hz wins; otherwise fall back to the continuous
    configuration's raw/decimation ratio, which is exactly the data clock when
    the ILA oversamples a 1/N data stream.
    """
    cap = profile.get("capture")
    cap = cap if isinstance(cap, dict) else {}
    explicit = cap.get("data_rate_hz")
    if _finite_positive(explicit):
        return float(explicit)
    raw = profile.get("ila_sample_rate_hz")
    dec = profile.get("decimation")
    if _finite_positive(raw) and _positive_int(dec):
        return float(raw) / int(dec)
    return None


def is_auto_decimation(value: Any) -> bool:
    return isinstance(value, str) and value.strip().lower() == "auto"


def analysis_params(
    profile: dict[str, Any], decimation: int | str | None = None
) -> tuple[float | None, int | str, list[str]]:
    """(fs_hz | None, decimation, notes) used for the FFT / time axis.

    "auto" (default) derives D and Fs from the *measured* hold length of the
    captured rows: a 384 MHz ILA clock with decode data updated every 120 rows
    is a 3.2 MSPS stream, so D=120. A fixed D=20 would keep six samples per data
    point and draw the zero-order-hold images (3.2 MHz ± f) as -22 dBFS spurs.
    With auto, fs_hz is None until the CSV has been measured.
    """
    cfg: Any = profile.get("decimation", "auto") if decimation is None else decimation
    if is_auto_decimation(cfg):
        return None, "auto", ["D=auto：按 CSV 实测保持长度确定抽取与 Fs"]
    dec = int(cfg)
    if not _positive_int(dec):
        raise ValueError("decimation must be int >= 1 or 'auto'")
    raw = profile.get("ila_sample_rate_hz")
    if _finite_positive(raw):
        return float(raw) / dec, dec, []
    return None, dec, []


def parse_profile_text(text: str) -> dict[str, Any]:
    """Parse bounded safe YAML and normalize; incomplete legacy files can load."""
    if not isinstance(text, str):
        raise ValueError("profile text must be a UTF-8 string")
    if len(text.encode("utf-8")) > MAX_PROFILE_BYTES:
        raise ValueError("profile size exceeds 1 MiB")
    try:
        data = yaml.safe_load(text)
    except (yaml.YAMLError, RecursionError) as exc:
        raise ValueError(f"invalid profile YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("profile must be a YAML mapping")
    return normalize_profile(data)


def load_profile(path: str | Path) -> dict[str, Any]:
    """Load at most 1 MiB of UTF-8 YAML and normalize without full validation."""
    with open(path, "rb") as f:
        raw = f.read(MAX_PROFILE_BYTES + 1)
    if len(raw) > MAX_PROFILE_BYTES:
        raise ValueError("profile size exceeds 1 MiB")
    return parse_profile_text(raw.decode("utf-8"))


def validate_profile(p: dict[str, Any]) -> list[str]:
    if isinstance(p, dict) and p.get("schema_version") == 4:
        try:
            from .scope_profile import normalize_scope
            normalize_scope(p)
            return []
        except (ValueError, TypeError, KeyError) as exc:
            return [str(exc)]
    errs: list[str] = []
    if not isinstance(p, dict):
        return ["profile must be a mapping"]
    try:
        rate_profile = normalize_profile(p)
    except ValueError as exc:
        errs.append(str(exc))
        rate_profile = {}
    if not str(p.get("name", "")).strip():
        errs.append("name is required")
    bitstream = str(p.get("bitstream", "") or "").strip()
    if bitstream and not bitstream.lower().endswith(".bit"):
        errs.append("bitstream must end with .bit (P1: record-only)")
    if not str(p.get("ltx", "") or "").strip():
        errs.append("ltx is required")
    elif not str(p["ltx"]).lower().endswith(".ltx"):
        errs.append("ltx must end with .ltx")
    ila_name = p.get("ila_name", "hw_ila_1")
    if not isinstance(ila_name, str) or not ila_name.strip():
        errs.append("ila_name must be a non-empty string")
    freq = p.get("jtag_freq_hz")
    if freq is not None and (isinstance(freq, bool) or not isinstance(freq, int)
                             or not 0 <= freq <= 200_000_000):
        errs.append("jtag_freq_hz must be an integer 0..200000000 (0 = leave the cable setting alone)")

    probes = p.get("probes")
    if not isinstance(probes, dict):
        errs.append("probes.i/q are required")
    else:
        cols = {}
        widths = {}
        for ch in ("i", "q"):
            spec = probes.get(ch)
            if not isinstance(spec, dict):
                errs.append(f"probes.{ch} must be {{column, bits}}")
                continue
            col = str(spec.get("column", "") or "").strip()
            bits = spec.get("bits")
            if not col:
                errs.append(f"probes.{ch}.column is required")
            if type(bits) is not int or not (1 <= bits <= 32):
                errs.append(f"probes.{ch}.bits must be int in 1..32")
            else:
                widths[ch] = bits
            cols[ch] = col
        if cols.get("i") and cols["i"] == cols.get("q"):
            errs.append("probes.i.column and probes.q.column must differ")
        if "i" in widths and "q" in widths and widths["i"] != widths["q"]:
            errs.append("probes.i.bits and probes.q.bits must match (mixed I/Q widths are not supported)")

    points = p.get("points")
    if not _positive_int(points):
        errs.append("points must be a positive int (ILA-depth bound, checked at capture)")

    fs = rate_profile.get("ila_sample_rate_hz")
    if not _finite_positive(fs):
        errs.append("ila_sample_rate_hz must be a finite positive number")

    dec = p.get("decimation")
    if is_auto_decimation(dec):
        pass  # Fs comes from the measured hold; resolved at analysis time
    elif not _positive_int(dec):
        errs.append("decimation must be int >= 1 or 'auto'")
    elif _finite_positive(fs):
        try:
            _effective_rate(fs, dec)
        except ValueError as exc:
            errs.append(str(exc))

    trig = p.get("trigger", {"mode": "immediate"})
    if not isinstance(trig, dict):
        errs.append("trigger must be a mapping")
    else:
        mode = str(trig.get("mode", "immediate")).strip().lower()
        if mode not in TRIGGER_MODES:
            errs.append(f"trigger.mode must be one of {TRIGGER_MODES} (P1)")
        if mode == "value" and not str(trig.get("probe", "") or "").strip():
            errs.append("trigger.probe is required for value mode")

    cap = p.get("capture", {"mode": "continuous"})
    if not isinstance(cap, dict):
        errs.append("capture must be a mapping")
    else:
        cap_mode = str(cap.get("mode", "continuous")).strip().lower()
        if cap_mode not in CAPTURE_MODES:
            errs.append(f"capture.mode must be one of {CAPTURE_MODES}")
        if cap_mode == "conditional" and not str(cap.get("probe", "") or "").strip():
            errs.append("capture.probe is required for conditional capture")
        cond = str(cap.get("condition", "AND")).strip().upper()
        if cond not in ("AND", "OR"):
            errs.append("capture.condition must be AND or OR")

    for key in ("expect_vio", "expect_ila"):
        if key in p and p[key] is not None:
            if type(p[key]) is not int or p[key] < 0:
                errs.append(f"{key} must be int >= 0")
    return errs


def check_header(p: dict[str, Any], header: list[str]) -> list[str]:
    """Return missing-column errors for a Vivado CSV header (offline-safe)."""
    missing: list[str] = []
    try:
        probes = p.get("probes", {})
        for ch in ("i", "q"):
            col = str(probes.get(ch, {}).get("column", ""))
            if col and col not in header:
                missing.append(f"probes.{ch}.column {col!r} not in CSV header")
    except Exception as e:  # never crash the check path
        missing.append(f"header check failed: {e!r}")
    return missing
