#!/usr/bin/env python3
"""Owned capture lifecycle, bounded failure fuse and successful-frame limit.

STARTING/OURS/COMPLETING/STOPPING never mean release is confirmed. IDLE is
reported only after the owned process tree exits; ERROR preserves failures.
A generic 27-3176 transport error does not identify an external JTAG owner.

Every atomic CSV publication emits ILA_SCOPE EVENT=FRAME_PUBLISHED;
RESULT:DONE_FRAMES must agree with those events and the requested count.
An anchored log tailer ignores source echoes and starts before launch output.
Production Windows process-tree inspection uses PID plus creation identity.
Injectable launchers/adapters keep the default regression entirely offline.
"""
from __future__ import annotations

import os
import json
import re
import socket
import subprocess
import threading
import time
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path, PureWindowsPath
from typing import Any, Callable
from uuid import uuid4

from .capture_tcl import render_capture_tcl

CAP_DONE_RE = re.compile(r"^ILA_SCOPE EVENT=FRAME_PUBLISHED frames=(\d+) attempt=(\d+)$")
CAP_TIMING_RE = re.compile(
    r"^ILA_SCOPE TIMING frames=(\d+) run=(\d+) wait=(\d+) upload=(\d+) write=(\d+) "
    r"validate=(\d+) publish=(\d+) total=(\d+)$")
JTAG_FREQ_RE = re.compile(r"^RESULT:JTAG_FREQ=(\d+)$")
CAP_FAIL_RE = re.compile(r"^\[ERROR\] CAPTURE idx=(\d+)\s+FAIL:\s*(.*)$")
DONE_RE = re.compile(r"^RESULT:DONE_FRAMES=(\d+)$")


def classify_capture_error(line: str) -> str:
    """A diagnostic category, not a claim about the hardware root cause."""
    text = line.lower()
    if "capture_setup" in text or "control.capture_mode" in text:
        return "capture_configuration"
    if "trigger_mark" in text or "trigger mark" in text:
        return "trigger_readback"
    if "corrupt" in text and ("ila" in text or "waveform" in text):
        return "waveform_readback"
    if "stage=csv_validate" in text or "csv_validation" in text:
        return "csv_validation"
    if "stage=csv_write" in text or "stage=csv_publish" in text:
        return "csv_publish"
    if "trigger_probe" in text or "trigger_compare_value" in text:
        return "trigger_config"
    if "27-3176" in text or "internal command" in text:
        return "hardware_transport"
    if "stage=upload" in text:
        return "waveform_readback"
    return "hardware_transport"


def _synchronized(method):
    @wraps(method)
    def locked(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return locked


def default_launcher(cmd: list[str], log_path: str):
    """Production launcher: detached Vivado batch appending to log_path."""
    with open(log_path, "a", encoding="utf-8", errors="replace") as logf:
        proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT)
    proc._ila_scope_owned = True
    proc._ila_scope_vivado_bin = str(PureWindowsPath(cmd[0]).parent)
    return proc


def parse_hw_url(hw_url: str) -> tuple[str, int]:
    """Split 'host:port' (default localhost:3121) for hw_server checks."""
    hw_url = (hw_url or "").strip() or "localhost:3121"
    if ":" in hw_url:
        host, _, port = hw_url.rpartition(":")
        try:
            return host.strip() or "localhost", int(port)
        except ValueError:
            pass
    return hw_url, 3121


def port_open(host: str, port: int, timeout: float = 2.0) -> bool:
    # 2026-10-16 fix: "localhost" may resolve to ::1 first while hw_server
    # listens on IPv4 127.0.0.1 — try 127.0.0.1 explicitly as fallback so
    # ensure_hw_server doesn't mis-fire a second hw_server.
    candidates = [host]
    if host.lower() == "localhost":
        candidates.append("127.0.0.1")
    for h in candidates:
        try:
            with socket.create_connection((h, port), timeout=timeout):
                return True
        except Exception:
            continue
    return False


def _tasklist_has(proc: str, args: list[str]) -> bool:
    """Run tasklist and grep, tolerating GBK output from Windows."""
    import subprocess as _sp
    try:
        r = _sp.run(args, capture_output=True, timeout=15)
        out = (r.stdout or b"").decode("utf-8", errors="replace")
        if proc.lower() not in out.lower():
            # retry with GBK (cmd.exe default) — utf-8 replace can mangle
            out = (r.stdout or b"").decode("gbk", errors="replace")
        return proc.lower() in out.lower()
    except Exception:
        return False


def hw_server_process_exists() -> bool:
    """Best-effort check: is hw_server.exe already running?

    Used by ensure_hw_server to avoid spawning a duplicate when the port
    isn't up yet (starting) or the port check flapped.
    """
    try:
        if os.name == "nt":
            return _tasklist_has("hw_server.exe",
                                 ["tasklist", "/FI", "IMAGENAME eq hw_server.exe"])
        wincmd = Path("/mnt/c/Windows/System32/cmd.exe")
        if wincmd.exists():
            return _tasklist_has("hw_server.exe",
                                 [str(wincmd), "/d", "/c", "tasklist"])
    except Exception:
        pass
    return False


