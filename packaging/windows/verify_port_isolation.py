#!/usr/bin/env python3
"""Native Windows regression: disposable legacy listener + two real frozen EXEs.

Only saved Popen handles created here may be killed. No user PID, port-based
kill, process-name kill, capture, health, Vivado, hw_server or JTAG operation is
used. The legacy server is an in-process daemon thread. All profiles, work,
CSV paths and logs are temporary and separate from the distribution directory.
Exit 0 means PASS, 1 means a regression/cleanup failure, 2 means a blocked test.

Example (Windows):
  C:\\Python314\\python.exe -B packaging\\windows\\verify_port_isolation.py \
    --exe D:/absolute/ILA_Scope.exe \
    --output D:/absolute/docs/validation/20261019-port-isolation-green.json \
    --expected-version 0.2.1
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes
import datetime as dt
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
VALIDATION = ROOT / "docs" / "validation"
HOST = "127.0.0.1"
STARTUP_BUDGET_S = 13.0
TOTAL_BUDGET_S = 20.0


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def file_version(path):
    """Read the binary's own PE version resource, if supplied by the builder."""
    api = ctypes.WinDLL("version", use_last_error=True)
    ignored = ctypes.c_ulong()
    size = api.GetFileVersionInfoSizeW(ctypes.c_wchar_p(str(path)), ctypes.byref(ignored))
    if not size:
        return None
    buffer = ctypes.create_string_buffer(size)
    if not api.GetFileVersionInfoW(ctypes.c_wchar_p(str(path)), 0, size, buffer):
        return None
    pointer, length = ctypes.c_void_p(), ctypes.c_uint()
    if not api.VerQueryValueW(buffer, ctypes.c_wchar_p("\\"), ctypes.byref(pointer), ctypes.byref(length)):
        return None
    if length.value < 24:
        return None
    signature, _, major_minor, patch_build = struct.unpack("<4I", ctypes.string_at(pointer, 16))
    if signature != 0xFEEF04BD:
        return None
    return ".".join(map(str, (major_minor >> 16, major_minor & 65535,
                              patch_build >> 16, patch_build & 65535)))


def get(port, path, timeout=0.2):
    """Direct loopback HTTP: no proxy, redirect, browser or mutation route."""
    if path not in {"/", "/api/instance", "/api/profile"}:
        raise ValueError("Read-route allowlist rejected request")
    connection = http.client.HTTPConnection(HOST, port, timeout=timeout)
    result = {"port": port, "path": path}
    try:
        connection.request("GET", path, headers={"Connection": "close"})
        response = connection.getresponse()
        body = response.read(2 * 1024 * 1024 + 1)
        if len(body) > 2 * 1024 * 1024:
            raise ValueError("Response exceeded read limit")
        headers = {key.lower(): value for key, value in response.getheaders()}
        result.update(status=response.status, bytes=len(body),
                      body_sha256=hashlib.sha256(body).hexdigest(),
                      version_header=headers.get("x-ila-scope-version"),
                      pid_header=headers.get("x-ila-scope-pid"))
        if path.startswith("/api/"):
            try:
                result["json"] = json.loads(body)
            except (ValueError, UnicodeError):
                result["body_preview"] = body[:200].decode("utf-8", "replace")
        else:
            title = re.search(rb"<title>(.*?)</title>", body, re.I | re.S)
            result["title"] = title.group(1).decode("utf-8", "replace") if title else None
            result["body_preview"] = body[:100].decode("utf-8", "replace")
    except (OSError, ValueError, http.client.HTTPException) as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        connection.close()
    return result


def reserve_free_range():
    """Prove the eleven-port test window was free before creating any EXE."""
    for _ in range(64):
        reservations = []
        try:
            first = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            reservations.append(first)
            first.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            first.bind((HOST, 0))
            base = first.getsockname()[1]
            if base > 65525:
                raise OSError("Ephemeral candidate too near end of port range")
            for port in range(base + 1, base + 11):
                candidate = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                reservations.append(candidate)
                candidate.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                candidate.bind((HOST, port))
            return base, reservations
        except OSError:
            for handle in reservations:
                handle.close()
    raise RuntimeError("Could not reserve an unused eleven-port loopback window")


