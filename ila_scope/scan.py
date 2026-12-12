"""Parse the read-only scan output and turn it into Profile suggestions.

The scan answers the questions a customer would otherwise have to answer by
hand in Vivado: which device is the FPGA, which ILA cores exist, how deep they
are, and what the probe names/widths are (CSV columns use those names).

A scan only counts as ``ok`` when the batch process exited 0, printed its
``SCAN|DONE`` marker with matching counts, and every record is tied to the
target/device that was selected. Anything else keeps its diagnostics but
yields no suggestion that could be applied.
"""
from __future__ import annotations

import fnmatch
import os
import re
import signal
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from ila_scope.scan_tcl import render_scan_tcl

_FPGA_PART = re.compile(r"^x[a-z0-9]", re.IGNORECASE)
_TAIL_CHARS = 4000


def is_fpga_part(part: str) -> bool:
    """Xilinx programmable parts start with x; DAPs (arm_dap) never do."""
    part = (part or "").strip()
    return bool(_FPGA_PART.match(part)) and "dap" not in part.lower()


def target_serial(target: str) -> str:
    """The serial is the last path component of a hw_target name."""
    return (target or "").strip().rstrip("/").rsplit("/", 1)[-1]


def device_matches(selector: str, name: str, part: str) -> bool:
    """Same meaning as the capture Tcl: instance name, PART, or a glob of either."""
    selector = (selector or "").strip()
    return bool(selector) and (selector in (name, part) or fnmatch.fnmatchcase(name, selector)
                               or fnmatch.fnmatchcase(part, selector))


@dataclass
class Probe:
    name: str
    width: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "width": self.width}


# ---- the one I/Q pairing algorithm (the UI only displays its result) ---------
_ROLE = re.compile(r"^([iq])(\d*)$", re.IGNORECASE)
_BUS_SUFFIX = re.compile(r"\[[^\]]*\]\s*$")


def _iq_role(probe: Probe) -> tuple[str, tuple[str, ...]] | None:
    """Identify the signal role without treating hierarchy/input prefixes as I/Q.

    A terminal role on the leaf signal wins (i_dfb_i / i_dfb_q). Otherwise
    retain the single-role naming rule. Full hierarchy and every other token
    remain in the key, so different instances/channels cannot be combined.
    """
    name = _BUS_SUFFIX.sub("", probe.name.strip())
    path = re.split(r"[/\\]", name)
    tokens = [t for t in re.split(r"[^A-Za-z0-9]+", path[-1]) if t]
    hits = [k for k, t in enumerate(tokens) if _ROLE.match(t)]
    if tokens and _ROLE.match(tokens[-1]):
        position = len(tokens) - 1
    elif len(hits) == 1:
        position = hits[0]
    else:
        return None
    match = _ROLE.match(tokens[position])
    key = (tuple(p.lower() for p in path[:-1]) + ("/",)
           + tuple(t.lower() for t in tokens[:position]) + ("@" + match.group(2),)
           + tuple(t.lower() for t in tokens[position + 1:]))
    return match.group(1).lower(), key


def iq_pairs(probes: list[Probe]) -> list[dict[str, Any]]:
    """All unambiguous same-channel, same-width I/Q pairs, in probe order."""
    groups: dict[tuple[str, ...], dict[str, list[Probe]]] = {}
    for probe in probes:
        if type(probe.width) is not int or not 1 <= probe.width <= 32:
            continue
        role = _iq_role(probe)
        if role is not None:
            groups.setdefault(role[1], {"i": [], "q": []})[role[0]].append(probe)
    pairs = []
    for channel in groups.values():
        if len(channel["i"]) == 1 and len(channel["q"]) == 1 \
                and channel["i"][0].width == channel["q"][0].width:
            pairs.append({"i": channel["i"][0].name, "q": channel["q"][0].name,
                          "bits": channel["i"][0].width})
    order = {p.name: n for n, p in enumerate(probes)}
    return sorted(pairs, key=lambda p: min(order[p["i"]], order[p["q"]]))


def iq_status(probes: list[Probe]) -> str:
    count = len(iq_pairs(probes))
    return "none" if count == 0 else ("unique" if count == 1 else "ambiguous")


