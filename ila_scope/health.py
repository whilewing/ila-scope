#!/usr/bin/env python3
"""Layered self-check engine (P1, offline-safe).

Ten layers, bottom-up. Hardware layers (hw_server/usb/jtag/device/cores/
trigger) default to SKIPPED (ok=None) unless a checker is injected — the
packaged Windows app wires real checkers; unit tests and WSL dev stay
offline. CSV layers (fresh/columns/data_quality) and the capture-log layer always
run for real.

Layer dict: {id, name, ok (True/False/None=skipped), message, fix, warnings?}
Overall: fail if any ok is False; warn if any warnings; else ok.
"""
from __future__ import annotations

import csv
import re
import socket
import time
from pathlib import Path
from typing import Any, Callable

from .profile import check_header

LAYER_DEFS = [
    ("hw_server", "hw_server 服务", "一键重启 hw_server"),
    ("usb_cable", "USB 线缆", "检查 USB 线缆/驱动"),
    ("jtag_target", "JTAG 目标", "确认板子已上电"),
    ("device", "FPGA 器件", "检查供电/JTAG 链路"),
    ("debug_cores", "调试核 VIO/ILA", "bit 与 Profile 不匹配（P2 重烧）"),
    ("ila_trigger", "ILA 触发", "检查触发条件/时钟"),
    ("csv_fresh", "CSV 新鲜度", "检查采集进程是否存活"),
    ("capture_log", "采集日志", "看 work\\capture\\capture_gen.log 的报错"),
    ("columns", "探针列名", "Profile 与 bit 不匹配，核对列名"),
    ("data_quality", "数据合理性", "检查时钟/复位/分频配置"),
]
HW_LAYERS = {"hw_server", "usb_cable", "jtag_target", "device", "debug_cores", "ila_trigger"}


def skipped(layer_id: str, why: str = "offline: no hardware checker wired") -> dict[str, Any]:
    name = next(n for i, n, _ in LAYER_DEFS if i == layer_id)
    fix = next(f for i, _, f in LAYER_DEFS if i == layer_id)
    return {"id": layer_id, "name": name, "ok": None,
            "message": f"skipped: {why}", "fix": fix}


