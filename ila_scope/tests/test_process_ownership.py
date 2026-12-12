"""Actual adapter regressions with injected identities/snapshots/killers only."""
from copy import deepcopy
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ila_scope import supervisor as sv
from ila_scope.tests.test_capture_stability import FakeProc


OLD = '2026-10-28T08:00:00.0000000Z'
ROOT = '2026-10-29T09:33:36.0000000Z'
CHILD = '2026-10-29T09:33:37.0000000Z'
END = '2026-10-29T09:33:38.0000000Z'
NEW = '2026-10-29T09:33:39.0000000Z'


class ProcessOwnership(unittest.TestCase):
    def setUp(self):
        self.proc = FakeProc()
        self.proc.pid = 4100
        self.proc._ila_scope_owned = True
        self.rows = {4100: (0, ROOT)}
        self.killed = []
        # This is the launched-handle boundary, never a PID lookup or OS call.
        self.identity = patch.object(sv, 'windows_process_identity', create=True,
                                     side_effect=lambda proc: (ROOT, END if proc.poll() is not None else None))
        self.identity.start()
        self.addCleanup(self.identity.stop)

    def adapter(self, killer=None, snapshot=None):
        return sv.ProcessTreeAdapter(snapshot=snapshot or (lambda: deepcopy(self.rows)),
                                     tree_killer=killer or (lambda pid: self.killed.append(pid) or True))

    def test_stale_ppid_older_process_cannot_be_adopted_or_block_release(self):
        self.rows[4200] = (4100, OLD)
        adapter = self.adapter()
        adapter.track(self.proc)
        self.assertEqual(set(adapter.known), {4100})
        del self.rows[4100]
        self.proc.rc = 0
        self.assertTrue(adapter.exited(self.proc))
        adapter.terminate(self.proc)
        self.assertEqual(self.killed, [])

    def test_stale_ppid_never_reaches_injected_killer(self):
        self.rows[4200] = (4100, OLD)
        def killer(pid):
            self.killed.append(pid)
            self.rows.pop(pid)
            if pid == 4100:
                self.proc.rc = -9
            return True
        adapter = self.adapter(killer=killer)
        adapter.track(self.proc)
        adapter.terminate(self.proc)
        self.assertEqual(self.killed, [4100])
        self.assertEqual(set(self.rows), {4200})

    def test_root_pid_reused_before_first_snapshot_is_not_owned(self):
        self.proc.rc = 0
        self.rows = {4100: (0, NEW), 4300: (4100, NEW)}
        adapter = self.adapter()
        adapter.track(self.proc)
        self.assertTrue(adapter.exited(self.proc))
        adapter.terminate(self.proc)
        self.assertEqual(self.killed, [])

    def test_root_exit_and_reuse_during_snapshot_use_post_snapshot_handle_times(self):
        def snapshot():
            self.proc.rc = 0
            return {4100: (0, NEW), 4300: (4100, NEW)}
        adapter = self.adapter(snapshot=snapshot)
        adapter.track(self.proc)
        self.assertEqual(set(adapter.known), {4100})
        self.assertTrue(adapter.exited(self.proc))
        self.assertEqual(self.killed, [])

    def test_exit_time_is_undefined_while_the_saved_handle_is_still_live(self):
        self.identity.stop()
        with patch.object(sv, 'windows_process_identity', return_value=(ROOT, OLD)):
            adapter = self.adapter()
            adapter.track(self.proc)
            self.assertFalse(adapter.exited(self.proc))
            self.assertIsNone(adapter.inspection['root_exit_time'])

    def test_absent_root_identity_is_never_inferred_from_a_snapshot(self):
        self.identity.stop()
        with patch.object(sv, 'windows_process_identity', create=True,
                          side_effect=OSError('saved launch handle unavailable')):
            adapter = self.adapter()
            with self.assertRaisesRegex(OSError, 'launch handle unavailable'):
                adapter.track(self.proc)
            self.proc.rc = 0
            self.rows.clear()
            with self.assertRaises(OSError):
                adapter.exited(self.proc)
            with self.assertRaises(OSError):
                adapter.terminate(self.proc)
        self.assertEqual(self.killed, [])

    def test_root_gone_before_first_observation_preserves_real_orphan(self):
        self.proc.rc = 0
        self.rows = {4200: (4100, CHILD)}
        adapter = self.adapter()
        adapter.track(self.proc)
        self.assertFalse(adapter.exited(self.proc))
        self.assertEqual(adapter.inspection['live'][0]['pid'], 4200)
        self.rows.clear()
        self.assertTrue(adapter.exited(self.proc))
        self.assertEqual(self.killed, [])

    def test_first_snapshot_after_reuse_preserves_old_orphan_and_excludes_new_owner(self):
        self.proc.rc = 0
        self.rows = {4100: (0, NEW), 4200: (4100, CHILD), 4300: (4100, NEW)}
        def killer(pid):
            self.killed.append(pid)
            self.rows.pop(pid)
            return True
        adapter = self.adapter(killer=killer)
        adapter.track(self.proc)
        self.assertFalse(adapter.exited(self.proc))
        adapter.terminate(self.proc)
        self.assertTrue(adapter.exited(self.proc))
        self.assertEqual(self.killed, [4200])
        self.assertEqual(set(self.rows), {4100, 4300})

    def test_older_grandchild_is_not_causally_possible(self):
        self.rows.update({4200: (4100, CHILD), 4300: (4200, ROOT)})
        adapter = self.adapter()
        adapter.track(self.proc)
        self.assertEqual(set(adapter.known), {4100, 4200})
        self.assertEqual(adapter.inspection['rejected_ancestry_count'], 1)

    def test_live_tree_is_retained_and_terminated_children_before_wrapper(self):
        self.rows.update({4300: (4200, END), 4200: (4100, CHILD)})
        def killer(pid):
            self.killed.append(pid)
            self.rows.pop(pid)
            if pid == 4100:
                self.proc.rc = 0
            return True
        adapter = self.adapter(killer=killer)
        adapter.track(self.proc)
        self.assertFalse(adapter.exited(self.proc))
        adapter.terminate(self.proc)
        self.assertEqual(self.killed, [4300, 4200, 4100])
        self.assertTrue(adapter.exited(self.proc))
        self.assertEqual(self.proc.kill_calls, 0)

    def test_snapshot_failure_and_unavailable_snapshot_never_release_or_kill(self):
        for result in (OSError('CIM inspection denied'), None):
            with self.subTest(result=result):
                snapshot = Mock(side_effect=result) if isinstance(result, Exception) else Mock(return_value=result)
                adapter = self.adapter(snapshot=snapshot)
                with self.assertRaises((OSError, ValueError)):
                    adapter.track(self.proc)
                self.proc.rc = 0
                with self.assertRaises((OSError, ValueError)):
                    adapter.exited(self.proc)
                with self.assertRaises((OSError, ValueError)):
                    adapter.terminate(self.proc)
                self.assertEqual(adapter.inspection['state'], 'error')
                self.assertIsNone(adapter.inspection['live'])
                self.assertFalse(adapter.inspection['tree_exited'])
        self.assertEqual(self.killed, [])

    def test_unknown_child_identity_cannot_become_empty_tree(self):
        adapter = self.adapter()
        adapter.track(self.proc)
        self.proc.rc = 0
        self.rows = {4200: (4100, '')}
        with self.assertRaises(ValueError):
            adapter.exited(self.proc)
        with self.assertRaises(ValueError):
            adapter.terminate(self.proc)
        self.assertEqual(self.killed, [])

    def test_unobservable_nonroot_parent_does_not_prove_new_descendant_ownership(self):
        self.rows[4200] = (4100, CHILD)
        adapter = self.adapter()
        adapter.track(self.proc)
        self.proc.rc = 0
        self.rows = {4300: (4200, END)}
        with self.assertRaisesRegex(RuntimeError, 'Unconfirmed ancestry'):
            adapter.exited(self.proc)
        self.assertEqual(self.killed, [])

    def test_non_native_injected_launcher_never_uses_identity_snapshot_or_os_killer(self):
        proc = FakeProc()
        forbidden = Mock(side_effect=AssertionError('OS boundary forbidden'))
        adapter = sv.ProcessTreeAdapter(snapshot=forbidden, tree_killer=forbidden, identity_reader=forbidden)
        adapter.track(proc)
        self.assertFalse(adapter.exited(proc))
        adapter.terminate(proc)
        self.assertTrue(adapter.exited(proc))
        self.assertEqual(proc.kill_calls, 1)
        forbidden.assert_not_called()

    def test_completed_observation_is_reused_without_more_snapshots(self):
        snapshot = Mock(side_effect=lambda: deepcopy(self.rows))
        adapter = self.adapter(snapshot=snapshot)
        adapter.track(self.proc)
        self.proc.rc = 0
        self.rows.clear()
        self.assertTrue(adapter.exited(self.proc))
        count = snapshot.call_count
        snapshot.side_effect = AssertionError('must reuse confirmed exit')
        self.assertTrue(adapter.exited(self.proc))
        adapter.terminate(self.proc)
        self.assertEqual(snapshot.call_count, count)
        self.assertEqual(adapter.inspection['live'], [])
        self.assertTrue(adapter.inspection['root_exited'])