def default_hw_server_starter(hw_server_bat: str, log_path: str):
    """Launch hw_server detached. Windows: Popen DETACHED; WSL: CIM create.

    Raises RuntimeError when no supported launch path exists (pure Linux).
    """
    if os.name == "nt":
        logf = open(log_path, "a", encoding="utf-8", errors="replace")
        DETACHED = 0x00000008
        NEW_GROUP = 0x00000200
        return subprocess.Popen(["cmd", "/c", hw_server_bat],
                                stdout=logf, stderr=subprocess.STDOUT,
                                creationflags=DETACHED | NEW_GROUP,
                                close_fds=True)
    wincmd = Path("/mnt/c/Windows/System32/cmd.exe")
    winps = Path("/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe")
    if wincmd.exists() and winps.exists():  # WSL driving Windows Vivado
        subprocess.run(
            [str(winps), "-NoProfile", "-Command",
             "Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
             f"-Arguments @{{CommandLine='cmd /c {hw_server_bat}'}}"],
            capture_output=True, timeout=60)
        return None  # CIM owns the process; readiness is polled via port
    raise RuntimeError("no hw_server launch path on this platform")


def kill_tree(pid: int) -> bool:
    """Best-effort kill of a launcher subtree (Windows taskkill /T).

    Popen.kill() only terminates the direct wrapper (cmd.exe running the
    .bat); without /T the vivado.exe child survives and keeps JTAG.
    Returns True only if taskkill reports success; caller still verifies exit.
    """
    try:
        pid = int(pid)
    except Exception:
        return False
    try:
        if os.name == "nt":
            result = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                                    capture_output=True, timeout=30)
            return result.returncode == 0
        wincmd = Path("/mnt/c/Windows/System32/cmd.exe")
        if wincmd.exists():  # WSL driving Windows Vivado
            result = subprocess.run([str(wincmd), "/d", "/c",
                                     f"taskkill /PID {pid} /T /F"],
                                    capture_output=True, timeout=30)
            return result.returncode == 0
    except Exception:
        pass
    return False


def windows_process_snapshot(*, runner=None) -> dict[int, tuple[int, str]]:
    """Read process ancestry and creation identity; never kill by image name."""
    powershell = ("powershell.exe" if os.name == "nt" else
                  "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe")
    query = ("$ErrorActionPreference='Stop'; "
             "@(Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,"
             "@{Name='Created';Expression={$_.CreationDate.ToUniversalTime().ToString('o')}}) "
             "| ConvertTo-Json -Compress")
    result = (runner or subprocess.run)([powershell, "-NoProfile", "-Command", query],
                                        capture_output=True, timeout=10)
    if result.returncode != 0:
        raise RuntimeError(f"Process tree inspection failed: {result.stderr!r}")
    output = result.stdout
    if isinstance(output, bytes):
        output = output.decode("utf-8-sig")
    rows = json.loads(output)
    if isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list) or not rows:
        raise RuntimeError('Process inspection returned no global process inventory')
    return {int(row["ProcessId"]): (int(row["ParentProcessId"]), str(row["Created"]))
            for row in rows}


_FILETIME_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)