def pick_iq(probes: list[Probe]) -> tuple[str, str]:
    """The I/Q pair only when it is unique; ambiguity is a manual choice."""
    pairs = iq_pairs(probes)
    return (pairs[0]["i"], pairs[0]["q"]) if len(pairs) == 1 else ("", "")


@dataclass
class Core:
    name: str
    depth: int | None = None
    probes: list[Probe] = field(default_factory=list)
    device: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "depth": self.depth, "device": self.device,
                "probes": [p.to_dict() for p in self.probes],
                "iq_pairs": iq_pairs(self.probes), "iq_status": iq_status(self.probes)}


@dataclass
class ScanResult:
    target: str = ""
    targets: list[str] = field(default_factory=list)
    devices: list[dict[str, str]] = field(default_factory=list)
    selected: dict[str, str] = field(default_factory=dict)
    cores: list[Core] = field(default_factory=list)
    vios: list[str] = field(default_factory=list)
    ltx_applied: list[dict[str, str]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    # Vendor diagnostics that explain empty probe lists: a probes file that does
    # not match the programmed design (27-1974) silently yields zero probes.
    warnings: list[str] = field(default_factory=list)
    # Integrity problems that make the transcript untrustworthy as a whole.
    issues: list[str] = field(default_factory=list)
    done: bool = False
    done_counts: dict[str, int] = field(default_factory=dict)
    returncode: int | None = None
    timed_out: bool = False
    process_error: str = ""
    stdout_tail: str = ""
    stderr_tail: str = ""
    log_path: str = ""
    request: dict[str, str] = field(default_factory=dict)
    # The batch's process tree was not confirmed gone (timeout or error path). The app keeps
    # its gate closed and re-asks ``exit_check`` (read-only) before admitting anything again.
    exit_unconfirmed: bool = False
    exit_detail: str = ""
    exit_check: Any = field(default=None, repr=False, compare=False)

    @property
    def fpga_devices(self) -> list[dict[str, str]]:
        return [d for d in self.devices if is_fpga_part(d.get("part", ""))]

    def core(self, name: str) -> Core | None:
        for c in self.cores:
            if c.name == name:
                return c
        return None

    @property
    def status(self) -> str:
        codes = [e.split("|", 1)[0] for e in self.errors]
        if self.exit_unconfirmed:
            return "exit_unconfirmed"
        if self.timed_out:
            return "timeout"
        if self.process_error:
            return "failed"
        if any(c in ("target_ambiguous", "device_ambiguous") for c in codes):
            return "selection_required"
        if any(c in ("target_not_found", "device_not_found") for c in codes):
            return "mismatch"
        if self.errors or self.returncode not in (None, 0):
            return "failed"
        if not self.done or self.issues:
            return "incomplete"
        if not self.cores:
            return "no_cores"
        if not any(c.probes for c in self.cores):
            return "no_probes"
        return "ok"

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status, "ok": self.ok,
                "target": self.target, "targets": self.targets,
                "target_choices": [{"target": t, "serial": target_serial(t)} for t in self.targets],
                "devices": self.devices, "selected_device": self.selected,
                "cores": [c.to_dict() for c in self.cores], "vios": self.vios,
                "ltx_applied": self.ltx_applied, "errors": self.errors,
                "warnings": self.warnings, "issues": self.issues,
                "fpga_devices": self.fpga_devices, "done": self.done,
                "returncode": self.returncode, "timed_out": self.timed_out,
                "process_error": self.process_error, "exit_unconfirmed": self.exit_unconfirmed,
                "exit_detail": self.exit_detail, "stdout_tail": self.stdout_tail,
                "stderr_tail": self.stderr_tail, "log_path": self.log_path,
                "request": self.request}


_VENDOR_WARN = {"27-1974": "LTX 与器件中已烧的设计不匹配（27-1974）：探针列表会为空，请改用本次实现导出的 ltx",
                "27-3413": "LTX 里有核在器件上找不到（27-3413）：LTX 与当前 bit 不是同一次实现"}


def _vendor_warnings(text: str) -> list[str]:
    return [f"[Labtools {code}] {message}" for code, message in _VENDOR_WARN.items()
            if code in (text or "")]