class WindowsHandleBoundary(unittest.TestCase):
    def test_absent_global_process_inventory_is_an_inspection_failure(self):
        for output in (b'[]', b'null', b''):
            with self.subTest(output=output):
                runner = Mock(return_value=SimpleNamespace(returncode=0, stdout=output, stderr=b''))
                with self.assertRaises((ValueError, RuntimeError)):
                    sv.windows_process_snapshot(runner=runner)

    def api(self, birth=ROOT):
        ticks = sv._birth_key(birth) * 10 + 7
        def times(handle, created, exited, kernel, user):
            created._obj.dwLowDateTime = ticks & 0xffffffff
            created._obj.dwHighDateTime = ticks >> 32
            return 1
        return SimpleNamespace(GetProcessTimes=Mock(side_effect=times),
                               OpenProcess=Mock(return_value=987),
                               TerminateProcess=Mock(return_value=1),
                               CloseHandle=Mock(return_value=1))

    def test_saved_popen_handle_and_filetime_cim_precision_agree(self):
        api = self.api()
        proc = SimpleNamespace(pid=4100, _handle=654)
        real = sv._windows_process_times
        with patch.object(sv, '_windows_process_times', side_effect=lambda h: real(h, kernel32=api)):
            created, end = sv.windows_process_identity(proc)
        self.assertEqual(created, sv._birth_key(ROOT))
        self.assertIsNone(end)
        self.assertEqual(api.GetProcessTimes.call_args.args[0], 654)
        self.assertEqual(len(api.GetProcessTimes.argtypes), 5)
        api.OpenProcess.assert_not_called()

    def test_pid_reused_at_termination_is_not_killed_and_handle_is_closed(self):
        api = self.api(NEW)
        self.assertFalse(sv.terminate_windows_identity(4100, ROOT, kernel32=api))
        api.TerminateProcess.assert_not_called()
        api.CloseHandle.assert_called_once_with(987)

    def test_matching_identity_uses_single_process_handle_not_recursive_pid_termination(self):
        api = self.api()
        self.assertTrue(sv.terminate_windows_identity(4100, ROOT, kernel32=api))
        api.OpenProcess.assert_called_once_with(0x1001, False, 4100)
        api.TerminateProcess.assert_called_once_with(987, 1)
        api.CloseHandle.assert_called_once_with(987)

    def test_process_time_and_open_failures_are_not_release(self):
        api = self.api()
        api.GetProcessTimes.return_value = 0
        api.GetProcessTimes.side_effect = None
        with self.assertRaises(OSError):
            sv.terminate_windows_identity(4100, ROOT, kernel32=api)
        api.TerminateProcess.assert_not_called()
        api.CloseHandle.assert_called_once_with(987)
        api.OpenProcess.return_value = 0
        with self.assertRaises(OSError):
            sv.terminate_windows_identity(4100, ROOT, kernel32=api)