def _birth_key(value) -> int:
    """UTC microseconds since FILETIME epoch; CIM dates have microsecond precision."""
    if type(value) is int and value > 0:
        return value
    if not isinstance(value, str):
        raise ValueError("Missing process creation identity")
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if stamp.tzinfo is None:
        raise ValueError("Process creation identity requires a UTC offset")
    delta = stamp.astimezone(timezone.utc) - _FILETIME_EPOCH
    result = (delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds
    if result <= 0:
        raise ValueError("Invalid process creation identity")
    return result


def _birth_text(value):
    return None if value is None else (_FILETIME_EPOCH + timedelta(microseconds=value)).isoformat()


def _windows_process_times(handle, *, kernel32=None):
    """GetProcessTimes(HANDLE, FILETIME*, FILETIME*, FILETIME*, FILETIME*).

    Popen retains the CreateProcess handle, including after the process exits.
    Never reopen the launched root by PID to establish its identity.
    """
    import ctypes
    from ctypes import wintypes
    api = kernel32 if kernel32 is not None else ctypes.WinDLL('kernel32', use_last_error=True)
    function = api.GetProcessTimes
    function.argtypes = [wintypes.HANDLE] + [wintypes.LPFILETIME] * 4
    function.restype = wintypes.BOOL
    created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
    if not function(handle, *(ctypes.byref(t) for t in (created, exited, kernel, user))):
        raise OSError(getattr(ctypes, 'get_last_error', lambda: 0)(), 'GetProcessTimes failed')
    def micros(stamp):
        return ((int(stamp.dwHighDateTime) << 32) | int(stamp.dwLowDateTime)) // 10
    birth, end = micros(created), micros(exited)
    if birth <= 0:
        raise ValueError('GetProcessTimes returned no creation identity')
    return birth, end or None


def windows_process_identity(proc):
    return _windows_process_times(int(proc._handle))


def terminate_windows_identity(pid, birth, *, kernel32=None):
    """Terminate one matching identity through its handle, never taskkill /T.

    Recursive PID-based termination would include children rejected by our
    ancestry checks. The handle also prevents PID reuse between check and kill.
    """
    import ctypes
    from ctypes import wintypes
    api = kernel32 if kernel32 is not None else ctypes.WinDLL('kernel32', use_last_error=True)
    api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    api.OpenProcess.restype = wintypes.HANDLE
    api.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    api.TerminateProcess.restype = wintypes.BOOL
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    api.CloseHandle.restype = wintypes.BOOL
    handle = api.OpenProcess(0x1000 | 0x0001, False, int(pid))  # query identity + terminate
    if not handle:
        raise OSError(getattr(ctypes, 'get_last_error', lambda: 0)(), 'OpenProcess failed')
    try:
        actual, _ = _windows_process_times(handle, kernel32=api)
        if actual != _birth_key(birth):
            return False
        if not api.TerminateProcess(handle, 1):
            raise OSError(getattr(ctypes, 'get_last_error', lambda: 0)(), 'TerminateProcess failed')
        return True
    finally:
        api.CloseHandle(handle)


def windows_capture_high_qos(pid, birth, *, root_pid, vivado_bin, kernel32=None):
    """Opt a proven capture identity into HighQoS, not high CPU priority.

    The adapter supplies only its live, causally owned identities. Reopen each
    with query/set rights and recheck birth on that SAME handle before writing.
    Descendants must additionally be vivado.exe below the launched bin folder;
    hw_server, other tools and other installations are never changed. No PID
    recursion, global power setting or inheritance assumption is used.
    """
    if kernel32 is None and os.name != 'nt':
        return {'state': 'unsupported_platform', 'pid': pid}
    import ctypes
    from ctypes import wintypes
    api = kernel32 if kernel32 is not None else ctypes.WinDLL('kernel32', use_last_error=True)
    api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    api.OpenProcess.restype = wintypes.HANDLE
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    api.CloseHandle.restype = wintypes.BOOL
    api.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                              wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    api.QueryFullProcessImageNameW.restype = wintypes.BOOL
    for name in ('GetProcessInformation', 'SetProcessInformation'):
        fn = getattr(api, name)
        fn.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        fn.restype = wintypes.BOOL
    class Power(ctypes.Structure):
        _fields_ = [('Version', wintypes.ULONG), ('ControlMask', wintypes.ULONG),
                    ('StateMask', wintypes.ULONG)]
    def fail(operation):
        raise OSError(getattr(ctypes, 'get_last_error', lambda: 0)(), operation + ' failed')
    handle = api.OpenProcess(0x1000 | 0x0200, False, int(pid))
    if not handle:
        fail('OpenProcess for capture QoS')
    try:
        actual, _ = _windows_process_times(handle, kernel32=api)
        if actual != _birth_key(birth):
            return {'state': 'identity_mismatch', 'pid': pid, 'created': birth}
        size = wintypes.DWORD(32768)
        image = ctypes.create_unicode_buffer(size.value)
        if not api.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(size)):
            fail('QueryFullProcessImageNameW')
        path, base = PureWindowsPath(image.value), PureWindowsPath(vivado_bin)
        if int(pid) != int(root_pid) and not (
                base.is_absolute() and path.is_absolute() and '..' not in path.parts
                and path.name.lower() == 'vivado.exe' and path.is_relative_to(base)):
            return {'state': 'not_capture_image', 'pid': pid, 'image': image.value}
        before = Power(1, 0, 0)
        if not api.GetProcessInformation(handle, 4, ctypes.byref(before), ctypes.sizeof(before)):
            fail('GetProcessInformation before capture QoS')
        desired = Power(1, before.ControlMask | 1, before.StateMask & ~1)
        if not api.SetProcessInformation(handle, 4, ctypes.byref(desired), ctypes.sizeof(desired)):
            fail('SetProcessInformation capture HighQoS')
        after = Power(1, 0, 0)
        if not api.GetProcessInformation(handle, 4, ctypes.byref(after), ctypes.sizeof(after)):
            fail('GetProcessInformation after capture QoS')
        if (after.ControlMask, after.StateMask) != (desired.ControlMask, desired.StateMask):
            raise RuntimeError('Capture HighQoS readback did not match requested policy')
        return {'state': 'applied', 'pid': pid, 'created': birth, 'image': image.value,
                'before': {'control': int(before.ControlMask), 'state': int(before.StateMask)},
                'after': {'control': int(after.ControlMask), 'state': int(after.StateMask)}}
    finally:
        api.CloseHandle(handle)


