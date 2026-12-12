"""Port ownership regressions. No Vivado, JTAG or user processes."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import types
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from ila_scope import app
from ila_scope.version import APP_VERSION


class PortIsolationTests(unittest.TestCase):
    def server_type(self):
        server, _ = app.bind_server("127.0.0.1", 0, BaseHTTPRequestHandler)
        try:
            return type(server)
        finally:
            server.server_close()

    def test_windows_exclusive_option_precedes_bind(self):
        events = []
        observed = {}
        server = object.__new__(self.server_type())
        server.socket = types.SimpleNamespace(
            setsockopt=lambda *args: events.append(("option", args)))
        server.allow_reuse_address = True
        fake_socket = types.SimpleNamespace(SOL_SOCKET=1, SO_EXCLUSIVEADDRUSE=99)

        def fake_bind(obj):
            # Recorded at bind time: moving the flag/setsockopt after super()
            # would leave the socket shared during the actual bind.
            observed["allow_reuse_address"] = obj.allow_reuse_address
            observed["allow_reuse_port"] = obj.allow_reuse_port
            events.append("bind")

        with patch.object(app, "os", types.SimpleNamespace(name="nt"), create=True), \
             patch.object(app, "socket", fake_socket, create=True), \
             patch.object(ThreadingHTTPServer, "server_bind", fake_bind):
            server.server_bind()
        self.assertEqual(events, [("option", (1, 99, 1)), "bind"])
        self.assertFalse(observed["allow_reuse_address"])
        self.assertFalse(observed["allow_reuse_port"])
        self.assertFalse(server.allow_reuse_address)


    def test_legacy_listener_is_preserved_and_next_port_is_independent(self):
        legacy = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
        server = None
        try:
            busy = legacy.server_address[1]
            server, actual = app.bind_server("127.0.0.1", busy, BaseHTTPRequestHandler)
            self.assertNotEqual(actual, busy)
            self.assertEqual(actual, server.server_address[1])
            self.assertFalse(server.allow_reuse_port)
            self.assertGreaterEqual(legacy.fileno(), 0)
        finally:
            if server is not None:
                server.server_close()
            legacy.server_close()

    def test_non_windows_keeps_normal_address_reuse(self):
        events = []
        server = object.__new__(self.server_type())
        server.socket = types.SimpleNamespace(
            setsockopt=lambda *args: events.append(("option", args)))
        server.allow_reuse_address = True
        with patch.object(app, "os", types.SimpleNamespace(name="posix")), \
             patch.object(ThreadingHTTPServer, "server_bind", lambda obj: events.append("bind")):
            server.server_bind()
        self.assertEqual(events, ["bind"])
        self.assertTrue(server.allow_reuse_address)

    def test_busy_range_exhaustion_does_not_close_legacy_listener(self):
        legacy = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
        try:
            with self.assertRaises(OSError):
                app.bind_server("127.0.0.1", legacy.server_address[1], BaseHTTPRequestHandler, tries=1)
            self.assertGreaterEqual(legacy.fileno(), 0)
        finally:
            legacy.server_close()

    def test_instance_identity_is_read_only_and_page_identifies_endpoint(self):
        # Deliberately no profile/supervisor: this route must not touch capture.
        with tempfile.TemporaryDirectory(prefix="ila_identity_test_") as root:
            state = types.SimpleNamespace(access_log=str(Path(root) / "access.log"))
            server, port = app.bind_server("127.0.0.1", 0, app.make_handler(state))
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                try:
                    response = urllib.request.urlopen(f"http://127.0.0.1:{port}/api/instance")
                except urllib.error.HTTPError as error:
                    response = error
                with response:
                    self.assertEqual(response.status, 200)
                    data = json.load(response)
                    self.assertEqual(response.headers["X-ILA-Scope-Version"], APP_VERSION)
                    self.assertEqual(response.headers["X-ILA-Scope-Pid"], str(os.getpid()))
                self.assertEqual(data["pid"], os.getpid())
                self.assertEqual(data["version"], APP_VERSION)
                self.assertEqual(data["host"], "127.0.0.1")
                self.assertEqual(data["port"], port)
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/") as response:
                    page = response.read().decode("utf-8")
                self.assertIn('id="serverAddress"', page)
                self.assertIn("window.location.origin", page)
                self.assertIn("v" + APP_VERSION, page)
            finally:
                server.shutdown()
                server.server_close()
                worker.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