class CompletionInspection(unittest.TestCase):
    def test_actual_adapter_observation_explains_live_child_then_idle_and_is_cached(self):
        proc = FakeProc()
        proc.pid, proc._ila_scope_owned = 4100, True
        rows = {4100: (0, ROOT), 4200: (4100, CHILD)}
        snapshot = Mock(side_effect=lambda: dict(rows))
        adapter = sv.ProcessTreeAdapter(snapshot=snapshot, tree_killer=Mock(),
                                        identity_reader=lambda p: (ROOT, END if p.poll() is not None else None))
        with tempfile.TemporaryDirectory(prefix='ila_ownership_completion_') as work:
            sup = sv.Supervisor({'ltx': 'fixture.ltx'}, work,
                                launcher=lambda *args: proc, process_adapter=adapter,
                                vivado_bat='C:/offline/bin/vivado.bat')
            sup.start_tailer = lambda: None
            self.assertTrue(sup.start_capture('OFFLINE.csv', max_frames=1)['ok'])
            sup.feed_log_line('ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=1')
            proc.rc = 0
            del rows[4100]
            result = sup.feed_log_line('RESULT:DONE_FRAMES=1')
            self.assertEqual(result['state'], 'COMPLETING')
            self.assertEqual(result['done_frames'], 1)
            observation = result['release_inspection']
            self.assertTrue(observation['root_exited'])
            self.assertEqual(observation['root_returncode'], 0)
            self.assertEqual([p['pid'] for p in observation['live']], [4200])
            rows.clear()
            result = sup.status()
            self.assertEqual(result['state'], 'IDLE')
            self.assertEqual(result['stop_reason'], 'n_frames_done')
            self.assertEqual(result['release_inspection']['live'], [])
            calls = snapshot.call_count
            for _ in range(3):
                self.assertEqual(sup.status()['state'], 'IDLE')
            self.assertEqual(snapshot.call_count, calls)
            adapter.tree_killer.assert_not_called()
            self.assertEqual(proc.kill_calls, 0)

    def test_failed_inspection_stays_completing_and_diagnostic_read_does_not_reinspect(self):
        proc = FakeProc()
        proc.pid, proc._ila_scope_owned = 4100, True
        snapshot = Mock(return_value={4100: (0, ROOT)})
        adapter = sv.ProcessTreeAdapter(snapshot=snapshot, tree_killer=Mock(),
                                        identity_reader=lambda p: (ROOT, END if p.poll() is not None else None))
        with tempfile.TemporaryDirectory(prefix='ila_ownership_failure_') as work:
            sup = sv.Supervisor({'ltx': 'fixture.ltx'}, work,
                                launcher=lambda *args: proc, process_adapter=adapter,
                                vivado_bat='C:/offline/bin/vivado.bat')
            sup.start_tailer = lambda: None
            sup.start_capture('OFFLINE.csv', max_frames=1)
            sup.feed_log_line('ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=1')
            proc.rc = 0
            snapshot.side_effect = OSError('CIM unavailable')
            count = snapshot.call_count
            result = sup.feed_log_line('RESULT:DONE_FRAMES=1')
            self.assertEqual(snapshot.call_count, count + 1, 'one required inspection, no diagnostic query')
            self.assertEqual(result['state'], 'COMPLETING')
            self.assertEqual(result['release_inspection']['state'], 'error')
            self.assertIsNone(result['release_inspection']['live'])
            self.assertIn('CIM unavailable', result['release_error'])
            adapter.tree_killer.assert_not_called()
            snapshot.side_effect = None
            snapshot.return_value = {}
            result = sup.status()
            self.assertEqual(result['state'], 'IDLE')
            self.assertIsNone(result['release_error'])

    def test_successful_tree_exit_still_requires_publication_done_count_and_exit_zero(self):
        with tempfile.TemporaryDirectory(prefix='ila_completion_protocol_') as root:
            for published, done, rc in ((0, 1, 0), (1, 2, 0), (1, 1, 3)):
                with self.subTest(published=published, done=done, rc=rc):
                    proc = FakeProc()
                    sup = sv.Supervisor({'ltx': 'fixture.ltx'}, Path(root) / str((published, done, rc)),
                                        launcher=lambda *args: proc, vivado_bat='C:/offline/bin/vivado.bat')
                    sup.start_tailer = lambda: None
                    sup.start_capture('OFFLINE.csv', max_frames=1)
                    if published:
                        sup.feed_log_line('ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=1')
                    proc.rc = rc
                    result = sup.feed_log_line('RESULT:DONE_FRAMES=' + str(done))
                    self.assertEqual(result['state'], 'ERROR')
                    self.assertEqual(result['stop_reason'], 'completion_protocol_error')
                    self.assertEqual(proc.kill_calls, 0)