def _add_warning(result: ScanResult, message: str) -> None:
    if message not in result.warnings:
        result.warnings.append(message)


def parse_scan_output(text: str) -> ScanResult:
    result = ScanResult()
    for message in _vendor_warnings(text):
        _add_warning(result, message)
    current: Core | None = None
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line.startswith("SCAN|"):
            continue
        parts = line[len("SCAN|"):].split("|")
        kind = parts[0]
        if kind == "TARGET" and len(parts) >= 2:
            result.target = parts[1]
        elif kind == "TARGETS" and len(parts) >= 2:
            result.targets = [t for t in parts[1].split(",") if t]
        elif kind == "DEVICE" and len(parts) >= 3:
            result.devices.append({"name": parts[1], "part": parts[2]})
        elif kind == "SELECTED" and len(parts) >= 3:
            result.selected = {"name": parts[1], "part": parts[2],
                               "how": parts[3] if len(parts) >= 4 else ""}
        elif kind == "LTX" and len(parts) >= 4:
            result.ltx_applied.append({"device": parts[1], "status": parts[2],
                                       "detail": parts[3]})
        elif kind == "ILA" and len(parts) >= 2:
            depth = parts[2] if len(parts) >= 3 and parts[2].isdigit() else None
            current = Core(name=parts[1], depth=int(depth) if depth else None,
                           device=parts[3] if len(parts) >= 4 else "")
            if result.core(current.name) is not None:
                result.issues.append(f"duplicate ILA core record: {current.name}")
            result.cores.append(current)
        elif kind == "PROBE" and len(parts) >= 3:
            width = parts[3] if len(parts) >= 4 and parts[3].isdigit() else None
            probe = Probe(name=parts[2], width=int(width) if width else None)
            owner = current if current is not None and parts[1] == current.name else result.core(parts[1])
            if owner is None:
                result.issues.append(f"probe {parts[2]!r} belongs to unknown core {parts[1]!r}")
            elif any(p.name == probe.name for p in owner.probes):
                result.issues.append(f"duplicate probe {probe.name!r} in core {owner.name}")
            else:
                owner.probes.append(probe)
        elif kind == "VIO" and len(parts) >= 2:
            result.vios.append(parts[1])
        elif kind == "WARN":
            _add_warning(result, "[scan] " + "|".join(parts[1:]))
        elif kind == "ERROR":
            result.errors.append("|".join(parts[1:]))
        elif kind == "DONE":
            result.done = True
            for item in parts[1:]:
                key, _, value = item.partition("=")
                if key and value.isdigit():
                    result.done_counts[key] = int(value)
    _check_integrity(result)
    return result


def _check_integrity(result: ScanResult) -> None:
    if not result.done:
        if not result.errors:
            result.issues.append("no SCAN|DONE marker: output is incomplete or truncated")
        return
    if result.errors:
        return
    counts = {"ilas": len(result.cores), "probes": sum(len(c.probes) for c in result.cores)}
    for key, parsed in counts.items():
        declared = result.done_counts.get(key)
        if declared is not None and declared != parsed:
            result.issues.append(f"truncated output: DONE declares {key}={declared} but {parsed} parsed")
    if not result.target:
        result.issues.append("no SCAN|TARGET record: the scanned JTAG target is unknown")
    elif result.targets and result.target not in result.targets:
        _add_warning(result, f"[scan] opened target {result.target} is not among the enumerated targets")
    names = {d["name"]: d for d in result.devices}
    if not result.selected:
        result.issues.append("no SCAN|SELECTED record: the scanned FPGA device is unknown")
    else:
        chosen = names.get(result.selected["name"])
        if chosen is None:
            result.issues.append(f"selected device {result.selected['name']} is not in the device list")
        elif not is_fpga_part(chosen.get("part", "")):
            result.issues.append(f"selected device {result.selected['name']} is not an FPGA")
        for core in result.cores:
            if core.device and core.device != result.selected["name"]:
                result.issues.append(f"core {core.name} belongs to device {core.device}, "
                                     f"not the selected {result.selected['name']}")
    for entry in result.ltx_applied:
        if entry["status"] in ("fail", "missing", "skipped"):
            _add_warning(result, f"[LTX {entry['status']}] {entry['detail']} — 探针列表可能为空")
    if not result.cores:
        _add_warning(result, "未发现 ILA 核：请确认 LTX 与器件中已烧的 bit 来自同一次实现。")
    for core in result.cores:
        if not core.probes:
            _add_warning(result, f"ILA 核 {core.name} 没有探针：多半是 LTX 与当前 bit 不匹配。")


