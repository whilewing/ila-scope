#!/usr/bin/env python3
"""ILA Scope 0.6.2 multi-source/channel application (self-contained).

Default UI: source/channel configuration, per-channel spectrum and waveform,
shared selected-channel EVM, health and serial JTAG ownership.
Legacy single-channel APIs remain available to direct AppState callers.

Run (Windows host next to Vivado):
  python -m ila_scope.app --profile profiles/example_iq.yaml
Starts the service AND opens the browser automatically (no URL typing).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
from collections import OrderedDict, deque
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import uuid4
import json
import math
import os
import ntpath
import re
import socket
import statistics
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import yaml
from numpy import hanning

from spectrum_core import analyze_csv

from .averaging import SpectrumAverager, disabled_block, parse_average
from .health import HealthChecker, LAYER_DEFS, hw_server_check
from .measurements import (NOISE_BAND_POWER_FORMULA, NOISE_DENSITY_DBC_FORMULA,
                           NOISE_DENSITY_FORMULA, NOISE_SCOPE_NOTE, delta_marker,
                           noise_marker, normal_marker, window_enbw_hz)
from .plotting import choose_ylim, make_plot_with_metadata
from .profile import (analysis_params, capture_mode, data_rate_hz,
                      effective_fs_hz, normalize_profile, validate_profile)
from .supervisor import Supervisor, parse_hw_url
from .transient import parse_bounds
from .profile_io import (clean_profile, import_profile_text, load_remembered_profile,
                         remember_profile, save_profile_file)
from .version import APP_VERSION
from .file_identity import file_identity, read_stable_file

DEFAULT_PORT = 8791


def profile_analyze_kwargs(profile: dict[str, Any], decimation: int | str | None = None) -> dict[str, Any]:
    profile = normalize_profile(profile)
    probes = profile.get("probes", {})
    fs_hz, dec, _notes = analysis_params(profile, decimation)
    return {
        "fs_hz": fs_hz,
        "decimation": dec,
        "i_col": str(probes.get("i", {}).get("column", "")) or None,
        "q_col": str(probes.get("q", {}).get("column", "")) or None,
        "bits": int(probes.get("i", {}).get("bits", 16)),
        "num_spurs": int(profile.get("num_spurs", 3)),
    }


def plot_options(profile: dict[str, Any], query: dict) -> dict[str, Any]:
    display = profile.get("display", {})
    if not isinstance(display, dict):
        display = {}
    mode = str(query.get("yscale", [display.get("y_scale", "auto")])[0])
    lower = upper = None
    if mode == "manual":
        lower = float(query.get("ymin", [display.get("y_min_dbfs", -180)])[0])
        upper = float(query.get("ymax", [display.get("y_max_dbfs", 10)])[0])
    choose_ylim([], mode=mode, ymin=lower, ymax=upper)
    return {"y_scale": mode, "y_min": lower, "y_max": upper}


RENDER_CACHE_LIMIT = 8
RENDER_FIELDS = ("y_scale", "y_min", "y_max", "time_start_us", "time_end_us",
                 "waveform_y_min", "waveform_y_max")


def _canonical(value: float | None) -> float | None:
    # 0.0 + -0.0 == 0.0: one spelling per number, so equal requests share a key.
    return None if value is None else float(value) + 0.0


SPECTRUM_PARAMS = ("yscale", "ymin", "ymax")
TRANSIENT_PARAMS = ("time_start_us", "time_end_us", "waveform_y_min", "waveform_y_max")
_DECIMAL = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def single_param(query: dict, name: str, *, required: bool = False) -> str | None:
    """The one non-empty value of ``name`` (``query`` must keep blank values)."""
    values = query.get(name)
    if values is None:
        if required:
            raise ValueError(f"{name} is required")
        return None
    if len(values) != 1:
        raise ValueError(f"{name} must be given exactly once")
    if not values[0]:
        raise ValueError(f"{name} must not be empty")
    return values[0]


def _decimal(text: str, name: str) -> float:
    # float() alone would also take nan/inf, 1_0 and padded text.
    if not _DECIMAL.fullmatch(text):
        raise ValueError(f"{name} must be a finite decimal number")
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"{name} must be a finite decimal number")
    return value


def reject_unknown(query: dict, allowed: tuple[str, ...]) -> None:
    extra = sorted(set(query) - set(allowed) - {"_"})
    if extra:
        raise ValueError("Unsupported parameter(s) for a read-only view: " + ", ".join(extra))


def view_options(profile: dict[str, Any], query: dict, *, strict: bool) -> dict[str, Any]:
    """Canonical render options: spectrum Y contract plus the transient view.

    ``query`` keeps blank values. ``strict`` (the read-only view API) refuses
    blank/repeated parameters; the legacy plot path keeps ignoring blank
    spectrum settings. Transient parameters are strict on both paths.
    """
    if strict:
        for name in SPECTRUM_PARAMS:
            single_param(query, name)
        spectrum_query = query
    else:
        spectrum_query = {k: [v for v in query[k] if v] for k in SPECTRUM_PARAMS
                          if any(query.get(k, ()))}
    options = plot_options(profile, spectrum_query)
    raw = {name: single_param(query, name) for name in TRANSIENT_PARAMS}
    values = {name: None if text is None else _decimal(text, name)
              for name, text in raw.items()}
    time = parse_bounds(values["time_start_us"], values["time_end_us"], "Time range")
    wave = parse_bounds(values["waveform_y_min"], values["waveform_y_max"], "Waveform Y")
    if wave is not None and not math.isfinite(wave[1] - wave[0]):
        raise ValueError("Waveform Y range is too large")
    options["time_start_us"], options["time_end_us"] = time or (None, None)
    options["waveform_y_min"], options["waveform_y_max"] = wave or (None, None)
    for name in RENDER_FIELDS[1:]:
        options[name] = _canonical(options[name])
    return options


@dataclass(frozen=True)
class RenderArtifact:
    """One PNG and the axes geometry of the Figure that produced it."""
    render_token: str
    frame_token: str
    key: tuple
    png: bytes
    metadata: dict
    options: dict


def compute_warnings(summary: dict[str, Any], profile: dict[str, Any]) -> list[str]:
    """Reasonableness guards: warn-only, never block viewing."""
    warnings: list[str] = []
    expected = profile.get("points")
    if isinstance(expected, int) and summary.get("raw_rows") != expected:
        warnings.append(
            f"行数 {summary.get('raw_rows')} ≠ Profile 点数 {expected}："
            "ILA 深度不匹配，请调小点数（采集数据可能不完整）")
    if summary.get("i_unique", -1) == 0 or (
            summary.get("i_min") == 0 and summary.get("i_max") == 0
            and summary.get("q_min") == 0 and summary.get("q_max") == 0):
        warnings.append("全零数据：检查时钟/复位/触发")
    elif isinstance(summary.get("i_unique"), int) and summary["i_unique"] <= 2:
        warnings.append(f"恒值数据 (I unique={summary['i_unique']})：检查时钟/复位/触发")
    rep = summary.get("repeat_median") or 1.0
    hold = float(summary.get("hold_rows") or 1.0)
    dec = int(summary.get("decimation") or 1)
    fs = float(summary.get("fs_hz") or 0.0)
    if hold > 1.5 and abs(hold - dec) > 0.5:
        data_rate = fs / max(dec, 1) * hold
        warnings.append(
            f"实测每 {hold:.0f} 行才更新一次数据（约 {data_rate / 1e6:.2f} MSPS），"
            f"当前 D={dec} 会在同一数据点上取 {hold / max(dec, 1):.1f} 次，"
            "零阶保持镜像会被画成假杂散；建议抽取选 auto")
    elif summary.get("hold_ambiguous"):
        warnings.append(
            f"实测保持长度不唯一（示例 {hold:.0f} 行）：数据不是均匀保持，"
            "抽取结果取决于相位，请核对探针/通道或改用条件采集")
    _fs, _dec, notes = analysis_params(profile)
    warnings.extend(notes)
    return warnings


def open_browser(url: str) -> bool:
    """Best-effort auto-open. WSL: ask Windows to open it. Else: webbrowser."""
    try:
        ver = Path("/proc/version")
        if ver.exists() and "microsoft" in ver.read_text().lower():
            import subprocess
            subprocess.run(
                ["/mnt/c/Windows/System32/cmd.exe", "/d", "/c", "start", url],
                timeout=15, check=False)
            return True
    except Exception:
        pass
    try:
        import webbrowser
        webbrowser.open(url, new=2)
        return True
    except Exception:
        return False


class ScopeHTTPServer(ThreadingHTTPServer):
    """One process per endpoint, including Windows with legacy listeners."""
    allow_reuse_port = False

    def server_bind(self):
        if os.name == "nt":
            # HTTPServer enables SO_REUSEADDR. On Windows that can silently
            # share a live legacy listener and keep serving its old page.
            # Set EXCLUSIVE before bind; do not stop the existing process.
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def bind_server(host: str, port: int, handler, tries: int = 11):
    """Bind an independent endpoint, skipping occupied ports without takeover."""
    last: OSError | None = None
    for p in range(port, port + tries):
        try:
            server = ScopeHTTPServer((host, p), handler)
            return server, server.server_address[1]
        except OSError as e:
            last = e
    raise last  # type: ignore[misc]


class FrameUnavailable(RuntimeError):
    """No publication from the current design/capture session is eligible."""
    def __init__(self, frame_state: str, message: str, jtag: dict):
        super().__init__(message)
        self.frame_state = frame_state
        self.jtag = jtag

    def payload(self):
        return {"ok": False, "frame_state": self.frame_state, "error": str(self),
                "jtag": self.jtag, "fix": "等待当前工程采集成功发布新帧；请先检查采集错误。"}


def design_identity(profile: dict) -> str:
    """Capture/source identity, independent of Profile filename and display options."""
    def artifact(value):
        text = str(value or "").strip()
        if not text:
            return "", None
        path = Path(text).expanduser()
        canonical = ntpath.normcase(ntpath.normpath(text)) if ntpath.splitdrive(text)[0] else str(path.resolve())
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            digest = None
        return canonical, digest

    source = {k: str(profile.get(k, "") or "").strip() for k in ("hw_url", "jtag_serial", "device", "ila_name")}
    source["hw_url"] = source["hw_url"] or "localhost:3121"
    source["jtag_serial"] = source["jtag_serial"].lower()
    source["points"] = profile.get("points")
    source["ila_sample_rate_hz"] = float(profile.get("ila_sample_rate_hz") or 0)
    source["probes"] = {ch: {k: (profile.get("probes", {}).get(ch) or {}).get(k)
                              for k in ("column", "bits")} for ch in ("i", "q")}
    trigger = profile.get("trigger") or {}
    source["trigger"] = {"mode": str(trigger.get("mode", "immediate")).strip().lower(),
                         "force_now": bool(trigger.get("force_now", False))}
    if source["trigger"]["mode"] == "value":
        source["trigger"].update(probe=str(trigger.get("probe", "")).strip(),
                                 value=str(trigger.get("value", "eq1'b1")).strip())
    capture = profile.get("capture") or {}
    source["capture"] = {"mode": str(capture.get("mode", "continuous")).strip().lower()}
    if source["capture"]["mode"] == "conditional":
        source["capture"].update(probe=str(capture.get("probe", "")).strip(),
                                 value=str(capture.get("value", "eq1'bR")).strip(),
                                 condition=str(capture.get("condition", "AND")).strip().upper() or "AND")
    source.update({k: artifact(profile.get(k)) for k in ("ltx", "bitstream")})
    return hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()


class AppState:
    def __init__(
        self,
        profile: dict[str, Any],
        profile_path: str,
        csv_path: str,
        workdir: str,
        launcher=None,
        fuse_limit: int = 5,
        vivado_bat: str = "",
        max_age_s: float = 30.0,
        hw_starter=None,
        auto_ensure_hw: bool = True,
        access_log: str | None = None,
        profiles_dir: str | None = None,
        remember_file: str | None = None,
        dialog_provider=None,
        scan_runner=None,
        live_csv: bool = False,
        evm_jobs=None,
        capture_supervisor=None,
    ):
        self.profile = normalize_profile(profile)
        self.profile_path = str(Path(profile_path).expanduser().resolve())
        self.profile_lock = threading.RLock()
        # Admission must remain available while analysis/readers wait for data.
        self._profile_mutation_cv = threading.Condition()
        self._pending_profile_mutations = 0
        self.profiles_dir = Path(profiles_dir) if profiles_dir else Path(workdir).resolve().parent / "profiles"
        self.remember_file = Path(remember_file) if remember_file else Path(workdir).resolve().parent / "config" / "active_profile.json"
        self.profile_warnings: list[str] = []
        self.csv_path = csv_path
        self.workdir = workdir
        self.vivado_bat = vivado_bat
        self.max_age_s = max_age_s
        self.hw_starter = hw_starter
        self.auto_ensure_hw = auto_ensure_hw
        self.access_log = access_log
        self.supervisor = capture_supervisor if capture_supervisor is not None else Supervisor(self.profile, Path(workdir) / "capture",
                                     launcher=launcher, fuse_limit=fuse_limit,
                                     vivado_bat=vivado_bat)
        self.last_result = None
        self.last_key = None
        self.frame_cache = OrderedDict()
        # Sliding linear-power mean over distinct source frames; only touched under profile_lock.
        self.averager = SpectrumAverager()
        # Identical (frame, plot options) requests must not re-render matplotlib:
        # a 0.5 s render per 2.5 s poll was the visible refresh ceiling.
        # Artifacts are looked up by key and read back by render token; both
        # maps are only touched under profile_lock and always change together.
        self.render_cache = OrderedDict()
        self.render_index: dict[str, tuple] = {}
        # Health probes (hw_server TCP + capture-log scan) cost ~2.2 s; the page
        # asks every cycle, so cache the report for a few seconds.
        self.health_cache = None
        self.scan_timeout_s = 300
        # The hardware scan runs long and outside profile_lock; this token (read and
        # set only after a capture/Profile-consistent check under profile_lock) is
        # what makes scan/scan, scan/capture start and scan/Profile writes exclusive.
        self.scan_runner = scan_runner
        self.scan_active: str | None = None
        self._scan_gate = threading.Lock()
        self._scan_recheck = threading.Lock()
        self.scan_unconfirmed: dict[str, Any] | None = None
        # Observed CSV publish cadence: a capture loop that publishes every
        # ~20-40 s must not be reported as "stale" by a fixed 30 s timer.
        self._publish_times: deque[float] = deque(maxlen=8)
        self.dialog_provider = dialog_provider
        from .evm import Jobs
        self.evm = evm_jobs if evm_jobs is not None else Jobs()
        self.profile_generation = 0
        self.source_generation = 0
        self._design_identity = design_identity(self.profile)
        # Existing direct callers explicitly supply an offline CSV. The CLI
        # marks shared live inputs; restart never trusts their unknown origin.
        self._require_current_frame = live_csv
        self._publication_session_floor = 0

    def eligible_csv(self) -> Path:
        """Called under profile_lock; reads never start/retry capture or alter CSV."""
        sup = self.supervisor
        with sup._lock:
            status = sup.status()
            current_session = sup._session_id > self._publication_session_floor
            if current_session and sup.publication_path is not None:
                if sup.frames_seen > 0 and sup.publication_path.is_file():
                    return sup.publication_path
            elif not self._require_current_frame:
                return Path(self.csv_path)
            error = status.get("last_error") if current_session else None
        if error:
            raise FrameUnavailable("capture_failed", "当前工程采集失败: " + error, status)
        raise FrameUnavailable("waiting_new_project_frame", "等待当前工程的新帧（旧 CSV 保留，来源未确认）。", status)

    def unavailable_health(self, exc: FrameUnavailable) -> dict:
        layers = [{"id": key, "name": name, "ok": False if key == "csv_fresh" else None,
                   "message": str(exc) if key == "csv_fresh" else "当前工程尚无有效帧，未检查",
                   "fix": fix} for key, name, fix in LAYER_DEFS]
        return {"ok": True, "frame_state": exc.frame_state, "frame_error": str(exc),
                "jtag": exc.jtag, "overall": "fail", "layers": layers,
                "profile": str(self.profile.get("name", "")),
                "summary": {"total": len(layers), "checked": 1, "passed": 0,
                            "failed": 1, "skipped": len(layers)-1, "warned": 0}}

    @property
    def freshness_limit_s(self) -> float:
        """Adaptive stale threshold: fixed floor, or 3x the observed cadence."""
        intervals = [b - a for a, b in zip(self._publish_times, list(self._publish_times)[1:])
                     if b > a]
        limit = max(45.0, self.max_age_s)
        if len(intervals) >= 2:
            limit = max(limit, 3.0 * statistics.median(intervals))
        return min(limit, 300.0)

    def _note_publish(self, mtime: float) -> None:
        if not self._publish_times or mtime > self._publish_times[-1]:
            self._publish_times.append(mtime)

    def analyze(self, force: bool = False, **overrides):
        with self.profile_lock:
            return self._analyze(force=force, **overrides)

    def _analyze(self, force: bool = False, **overrides):
        p = self.eligible_csv()
        try:
            st = p.stat()
        except FileNotFoundError:
            raise FileNotFoundError(
                f"CSV not found: {self.csv_path} — "
                "start capture first (恢复采集) or point --csv at an existing ILA export")
        # D="auto" derives the decimation (and therefore Fs) from the hold
        # length measured in the CSV: 384 MHz ILA / 120-row hold = 3.2 MSPS.
        # A fixed D that is not the hold leaves several samples per data point
        # and paints the zero-order-hold images as fake spurs.
        override_dec = overrides.get("decimation")
        average = overrides.pop("average", None)
        kw = profile_analyze_kwargs(self.profile, override_dec)
        kw.update({k: v for k, v in overrides.items()
                   if v is not None and k not in ("fs_hz", "decimation")})
        raw_rate = self.profile.get("ila_sample_rate_hz")
        if not isinstance(raw_rate, (int, float)) or raw_rate <= 0:
            raise ValueError("ila_sample_rate_hz must be a finite positive number")
        # Filesystems may preserve mtime/size while replacing sample contents.
        raw, st = read_stable_file(p)
        publication_identity = file_identity(st)
        digest = hashlib.sha256(raw).hexdigest()
        key = (str(p), publication_identity, digest, kw["decimation"],
               kw["num_spurs"], kw["i_col"], kw["q_col"], kw["bits"], float(raw_rate))
        if not force and self.last_result is not None and self.last_key == key:
            self._note_publish(st.st_mtime)
            return self._publish(self.last_result, average)
        result = analyze_csv(
            p, fs_hz=float(kw["fs_hz"] or raw_rate), raw_rate_hz=float(raw_rate),
            decimation=kw["decimation"], phase=0,
            num_spurs=kw["num_spurs"], i_col=kw["i_col"], q_col=kw["q_col"],
            bits=kw["bits"])
        checked_raw, checked_stat = read_stable_file(p)
        if file_identity(checked_stat) != publication_identity or checked_raw != raw:
            raise ValueError("CSV changed during analysis; wait for a complete atomic publication")
        self.last_result = result
        self.last_key = key
        result._frame_token = uuid4().hex
        result._csv_mtime = st.st_mtime
        self._note_publish(st.st_mtime)
        result._ila_sample_rate_hz = effective_fs_hz(self.profile, 1)
        result._source_id = repr((publication_identity, digest))
        # What a bin means / what the EVM input is: any change must read as a different input.
        result._config_identity = (self.profile_generation, str(self.csv_path), kw["i_col"], kw["q_col"],
                                   kw["bits"], result.fs_hz, result.decimation, 0, result.sample_count)
        result._source_frame_id = hashlib.sha256(
            repr((result._source_id,) + result._config_identity[2:]).encode()).hexdigest()[:24]
        return self._publish(result, average)

    def _publish(self, raw, average):
        """The result a caller receives: the single frame, or the sliding power mean ending at it."""
        if average is None:
            result = raw
        elif not average.enabled:
            if self.averager.frames:
                self.averager.reset("averaging turned off")
                self.averager.window = None
            result = raw
        else:
            result = self.averager.observe(raw, average, raw._config_identity)
            if not hasattr(result, "_frame_token"):
                # A new snapshot: its own token; I/Q, Fs and source identity stay the newest raw frame's.
                result._frame_token = uuid4().hex
                result._csv_mtime = raw._csv_mtime
                result._ila_sample_rate_hz = raw._ila_sample_rate_hz
                result._source_id = raw._source_id
                result._source_frame_id = raw._source_frame_id
                result._config_identity = raw._config_identity
        if result._frame_token not in self.frame_cache:
            self.frame_cache[result._frame_token] = result
            while len(self.frame_cache) > 8:
                self.frame_cache.popitem(last=False)
        return result

    def clear_average(self) -> int:
        with self.profile_lock:
            return self.averager.clear()

    def get_frame(self, token: str):
        with self.profile_lock:
            if token not in self.frame_cache:
                raise ValueError("Frame expired; refresh status before requesting its plot")
            return self.frame_cache[token]

    def measurements(self, query: dict) -> dict[str, Any]:
        """Measure a cached full-resolution frame; never analyze or control capture."""
        token = single_param(query, "frame_token", required=True)
        kind = single_param(query, "kind", required=True)
        fields = {"normal": ("frequency_hz",),
                  "delta": ("reference_frequency_hz", "frequency_hz"),
                  "noise": ("f_start_hz", "f_stop_hz")}
        if kind not in fields:
            raise ValueError("Unsupported measurement kind")
        reject_unknown(query, ("frame_token", "kind") + fields[kind])
        values = {name: _decimal(single_param(query, name, required=True), name)
                  for name in fields[kind]}
        with self.profile_lock:
            result = self.get_frame(token)
            reference = normal_marker(result.freq_hz, result.spectrum_dbfs, result.main_freq_hz)
            payload = {"ok": True, "frame_token": token, "kind": kind,
                       "averaging": getattr(result, "_averaging", None) or disabled_block(),
                       "source_frame_id": result._source_frame_id,
                       "reference": {"kind": "main_peak_bin",
                                     "actual_frequency_hz": reference["actual_frequency_hz"],
                                     "level_dbfs": reference["level_dbfs"]}}
            if kind == "noise":
                enbw = window_enbw_hz(result.fs_hz, hanning(result.sample_count))
                measured = noise_marker(result.freq_hz, result.spectrum_dbfs,
                                        f_start_hz=values["f_start_hz"],
                                        f_stop_hz=values["f_stop_hz"], enbw_hz=enbw,
                                        reference_dbfs=reference["level_dbfs"])
                payload.update(measurement=measured, window="hann", scope=NOISE_SCOPE_NOTE,
                               formulas={"density_dbfs_hz": NOISE_DENSITY_FORMULA,
                                         "density_dbc_hz": NOISE_DENSITY_DBC_FORMULA,
                                         "band_power_dbfs": NOISE_BAND_POWER_FORMULA})
            else:
                measured = normal_marker(result.freq_hz, result.spectrum_dbfs, values["frequency_hz"],
                                         reference_dbfs=reference["level_dbfs"])
                payload["measurement"] = measured
                if kind == "delta":
                    first = normal_marker(result.freq_hz, result.spectrum_dbfs,
                                          values["reference_frequency_hz"],
                                          reference_dbfs=reference["level_dbfs"])
                    payload.update(reference_marker=first, current_marker=measured,
                                   measurement=delta_marker(first, measured))
            return payload

    def _drop_render(self, key: tuple) -> None:
        artifact = self.render_cache.pop(key, None)
        if artifact is not None:
            self.render_index.pop(artifact.render_token, None)

    def render(self, result, options: dict[str, Any]) -> RenderArtifact:
        """Cached render of an analyzed frame. Lock order: profile_lock, then plot lock."""
        frame_token = result._frame_token
        key = (frame_token,) + tuple(options[name] for name in RENDER_FIELDS)
        with self.profile_lock:
            artifact = self.render_cache.get(key)
            if artifact is not None:
                return artifact
            png, metadata = make_plot_with_metadata(result, **options)
            artifact = RenderArtifact(uuid4().hex, frame_token, key, png, metadata,
                                      dict(options))
            # A Profile adopted meanwhile may have dropped the frame: serve, don't keep.
            if self.frame_cache.get(frame_token) is result:
                self.render_cache[key] = artifact
                self.render_index[artifact.render_token] = key
                for stale in [k for k in self.render_cache if k[0] not in self.frame_cache]:
                    self._drop_render(stale)
                while len(self.render_cache) > RENDER_CACHE_LIMIT:
                    self._drop_render(next(iter(self.render_cache)))
            return artifact

    def render_frame(self, frame_token: str, options: dict[str, Any]) -> RenderArtifact:
        with self.profile_lock:
            return self.render(self.get_frame(frame_token), options)

    def get_render(self, render_token: str) -> RenderArtifact:
        with self.profile_lock:
            key = self.render_index.get(render_token)
            artifact = self.render_cache.get(key) if key is not None else None
            if artifact is not None and artifact.frame_token not in self.frame_cache:
                self._drop_render(key)
                artifact = None
            if artifact is None:
                raise ValueError("Render expired or unknown; request /api/view again")
            return artifact

    def status_payload(self, result) -> dict[str, Any]:
        payload = result.summary()
        now = time.time()
        age = max(0.0, now - result._csv_mtime)
        payload.update({"ok": True, "csv_mtime": result._csv_mtime,
                        "frame_state": "ready", "source_generation": self.source_generation,
                        "server_time": now, "csv_age_s": age,
                        "csv_limit_s": self.freshness_limit_s,
                        "csv_stale": age > self.freshness_limit_s,
                        "frame_token": result._frame_token,
                        "source_frame_id": result._source_frame_id,
                        "averaging": getattr(result, "_averaging", None) or disabled_block(),
                        "ila_sample_rate_hz": result._ila_sample_rate_hz,
                        "analysis_fs_hz": result.fs_hz,
                        "capture_mode": capture_mode(self.profile),
                        "analysis_decimation": analysis_params(self.profile)[1],
                        "app_version": APP_VERSION,
                        "stage_ms": self.supervisor.last_timing,
                        "jtag_freq_hz": self.supervisor.jtag_freq_hz,
                        "warnings": compute_warnings(payload, self.profile),
                        "jtag": self.supervisor.status()})
        if payload["csv_stale"]:
            payload["warnings"].append(f"CSV 已过期（{age:.1f} s）；当前显示旧数据，不代表正在采集")
        if self.profile.get("_rate_migration_warning"):
            payload["warnings"].append("旧 Profile 的分析 Fs 已迁移，请核对原始 ILA 采样率后保存")
        return payload

    def _scan_exit_recheck(self) -> None:
        """Re-ask (read-only) whether a scan whose exit was unconfirmed is gone now.

        The gate only reopens on an affirmative answer; an error or a doubt keeps it closed.
        """
        with self._scan_recheck:
            with self._scan_gate:
                held = self.scan_unconfirmed
            if held is None:
                return
            try:
                gone = bool(held["check"]())
            except Exception:
                gone = False
            if gone:
                with self._scan_gate:
                    if self.scan_unconfirmed is held:
                        self.scan_unconfirmed = None
                        if self.scan_active == held["token"]:
                            self.scan_active = None

    def ensure_no_scan(self, what: str) -> None:
        self._scan_exit_recheck()
        if self.scan_active:
            held = self.scan_unconfirmed
            if held is not None:
                raise RuntimeError("An earlier hardware scan's Vivado process tree is not confirmed exited"
                                   + (f" ({held['detail']})" if held["detail"] else "")
                                   + f"; wait until it is gone before {what}")
            raise RuntimeError(f"A hardware scan is in progress; wait for it to finish before {what}")

    def begin_scan(self, token: str) -> tuple[dict[str, Any], str]:
        """Atomically admit one scan; returns the (Profile, path) it is bound to.

        Taken under profile_lock, the same lock capture start and Profile
        mutations decide under, so exactly one of them can win. The lock is not
        held while the scan runs.
        """
        with self.profile_lock:
            status = self.supervisor.status()
            proc = self.supervisor.proc
            try:
                alive = proc is not None and proc.poll() is None
            except Exception:
                alive = True
            if status["state"] != "IDLE" or alive:
                raise RuntimeError("Release JTAG and confirm the capture process exited before scanning; "
                                   f"capture state is {status['state']}")
            self._scan_exit_recheck()
            with self._scan_gate:
                if self.scan_active:
                    if self.scan_unconfirmed is not None:
                        raise RuntimeError("An earlier hardware scan's Vivado process tree is not confirmed "
                                           "exited; wait until it is gone before scanning again")
                    raise RuntimeError("A hardware scan is already running")
                self.scan_active = token
            return dict(self.profile), self.profile_path

    def end_scan(self, token: str, unconfirmed: dict[str, Any] | None = None) -> None:
        """Release the gate, unless the scan's process tree is not confirmed gone.

        An unconfirmed exit keeps ``scan_active`` set; it reopens only through
        ``_scan_exit_recheck`` getting an affirmative answer.
        """
        with self._scan_gate:
            if unconfirmed is not None and self.scan_active == token:
                self.scan_unconfirmed = dict(unconfirmed, token=token)
            elif self.scan_active == token:
                self.scan_active = None

    def ensure_released(self) -> None:
        self.ensure_no_scan("changing Profile")
        status = self.supervisor.status()
        proc = self.supervisor.proc
        try:
            alive = proc is not None and proc.poll() is None
        except Exception:
            alive = True
        if status["state"] != "IDLE" or alive:
            raise RuntimeError("Release JTAG and confirm the capture process exited before changing Profile")

    @contextmanager
    def profile_mutation(self):
        """Register a Profile write before waiting for its data lock."""
        with self._profile_mutation_cv:
            self._pending_profile_mutations += 1
        try:
            with self.profile_lock:
                yield
        finally:
            with self._profile_mutation_cv:
                self._pending_profile_mutations -= 1
                self._profile_mutation_cv.notify_all()

    def read_profile_payload(self) -> dict[str, Any]:
        """Snapshot only after registered writes settle, without blocking admission."""
        while True:
            with self._profile_mutation_cv:
                self._profile_mutation_cv.wait_for(lambda: self._pending_profile_mutations == 0)
            # Do not hold admission across a potentially long data-lock wait.
            with self.profile_lock:
                with self._profile_mutation_cv:
                    if self._pending_profile_mutations:
                        continue
                    return self.profile_payload()

    def profile_payload(self) -> dict[str, Any]:
        warning = self.profile.get("_rate_migration_warning")
        migration = (["旧 Profile 的 Fs 是抽取后分析速率，已按旧 Fs × D 换算；请核对原始 ILA 速率后保存。 " + str(warning)] if warning else [])
        try:
            self.eligible_csv()
            frame_state = "ready"
        except FrameUnavailable as exc:
            frame_state = exc.frame_state
        return {"ok": True, "profile": self.profile, "profile_path": self.profile_path,
                "source_generation": self.source_generation, "frame_state": frame_state,
                "migration_warnings": migration + self.profile_warnings,
                "app_version": APP_VERSION, "schema_version": 2}

    def adopt_profile(self, profile: dict[str, Any], path: str | Path) -> None:
        normalized = normalize_profile(profile)
        errors = validate_profile(normalized)
        if errors:
            raise ValueError("; ".join(errors))
        resolved = str(Path(path).expanduser().resolve())
        identity = design_identity(normalized)
        if identity != self._design_identity:
            self._require_current_frame = True
            self._publication_session_floor = self.supervisor._session_id
            self.source_generation += 1
            self._design_identity = identity
            self._publish_times.clear()
        remembered_warning = []
        try:
            remember_profile(resolved, self.remember_file)
        except (OSError, ValueError) as exc:
            remembered_warning.append("配置已载入，但记住最后路径失败: " + str(exc))
        self.profile = normalized
        self.profile_path = resolved
        self.profile_warnings = remembered_warning
        self.supervisor.profile = self.profile
        self.last_result = self.last_key = None
        self.frame_cache.clear()
        self.averager.reset("Profile changed")
        self.profile_generation += 1
        self.render_cache.clear()
        self.render_index.clear()
        self.health_cache = None

    def ask_open_path(self) -> str | None:
        """Native Open dialog on the machine running the service."""
        initial = str(Path(self.profile_path).parent)
        if self.dialog_provider is not None:
            return self.dialog_provider.open_path(initial)
        from . import filedialog
        return filedialog.open_path(initial)

    def ask_save_path(self) -> str | None:
        """Native Save-as dialog on the machine running the service."""
        current = Path(self.profile_path)
        if self.dialog_provider is not None:
            return self.dialog_provider.save_path(str(current.parent), current.name)
        from . import filedialog
        return filedialog.save_path(str(current.parent), current.name)

    def save_profile(self) -> None:
        self.ensure_released()
        path = save_profile_file(self.profile, self.profile_path, overwrite=True)
        self.adopt_profile(clean_profile(self.profile), path)


def apply_profile_form(profile: dict[str, Any], form: dict[str, list[str]]) -> tuple[dict, list[str]]:
    """Apply explicit form values without mutating the active Profile."""
    new = normalize_profile(profile)
    errors: list[str] = []

    def get(key):
        return form[key][0].strip() if key in form else None

    for key in ("name", "bitstream", "ltx", "jtag_serial", "device", "ila_name"):
        value = get(key)
        if value is not None:
            new[key] = value
    for key in ("expect_vio", "expect_ila", "points", "decimation", "num_spurs"):
        value = get(key)
        if value is None:
            continue
        if value == "" and key in ("expect_vio", "expect_ila"):
            new.pop(key, None)
            continue
        if key == "decimation" and str(value).strip().lower() == "auto":
            new[key] = "auto"
            continue
        try:
            new[key] = int(value)
        except ValueError:
            errors.append(key + " must be an integer or 'auto'" if key == "decimation" else key + " must be an integer")
    for channel in ("i", "q"):
        spec = new.setdefault("probes", {}).setdefault(channel, {})
        column = get(channel + "_col")
        bits = get(channel + "_bits")
        if column is not None:
            spec["column"] = column
        if bits is not None:
            try:
                spec["bits"] = int(bits)
            except ValueError:
                errors.append(channel + "_bits must be an integer")
    raw = get("ila_sample_rate_hz")
    legacy = get("fs_hz")
    try:
        if raw is not None:
            new["ila_sample_rate_hz"] = float(raw)
            new.pop("_rate_migration_warning", None)
        elif legacy is not None:
            legacy_dec = new.get("decimation", 1)
            new["ila_sample_rate_hz"] = float(legacy) * (legacy_dec if isinstance(legacy_dec, int) else 1)
            new["_rate_migration_warning"] = "Legacy API fs_hz was converted from analysis rate to raw rate; confirm before saving."
    except (ValueError, TypeError, OverflowError):
        errors.append("ila_sample_rate_hz must be a finite positive number")
    for key in ("mode", "probe", "value"):
        value = get("trigger_" + key)
        if value is not None:
            new.setdefault("trigger", {})[key] = value
    for key in ("mode", "probe", "value", "condition"):
        value = get("capture_" + key)
        if value is not None:
            new.setdefault("capture", {})[key] = value
    display = dict(new.get("display", {}))
    for form_key, profile_key in (("y_scale", "y_scale"), ("y_min_dbfs", "y_min_dbfs"), ("y_max_dbfs", "y_max_dbfs")):
        value = get(form_key)
        if value is not None:
            try:
                display[profile_key] = value if profile_key == "y_scale" else float(value)
            except ValueError:
                errors.append(form_key + " must be a finite number")
    if display:
        new["display"] = display
        try:
            plot_options(new, {})
        except ValueError as exc:
            errors.append(str(exc))
    if not isinstance(new.get("num_spurs", 3), int) or not 0 <= new.get("num_spurs", 3) <= 32:
        errors.append("num_spurs must be an integer in 0..32")
    new["setup_required"] = False
    return new, errors


from .ui import INDEX_HTML


def make_handler(state: AppState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            # 2026-10-15 field lesson: per-request print() to a Windows
            # console blocks the server on conhost rendering, and Windows
            # schedules background consoles slower — the page then only
            # refreshes while the cmd window stays in the foreground.
            # Default: append to a file (no console I/O on the hot path).
            line = "[%s] %s" % (self.log_date_time_string(), fmt % args)
            target = getattr(state, "access_log", None)
            if target:
                try:
                    Path(target).parent.mkdir(parents=True, exist_ok=True)
                    with open(target, "a", encoding="utf-8", errors="replace") as f:
                        f.write(line + "\n")
                except Exception:
                    pass
            else:
                print(line)

        def _send(self, status: int, body: bytes, ctype: str):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-ILA-Scope-Version", APP_VERSION)
            self.send_header("X-ILA-Scope-Pid", str(os.getpid()))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj: Any, status: int = 200):
            self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _overrides(self, qs: dict, raw: dict | None = None) -> dict[str, Any]:
            ov: dict[str, Any] = {}
            if raw is not None:
                # Strict and first: an invalid average control must not reach any state.
                average = parse_average(raw)
                if average is not None:
                    ov["average"] = average
            if "fs_mhz" in qs:
                raise ValueError("Analysis Fs is derived automatically; set ila_sample_rate_hz in Profile and select decimation")
            if "decimation" in qs:
                raw_dec = qs["decimation"][0].strip()
                if raw_dec.lower() == "auto":
                    ov["decimation"] = "auto"
                else:
                    try:
                        ov["decimation"] = int(raw_dec)
                    except ValueError:
                        pass
            if "spurs" in qs:
                try:
                    ov["num_spurs"] = max(0, int(qs["spurs"][0]))
                except ValueError:
                    pass
            return ov

        def do_GET(self):
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            raw_qs = parse_qs(parsed.query, keep_blank_values=True)
            try:
                if parsed.path == "/api/instance":
                    self._json({"app": "ILA Scope", "version": APP_VERSION,
                                "pid": os.getpid(),
                                "host": self.server.server_address[0],
                                "port": self.server.server_address[1]})
                elif parsed.path in ("/", "/index.html"):
                    self._send(200, INDEX_HTML.encode("utf-8"), "text/html; charset=utf-8")
                elif parsed.path == "/status":
                    # Legacy two-page URL: merged into / — redirect.
                    self.send_response(302)
                    self.send_header("Location", "/")
                    self.end_headers()
                elif parsed.path == "/api/health":
                    with state.profile_lock:
                        try:
                            health_csv = state.eligible_csv()
                        except FrameUnavailable as exc:
                            self._json(state.unavailable_health(exc))
                            return
                        with state.supervisor._lock:
                            capture_status = state.supervisor.status()
                            capture_session = state.supervisor._session_id
                            capture_log_start = state.supervisor._log_start if capture_session else None
                    overrides = self._overrides(qs, raw_qs)
                    average = overrides.get("average")
                    try:
                        log_path = state.supervisor.log_path
                        log_stat = log_path.stat() if log_path.exists() else None
                        hkey = (qs.get("decimation", [""])[0], qs.get("spurs", [""])[0], average,
                                state.source_generation, capture_session,
                                str(health_csv), health_csv.stat().st_mtime_ns if health_csv.exists() else 0,
                                capture_log_start, capture_status.get("state"),
                                capture_status.get("frames_seen"), capture_status.get("last_error"),
                                (log_stat.st_size, log_stat.st_mtime_ns) if log_stat else None)
                    except OSError:
                        hkey = ("", "", 0)
                    now = time.monotonic()
                    hit = state.health_cache
                    if hit is not None and hit[0] == hkey and now - hit[1] < 3.0:
                        report = hit[2]
                        report["jtag"] = state.supervisor.status()
                        self._json(report)
                        return
                    try:
                        host, port = parse_hw_url(str(state.profile.get("hw_url", "localhost:3121")))
                        hc = HealthChecker(state.profile, health_csv,
                                           probes={"hw_server": lambda h=host, p=port: hw_server_check(h, p)},
                                           result_provider=lambda: state.analyze(**dict(overrides)),
                                           max_age_s=state.freshness_limit_s,
                                           capture_log=getattr(state.supervisor, "log_path", None),
                                           capture_log_start=capture_log_start,
                                           capture_error=capture_status.get("last_error") if capture_session else None)
                        report = hc.run()
                        report["capture_session_id"] = capture_session
                        report["source_generation"] = state.source_generation
                    except Exception as e:  # last-resort guard: health never 500s
                        report = {"layers": [], "overall": "fail",
                                  "error": f"health crashed (bug): {e!r}",
                                  "profile": str(state.profile.get("name", ""))}
                    state.health_cache = (hkey, time.monotonic(), report)
                    report["jtag"] = state.supervisor.status()
                    self._json(report)
                elif parsed.path == "/api/profile":
                    self._json(state.read_profile_payload())
                elif parsed.path == "/api/measurements":
                    self._json(state.measurements(raw_qs))
                elif parsed.path == "/api/evm/status":
                    reject_unknown(raw_qs, ("job_id",))
                    job = state.evm.status(single_param(raw_qs, "job_id", required=True))
                    if job["metadata"]["profile_generation"] != state.profile_generation:
                        raise ValueError("Profile 已改变，这个 EVM 结果属于旧配置，请重新测量")
                    self._json(job)
                elif parsed.path == "/api/evm/start":
                    self._json({"ok": False, "error": "Use an explicit POST request for EVM analysis"}, status=405)
                elif parsed.path == "/api/status":
                    with state.profile_lock:
                        result = state.analyze(**self._overrides(qs, raw_qs))
                        self._json(state.status_payload(result))
                elif parsed.path == "/api/view":
                    reject_unknown(raw_qs, ("frame_token",) + SPECTRUM_PARAMS + TRANSIENT_PARAMS)
                    token = single_param(raw_qs, "frame_token", required=True)
                    with state.profile_lock:
                        options = view_options(state.profile, raw_qs, strict=True)
                        art = state.render_frame(token, options)
                    self._json({"ok": True, "frame_token": art.frame_token,
                                "render_token": art.render_token,
                                "png_url": "/spectrum.png?render_token=" + art.render_token,
                                "view_options": art.options, "metadata": art.metadata})
                elif parsed.path == "/spectrum.png":
                    if "render_token" in raw_qs:
                        reject_unknown(raw_qs, ("render_token",))
                        token = single_param(raw_qs, "render_token", required=True)
                        self._send(200, state.get_render(token).png, "image/png")
                        return
                    token = qs.get("frame_token", [None])[0]
                    with state.profile_lock:
                        options = view_options(state.profile, raw_qs, strict=False)
                        result = state.get_frame(token) if token else state.analyze(**self._overrides(qs))
                        art = state.render(result, options)
                    self._send(200, art.png, "image/png")
                elif parsed.path == "/api/capture/status":
                    # Read-only capture ownership snapshot: no CSV, analysis, probe or hardware start.
                    self._json(state.supervisor.status())
                elif parsed.path in ("/api/capture/start", "/api/capture/stop"):
                    self._json({"ok": False, "error": "Use an explicit POST request for capture controls"}, status=405)
                else:
                    self._send(404, b"not found", "text/plain")
            except FrameUnavailable as e:
                self._json(e.payload(), status=409)
            except FileNotFoundError as e:
                # Missing CSV (not started capturing yet): actionable 404, not 500.
                self._json({"ok": False, "error": str(e),
                            "fix": "CSV missing — click 恢复采集 after capture writes it, "
                                   "or restart with --csv pointing at an existing ILA export"},
                           status=404)
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, status=400)
            except Exception as e:
                self._json({"ok": False, "error": repr(e)}, status=500)

        def do_POST(self):
            parsed = urlparse(self.path)
            try:
                origin = self.headers.get("Origin")
                if origin and urlparse(origin).netloc != self.headers.get("Host"):
                    self._json({"ok": False, "error": "Cross-origin control requests are forbidden"}, status=403)
                    return
                length = int(self.headers.get("Content-Length", 0))
                if not 0 <= length <= 4 * 1024 * 1024:
                    raise ValueError("Request body exceeds the supported limit")
                form = parse_qs(self.rfile.read(length).decode("utf-8"), keep_blank_values=True)
                value = lambda key, default="": form.get(key, [default])[0]
                if parsed.path == "/api/evm/start":
                    from .evm import one, parse_settings
                    settings = parse_settings(form)
                    token = one(form, "frame_token")
                    with state.profile_lock:
                        result = state.get_frame(token)
                        if result.hold_ambiguous:
                            raise ValueError("当前帧保持长度不一致，时基未确认，不能进行 EVM 测量")
                        metadata = {"frame_token": token, "profile_generation": state.profile_generation,
                                    "source_frame_id": result._source_frame_id,
                                    "csv_path": result.csv_path, "csv_mtime": result._csv_mtime,
                                    "decimation": result.decimation, "raw_rows": result.raw_rows,
                                    "i_column": state.profile.get("probes", {}).get("i", {}).get("column", ""),
                                    "q_column": state.profile.get("probes", {}).get("q", {}).get("column", "")}
                        job = state.evm.start(result.i_data + 1j * result.q_data, result.fs_hz,
                                              settings, metadata)
                    self._json(job, status=202)
                elif parsed.path == "/api/average/clear":
                    if form:
                        raise ValueError("Clearing the spectrum average takes no parameters")
                    self._json({"ok": True, "generation": state.clear_average()})
                elif parsed.path == "/api/scan":
                    from ila_scope.scan import run_scan, suggest_profile_patch
                    if not str(state.vivado_bat or "").strip():
                        raise RuntimeError("Vivado path is not configured on this computer; "
                                           "set --vivado-bat before scanning")
                    token = value("request_id").strip() or uuid4().hex
                    prof, profile_path = state.begin_scan(token)
                    unconfirmed = None
                    try:
                        if value("profile_path") and value("profile_path") != profile_path:
                            raise RuntimeError("The active Profile changed since this scan was requested; "
                                               "reload the Profile and scan again")
                        # The form carries the unsaved draft; a bare POST scans the saved Profile.
                        draft = lambda key: (form[key][0].strip() if key in form
                                             else str(prof.get(key, "") or "").strip())
                        req = {"request_id": token, "profile_path": profile_path,
                               "hw_url": str(prof.get("hw_url", "localhost:3121")),
                               "ltx": draft("ltx"), "jtag_serial": draft("jtag_serial"),
                               "device": draft("device"), "ila_name": draft("ila_name")}
                        scan = run_scan(state.vivado_bat, req["hw_url"], req["ltx"], Path(state.workdir),
                                        timeout_s=state.scan_timeout_s, jtag_serial=req["jtag_serial"],
                                        device=req["device"], runner=state.scan_runner)
                        if getattr(scan, "exit_unconfirmed", False):
                            unconfirmed = {"check": scan.exit_check, "detail": scan.exit_detail}
                    finally:
                        # An unconfirmed process tree keeps the gate closed (see end_scan).
                        state.end_scan(token, unconfirmed)
                    scan.request = {**scan.request, **req}
                    draft_profile = dict(prof, device=req["device"], ila_name=req["ila_name"] or prof.get("ila_name", ""))
                    if "i_col" in form or "q_col" in form:
                        probes = {ch: dict((prof.get("probes") or {}).get(ch) or {}) for ch in ("i", "q")}
                        for ch in ("i", "q"):
                            if ch + "_col" in form:
                                probes[ch]["column"] = form[ch + "_col"][0].strip()
                        draft_profile["probes"] = probes
                    # Current CSV header is a reference, not proof of the scanned design.
                    # Do not manufacture bus ranges from WIDTH or use sample data.
                    csv_columns = []
                    try:
                        with open(state.csv_path, "r", encoding="utf-8-sig", newline="") as fh:
                            csv_columns = next(csv.reader(fh), [])
                        if not csv_columns or len(csv_columns) != len(set(csv_columns)):
                            csv_columns = []
                    except (OSError, UnicodeError, csv.Error, StopIteration):
                        pass
                    from ila_scope.probe_columns import column_choices
                    scan_payload = scan.to_dict()
                    choices, column_notes = column_choices(scan_payload, req["ltx"], csv_columns)
                    self._json({"ok": scan.ok, "status": scan.status, "scan": scan_payload,
                                "suggestions": suggest_profile_patch(scan, draft_profile) if scan.ok else {},
                                "column_choices": choices, "column_notes": column_notes,
                                "csv_columns": csv_columns, "request": req})
                elif parsed.path == "/api/capture/start":
                    with state.profile_lock:
                        state.ensure_no_scan("starting capture")
                        errors = validate_profile(state.profile)
                        if state.profile.get("setup_required") or errors:
                            raise ValueError("Configure and save a valid Profile first: " + "; ".join(errors))
                        n = int(value("n", "0"))
                        if n < 0:
                            raise ValueError("N must be a positive success-frame count, or 0 for continuous capture")
                        result = state.supervisor.start_capture(
                            csv_win=str(state.csv_path), max_frames=n,
                            interval_ms=int(value("interval_ms", "500")),
                            ensure_hw=state.auto_ensure_hw, hw_starter=state.hw_starter)
                    self._json(result, status=200 if result.get("ok") else 409)
                elif parsed.path == "/api/capture/stop":
                    result = state.supervisor.stop_capture()
                    self._json(result, status=200 if result.get("ok") else 409)
                elif parsed.path in ("/api/profile", "/api/profile/save-as", "/api/profile/open", "/api/profile/import"):
                    from .profile import load_profile
                    with state.profile_mutation():
                        state.ensure_released()
                        if parsed.path == "/api/profile/open":
                            raw_path = value("path").strip()
                            if not raw_path:
                                raw_path = state.ask_open_path() or ""
                                if not raw_path:
                                    raise RuntimeError("已取消打开 Profile")
                            path = Path(raw_path).expanduser().resolve()
                            if path.suffix.lower() not in (".yaml", ".yml"):
                                raise ValueError("Profile path must end with .yaml or .yml")
                            new = load_profile(path)
                            errors = validate_profile(new)
                            if errors:
                                raise ValueError("; ".join(errors))
                        elif parsed.path == "/api/profile/import":
                            new, path = import_profile_text(value("content"), value("filename"), state.profiles_dir,
                                                            overwrite=value("overwrite") == "1")
                        else:
                            new, type_errors = apply_profile_form(state.profile, form)
                            errors = type_errors + validate_profile(new)
                            if errors:
                                self._json({"ok": False, "errors": errors}, status=400)
                                return
                            path = state.profile_path if parsed.path == "/api/profile" else value("path")
                            if parsed.path == "/api/profile/save-as" and not str(path).strip():
                                path = state.ask_save_path() or ""
                                if not path:
                                    raise RuntimeError("已取消另存为")
                            if not str(path).strip():
                                raise ValueError("A Profile save path is required")
                            path = save_profile_file(new, path, overwrite=(parsed.path == "/api/profile" or value("overwrite") == "1"))
                        state.adopt_profile(new, path)
                        self._json(state.profile_payload())
                else:
                    self._send(404, b"not found", "text/plain")
            except FileExistsError as exc:
                self._json({"ok": False, "error": "Profile exists; confirm overwrite: " + str(exc)}, status=409)
            except RuntimeError as exc:
                self._json({"ok": False, "error": str(exc)}, status=409)
            except (ValueError, UnicodeError, yaml.YAMLError) as exc:
                self._json({"ok": False, "error": str(exc)}, status=400)
            except OSError as exc:
                self._json({"ok": False, "error": str(exc)}, status=400)
            except Exception as exc:
                self._json({"ok": False, "error": repr(exc)}, status=500)

    return Handler


def main():
    if "--selftest-dialogs" in sys.argv:
        # Proves the frozen bundle can host Tk dialogs without opening one.
        from . import filedialog
        payload = {"tkinter_available": filedialog.available(), "tk_root_ok": False, "error": None}
        try:
            import tkinter as tk
            root = tk.Tk()
            root.withdraw()
            root.update_idletasks()
            root.destroy()
            payload["tk_root_ok"] = True
        except Exception as exc:  # pragma: no cover - environment dependent
            payload["error"] = repr(exc)
        print(json.dumps(payload, ensure_ascii=False))
        raise SystemExit(0 if payload["tkinter_available"] and payload["tk_root_ok"] else 1)
    ap = argparse.ArgumentParser(description=f"ILA Scope {APP_VERSION} multi-signal (serial ILA sources)")
    ap.add_argument("--version", action="version", version=f"ILA Scope {APP_VERSION}")
    ap.add_argument("--profile", required=True, help="Profile YAML path")
    ap.add_argument("--csv", default="", help="Capture CSV path (default: <workdir>/live.csv)")
    ap.add_argument("--legacy-ui", action="store_true",
                    help="Use the advanced single-channel compatibility UI/APIs (startup only)")
    ap.add_argument("--offline-csv", action="store_true",
                    help="Explicitly view --csv as an offline export, even with Vivado configured")
    ap.add_argument("--workdir", default="work", help="Working dir (TCL/logs/internal CSV)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--vivado-bat", default="", help="Path to this PC's vivado.bat (set by the Windows package launcher)")
    ap.add_argument("--remember-profile", action="store_true",
                    help="Use the last valid Profile selected in this workdir; --profile is the fallback")
    ap.add_argument("--no-browser", action="store_true", help="Do not auto-open browser")
    ap.add_argument("--access-log", default="",
                    help="Per-request log file (default: <workdir>/access.log; "
                         "'-' = print to console)")
    args = ap.parse_args()
    if args.offline_csv and not args.csv:
        ap.error("--offline-csv requires --csv")

    from .profile import load_profile
    if args.remember_profile:
        memory_path = Path(args.workdir).resolve().parent / "config" / "active_profile.json"
        args.profile = str(load_remembered_profile(memory_path, args.profile))
    profile = load_profile(args.profile)
    errs = validate_profile(profile)
    if errs:
        raise SystemExit(f"Profile invalid: {errs}")
    csv_path = args.csv or str(Path(args.workdir) / "live.csv")
    access_log = None if args.access_log == "-" else (
        args.access_log or str(Path(args.workdir) / "access.log"))
    from .scope_profile import scope_document, bootstrap_profile, derive_project, ProfileOwner
    document = scope_document(profile, csv_path, offline=args.offline_csv)
    if args.legacy_ui and profile.get("schema_version") == 4:
        raise SystemExit("--legacy-ui accepts legacy single-channel YAML only; open schema 4 in the default UI")
    state = AppState(profile=profile if args.legacy_ui else bootstrap_profile(document), profile_path=args.profile,
                     csv_path=csv_path, workdir=args.workdir,
                     vivado_bat=args.vivado_bat, access_log=access_log,
                     live_csv=not args.offline_csv)
    from .multi import MultiState
    from .multi_http import make_multi_handler
    multi = None if args.legacy_ui else MultiState(state, derive_project(document))
    if multi is not None:
        multi.profile_owner = ProfileOwner(multi, document)
    handler = make_handler(state)
    if multi is not None:
        handler = make_multi_handler(handler, multi)
    httpd, port = bind_server(args.host, args.port, handler)
    url = f"http://localhost:{port}/"
    print(f"ILA Scope running: {url}")
    print(f"Profile: {args.profile}  CSV: {csv_path}")
    if not args.no_browser:
        threading.Timer(0.8, lambda: open_browser(url)).start()
        print("Opening browser...")
    try:
        httpd.serve_forever()
    finally:
        if multi is not None:
            multi.shutdown()
        state.supervisor.stop_capture("application_shutdown")
        httpd.server_close()


if __name__ == "__main__":
    main()