class ScanOwnership(unittest.TestCase):
    def test_unconfirmed_runner_reaches_existing_application_scan_gate(self):
        from ila_scope.scan import default_scan_runner, run_scan
        from ila_scope.tests.test_project_switch_capture import state_fixture
        proc = FakeProc(rc=0)
        proc.pid, proc._ila_scope_owned, proc.returncode = 4100, True, 0
        proc.communicate = Mock(return_value=('SCAN|DONE\n', ''))
        snapshot = Mock(side_effect=OSError('inspection unavailable'))
        adapter = sv.ProcessTreeAdapter(snapshot=snapshot, tree_killer=Mock(),
                                        identity_reader=lambda p: (ROOT, END))
        with state_fixture() as (state, root):
            state.begin_scan('offline-owned-scan')
            with patch('ila_scope.scan.subprocess.Popen', return_value=proc):
                result = run_scan('OFFLINE.bat', 'offline.invalid:1', 'fixture.ltx', root / 'scan',
                                  runner=lambda cmd, timeout: default_scan_runner(cmd, timeout, adapter=adapter))
            self.assertTrue(result.exit_unconfirmed)
            self.assertEqual(result.status, 'exit_unconfirmed')
            state.end_scan('offline-owned-scan', {'check': result.exit_check, 'detail': result.exit_detail})
            with self.assertRaisesRegex(RuntimeError, 'not confirmed exited'):
                state.ensure_released()
            snapshot.side_effect = None
            snapshot.return_value = {}
            state.ensure_released()
            self.assertIsNone(state.scan_active)
            self.assertIsNone(state.scan_unconfirmed)
        adapter.tree_killer.assert_not_called()
        self.assertEqual(proc.kill_calls, 0)

    def test_successful_scan_wrapper_with_failed_inspection_cannot_release(self):
        from ila_scope.scan import ScanAbort, default_scan_runner
        proc = FakeProc(rc=0)
        proc.pid, proc._ila_scope_owned = 4100, True
        proc.returncode = 0
        proc.communicate = Mock(return_value=('SCAN|DONE\n', ''))
        adapter = sv.ProcessTreeAdapter(snapshot=Mock(side_effect=OSError('inspection unavailable')),
                                        tree_killer=Mock(), identity_reader=lambda p: (ROOT, END))
        with patch('ila_scope.scan.subprocess.Popen', return_value=proc):
            with self.assertRaises(ScanAbort) as caught:
                default_scan_runner(['OFFLINE.bat'], 1, adapter=adapter)
        self.assertFalse(caught.exception.exited())
        self.assertIn('inspection unavailable', caught.exception.detail)
        adapter.tree_killer.assert_not_called()
        self.assertEqual(proc.kill_calls, 0)

    def test_successful_scan_wrapper_preserves_surviving_child_until_proven_gone(self):
        from ila_scope.scan import ScanAbort, default_scan_runner
        proc = FakeProc(rc=0)
        proc.pid, proc._ila_scope_owned = 4100, True
        proc.returncode = 0
        proc.communicate = Mock(return_value=('SCAN|DONE\n', ''))
        rows = {4200: (4100, CHILD)}
        adapter = sv.ProcessTreeAdapter(snapshot=lambda: dict(rows), tree_killer=Mock(),
                                        identity_reader=lambda p: (ROOT, END))
        with patch('ila_scope.scan.subprocess.Popen', return_value=proc):
            with self.assertRaises(ScanAbort) as caught:
                default_scan_runner(['OFFLINE.bat'], 1, adapter=adapter)
        self.assertFalse(caught.exception.exited())
        rows.clear()
        self.assertTrue(caught.exception.exited())
        adapter.tree_killer.assert_not_called()
        self.assertEqual(proc.kill_calls, 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
