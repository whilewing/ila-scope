#!/usr/bin/env python3
"""hw_server readiness tests: fake port/process/starter; no real networking."""
from __future__ import annotations

import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import ila_scope.supervisor as sv
from ila_scope.supervisor import Supervisor, parse_hw_url


def make_sup(**kw):
    kw.setdefault("vivado_bat", r"C:\fixture\Vivado\bin\vivado.bat")
    return Supervisor({"ltx": "FIXTURE.ltx", "points": 3,
                       "hw_url": "offline.invalid:1", "trigger": {"mode": "immediate"}},
                      tempfile.mkdtemp(prefix="ila_hw_fixture_"),
                      launcher=lambda *args: (_ for _ in ()).throw(AssertionError("launch forbidden")), **kw)


class Clock:
    def __init__(self):
        self.now = 0.0

    def time(self):
        return self.now

    def sleep(self, duration):
        self.now += duration


@contextmanager
def fake_hw(port=lambda *args: False, existing=False):
    clock = Clock()
    with patch.object(sv, "port_open", port), \
         patch.object(sv, "hw_server_process_exists", lambda: existing), \
         patch.object(sv.time, "time", clock.time), \
         patch.object(sv.time, "sleep", clock.sleep):
        yield clock


def test_parse_hw_url():
    assert parse_hw_url("localhost:3121") == ("localhost", 3121)
    assert parse_hw_url("") == ("localhost", 3121)
    assert parse_hw_url("myhost:9999") == ("myhost", 9999)


def test_hw_bat_derivation():
    assert make_sup().hw_server_bat() == r"C:\fixture\Vivado\bin\hw_server.bat"


def test_start_capture_requires_vivado_path():
    sup = make_sup(vivado_bat="")
    result = sup.start_capture("FIXTURE.csv")
    assert result["ok"] is False and "not configured" in result["error"], result
    assert "vivado.bat" in result["fix"]
    starts = []
    with fake_hw():
        ok, message = sup.ensure_hw_server(timeout_s=1, starter=lambda *a: starts.append(a))
    assert not ok and "not configured" in message and starts == []
    assert sup.state == "IDLE"


def test_ensure_open_port_never_starts_server():
    calls = []
    with fake_hw(port=lambda *a: True):
        ok, message = make_sup().ensure_hw_server(starter=lambda *a: calls.append(a))
    assert ok and "already listening" in message and calls == []


def test_closed_port_noop_starter_is_bounded():
    starts = []
    with fake_hw() as clock:
        ok, message = make_sup().ensure_hw_server(timeout_s=2, starter=lambda *a: starts.append(a))
    assert not ok and "unreachable" in message and len(starts) == 1, message
    assert clock.now == 2


def test_ensure_waits_for_delayed_fake_listener():
    checks = []

    def port(*args):
        checks.append(args)
        return len(checks) >= 3

    starts = []
    with fake_hw(port=port):
        ok, message = make_sup().ensure_hw_server(timeout_s=3, starter=lambda *a: starts.append(a))
    assert ok and len(starts) == 1, (ok, message, starts)


def test_start_capture_refuses_when_hw_down():
    with fake_hw():
        result = make_sup().start_capture("FIXTURE.csv", ensure_hw=True, hw_starter=lambda *a: None)
    assert result["ok"] is False and "unreachable" in result["error"], result


def test_existing_server_is_never_duplicated_when_port_closed():
    starts = []
    with fake_hw(existing=True) as clock:
        ok, message = make_sup().ensure_hw_server(timeout_s=3, starter=lambda *a: starts.append(a))
    assert not ok and "is running" in message and starts == [], message
    assert clock.now == 3


def test_existing_server_that_listens_late_never_restarts():
    calls = []

    def port(*args):
        calls.append(args)
        return len(calls) > 2

    starts = []
    with fake_hw(port=port, existing=True):
        ok, message = make_sup().ensure_hw_server(timeout_s=3, starter=lambda *a: starts.append(a))
    assert ok and starts == [], message


def test_localhost_falls_back_to_ipv4_using_only_fake_socket():
    calls = []

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    def connection(address, **kwargs):
        calls.append(address)
        if address[0] != "127.0.0.1":
            raise ConnectionRefusedError("injected IPv6 resolution failure")
        return Connection()

    with patch.object(sv.socket, "create_connection", connection):
        assert sv.port_open("localhost", 1)
    assert calls == [("localhost", 1), ("127.0.0.1", 1)], calls


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("HWSERVER_TESTS_OK")
