"""Process QoS tests: offline inventories, never real board/vendor actions."""
import unittest
from unittest.mock import patch
from ila_scope import supervisor as subject


class OwnedProc:
    pid = 100
    _ila_scope_owned = True
    _ila_scope_vivado_bin = r'D:\Vendor\Vivado\bin'
    def __init__(self):
        self.rc = None
    def poll(self):
        return self.rc


class AdapterQoS(unittest.TestCase):
    def test_only_proven_live_identities_are_attempted_once_per_launch(self):
        proc = OwnedProc()
        rows = {100: (1, 1000), 101: (100, 1010),
                102: (100, 999), 103: (999, 1200)}
        calls = []
        def apply(pid, birth, **kw):
            calls.append((pid, birth, kw))
            return {'state': 'applied', 'pid': pid, 'created': birth}
        adapter = subject.ProcessTreeAdapter(snapshot=lambda: dict(rows),
                                             identity_reader=lambda p: (1000, None))
        with patch.object(subject, 'windows_capture_high_qos', apply, create=True):
            adapter.track(proc)
            self.assertEqual([(p, b) for p, b, _ in calls], [(100, 1000), (101, 1010)])
            self.assertFalse(adapter.exited(proc))
            self.assertEqual(len(calls), 2)
            rows[104] = (101, 1050)
            self.assertFalse(adapter.exited(proc))
            self.assertEqual([(p, b) for p, b, _ in calls],
                             [(100, 1000), (101, 1010), (104, 1050)])
            self.assertTrue(all(k['root_pid'] == 100 and
                                k['vivado_bin'] == proc._ila_scope_vivado_bin
                                for _, _, k in calls))


import ctypes
from ctypes import wintypes


class FakeFunction:
    def __init__(self, callback):
        self.callback = callback
    def __call__(self, *args):
        return self.callback(*args)


class FakeKernel:
    def __init__(self, image=r'D:\Vendor\Vivado\bin\unwrapped\win64.o\vivado.exe', birth=1010):
        self.image = image
        self.birth = birth
        self.control = 2
        self.state = 2
        self.writes = []
        self.closed = []
        self.fail_set = False
        self.bad_readback = False
        self.OpenProcess = FakeFunction(lambda rights, inherit, pid: 800)
        self.CloseHandle = FakeFunction(lambda handle: self.closed.append(handle) or 1)
        self.GetProcessTimes = FakeFunction(self.times)
        self.QueryFullProcessImageNameW = FakeFunction(self.image_name)
        self.GetProcessInformation = FakeFunction(self.get_info)
        self.SetProcessInformation = FakeFunction(self.set_info)
    def times(self, handle, created, exited, kernel, user):
        value = self.birth * 10
        p = ctypes.cast(created, ctypes.POINTER(wintypes.FILETIME)).contents
        p.dwHighDateTime, p.dwLowDateTime = value >> 32, value & 0xffffffff
        return 1
    def image_name(self, handle, flags, buffer, size):
        buffer.value = self.image
        return 1
    def get_info(self, handle, kind, pointer, size):
        p = ctypes.cast(pointer, ctypes.POINTER(wintypes.ULONG))
        p[0], p[1], p[2] = 1, self.control, self.state
        return 1
    def set_info(self, handle, kind, pointer, size):
        p = ctypes.cast(pointer, ctypes.POINTER(wintypes.ULONG))
        self.writes.append((handle, kind, int(p[0]), int(p[1]), int(p[2])))
        if self.fail_set:
            return 0
        if not self.bad_readback:
            self.control, self.state = int(p[1]), int(p[2])
        return 1


