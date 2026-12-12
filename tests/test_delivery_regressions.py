"""Release integration regressions; all processes and servers are fakes."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from ila_scope.app import AppState, main
from ila_scope.profile_io import remember_profile, save_profile_file
from ila_scope.supervisor import ProcessTreeAdapter
from ila_scope.tests.test_usability_api import fixture_profile


class ReleaseRegressionTests(unittest.TestCase):
    def test_child_termination_may_naturally_close_wrapper_before_parent_kill(self):
        proc = Mock(pid=101, _ila_scope_owned=True)
        proc.poll.return_value = None
        root_birth = "2026-10-29T09:33:36Z"
        rows = {101: (0, root_birth), 102: (101, "2026-10-29T09:33:37Z")}
        killed = []

        def killer(pid):
            killed.append(pid)
            if pid == 102:
                rows.clear()  # wrapper also exits naturally when its child dies
                proc.poll.return_value = 0
                return True
            return False  # taskkill correctly reports an already-exited PID

        adapter = ProcessTreeAdapter(snapshot=lambda: dict(rows), tree_killer=killer,
                                     identity_reader=lambda p: (root_birth, "2026-10-29T09:33:38Z" if p.poll() is not None else None))
        adapter.track(proc)
        adapter.terminate(proc)
        self.assertTrue(adapter.exited(proc))
        self.assertEqual(killed, [102], "do not send an already-exited/reused wrapper PID to the killer")

    def test_opt_in_startup_restores_last_valid_profile_path(self):
        with tempfile.TemporaryDirectory(prefix="ila_startup_profile_") as temp:
            root = Path(temp)
            fallback = save_profile_file(fixture_profile(), root / "default.yaml")
            selected = save_profile_file({**fixture_profile(), "name": "My other board"}, root / "custom name.yaml")
            remember_profile(selected, root / "config" / "active_profile.json")
            argv = ["ila-scope", "--profile", str(fallback), "--workdir", str(root / "work"),
                    "--remember-profile", "--no-browser"]
            server = Mock()
            with patch.object(sys, "argv", argv), \
                 patch("ila_scope.app.AppState", wraps=AppState) as factory, \
                 patch("ila_scope.app.bind_server", return_value=(server, 19001)):
                main()
            self.assertEqual(Path(factory.call_args.kwargs["profile_path"]), Path(selected))
            self.assertEqual(factory.call_args.kwargs["profile"]["name"], "My other board")
            server.serve_forever.assert_called_once()


if __name__ == "__main__":
    unittest.main()