def own_listeners(proc, psutil):
    """Read only the process whose creation handle this verifier owns."""
    if proc.poll() is not None:
        return []
    try:
        return sorted({connection.laddr.port
                       for connection in psutil.Process(proc.pid).net_connections(kind="tcp")
                       if connection.status == psutil.CONN_LISTEN
                       and connection.laddr.ip == HOST})
    except psutil.NoSuchProcess:
        return []


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--expected-version", required=True)
    args = parser.parse_args()
    # Fail closed before creating processes or files outside this evidence scope.
    if os.name != "nt":
        parser.error("Use native Windows Python, not WSL Python")
    if not args.exe.is_absolute() or not args.output.is_absolute():
        parser.error("--exe and --output must be absolute Windows paths")
    exe, output = args.exe.resolve(), args.output.resolve()
    if (output.parent != VALIDATION.resolve()
            or not re.fullmatch(r"\d{8}-[A-Za-z0-9_-]*port-isolation-[A-Za-z0-9_-]+\.json", output.name)):
        parser.error("--output must be docs/validation/<date>-port-isolation-*.json")
    if not exe.is_file() or exe.suffix.lower() != ".exe":
        parser.error("--exe must name an existing frozen Windows executable")
    if not re.fullmatch(r"\d+\.\d+\.\d+", args.expected_version):
        parser.error("--expected-version must use major.minor.patch syntax")
    started = time.monotonic()
    now = lambda: dt.datetime.now(dt.timezone.utc).isoformat()
    report = {
        "schema_version": 1, "started_utc": now(), "status": "BLOCKED_PORT_ISOLATION",
        "expected_version": args.expected_version, "actual_versions_from_api": [],
        "platform": {"os_name": os.name, "python": sys.version, "executable": sys.executable},
        "exe": {"path": str(exe)}, "source_sha256": {},
        "scope": {"termination": "saved test-created Popen handles only",
                  "old_server": "test-owned in-process daemon ThreadingHTTPServer(reuse=True)",
                  "no_process_name_or_port_kill": True,
                  "no_user_process_termination": True,
                  "allowed_routes": ["/", "/api/instance", "/api/profile"],
                  "path": "C:\\Windows\\System32;C:\\Windows",
                  "startup_budget_s": STARTUP_BUDGET_S, "total_budget_s": TOTAL_BUDGET_S},
        "hardware": {"status": "NOT_RUN_HARDWARE",
                     "reason": "No capture/health routes, Vivado, hw_server, FPGA or JTAG operations."},
        "checks": {}, "instances": [], "probes": [],
        "cleanup": {"processes": [], "errors": [], "temporary_directory_removed": False},
        "reproduce_command": subprocess.list2cmdline([sys.executable, "-B", str(Path(__file__).resolve()),
            "--exe", str(exe), "--output", str(output), "--expected-version", args.expected_version]),
    }
    processes, logs, reservations = [], [], []
    server = server_thread = run_dir = None
    psutil = None
    base = None
    sentinel = "ILA_SCOPE_LEGACY_SENTINEL_" + uuid.uuid4().hex
    exit_code, stage = 2, "preflight"
    checks = report["checks"]
    try:
        import psutil as process_inspection
        psutil = process_inspection
        report["exe"].update(sha256=sha256(exe), file_version_resource=file_version(exe))
        for relative in ("ila_scope/app.py", "ila_scope/ui.py", "ila_scope/version.py",
                         "packaging/windows/ila_profile.yaml", "packaging/windows/verify_port_isolation.py"):
            report["source_sha256"][relative] = sha256(ROOT / relative)
        output.parent.mkdir(parents=True, exist_ok=True)
        run_dir = Path(tempfile.mkdtemp(prefix=".port-isolation-", dir=output.parent))
        report["temporary_directory"] = str(run_dir)
        base, reservations = reserve_free_range()
        report["base_port"] = base
        report["reserved_initially_free_ports"] = list(range(base, base + 11))

        class LegacyHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = sentinel.encode("ascii")
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        class LegacyServer(ThreadingHTTPServer):
            allow_reuse_address = True
            allow_reuse_port = False
            daemon_threads = True

        reservations.pop(0).close()
        server = LegacyServer((HOST, base), LegacyHandler)
        server_thread = threading.Thread(target=server.serve_forever,
                                         kwargs={"poll_interval": 0.03}, daemon=True)
        server_thread.start()
        report["legacy"] = {"pid": os.getpid(), "port": base, "sentinel": sentinel,
                            "allow_reuse_address": server.allow_reuse_address,
                            "thread_daemon": server_thread.daemon, "observations": []}
        initial = get(base, "/")
        report["legacy"]["observations"].append(initial)
        checks["legacy_sentinel_before_launch"] = initial.get("body_preview") == sentinel
        if not checks["legacy_sentinel_before_launch"]:
            raise AssertionError("Self-created legacy server did not return its sentinel")
        env = os.environ.copy()
        env.update(PATH=r"C:\Windows\System32;C:\Windows", PYTHONDONTWRITEBYTECODE="1")
        for handle in reservations:
            handle.close()
        reservations.clear()
        stage = "launch"
        for index in (1, 2):
            directory = run_dir / f"instance-{index}"
            directory.mkdir()
            profile = directory / "profile.yaml"
            shutil.copyfile(ROOT / "packaging/windows/ila_profile.yaml", profile)
            work = directory / "work"
            work.mkdir()
            log_path = directory / "exe.log"
            log = log_path.open("wb")
            logs.append(log)
            command = [str(exe), "--profile", str(profile), "--workdir", str(work),
                       "--csv", str(directory / "not-captured.csv"), "--host", HOST,
                       "--port", str(base), "--no-browser"]
            proc = subprocess.Popen(command, cwd=directory, env=env, stdin=subprocess.DEVNULL,
                                    stdout=log, stderr=subprocess.STDOUT, close_fds=True,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            processes.append(proc)
            report["instances"].append({"index": index, "pid": proc.pid, "command": command,
                "profile": str(profile), "profile_sha256_before": sha256(profile),
                "workdir": str(work), "csv": str(directory / "not-captured.csv"),
                "listener_ports": [], "port": None, "actual_version": None})
        stage = "discovery"
        expected_pids = {proc.pid for proc in processes}
        deadline = started + STARTUP_BUDGET_S
        discovered = {}
        with ThreadPoolExecutor(max_workers=11) as pool:
            while time.monotonic() < deadline:
                for proc, item in zip(processes, report["instances"]):
                    item["listener_ports"] = own_listeners(proc, psutil)
                    item["returncode_during_test"] = proc.poll()
                    if len(item["listener_ports"]) == 1:
                        item["observed_listener_port"] = item["listener_ports"][0]
                batch = list(pool.map(lambda port: get(port, "/api/instance", 0.15),
                                      range(base, base + 11)))
                report["probes"] = batch
                legacy = get(base, "/", 0.2)
                report["legacy"]["observations"].append(legacy)
                for probe in batch:
                    identity = probe.get("json")
                    if not isinstance(identity, dict):
                        continue
                    pid = identity.get("pid")
                    if type(pid) is int and pid in expected_pids:
                        discovered[pid] = probe
                if len(discovered) == 2:
                    break
                if all(base in item["listener_ports"] for item in report["instances"]):
                    checks["two_distinct_new_ports"] = False
                    checks["legacy_sentinel_during_coexistence"] = all(
                        probe.get("status") == 200 and probe.get("body_preview") == sentinel
                        for probe in report["legacy"]["observations"])
                    raise AssertionError("PORT_COLLISION: both test-owned frozen EXE PIDs listen on legacy base "
                                         f"port {base}; discovered {len(discovered)}/2 identity endpoints on distinct new ports")
                if any(proc.poll() is not None for proc in processes):
                    raise AssertionError("A test-owned frozen EXE exited before identity discovery")
                time.sleep(0.08)
        if len(discovered) != 2:
            raise AssertionError(f"Discovered {len(discovered)}/2 test-owned instance endpoints within "
                                 f"{STARTUP_BUDGET_S}s; legacy base must not be shared")
        stage = "acceptance"
        ports = []
        for proc, item in zip(processes, report["instances"]):
            probe = discovered[proc.pid]
            identity, port = probe["json"], probe["port"]
            item.update(port=port, actual_version=identity.get("version"), instance=probe)
            ports.append(port)
            routes = [probe, get(port, "/"), get(port, "/api/profile")]
            item["routes"] = routes
            prefix = f"instance_{item['index']}_"
            checks[prefix + "new_port"] = base < port <= base + 10
            checks[prefix + "owned_listener"] = port in own_listeners(proc, psutil)
            checks[prefix + "api_identity"] = (
                identity.get("pid") == proc.pid and identity.get("host") == HOST
                and identity.get("port") == port and bool(identity.get("app"))
                and identity.get("version") == args.expected_version)
            checks[prefix + "route_pid_version_headers"] = all(
                route.get("status") == 200 and route.get("pid_header") == str(proc.pid)
                and route.get("version_header") == args.expected_version for route in routes)
            checks[prefix + "html_readable"] = bool(routes[1].get("title"))
            checks[prefix + "profile_readable"] = isinstance(routes[2].get("json"), dict)
            checks[prefix + "profile_not_modified"] = sha256(item["profile"]) == item["profile_sha256_before"]
            checks[prefix + "csv_not_created"] = not Path(item["csv"]).exists()
        report["actual_versions_from_api"] = sorted({item["actual_version"] for item in report["instances"]
                                                    if isinstance(item["actual_version"], str)})
        checks["two_distinct_new_ports"] = len(set(ports)) == 2 and base not in ports
        checks["two_live_frozen_exe_processes"] = len(expected_pids) == 2 and all(
            proc.poll() is None for proc in processes)
        checks["legacy_sentinel_during_coexistence"] = all(
            probe.get("status") == 200 and probe.get("body_preview") == sentinel
            for probe in report["legacy"]["observations"])
        if not all(checks.values()):
            raise AssertionError("Acceptance checks failed: " + ", ".join(key for key, value in checks.items() if not value))
        report["status"], exit_code = "PASS_PORT_ISOLATION", 0
    except Exception as exc:
        blocked = stage in {"preflight", "launch"} and not isinstance(exc, AssertionError)
        report["status"] = "BLOCKED_PORT_ISOLATION" if blocked else "FAIL_PORT_ISOLATION"
        report["error"] = {"stage": stage, "type": type(exc).__name__, "message": str(exc),
                           "traceback": traceback.format_exc()}
        exit_code = 2 if blocked else 1
    finally:
        cleanup = report["cleanup"]
        # Crucially, no PID reopen/terminate, taskkill, or kill-by-port fallback.
        for proc, item in zip(processes, report["instances"]):
            entry = {"pid": proc.pid, "method": "saved_Popen_handle.kill+wait", "kill_used": False}
            try:
                if proc.poll() is None:
                    proc.kill()
                    entry["kill_used"] = True
                entry["returncode"] = proc.wait(timeout=1.5)
                entry["popen_exit_confirmed"] = proc.poll() is not None
                entry["test_owned_listener_process_exited"] = entry["popen_exit_confirmed"]
                # Independent read-only kernel listener snapshot, filtered before
                # persisting. Never terminate any PID returned by inspection.
                try:
                    remaining = sorted({connection.laddr.port
                        for connection in psutil.net_connections(kind="tcp")
                        if connection.pid == proc.pid
                        and connection.status == psutil.CONN_LISTEN
                        and connection.laddr.ip == HOST}) if psutil else []
                    entry["remaining_owned_listener_ports"] = remaining
                    entry["listener_readback_method"] = "read-only kernel TCP table filtered by owned Popen PID"
                except Exception as exc:
                    entry["listener_readback_error"] = str(exc)
                    raise
                if not entry["popen_exit_confirmed"] or remaining:
                    raise AssertionError("Test-owned process/listener has not exited")
            except Exception as exc:
                cleanup["errors"].append(f"PID {proc.pid}: {exc!r}")
            cleanup["processes"].append(entry)
        if server is not None:
            try:
                after = get(base, "/", 0.3)
                cleanup["legacy_after_new_process_exit"] = after
                cleanup["legacy_sentinel_alive_after_new_exit"] = (
                    after.get("status") == 200 and after.get("body_preview") == sentinel
                    and server_thread.is_alive())
                if not cleanup["legacy_sentinel_alive_after_new_exit"]:
                    raise AssertionError("Legacy sentinel not alive after new EXEs exited")
            except Exception as exc:
                cleanup["errors"].append(f"legacy preservation: {exc!r}")
            finally:
                server.shutdown()
                server.server_close()
                server_thread.join(timeout=0.5)
                cleanup["legacy_test_server_closed"] = not server_thread.is_alive()
        for handle in reservations:
            handle.close()
        for log in logs:
            log.close()
        if run_dir is not None:
            report["exe_logs"] = {str(path.relative_to(run_dir)): path.read_text(encoding="utf-8", errors="replace")[-12000:]
                                  for path in run_dir.glob("instance-*/exe.log")}
            try:
                shutil.rmtree(run_dir)
                cleanup["temporary_directory_removed"] = not run_dir.exists()
            except Exception as exc:
                cleanup["errors"].append(f"temporary directory cleanup: {exc!r}")
        checks["cleanup_complete"] = (len(cleanup["processes"]) == len(processes)
            and all(entry.get("popen_exit_confirmed") for entry in cleanup["processes"])
            and not cleanup["errors"] and cleanup["temporary_directory_removed"]
            and cleanup.get("legacy_sentinel_alive_after_new_exit", False)
            and cleanup.get("legacy_test_server_closed", False))
        report["duration_s"] = round(time.monotonic() - started, 3)
        checks["completed_within_20s"] = report["duration_s"] <= TOTAL_BUDGET_S
        if exit_code == 0 and not all(checks.values()):
            report["status"], exit_code = "FAIL_PORT_ISOLATION", 1
        report.update(exit_code=exit_code, finished_utc=now())
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"status": report["status"], "exit_code": exit_code,
                          "error": report.get("error", {}).get("message"),
                          "duration_s": report["duration_s"], "cleanup_complete": checks["cleanup_complete"],
                          "hardware_status": report["hardware"]["status"], "report": str(output)},
                         ensure_ascii=False), flush=True)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