def verify_request(result: ScanResult, request: dict[str, str], *, allow_stale_device=False) -> None:
    """Tie the transcript to what was asked for; never trust the process alone."""
    result.request = dict(request)
    serial = (request.get("jtag_serial") or "").strip()
    if serial and result.target and target_serial(result.target).lower() != serial.lower():
        result.issues.append(f"scanned target serial {target_serial(result.target)} "
                             f"does not match requested jtag_serial {serial}")
    selector = (request.get("device") or "").strip()
    fpga = result.fpga_devices
    permitted_replacement = (allow_stale_device and request.get("ltx") and result.selected
        and result.selected.get("how") == "stale_selector_single" and len(fpga) == 1
        and fpga[0]["name"] == result.selected["name"])
    if selector and result.selected and not permitted_replacement \
            and not device_matches(selector, result.selected["name"], result.selected["part"]):
        result.issues.append(f"scanned device {result.selected['name']} ({result.selected['part']}) "
                             f"does not match requested device {selector}")


def suggest_profile_patch(scan: ScanResult, profile: dict[str, Any]) -> dict[str, Any]:
    """Fill only what the hardware can prove; leave sampling rate alone.

    I and Q are replaced together or not at all, a pair is never guessed among
    several, and capture/trigger probes and the sample clock stay manual.
    """
    patch: dict[str, Any] = {}
    fpgas = scan.fpga_devices
    if not str(profile.get("device", "") or "").strip():
        if scan.selected.get("name"):
            patch["device"] = scan.selected["name"]
        elif len(fpgas) == 1:
            patch["device"] = fpgas[0]["name"]

    wanted = str(profile.get("ila_name", "") or "").strip()
    core = scan.core(wanted) if wanted else None
    if core is None and len(scan.cores) == 1:
        core = scan.cores[0]
        patch["ila_name"] = core.name
    elif core is None and len(scan.cores) > 1:
        patch["core_choices"] = [c.name for c in scan.cores]
    if core is not None:
        if core.depth:
            patch["points"] = core.depth
        existing = profile.get("probes") or {}
        ex_i = ((existing.get("i") or {}).get("column") or "").strip()
        ex_q = ((existing.get("q") or {}).get("column") or "").strip()
        names = {p.name for p in core.probes}
        pairs = iq_pairs(core.probes)
        if ex_i and ex_q and ex_i != ex_q and ex_i in names and ex_q in names:
            patch["iq_status"] = "kept"
            widths = {p.name: p.width for p in core.probes}
            if widths[ex_i] is not None and widths[ex_i] != widths[ex_q]:
                patch["iq_note"] = f"现有 I/Q 位宽不同（{widths[ex_i]} / {widths[ex_q]}），请核对"
        elif len(pairs) == 1:
            patch.update(iq_status="unique", i_col=pairs[0]["i"], i_bits=pairs[0]["bits"],
                         q_col=pairs[0]["q"], q_bits=pairs[0]["bits"])
        else:
            patch["iq_status"] = "ambiguous" if pairs else "none"
            patch["iq_choices"] = pairs
    patch["probe_choices"] = [p.name for p in core.probes] if core else []
    return patch


def _text(value: Any) -> str:
    if value is None:
        return ""
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else str(value)


class ScanTimeout(subprocess.TimeoutExpired):
    """A scan batch timed out; ``exited()`` is a read-only re-check of its process tree.

    ``exited()`` never signals anything and answers False on any doubt. A runner that
    raises a plain TimeoutExpired is taken to have confirmed the exit itself.
    """

    def __init__(self, cmd, timeout, output=None, stderr=None, exited=None, detail=""):
        super().__init__(cmd, timeout, output=output, stderr=stderr)
        self.exited = exited
        self.detail = detail