def hw_server_check(host: str = "localhost", port: int = 3121, timeout: float = 2.0) -> dict[str, Any]:
    """Production checker: TCP-connect to hw_server (real, hardware needs)."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return {"id": "hw_server", "name": "hw_server 服务", "ok": True,
                    "message": f"{host}:{port} listening", "fix": ""}
    except Exception as e:
        return {"id": "hw_server", "name": "hw_server 服务", "ok": False,
                "message": f"{host}:{port} unreachable: {e!r}",
                "fix": "一键重启 hw_server"}


def check_csv_fresh(csv_path: str | Path, max_age_s: float = 10.0) -> tuple[bool, str]:
    p = Path(csv_path)
    if not p.exists():
        return False, f"CSV missing: {p}"
    try:
        size = p.stat().st_size
    except Exception as e:
        return False, f"CSV stat failed: {e!r}"
    if size == 0:
        return False, "CSV empty (0 bytes)"
    age = time.time() - p.stat().st_mtime
    if age > max_age_s:
        return False, f"CSV stale: age {age:.1f}s > {max_age_s:.0f}s — 采集进程可能已停"
    return True, f"fresh: age {age:.1f}s, {size} bytes"


def _read_header(csv_path: str | Path) -> list[str]:
    with open(csv_path, "r", newline="", errors="replace") as f:
        return next(csv.reader(f))


def check_columns(profile: dict[str, Any], header: list[str]) -> list[str]:
    return check_header(profile, header)


def check_data_quality(
    profile: dict[str, Any], csv_path: str | Path, result=None
) -> tuple[bool, list[str], dict[str, Any]]:
    """Content guards: warn-only except row-count mismatch (error,拦错).

    Returns (ok, warnings, info). Viewing is never blocked except when the
    row count disagrees with profile.points (ILA-depth bound violated).
    Pass result= (a shared analyze_csv product) to skip re-parsing.
    """
    from spectrum_core import analyze_csv  # local import: keeps module import light

    warnings: list[str] = []
    probes = profile.get("probes", {})
    i_col = str(probes.get("i", {}).get("column", ""))
    q_col = str(probes.get("q", {}).get("column", ""))
    try:
        bits = int(probes.get("i", {}).get("bits", 16))
    except Exception:
        bits = 16
    from .profile import effective_fs_hz
    fs = effective_fs_hz(profile)
    dec = profile.get("decimation", 1)
    try:
        dec_arg = int(dec)
    except Exception:
        dec_arg = 1
    try:
        res = (result if result is not None
               else analyze_csv(csv_path, fs_hz=fs, decimation=dec_arg, phase=0,
                                i_col=i_col or None, q_col=q_col or None, bits=bits))
    except (ValueError, FileNotFoundError, OSError) as e:
        return False, [f"解析失败: {e}"], {}
    s = res.summary()
    info = {"raw_rows": s["raw_rows"], "sample_count": s["sample_count"],
            "main_mhz": round(s["main_freq_mhz"], 6),
            "repeat_median": s.get("repeat_median")}
    expected = profile.get("points")
    if isinstance(expected, int) and s["raw_rows"] != expected:
        return False, [f"行数 {s['raw_rows']} ≠ Profile 点数 {expected}：ILA 深度不匹配，请调小点数"], info
    import numpy as np
    mag = np.maximum(np.abs(res.i_data), np.abs(res.q_data))
    if mag.size and float(np.max(mag)) == 0.0:
        warnings.append("全零数据：检查时钟/复位/触发")
    else:
        uniq = len(np.unique(res.i_data.astype(np.int64)))
        if uniq <= 2:
            warnings.append(f"恒值数据 (I unique={uniq})：检查时钟/复位/触发")
    rep = float(s.get("repeat_median") or 1.0)
    if rep > 1.5 and dec_arg == 1:
        warnings.append(f"重复采样 repeat≈{rep:.1f} (decimation=1)：疑似分频/hold 错配")
    return True, warnings, info


def _capture_runtime_lines(path: Path, log_start: int | None = None) -> list[str]:
    """Read one capture session only, excluding Vivado's echoed Tcl source."""
    with path.open("rb") as handle:
        handle.seek(0, 2)
        size = handle.tell()
        start = max(0, size - 4_000_000, log_start or 0)
        handle.seek(start)
        if start > (log_start or 0):
            handle.readline()  # do not parse a partial first line
        lines = handle.read().decode("utf-8", "replace").splitlines()
    runtime = [line for line in lines
               if not line.lstrip().startswith("#") and 'lerr "' not in line]
    latest = 0
    for index, line in enumerate(runtime):
        if line.startswith("=== ila_capture_loop") or line.startswith("[INFO] Connecting hw_server:"):
            latest = index
    return runtime[latest:]


def hw_layers_from_log(path: str | Path, tail_lines: int = 400, *,
                       log_start: int | None = None) -> dict[str, dict[str, Any]]:
    """Derive the five hardware layers from the capture log.

    These are *log-derived*, not independent probes: they say what the last
    capture session actually managed to do. Unknown stays None (skipped)
    rather than being reported as a pass.

    The whole current session is scanned (up to 4 MB), because open/target/
    core evidence sits at its head while errors accumulate at its tail.
    """
    path = Path(path)
    if not path.is_file():
        return {}
    try:
        stat = path.stat()
        cache_key = (str(path), log_start)
        cached = _HW_CACHE.get(cache_key)
        if cached and cached[0] == stat.st_size and cached[1] == stat.st_mtime_ns:
            return cached[2]
        runtime = _capture_runtime_lines(path, log_start)
    except OSError:
        return {}
    if not any(line.strip() for line in runtime):
        return {}
    text = "\n".join(runtime)
    opened = "RESULT:OPENED=" in text
    no_target = "NO_JTAG_TARGET" in text or "open_target FAIL" in text
    refresh_fail = "refresh FAIL" in text
    counts = re.findall(r"RESULT:ILA=(\d+)", text)
    ila_count = int(counts[-1]) if counts else None
    missing = bool(re.search(r"\b\w+\s+not found", text))
    armed = ("trigger was armed" in text or "TRIGGER immediate" in text
             or "TRIGGER value probe=" in text)
    trigger_err = "TRIGGER_PROBE_NOT_UNIQUE" in text
    mismatch = "27-1972" in text
    layers: dict[str, dict[str, Any]] = {}

    def put(layer_id: str, ok: bool | None, message: str, warnings=None):
        layers[layer_id] = {"id": layer_id, "ok": ok, "message": message,
                            "warnings": warnings or [], "source": "capture_log"}

    if no_target:
        put("usb_cable", False, "日志：找不到 JTAG 目标（线缆/驱动/供电）")
        put("jtag_target", False, "日志：open_hw_target 失败")
    elif opened:
        put("usb_cable", True, "日志：JTAG 目标已打开，线缆在线")
        put("jtag_target", True, "日志：open_hw_target 成功")
    else:
        put("usb_cable", None, "日志：尚未打开 JTAG 目标（未采集）")
        put("jtag_target", None, "日志：尚未打开 JTAG 目标（未采集）")

    if refresh_fail:
        put("device", False, "日志：refresh_hw_device 失败（器件/bit 不匹配或链路中断）")
    elif opened:
        put("device", True, "日志：器件已刷新" + ("（设计与 ltx 不匹配）" if mismatch else ""),
            ["设备内设计与 probes 文件不匹配（Labtools 27-1972），列名可能对不上"] if mismatch else [])
    else:
        put("device", None, "日志：尚未刷新器件（未采集）")

    if missing:
        put("debug_cores", False, "日志：Profile 指定的 ILA 核不存在")
    elif ila_count is not None:
        put("debug_cores", ila_count >= 1, f"日志：发现 {ila_count} 个 ILA 核")
    else:
        put("debug_cores", None, "日志：尚未枚举调试核")

    if trigger_err:
        put("ila_trigger", False, "日志：触发探针不唯一")
    elif armed:
        put("ila_trigger", True, "日志：触发已配置并成功启动")
    else:
        put("ila_trigger", None, "日志：尚未配置触发")
    _HW_CACHE[cache_key] = (stat.st_size, stat.st_mtime_ns, layers)
    return layers