class ProcessTreeAdapter:
    """Track only the launched tree, keyed by PID *and* creation identity.

    OS inspection is opt-in on processes marked by default_launcher. Ordinary
    fake launchers, including PID-less fakes, never query or terminate the OS.
    Custom native launchers must mark ownership or inject their own adapter.
    """
    def __init__(self, snapshot=None, tree_killer=None, identity_reader=None):
        self._lock = threading.RLock()
        self.snapshot = snapshot or (lambda: windows_process_snapshot())
        self.tree_killer = tree_killer or (lambda pid: terminate_windows_identity(pid, self.known[pid]))
        self.identity_reader = identity_reader or windows_process_identity
        self.known = {}
        self.root = None
        self.root_birth = None
        self._proc = None
        self._released = False
        self._inspections = 0
        self.inspection = {'state': 'not_started', 'live': None}
        self.capture_qos = {}

    @staticmethod
    def _native(proc):
        return (proc is not None and getattr(proc, "pid", None) is not None
                and getattr(proc, "_ila_scope_owned", False))

    @_synchronized
    def track(self, proc):
        self.known = {}
        self.capture_qos = {}
        self.root = getattr(proc, "pid", None)
        self.root_birth = None
        self._proc = proc
        self._released = False
        self._inspections = 0
        self.inspection = {'state': 'not_required', 'live': None}
        if self._native(proc):
            self._observe()

    def _observe(self):
        rc = None
        started = time.monotonic()
        try:
            if not self._native(self._proc):
                raise RuntimeError('No launched owned process identity to inspect')
            rc = self._proc.poll()
            if self.root_birth is None:
                # Anchor before the first snapshot, from the saved handle.
                created, _ = self.identity_reader(self._proc)
                self.root_birth = _birth_key(created)
                self.known[self.root] = self.root_birth
            self._inspections += 1
            rows = self.snapshot()
            if not isinstance(rows, dict):
                raise ValueError('Process snapshot is unavailable')
            # The root may exit and its PID be reused during a slow CIM query.
            # Read its handle *after* that query to bound orphan creation.
            rc = self._proc.poll()
            birth, end = self.identity_reader(self._proc)
            birth = _birth_key(birth)
            # GetProcessTimes exit output is undefined for a live process.
            end = _birth_key(end) if rc is not None and end is not None else None
            if self.root_birth is not None and birth != self.root_birth:
                raise RuntimeError('Launched process handle creation identity changed')
            self.root_birth = birth
            self.known[self.root] = birth
            if end is not None and end < birth:
                raise ValueError('Process exit predates its creation')
            if rc is not None and end is None:
                raise RuntimeError('Exited root has no handle-based exit identity')
            present = {pid: _birth_key(rows[pid][1]) for pid in self.known if pid in rows}
            parents = {pid: (created, None) for pid, created in self.known.items()
                       if present.get(pid) == created}
            # The saved handle bounds the real root's lifetime even when its
            # PID is absent/reused in the very first snapshot. This preserves
            # genuine orphans without adopting children of a later PID owner.
            parents[self.root] = (birth, end)
            changed = True
            rejected = set()
            while changed:
                changed = False
                for pid, (parent, created) in rows.items():
                    if pid in self.known or parent not in self.known:
                        continue
                    created = _birth_key(created)
                    if created < self.known[parent]:
                        rejected.add(pid)
                        continue
                    if parent not in parents:
                        replacement = rows.get(parent)
                        if replacement is not None and created >= _birth_key(replacement[1]):
                            rejected.add(pid)  # child of the replacement identity
                            continue
                        raise RuntimeError('Unconfirmed ancestry: tracked parent is no longer observable')
                    start, stop = parents[parent]
                    if created < start or (stop is not None and created > stop):
                        rejected.add(pid)
                        continue
                    self.known[pid] = created
                    parents[pid] = (created, None)
                    changed = True
            live = {pid: created for pid, created in self.known.items()
                    if pid in rows and _birth_key(rows[pid][1]) == created}
            # Reuse this already-required ownership observation. Never scan on
            # status reads or retry failed QoS calls on every frame. QoS is a
            # best-effort performance policy, not a release/CSV success gate.
            vivado_bin = getattr(self._proc, '_ila_scope_vivado_bin', None)
            if vivado_bin:
                for pid, created in live.items():
                    identity = (pid, created)
                    if identity not in self.capture_qos:
                        try:
                            result = windows_capture_high_qos(
                                pid, created, root_pid=self.root, vivado_bin=vivado_bin)
                        except Exception as exc:
                            result = {'state': 'error', 'pid': pid,
                                      'created': created, 'error': repr(exc)}
                        self.capture_qos[identity] = result
            self._released = not live and rc is not None
            self.inspection = {'state': 'ok', 'root_pid': self.root,
                               'root_created': _birth_text(birth), 'root_returncode': rc,
                               'root_exited': rc is not None, 'root_exit_time': _birth_text(end),
                               'root_snapshot': ('absent' if self.root not in rows else
                                                 'matching' if present[self.root] == birth else 'different_identity'),
                               'live': [{'pid': pid, 'created': _birth_text(created)}
                                        for pid, created in live.items()],
                               'rejected_ancestry_count': len(rejected),
                               'snapshot_count': self._inspections, 'observed_at': time.time(),
                               'duration_ms': round((time.monotonic() - started) * 1000, 3),
                               'tree_exited': self._released, 'error': None}
            return live
        except Exception as exc:
            self._released = False
            self.inspection = {'state': 'error', 'root_pid': self.root,
                               'root_created': _birth_text(self.root_birth),
                               'root_returncode': rc, 'root_exited': rc is not None,
                               'live': None, 'tree_exited': False,
                               'snapshot_count': self._inspections, 'observed_at': time.time(),
                               'duration_ms': round((time.monotonic() - started) * 1000, 3),
                               'error': str(exc)}
            raise

    @_synchronized
    def exited(self, proc) -> bool:
        if not self._native(proc):
            rc = None if proc is None else proc.poll()
            released = proc is None or rc is not None
            self.inspection = {'state': 'not_required', 'root_returncode': rc,
                               'root_exited': released, 'live': None, 'tree_exited': released}
            return released
        if proc is not self._proc:
            raise RuntimeError('Process was not tracked from its launched identity')
        if not self._released:
            self._observe()
        return self._released

    @_synchronized
    def terminate(self, proc):
        if not self._native(proc):
            if proc is not None and proc.poll() is None:
                proc.kill()
            return
        if proc is not self._proc:
            raise RuntimeError('Process was not tracked from its launched identity')
        if self._released:
            return
        live = self._observe()
        # Discovery order is parents before children. Keep wrapper alive if a
        # child cannot be terminated, retaining a visible ownership boundary.
        for pid in reversed(list(live)):
            if pid not in live:
                continue
            killed = self.tree_killer(pid)
            live = self._observe()
            if not killed and pid in live:
                raise RuntimeError(f"Unable to terminate owned process subtree PID={pid}")