class ScanAbort(RuntimeError):
    """The runner failed after starting the batch and could not confirm it is gone."""

    def __init__(self, message, stdout="", stderr="", exited=None, detail=""):
        super().__init__(message)
        self.stdout, self.stderr, self.exited, self.detail = stdout, stderr, exited, detail


def _tree_exit_check(proc, adapter, pgid, drained):
    """Read-only 'is the batch's whole tree gone?' for a tree this runner started.

    POSIX: the batch leads its own process group, so the group is empty (ESRCH) only when
    no descendant is left. Windows: the owned-tree adapter (PID + creation identity).
    Either way the pipes must also have reached EOF, because a descendant that left the
    tree still holds them. Nothing here signals a process, and any error is "not exited".
    """
    state = {"drained": drained}

    def exited() -> bool:
        try:
            if adapter is not None:
                if not adapter.exited(proc):
                    return False
            else:
                proc.poll()
                try:
                    os.killpg(pgid, 0)
                    return False
                except ProcessLookupError:
                    pass
            if not state["drained"]:
                try:
                    proc.communicate(timeout=0.5)
                except subprocess.TimeoutExpired:
                    return False
                state["drained"] = True
            return True
        except Exception:
            return False

    return exited


def _stop_batch(proc, adapter, pgid):
    """Terminate only the tree this runner started, once, before the leader is reaped."""
    try:
        if adapter is not None:
            adapter.terminate(proc)
        else:
            os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        return ""
    except Exception as exc:
        return f"terminating the scan batch's process tree failed: {exc!r}"
    return ""


def default_scan_runner(cmd: list[str], timeout_s: float, *, adapter=None, cancel_event=None):
    """Run the scan batch. A failure only counts as handled once its tree is confirmed gone.

    ``adapter`` is the Windows owned-process-tree boundary (supervisor.ProcessTreeAdapter by
    default on nt, injectable for tests); on POSIX the batch gets its own session instead.
    """
    posix = os.name != "nt"
    if adapter is None and not posix:
        from ila_scope.supervisor import ProcessTreeAdapter
        adapter = ProcessTreeAdapter()
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            encoding="utf-8", errors="replace",
                            start_new_session=posix and adapter is None)
    pgid = proc.pid
    detail = ""
    if adapter is not None:
        proc._ila_scope_owned = True
        try:
            adapter.track(proc)
        except Exception as exc:
            detail = f"tracking the scan batch's process tree failed: {exc!r}"
    try:
        if cancel_event is None:
            out, err = proc.communicate(timeout=timeout_s)
        else:
            deadline = time.monotonic() + timeout_s
            while True:
                if cancel_event.is_set():
                    raise RuntimeError("Owned scan cancelled by application shutdown/release")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(cmd, timeout_s)
                try:
                    out, err = proc.communicate(timeout=min(.1, remaining))
                    break
                except subprocess.TimeoutExpired:
                    continue
    except BaseException as failure:
        if not isinstance(failure, Exception):
            raise
        first = failure if isinstance(failure, subprocess.TimeoutExpired) else None
        out, err = (first.stdout, first.stderr) if first else (None, None)
        detail = (detail + " " + _stop_batch(proc, adapter, pgid)).strip()
        drained = False
        try:
            out, err = proc.communicate(timeout=5)
            drained = True
        except subprocess.TimeoutExpired as late:
            out, err = late.stdout or out, late.stderr or err
        except Exception as exc:
            detail = (detail + f" collecting the batch's output failed: {exc!r}").strip()
        exited = _tree_exit_check(proc, adapter, pgid, drained)
        deadline = time.monotonic() + 3
        while not exited() and time.monotonic() < deadline:
            time.sleep(0.05)
        if first is not None:
            raise ScanTimeout(cmd, timeout_s, output=out, stderr=err, exited=exited, detail=detail) from None
        if exited():
            raise
        raise ScanAbort(f"{type(failure).__name__}: {failure}", _text(out), _text(err), exited, detail) from failure
    else:
        if adapter is not None:
            # A successful wrapper/EOF cannot release an uninspected tree or
            # a surviving child. Preserve the gate and a read-only recheck;
            # successful scans do not implicitly terminate such descendants.
            exited = _tree_exit_check(proc, adapter, pgid, True)
            if not exited():
                observation = getattr(adapter, 'inspection', {})
                error = observation.get('error') if isinstance(observation, dict) else None
                detail = (detail + ' ' + (error or 'owned scan process tree is not confirmed exited')).strip()
                raise ScanAbort('Scan process tree exit is unconfirmed', _text(out), _text(err), exited, detail)
        return SimpleNamespace(returncode=proc.returncode, stdout=out, stderr=err)


