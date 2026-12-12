"""Deterministic performance contracts; no Vivado/JTAG or machine-speed limits."""
import threading
import unittest

from ila_scope.tests.test_capture_stability import make_sup, TclFixture
from ila_scope.supervisor import Supervisor
from ila_scope.capture_tcl import _CSV_VALIDATION_TCL, render_capture_tcl


class RefreshPerformanceTests(unittest.TestCase):
    def test_full_validation_still_checks_interior_rows_bits_and_csv_structure(self):
        tcl = TclFixture()
        try:
            self.assertEqual(tcl.eval(_CSV_VALIDATION_TCL)[0], 0)
            for bits in range(1, 33):
                value = format((1 << bits) - 1, 'x')
                rows = ['Sample in Buffer,Sample in Window,TRIGGER,I,Q',
                        'Radix - UNSIGNED,UNSIGNED,UNSIGNED,HEX,HEX']
                rows += [f'{i},{i},{int(i == 64)},0x{value},{value.upper()}' for i in range(128)]
                command = f'validate_csv {{{tcl.csv}}} 128 [list I {bits} Q {bits}] 1'
                with self.subTest(bits=bits, mutation='valid'):
                    tcl.csv.write_text('\n'.join(rows) + '\n')
                    rc, text = tcl.eval(command)
                    self.assertEqual(rc, 0, text)
                bad_rows = [f'73,73,0,{1 << bits:x},{value}',
                            f'73,73,0,zz,{value}', f'73,73,0,{value}',
                            f'74,73,0,{value},{value}', f'73,73,2,{value},{value}',
                            f'73,73,1,{value},{value}', f'73,73,0,"{value},{value}']
                for bad in bad_rows:
                    with self.subTest(bits=bits, mutation=bad):
                        altered = rows.copy()
                        altered[75] = bad
                        tcl.csv.write_text('\n'.join(altered) + '\n')
                        rc, text = tcl.eval(command)
                        self.assertNotEqual(rc, 0, 'corrupt non-sampled row was accepted')
            rendered = render_capture_tcl(dict(ltx_file='SYNTHETIC.ltx', csv_file='SYNTHETIC.csv',
                points=128, probe_pairs=[dict(i=dict(column='I', bits=16), q=dict(column='Q', bits=16))]))
            self.assertIn('validate_csv $csv_tmp 128 [list {I} 16 {Q} 16] 1', rendered)
        finally:
            tcl.close()

    def test_status_is_readable_while_tail_inspection_is_blocked(self):
        entered, release, read = (threading.Event() for _ in range(3))

        class SlowInspection:
            def track(self, proc):
                pass

            def exited(self, proc):
                entered.set()
                if not release.wait(5):
                    raise RuntimeError('test gate not released')
                return proc.poll() is not None

            def terminate(self, proc):
                proc.kill()

        sup = make_sup(process_adapter=SlowInspection())
        sup.start_tailer = Supervisor.start_tailer.__get__(sup)
        sup.log_path.write_text('')
        results = []
        reader = None
        try:
            sup.start_capture('SYNTHETIC.csv')
            self.assertTrue(entered.wait(2), 'real tailer must enter the inspection')
            def read_status():
                results.append(sup.status())
                read.set()
            reader = threading.Thread(target=read_status)
            reader.start()
            self.assertTrue(read.wait(.5), 'slow process inspection must not hold the frame/status lock')
            self.assertEqual(results[0]['state'], 'OURS')
            self.assertEqual(results[0]['frames_seen'], 0)
            self.assertIsNone(sup.proc.poll(), 'a read must never stop the vendor')
        finally:
            release.set()
            if reader:
                reader.join(3)
            sup.stop_capture()
            if sup._tailer:
                sup._tailer.join(3)
                self.assertFalse(sup._tailer.is_alive())
            self.assertFalse(reader and reader.is_alive())

    def test_old_tail_inspection_is_discarded_after_stop_and_restart(self):
        for outcome in ('exited', 'inspection_error'):
            with self.subTest(outcome=outcome):
                entered, release = threading.Event(), threading.Event()
                old_tailer = None

                class SlowInspection:
                    def track(self, proc):
                        pass

                    def exited(self, proc):
                        if threading.current_thread() is old_tailer:
                            entered.set()
                            if not release.wait(5):
                                raise RuntimeError('test gate not released')
                            if outcome == 'inspection_error':
                                raise RuntimeError('stale old-session inspection')
                            return True
                        return proc is None or proc.poll() is not None

                    def terminate(self, proc):
                        proc.kill()

                sup = make_sup(process_adapter=SlowInspection())
                sup.log_path.write_bytes(b'')
                try:
                    self.assertTrue(sup.start_capture('SYNTHETIC.csv')['ok'])
                    old_proc, old_session = sup.proc, sup._session_id
                    # Run the real old follower, gated exactly inside exited().
                    old_tailer = threading.Thread(target=sup._tail_loop,
                        args=(old_session, sup._log_start, threading.Event()))
                    old_tailer.start()
                    self.assertTrue(entered.wait(2), 'old follower must reach the slow check')
                    self.assertTrue(sup.stop_capture()['ok'])
                    self.assertIsNotNone(old_proc.poll())
                    self.assertTrue(sup.start_capture('SYNTHETIC.csv')['ok'])
                    self.assertIsNot(sup.proc, old_proc)
                    self.assertNotEqual(sup._session_id, old_session)
                    # The restarted session owns a new verified publication;
                    # no second follower is needed to exercise the old result.
                    sup.feed_log_line('ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=1')
                    before = sup.status()
                    self.assertEqual(before['state'], 'OURS')
                    self.assertEqual(before['frames_seen'], 1)
                    self.assertIsNone(before['release_error'])
                    self.assertIsNone(before['stop_reason'])
                    self.assertFalse(release.is_set(), 'restart must precede the stale result')
                    release.set()
                    old_tailer.join(3)
                    self.assertFalse(old_tailer.is_alive(), 'stale follower must exit')
                    after = sup.status()
                    for key in ('state', 'release_error', 'frames_seen',
                                'stop_reason', 'last_error', 'last_error_kind'):
                        self.assertEqual(after[key], before[key], key)
                    self.assertIsNone(sup.proc.poll(), 'stale follower must not stop the new process')
                finally:
                    release.set()
                    if old_tailer:
                        old_tailer.join(3)
                        self.assertFalse(old_tailer.is_alive())
                    sup.stop_capture()


if __name__ == '__main__':
    unittest.main()