class Supervisor:
    def __init__(
        self,
        profile: dict[str, Any],
        workdir: str | Path,
        launcher: Callable | None = None,
        fuse_limit: int = 5,
        vivado_bat: str = "",
        process_adapter=None,
        stop_timeout_s: float = 3.0,
    ):
        self._lock = threading.RLock()
        self.profile = profile
        self.workdir = Path(workdir)
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.launcher = launcher or default_launcher
        self.process_adapter = process_adapter or ProcessTreeAdapter()
        self.stop_timeout_s = max(0.0, float(stop_timeout_s))
        self.fuse_limit = max(1, int(fuse_limit))
        self.vivado_bat = vivado_bat
        self.state: str = "IDLE"  # OURS | IDLE | FOREIGN
        self.proc = None
        self.frames_seen: int = 0
        self.target_frames: int = 0
        self._done_frames: int | None = None
        self.consec_failures: int = 0
        self.stop_reason: str | None = None
        self.last_error: str | None = None
        self.last_error_kind: str | None = None
        self.last_timing: dict[str, int] | None = None
        self.jtag_freq_hz: int | None = None
        self.release_error: str | None = None
        self.tcl_path = self.workdir / "capture_gen.tcl"
        self.log_path = self.workdir / "capture_gen.log"
        self._tailer: threading.Thread | None = None
        self._session_id = 0
        self._tailer_session = -1
        self._log_start = 0
        self.publication_path: Path | None = None
        self.tail_ready = threading.Event()

    # -- control ---------------------------------------------------------
    def hw_server_bat(self) -> str:
        """hw_server.bat sits next to vivado.bat (Windows-style path kept)."""
        bat = self.vivado_bat.replace("/", "\\")
        idx = bat.lower().rfind("vivado.bat")
        if idx >= 0:
            return bat[:idx] + "hw_server.bat"
        return bat

    def ensure_hw_server(self, timeout_s: float = 30.0, starter=None) -> tuple[bool, str]:
        """Make sure hw_server listens; start it detached if missing.

        Returns (ok, message). Never raises: failure is a message, and the
        caller (start_capture / health) reports it instead of hanging.
        """
        host, port = parse_hw_url(str(self.profile.get("hw_url", "localhost:3121")))
        if port_open(host, port):
            return True, f"{host}:{port} already listening"
        # 2026-10-16 fix: port closed but hw_server.exe alive (starting or
        # flap) — wait for it instead of spawning a duplicate.
        if hw_server_process_exists():
            deadline = time.time() + min(15.0, max(1.0, timeout_s))
            while time.time() < deadline:
                if port_open(host, port):
                    return True, f"{host}:{port} listening (existing process)"
                time.sleep(1.0)
            return False, (f"{host}:{port} unreachable but hw_server.exe is running — "
                           "请检查线缆/板子供电后，再点恢复采集（不要重复启动 hw_server）")
        if not self.vivado_bat.strip():
            return False, "Vivado path is not configured on this computer; set the path to vivado.bat first"
        try:
            (starter or default_hw_server_starter)(self.hw_server_bat(), str(self.log_path))
        except Exception as e:
            return False, f"hw_server start failed: {e!r} — 请手动启动 hw_server 后重试"
        deadline = time.time() + max(1.0, timeout_s)
        while time.time() < deadline:
            if port_open(host, port):
                return True, f"{host}:{port} listening"
            time.sleep(1.0)
        return False, f"{host}:{port} still unreachable after start — 请检查 Vivado 安装/防火墙后手动启动 hw_server"

    @_synchronized
    def start_capture(
        self,
        csv_win: str,
        max_frames: int | None = None,
        interval_ms: int = 500,
        ensure_hw: bool = False,
        hw_starter=None,
    ) -> dict[str, Any]:
        # 2026-10-16 field lesson: double-clicking 恢复采集 spawned a second
        # Vivado batch that fought the first one over JTAG (both 27-3176).
        # One batch at a time — a duplicate start returns current status.
        try:
            already = (self.state == "OURS" and self.proc is not None
                       and self.proc.poll() is None)
        except Exception:
            already = False
        if already:
            s = self.status()
            s.update({"ok": True,
                      "note": "capture already running — duplicate start ignored "
                              "(one Vivado batch at a time; use 释放 JTAG first "
                              "to restart)"})
            return s
        if self.proc is not None and not self._tree_exited():
            return {**self.status(), "ok": False,
                    "error": "Previous capture is not confirmed exited; release it before restarting"}
        if not self.vivado_bat.strip():
            return {"ok": False, "state": self.state,
                    "error": "Vivado path is not configured on this computer",
                    "fix": "Set --vivado-bat to this computer's full path to vivado.bat and restart ILA Scope"}
        vivado_path = PureWindowsPath(self.vivado_bat)
        if not vivado_path.is_absolute() or vivado_path.name.lower() != "vivado.bat":
            return {"ok": False, "state": self.state,
                    "error": "Configured Vivado path must be an absolute path to vivado.bat",
                    "fix": "Enter the full path ending in bin/vivado.bat"}
        if ensure_hw:
            ok, msg = self.ensure_hw_server(starter=hw_starter)
            if not ok:
                return {"ok": False, "state": self.state, "error": msg,
                        "fix": "启动 hw_server 后再点恢复采集"}
        ltx = str(self.profile.get("ltx", "") or "").strip()
        if not ltx:
            raise ValueError("profile.ltx is required to start capture")
        trig = self.profile.get("trigger", {"mode": "immediate"})
        target = int(max_frames) if max_frames else 0
        # Publish each frame atomically to the configured CSV.  Do not create
        # a second frame_<uuid>.csv snapshot: continuous capture must not grow
        # the work directory without bound.
        publication_path = Path(csv_win)
        tcl = self._render_tcl({
            "hw_url": str(self.profile.get("hw_url", "localhost:3121")),
            "ltx_file": ltx,
            "csv_file": csv_win,
            "publication_file": str(publication_path),
            "interval_ms": interval_ms,
            "jtag_freq_hz": int(self.profile.get("jtag_freq_hz", 0) or 0),
            "force_now": bool((self.profile.get("trigger") or {}).get("force_now", False)),
            "max_frames": target,
            "fuse_limit": self.fuse_limit,
            "points": self.profile.get("points"),
            **({"probes": self.profile["probes"]} if "probes" in self.profile else {}),
            **({"probe_pairs": self.profile["probe_pairs"]} if "probe_pairs" in self.profile else {}),
            "ila_name": str(self.profile.get("ila_name", "hw_ila_1")),
            # Zynq chains expose arm_dap_0 first; without a selector the Tcl
            # picks the first device that reports a PART.
            "device": str(self.profile.get("device", "") or ""),
            # Several JTAG targets: the Profile's serial picks the board (see capture_tcl).
            "jtag_serial": str(self.profile.get("jtag_serial", "") or ""),
            "trigger": trig if isinstance(trig, dict) else {"mode": "immediate"},
            "capture": self.profile.get("capture", {"mode": "continuous"}),
        })
        self.tcl_path.write_text(tcl, encoding="utf-8")
        cmd = [self.vivado_bat, "-mode", "batch", "-source", str(self.tcl_path)]
        with self.log_path.open("ab") as f:
            self._log_start = f.tell()
        self._session_id += 1
        self.publication_path = publication_path
        self.frames_seen = 0
        self.target_frames = target
        self._done_frames = None
        self.consec_failures = 0
        self.stop_reason = None
        self.last_error = None
        self.last_error_kind = None
        self.release_error = None
        self.last_timing = None
        self.jtag_freq_hz = None
        self.state = "STARTING"
        self._group_owner = None
        self.capture_group = None
        self.proc = None
        try:
            self.proc = self.launcher(cmd, str(self.log_path))
            if self.proc is None:
                raise RuntimeError("Capture launcher returned no owned process")
            self.process_adapter.track(self.proc)
        except Exception as exc:
            self.state = "ERROR"
            self.stop_reason = "launch_failed" if self.proc is None else "process_tracking_failed"
            self.last_error = f"Capture start failed: {exc!r}"
            self.last_error_kind = "launch" if self.proc is None else "process_tracking"
            return {**self.status(), "ok": False, "error": self.last_error}
        self.state = "OURS"
        self.start_tailer()
        return {"ok": True, "state": self.state, "target_frames": target}

    def _render_tcl(self, params):
        return render_capture_tcl(params)

    def stop_capture(self, reason: str = "stopped_by_user") -> dict[str, Any]:
        owner = getattr(self, '_group_owner', None)
        if owner is not None:
            # The root parser takes root -> member. Never wait for root while
            # holding member, even when a direct caller stops just one member.
            result = owner.stop_capture(reason)
            with self._lock:
                self.stop_reason = reason
                self.state = 'IDLE' if result['ok'] else 'STOPPING'
                self.release_error = owner.release_error
                return {**self.status(), 'ok': result['ok'], 'reason': reason}
        return self._stop_owned_capture(reason)

    @_synchronized
    def _stop_owned_capture(self, reason):
        self.state = "STOPPING"
        self.stop_reason = reason
        released = self._kill_proc()
        if released:
            self.state = "IDLE"
        return {**self.status(), "ok": released, "reason": reason}

    def start_tailer(self) -> None:
        """Follow the batch log; idempotent (one live tailer max)."""
        if (self._tailer is not None and self._tailer.is_alive()
                and self._tailer_session == self._session_id):
            return
        self.tail_ready.clear()
        self._tailer_session = self._session_id
        self._tailer = threading.Thread(target=self._tail_loop,
                                        args=(self._session_id, self._log_start, self.tail_ready),
                                        daemon=True)
        self._tailer.start()

    # -- log tailing -------------------------------------------------------
    def _tail_text(self, chars: int = 4000) -> str:
        try:
            with open(self.log_path, "r", encoding="utf-8", errors="replace") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - chars))
                return f.read()[-chars:]
        except Exception:
            return ""

    def _tail_loop(self, session_id: int, log_start: int, ready: threading.Event) -> None:
        try:
            with self.log_path.open("rb") as f:
                f.seek(log_start)  # fixed before launch, not EOF after output
                ready.set()
                pending = b""
                while True:
                    with self._lock:
                        if session_id != self._session_id or self.state not in {"OURS", "COMPLETING", "STOPPING"}:
                            return
                        chunk = f.readline()
                        proc = self.proc
                    exited, inspection_error = False, None
                    if not chunk:
                        # CIM/PowerShell can take seconds. Keep it outside the
                        # frame/status lock; the adapter serializes its own
                        # identity observations against track/stop operations.
                        try:
                            exited = self.process_adapter.exited(proc)
                        except Exception as exc:
                            inspection_error = f"Unable to inspect owned process tree: {exc!r}"
                    with self._lock:
                        # Stop/restart may have happened during inspection.
                        # Never apply an old tree observation to a new launch.
                        if (session_id != self._session_id or proc is not self.proc
                                or self.state not in {"OURS", "COMPLETING", "STOPPING"}):
                            return
                        if not chunk:
                            if inspection_error:
                                self.release_error = inspection_error
                            elif exited or (self.release_error or '').startswith('Unable to inspect owned process tree:'):
                                self.release_error = None
                            # A publication can arrive during the slow check
                            # even while the writer stays alive. Drain it now,
                            # retaining the post-exit EOF completion protection.
                            chunk = f.readline()
                        if chunk:
                            pending += chunk
                            if pending.endswith(b"\n"):
                                self.feed_log_line(pending.decode("utf-8", "replace"))
                                pending = b""
                            continue
                        if exited:
                            # Drain a final unterminated line before deciding
                            # whether the batch completed its protocol.
                            if pending:
                                self.feed_log_line(pending.decode("utf-8", "replace"))
                                pending = b""
                            if self.state == "COMPLETING":
                                self.status()
                            elif self.state in {"OURS", "STOPPING"}:
                                self.state = "ERROR"
                                self.stop_reason = self.stop_reason or "batch_exit"
                                if self.last_error is None:
                                    self.last_error = f"Capture batch exited without completion (rc={self.proc.poll()})"
                                    self.last_error_kind = "batch_exit"
                            return
                    time.sleep(0.05)
        except Exception as exc:
            with self._lock:
                if session_id == self._session_id:
                    self.state = "ERROR"
                    self.last_error = f"tailer stopped: {exc!r}"
                    self.last_error_kind = "tailer"

    # -- log parsing ------------------------------------------------------
    @_synchronized
    def feed_log_line(self, line: str) -> dict[str, Any]:
        line = line.rstrip("\r\n")
        # Vivado echoes Tcl source with '# ' prefixes. Only anchored runtime
        # messages belong to the protocol; source text must not trip a fuse.
        if not line.startswith(("ILA_SCOPE ", "[INFO] ", "[ERROR] ", "ERROR: ", "RESULT:")):
            return self.status()
        if self.state not in {"OURS", "COMPLETING"}:
            return self.status()
        if line.startswith(("[ERROR] ", "ERROR: ")):
            self.last_error = line
            # An internal-command transport error is not proof of an owner.
            self.last_error_kind = classify_capture_error(line)
            if not CAP_FAIL_RE.fullmatch(line):
                # Native diagnostics may be repeated inside the caught frame
                # error. Preserve them, but count the frame failure only once.
                return self.status()
            self.consec_failures += 1
            if self.consec_failures >= self.fuse_limit:
                self.stop_capture(reason="fuse_tripped")
                if self.state == "IDLE":
                    self.state = "ERROR"
            return self.status()
        m = CAP_TIMING_RE.search(line)
        if m:
            keys = ("frames", "run_ms", "wait_ms", "upload_ms", "write_ms",
                    "validate_ms", "publish_ms", "total_ms")
            self.last_timing = dict(zip(keys, (int(v) for v in m.groups())))
            return self.status()
        m = JTAG_FREQ_RE.search(line)
        if m:
            self.jtag_freq_hz = int(m.group(1))
            return self.status()
        m = CAP_DONE_RE.search(line)
        if m:
            # Count individual atomic publications, never attempt indices.
            # Duplicate events are harmless; gaps must not invent frames.
            if int(m.group(1)) == self.frames_seen + 1:
                self.frames_seen += 1
                self.consec_failures = 0
                # A later successful publication supersedes a transient error;
                # the original diagnostic remains intact in the capture log.
                self.last_error = None
                self.last_error_kind = None
            return self.status()
        m = DONE_RE.search(line)
        if m:
            self._done_frames = int(m.group(1))
            self.state = "COMPLETING"
            return self.status()
        return self.status()

    def _kill_proc(self) -> bool:
        try:
            if self.proc is None:
                return True
            self.process_adapter.terminate(self.proc)
            deadline = time.monotonic() + self.stop_timeout_s
            released = self._tree_exited()
            while not released and time.monotonic() < deadline:
                time.sleep(0.05)
                released = self._tree_exited()
            self.release_error = None if released else "Capture process still running after stop"
            return released
        except Exception as exc:
            self.release_error = f"Unable to confirm capture release: {exc!r}"
            return False

    def _tree_exited(self) -> bool:
        owner = getattr(self, '_group_owner', None)
        if owner is not None:
            released = owner._tree_exited()
            self.release_error = owner.release_error
            return released
        try:
            released = self.process_adapter.exited(self.proc)
            if released or (self.release_error or '').startswith('Unable to inspect owned process tree:'):
                self.release_error = None
            return released
        except Exception as exc:
            self.release_error = f"Unable to inspect owned process tree: {exc!r}"
            return False

    @_synchronized
    def status(self) -> dict[str, Any]:
        if self.state == "COMPLETING" and self._tree_exited():
            if (self.proc is not None and self.proc.poll() == 0
                    and self.target_frames > 0
                    and self._done_frames == self.frames_seen == self.target_frames):
                self.state = "IDLE"
                self.stop_reason = "n_frames_done"
            else:
                self.state = "ERROR"
                self.stop_reason = "completion_protocol_error"
                self.last_error = (f"Completion mismatch: published={self.frames_seen}, "
                                   f"done={self._done_frames}, target={self.target_frames}")
                self.last_error_kind = "protocol"
        return {
            "state": self.state,
            "frames_seen": self.frames_seen,
            "target_frames": self.target_frames,
            "done_frames": self._done_frames,
            "consec_failures": self.consec_failures,
            "stop_reason": self.stop_reason,
            "last_error": self.last_error,
            "last_error_kind": self.last_error_kind,
            "release_error": self.release_error,
            # No inspection here: reuse the observation needed for release.
            "release_inspection": deepcopy(getattr((getattr(self, '_group_owner', None) or self).process_adapter,
                                                   'inspection', {'state': 'unavailable', 'live': None})),
            "capture_qos": deepcopy(list(getattr(
                (getattr(self, '_group_owner', None) or self).process_adapter,
                'capture_qos', {}).values())),
            "last_timing": self.last_timing,
            "jtag_freq_hz": self.jtag_freq_hz,
            **({"capture_group": deepcopy(self.capture_group)} if getattr(self, 'capture_group', None) else {}),
        }