def run_scan(vivado_bat: str, hw_url: str, ltx_file: str, workdir: Path,
             timeout_s: int = 240, *, jtag_serial: str = "", device: str = "",
             runner=None, cancel_event=None, allow_stale_device=False) -> ScanResult:
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    tcl_path = workdir / "scan_hw.tcl"
    tcl_path.write_text(render_scan_tcl({"hw_url": hw_url, "ltx_file": ltx_file,
                                         "jtag_serial": jtag_serial, "device": device,
                                         "allow_stale_device": allow_stale_device}),
                        encoding="utf-8")
    cmd = [vivado_bat, "-mode", "batch", "-nojournal", "-nolog", "-notrace",
           "-source", str(tcl_path)]
    stdout = stderr = process_error = ""
    returncode: int | None = None
    timed_out = False
    exit_check = None
    exit_detail = ""
    try:
        if runner is None and cancel_event is not None:
            done = default_scan_runner(cmd, timeout_s, cancel_event=cancel_event)
        else:
            done = (runner or default_scan_runner)(cmd, timeout_s)
        returncode, stdout, stderr = done.returncode, _text(done.stdout), _text(done.stderr)
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        stdout, stderr = _text(exc.stdout), _text(exc.stderr)
        exit_check, exit_detail = getattr(exc, "exited", None), getattr(exc, "detail", "")
    except Exception as exc:  # the batch could not run at all, or could not be stopped
        process_error = f"{type(exc).__name__}: {exc}"
        stdout, stderr = _text(getattr(exc, "stdout", None)), _text(getattr(exc, "stderr", None))
        exit_check, exit_detail = getattr(exc, "exited", None), getattr(exc, "detail", "")
    # A runner that reports an exit re-check is only believed once the check says the tree is gone.
    unconfirmed = False
    if callable(exit_check):
        try:
            unconfirmed = not bool(exit_check())
        except Exception as exc:
            unconfirmed = True
            exit_detail = f"{exit_detail} exit check failed: {exc!r}".strip()
    log_path = workdir / "scan_hw.log"
    log_error = ""
    try:
        log_path.write_text(f"=== stdout ===\n{stdout}\n=== stderr ===\n{stderr}\n"
                            f"=== exit: returncode={returncode} timed_out={timed_out} "
                            f"error={process_error} exit_unconfirmed={unconfirmed} {exit_detail} ===\n",
                            encoding="utf-8", errors="replace")
    except OSError as exc:
        log_error = f"scan log could not be written: {exc}"
    result = parse_scan_output(stdout)
    result.returncode, result.timed_out, result.process_error = returncode, timed_out, process_error
    result.stdout_tail, result.stderr_tail = stdout[-_TAIL_CHARS:], stderr[-_TAIL_CHARS:]
    result.log_path = str(log_path)
    for message in _vendor_warnings(stderr):
        _add_warning(result, message)
    for line in stderr.splitlines():
        if line.strip().upper().startswith("WARNING:") and len(result.warnings) < 40:
            _add_warning(result, line.strip())
    if timed_out:
        result.errors.append(f"timeout|scan did not finish within {timeout_s} s")
    if unconfirmed:
        result.exit_unconfirmed, result.exit_check, result.exit_detail = True, exit_check, exit_detail
        result.errors.append("exit_unconfirmed|the scan batch's process tree is not confirmed exited"
                             + (f" ({exit_detail})" if exit_detail else "")
                             + "; capture, scan and Profile writes stay refused until it is gone")
    if process_error:
        result.errors.append(f"process|{process_error}")
    if log_error:
        _add_warning(result, log_error)
    verify_request(result, {"hw_url": hw_url, "ltx": ltx_file, "jtag_serial": jtag_serial,
                            "device": device}, allow_stale_device=allow_stale_device)
    return result