_HW_CACHE: dict[tuple[str, int | None], tuple[int, int, dict]] = {}
_MISMATCH_CACHE: dict[tuple[str, int | None], tuple[int, int, bool]] = {}


def _mismatch_in_log(path: Path, log_start: int | None = None) -> bool:
    """True only for Labtools 27-1972 in the selected capture session."""
    try:
        stat = path.stat()
    except OSError:
        return False
    cache_key = (str(path), log_start)
    cached = _MISMATCH_CACHE.get(cache_key)
    if cached and cached[0] == stat.st_size and cached[1] == stat.st_mtime_ns:
        return cached[2]
    found = False
    try:
        found = any("27-1972" in line for line in _capture_runtime_lines(path, log_start))
    except OSError:
        pass
    _MISMATCH_CACHE[cache_key] = (stat.st_size, stat.st_mtime_ns, found)
    return found


def check_capture_log(path: str | Path, tail_lines: int = 400, *, log_start: int | None = None):
    """Explain a stalled plot from the capture log, not from guesswork.

    Returns (ok, message, warnings). ok=None means the log does not exist yet
    (capture never started). Errors *after* the last published frame are the
    ones that actually block refreshing; an ltx/design mismatch is a warning
    because capture may keep running with wrong probe mapping.
    """
    path = Path(path)
    if not path.is_file():
        return None, "未找到采集日志（尚未开始采集）", []
    try:
        lines = _capture_runtime_lines(path, log_start)
    except OSError as exc:
        return False, f"读采集日志失败: {exc!r}", []
    if not any(line.strip() for line in lines):
        return None, "采集日志为空（采集尚未写入内容）", []
    lines = lines[-tail_lines:]
    last_frame = -1
    last_number = None
    for index, line in enumerate(lines):
        if re.fullmatch(r"ILA_SCOPE EVENT=FRAME_PUBLISHED frames=\d+ attempt=\d+", line):
            last_frame = index
            match = re.search(r"frames=(\d+)", line)
            if match:
                last_number = int(match.group(1))
    tail = lines[last_frame + 1:] if last_frame >= 0 else lines
    errors = []
    for line in tail:
        if line.startswith(("ERROR:", "[ERROR] ")):
            signature = line.split("ERROR:", 1)[1].strip() if line.startswith("ERROR:") else line[8:].strip()
            if signature not in errors:
                errors.append(signature)
    mismatch = _mismatch_in_log(path, log_start)
    warnings = ["设备内设计与 probes 文件不匹配（Labtools 27-1972），列名可能对不上"] if mismatch else []
    if errors:
        return False, "最后成功帧之后有 %d 类错误: %s" % (len(errors), " | ".join(errors[:3])), warnings
    if last_frame < 0:
        return None, "当前采集会话尚无成功帧；最近 %d 行无错误" % len(lines), warnings
    return True, "最后成功帧 #%s，其后无错误（回看 %d 行）" % (
        last_number if last_number is not None else "?", len(lines)), warnings