class WindowsQoS(unittest.TestCase):
    def apply(self, api, pid=101, birth=1010):
        fn = getattr(subject, 'windows_capture_high_qos', lambda *a, **kw: {'state': 'missing'})
        return fn(pid, birth, root_pid=100, vivado_bin=r'D:\Vendor\Vivado\bin', kernel32=api)
    def test_same_handle_identity_image_and_readback_preserve_other_bits(self):
        api = FakeKernel()
        result = self.apply(api)
        self.assertEqual(result['state'], 'applied')
        self.assertEqual(api.writes, [(800, 4, 1, 3, 2)])
        self.assertEqual(api.closed, [800])
        self.assertEqual((result['before']['control'], result['before']['state']), (2, 2))
        self.assertEqual((result['after']['control'], result['after']['state']), (3, 2))


    def test_wrong_birth_never_writes(self):
        api = FakeKernel(birth=1020)
        self.assertEqual(self.apply(api)['state'], 'identity_mismatch')
        self.assertEqual(api.writes, [])
        self.assertEqual(api.closed, [800])

    def test_other_images_and_installations_never_write(self):
        for image in (r'D:\Vendor\Vivado\bin\hw_server.exe',
                      r'D:\Other\bin\vivado.exe',
                      r'D:\Vendor\Vivado\bin2\vivado.exe',
                      r'D:\Vendor\Vivado\bin\..\other\vivado.exe'):
            with self.subTest(image=image):
                api = FakeKernel(image=image)
                self.assertEqual(self.apply(api)['state'], 'not_capture_image')
                self.assertEqual(api.writes, [])
                self.assertEqual(api.closed, [800])

    def test_owned_wrapper_is_allowed_by_launch_identity(self):
        api = FakeKernel(image=r'C:\Windows\System32\cmd.exe')
        self.assertEqual(self.apply(api, pid=100)['state'], 'applied')
        self.assertEqual(len(api.writes), 1)

    def test_access_denied_is_not_reported_as_applied(self):
        api = FakeKernel()
        api.OpenProcess.callback = lambda *a: 0
        with self.assertRaisesRegex(OSError, 'OpenProcess'):
            self.apply(api)
        self.assertEqual(api.writes, [])
        self.assertEqual(api.closed, [])

    def test_set_failure_closes_handle(self):
        api = FakeKernel()
        api.fail_set = True
        with self.assertRaisesRegex(OSError, 'SetProcessInformation'):
            self.apply(api)
        self.assertEqual(api.closed, [800])

    def test_wrong_readback_cannot_claim_high_qos(self):
        api = FakeKernel()
        api.bad_readback = True
        with self.assertRaisesRegex(RuntimeError, 'readback'):
            self.apply(api)
        self.assertEqual(api.closed, [800])

    def test_no_change_to_priority_api_is_possible(self):
        api = FakeKernel()
        # FakeKernel deliberately has no SetPriorityClass / global power API.
        result = self.apply(api)
        self.assertEqual(result['after'], {'control': 3, 'state': 2})


class AdapterSafety(unittest.TestCase):
    def test_policy_failure_does_not_change_release_evidence_or_repeat(self):
        proc = OwnedProc()
        rows = {100: (1, 1000)}
        adapter = subject.ProcessTreeAdapter(snapshot=lambda: dict(rows),
                     identity_reader=lambda p: (1000, 1100 if p.rc is not None else None))
        with patch.object(subject, 'windows_capture_high_qos', side_effect=OSError('denied')) as apply:
            adapter.track(proc)
            self.assertEqual(adapter.inspection['state'], 'ok')
            self.assertFalse(adapter.exited(proc))
            self.assertEqual(apply.call_count, 1)
            self.assertEqual(adapter.capture_qos[(100, 1000)]['state'], 'error')
            proc.rc = 0
            rows.clear()
            self.assertTrue(adapter.exited(proc))
            self.assertTrue(adapter.inspection['tree_exited'])
            self.assertEqual(apply.call_count, 1)

    def test_plain_fake_and_scan_markers_do_not_opt_into_capture_policy(self):
        for marker, bin_path in ((False, OwnedProc._ila_scope_vivado_bin), (True, None)):
            with self.subTest(owned=marker, bin_path=bin_path):
                proc = OwnedProc()
                proc._ila_scope_owned = marker
                proc._ila_scope_vivado_bin = bin_path
                adapter = subject.ProcessTreeAdapter(snapshot=lambda: {100: (1, 1000)},
                                                     identity_reader=lambda p: (1000, None))
                with patch.object(subject, 'windows_capture_high_qos') as apply:
                    adapter.track(proc)
                    self.assertFalse(adapter.exited(proc))
                    apply.assert_not_called()

    def test_restart_resets_policy_diagnostics_and_status_is_read_only(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            adapter = subject.ProcessTreeAdapter(snapshot=lambda: {100: (1, 1000)},
                                                 identity_reader=lambda p: (1000, None))
            sv = subject.Supervisor({}, directory, process_adapter=adapter)
            proc = OwnedProc()
            with patch.object(subject, 'windows_capture_high_qos', return_value={'state': 'applied'}) as apply:
                adapter.track(proc)
                sv.proc, sv.state = proc, 'OURS'
                for _ in range(5):
                    self.assertEqual(sv.status()['capture_qos'], [{'state': 'applied'}])
                self.assertEqual(apply.call_count, 1)
                adapter.track(OwnedProc())
                self.assertEqual(apply.call_count, 2)
                self.assertEqual(len(adapter.capture_qos), 1)

    def test_unknown_inventory_never_attempts_policy(self):
        adapter = subject.ProcessTreeAdapter(snapshot=lambda: None,
                                             identity_reader=lambda p: (1000, None))
        with patch.object(subject, 'windows_capture_high_qos') as apply:
            with self.assertRaisesRegex(ValueError, 'snapshot'):
                adapter.track(OwnedProc())
            apply.assert_not_called()
            self.assertFalse(adapter.inspection['tree_exited'])


if __name__ == '__main__':
    unittest.main()