class HealthChecker:
    def __init__(
        self,
        profile: dict[str, Any],
        csv_path: str | Path,
        probes: dict[str, Callable[[], dict[str, Any]]] | None = None,
        result_provider=None,
        max_age_s: float = 10.0,
        capture_log: str | Path | None = None,
        capture_log_start: int | None = None,
        capture_error: str | None = None,
    ):
        self.profile = profile
        self.csv_path = Path(csv_path)
        self.probes = probes or {}
        self.result_provider = result_provider
        self.max_age_s = max_age_s
        self.capture_log = Path(capture_log) if capture_log else None
        self.capture_log_start = capture_log_start
        self.capture_error = capture_error

    def run(self) -> dict[str, Any]:
        layers: list[dict[str, Any]] = []
        derived = hw_layers_from_log(self.capture_log, log_start=self.capture_log_start) if self.capture_log else {}
        for layer_id, name, fix in LAYER_DEFS:
            if layer_id in self.probes:
                try:
                    layer = self.probes[layer_id]()
                except Exception as e:
                    layer = {"id": layer_id, "name": name, "ok": False,
                             "message": f"checker crashed: {e!r}", "fix": fix}
                layers.append(layer)
            elif layer_id in HW_LAYERS:
                from_log = derived.get(layer_id)
                if from_log is None:
                    layers.append(skipped(layer_id, "未采集：没有可用的硬件检查依据"))
                else:
                    layers.append({**from_log, "name": name,
                                   "fix": "" if from_log.get("ok") else fix})
            elif layer_id == "csv_fresh":
                ok, msg = check_csv_fresh(self.csv_path, self.max_age_s)
                age = None
                try:
                    age = max(0.0, time.time() - Path(self.csv_path).stat().st_mtime)
                except OSError:
                    pass
                layers.append({"id": layer_id, "name": name, "ok": ok,
                               "message": msg, "fix": "" if ok else fix,
                               "age_s": age, "limit_s": self.max_age_s})
            elif layer_id == "capture_log":
                if self.capture_error:
                    layers.append({"id": layer_id, "name": name, "ok": False,
                                   "message": self.capture_error, "fix": fix, "warnings": []})
                elif self.capture_log is None:
                    layers.append(skipped(layer_id, "本次未配置采集日志路径"))
                else:
                    try:
                        ok, msg, warns = check_capture_log(self.capture_log, log_start=self.capture_log_start)
                    except Exception as exc:  # health must never 500
                        ok, msg, warns = False, f"自检异常: {exc!r}", []
                    layers.append({"id": layer_id, "name": name, "ok": ok,
                                   "message": msg, "fix": "" if ok else fix,
                                   "warnings": warns})
            elif layer_id == "columns":
                try:
                    header = _read_header(self.csv_path)
                    errs = check_columns(self.profile, header)
                    layers.append({"id": layer_id, "name": name,
                                   "ok": not errs,
                                   "message": "列名匹配" if not errs else "; ".join(errs),
                                   "fix": "" if not errs else fix})
                except Exception as e:
                    layers.append({"id": layer_id, "name": name, "ok": False,
                                   "message": f"读表头失败: {e!r}", "fix": fix})
            elif layer_id == "data_quality":
                try:
                    try:
                        shared = (self.result_provider()
                                  if self.result_provider else None)
                    except (ValueError, FileNotFoundError, OSError):
                        shared = None  # canonical 解析失败 message below
                    ok, warnings, info = check_data_quality(
                        self.profile, self.csv_path, result=shared)
                except Exception as e:  # health must never 500: report, don't raise
                    ok, warnings, info = False, [f"自检异常: {e!r}"], {}
                layers.append({"id": layer_id, "name": name, "ok": ok,
                               "message": info if ok and not warnings else ("; ".join(warnings) or info),
                               "fix": "" if ok else fix,
                               "warnings": warnings, "info": info})
        overall = "ok"
        if any(layer.get("ok") is False for layer in layers):
            overall = "fail"
        elif any(layer.get("warnings") for layer in layers):
            overall = "warn"
        summary = {
            "total": len(layers),
            "checked": sum(1 for layer in layers if layer.get("ok") is not None),
            "passed": sum(1 for layer in layers if layer.get("ok") is True),
            "failed": sum(1 for layer in layers if layer.get("ok") is False),
            "skipped": sum(1 for layer in layers if layer.get("ok") is None),
            "warned": sum(1 for layer in layers if layer.get("warnings")),
        }
        return {"layers": layers, "overall": overall, "summary": summary,
                "profile": str(self.profile.get("name", ""))}
