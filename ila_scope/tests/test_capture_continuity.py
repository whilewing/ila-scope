"""Real scheduler/supervisor/HTTP path; ONLY vendor execution is SYNTHETIC.

The launcher is an in-process PID-less vendor fixture. No subprocess, Vivado,
JTAG, hw_server, OS process inspection or real hardware port is permitted.
"""
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
import os
import threading
import time
import unittest

from ila_scope.tests.multi_support import fixture, write_synthetic


def wait_for(predicate, timeout=4):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        value=predicate()
        if value:return value
        time.sleep(.01)
    raise AssertionError('SYNTHETIC vendor boundary did not reach expected state')


class VendorProcess:
    def __init__(self):
        self.rc=None
        self.killed=False
    def poll(self):return self.rc
    def kill(self):self.killed=True;self.rc=-9


class SyntheticVendor:
    """Publish validated CSVs and protocol events; product consumes its real log."""
    def __init__(self,multi):
        self.multi=multi
        self.calls=[]
        self.lock=threading.Lock()
        for st in multi.sources.values():
            st.supervisor.launcher=self.launch
    def launch(self,cmd,log_path):
        path=Path(cmd[cmd.index('-source')+1])
        sid,st=next((sid,st) for sid,st in self.multi.sources.items() if st.supervisor.tcl_path==path)
        sup=st.supervisor
        proc=VendorProcess()
        record=dict(source_id=sid,supervisor=sup,proc=proc,log_path=Path(log_path),
                    publication=Path(sup.publication_path),shared=Path(st.csv_path),
                    session=sup._session_id,target=sup.target_frames,frames=0,
                    tcl=path.read_text(),profile=deepcopy(sup.profile))
        with self.lock:self.calls.append(record)
        return proc
    def call(self,index):
        record=wait_for(lambda:self.calls[index] if len(self.calls)>index else None)
        sup=record['supervisor']
        wait_for(lambda:sup._tailer_session==record['session'] and sup.tail_ready.is_set())
        record['tailer']=sup._tailer
        return record
    def publish(self,record,*,bins=None):
        assert record['proc'].poll() is None,'Never publish after vendor process exit'
        p=record['profile'];pairs=p.get('probe_pairs',[p['probes']])
        names=list(dict.fromkeys(x['i']['column'].removesuffix('_i') for x in pairs))
        frequencies=bins or tuple((64 if n==0 else -128) for n in range(len(names)))
        staging=record['publication'].with_suffix('.SYNTHETIC.tmp')
        write_synthetic(staging,rows=p['points'],pairs=tuple(names),bins=frequencies,
                        amps=tuple(12000//(i+1) for i in range(len(names))))
        # Both destinations mimic Tcl's atomic publication; the private one
        # and exact runtime event are required by the real source gate.
        record['shared'].write_bytes(staging.read_bytes())
        os.replace(staging,record['publication'])
        record['frames']+=1
        with record['log_path'].open('a') as log:
            log.write(f"ILA_SCOPE EVENT=FRAME_PUBLISHED frames={record['frames']} attempt={record['frames']}\n")
        wait_for(lambda:record['supervisor'].frames_seen==record['frames'])
    def finish(self,record):
        with record['log_path'].open('a') as log:log.write(f"RESULT:DONE_FRAMES={record['frames']}\n")
        record['proc'].rc=0
    def error(self,record,message='SYNTHETIC next-cycle failure'):
        with record['log_path'].open('a') as log:log.write('ERROR: '+message+'\n')
        wait_for(lambda:message in (record['supervisor'].last_error or ''))
    def cleanup(self):
        self.multi.stop()
        if self.multi.capture_thread:self.multi.capture_thread.join(5)
        for record in self.calls:
            tailer=record.get('tailer',record['supervisor']._tailer)
            if tailer:tailer.join(5)
            assert not tailer or not tailer.is_alive()
            assert record['proc'].poll() is not None
        assert not self.multi.capture_thread or not self.multi.capture_thread.is_alive()


@contextmanager
def vendor_fixture(count=2,scope=False,legacy_batches=False):
    with fixture(count=count,live=True) as (root,m,_):
        if scope:
            from ila_scope.scope_profile import ProfileOwner,derive_project
            from ila_scope.tests.test_scope_profile import from_project
            document=from_project(m.project)
            m.apply(derive_project(document))
            m.profile_owner=ProfileOwner(m,document)
        if legacy_batches:
            # Preserve the legacy finite-batch retained-frame rollback test.
            # The persistent scope path has its own real-root rollback test.
            m.apply(dict(m.project,serial_acquisition=False))
        vendor=SyntheticVendor(m)
        try:yield root,m,vendor
        finally:vendor.cleanup()


class ContinuousCaptureTests(unittest.TestCase):
    def test_single_compatible_group_stays_in_one_real_supervisor_session(self):
        with vendor_fixture() as (_,m,vendor):
            m.start(0)
            first=vendor.call(0)
            self.assertEqual(first['target'],0,'Continuous one-group capture must not be scheduled as single-frame batches')
            frames=[]
            for index in range(3):
                vendor.publish(first,bins=(64*(index+1),-128))
                a=m.status('channel1');b=m.status('channel2')
                self.assertEqual(a['source_frame_id'],b['source_frame_id'])
                self.assertEqual(a['main_freq_hz'],64000*(index+1))
                self.assertEqual(a['capture_session_id'],first['session'])
                frames.append(a['source_frame_id'])
            self.assertEqual(len(set(frames)),3)
            self.assertEqual(len(vendor.calls),1)
            self.assertEqual(first['supervisor'].frames_seen,3)
            self.assertTrue(m.owner_status()['busy'])

    def test_late_http_reader_gets_verified_previous_cycle_and_then_real_new_frame(self):
        from ila_scope.scope_profile import ProfileOwner
        from ila_scope.tests.test_scope_profile import from_project
        from ila_scope.tests.scope_browser_acceptance import serve
        from ila_scope.tests.test_multi_signal import request
        with vendor_fixture(count=3) as (_,m,vendor):
            owner=ProfileOwner(m,from_project(m.project))
            m.profile_owner=owner
            m.start(0)
            first=vendor.call(0);vendor.publish(first);vendor.finish(first)
            second=vendor.call(1);vendor.publish(second);vendor.finish(second)
            third=vendor.call(2)
            self.assertEqual(third['source_id'],first['source_id'])
            self.assertNotEqual(third['session'],first['session'])
            self.assertEqual(third['supervisor'].frames_seen,0)
            # No status/browser read occurred before rollover. Only the real
            # scheduler could have retained the source-bound publication.
            with serve(m) as base:
                code,old=request(base,'/api/scope/status?channel_id=channel1')
                self.assertEqual(code,200,old)
                self.assertEqual(old['capture_session_id'],first['session'])
                self.assertEqual(old['main_freq_hz'],64000)
                self.assertEqual(old['frame_state'],'retained_verified_frame')
                self.assertEqual(old['jtag']['frames_seen'],0)
                self.assertEqual(owner.status('channel2')['source_frame_id'],old['source_frame_id'])
                # Lifecycle/identity check only, not EVM numerical acceptance.
                m.jobs.worker=lambda *args:{'synthetic_only':True}
                form=dict(channel_id='channel1',generation=m.generation,
                          selection_generation=m.selection_generation,
                          frame_token=old['frame_token'],modulation='QPSK',
                          rate_mode='symbol_rate',rate_hz=1024000,alpha=.35,eq_taps=0,remove_dc=1)
                code,job=request(base,'/api/scope/evm/start',form)
                self.assertEqual(code,200,job)
                wait_for(lambda:not m.jobs.active)
                code,done=request(base,'/api/scope/evm/status?job_id='+job['job_id'])
                self.assertEqual(code,200,done)
                self.assertEqual(done['metadata']['source_frame_id'],old['source_frame_id'])
                vendor.publish(third,bins=(192,-128))
                new=owner.status('channel1')
                self.assertEqual(new['capture_session_id'],third['session'])
                self.assertNotEqual(new['source_frame_id'],old['source_frame_id'])
                self.assertEqual(new['main_freq_hz'],192000)
                self.assertEqual(new['frame_state'],'current_verified_frame')
                self.assertEqual(owner.status('channel3')['capture_session_id'],second['session'])
                self.assertEqual(request(base,'/api/scope/evm/status?job_id='+job['job_id'])[0],400)

    def test_save_failure_restores_retained_admission_with_original_runtime(self):
        from unittest.mock import patch
        with vendor_fixture(count=3,scope=True,legacy_batches=True) as (root,m,vendor):
            owner=m.profile_owner
            m.start(0)
            first=vendor.call(0);vendor.publish(first);vendor.finish(first)
            second=vendor.call(1);vendor.publish(second);vendor.finish(second)
            vendor.call(2)
            vendor.cleanup()
            before=owner.status('channel1');retained=m.serial_retained
            with patch('ila_scope.profile_io.save_profile_file',side_effect=OSError('SYNTHETIC save rejected')):
                with self.assertRaisesRegex(OSError,'save rejected'):
                    owner.file('save-as',m.generation,owner.document,str(root/'not_written.yaml'))
            self.assertIs(m.serial_retained,retained,'Atomic rollback must restore publication admission too')
            self.assertEqual(owner.status('channel1')['frame_token'],before['frame_token'])
            self.assertFalse((root/'not_written.yaml').exists())

    def test_finite_success_count_still_completes_and_releases_each_group(self):
        with vendor_fixture(count=3) as (_,m,vendor):
            m.start(2)
            for index in range(2):
                rec=vendor.call(index)
                self.assertEqual(rec['target'],2)
                vendor.publish(rec);vendor.publish(rec);vendor.finish(rec)
            m.capture_thread.join(4)
            self.assertFalse(m.capture_thread.is_alive())
            self.assertEqual(len(vendor.calls),2)
            for rec in vendor.calls:
                state=rec['supervisor'].status()
                self.assertEqual((state['state'],state['frames_seen'],state['done_frames']),('IDLE',2,2))
                self.assertTrue(rec['supervisor']._tree_exited())

    def test_unknown_tree_exit_blocks_next_source_even_after_done(self):
        from unittest.mock import patch
        with vendor_fixture(count=3) as (_,m,vendor):
            m.start(0);first=vendor.call(0);sup=first['supervisor']
            with patch.object(sup.process_adapter,'exited',return_value=False):
                vendor.publish(first);vendor.finish(first)
                time.sleep(.15)
                self.assertEqual(len(vendor.calls),1)
                self.assertEqual(sup.status()['state'],'COMPLETING')
                with self.assertRaisesRegex(RuntimeError,'release is unknown'):m.apply(m.project)
            # Only after positive release may the real owner advance.
            second=vendor.call(1)
            self.assertNotEqual(second['source_id'],first['source_id'])

    def test_failed_empty_next_cycle_preserves_verified_data_and_current_error(self):
        with vendor_fixture(count=3) as (_,m,vendor):
            m.start(0)
            first=vendor.call(0);vendor.publish(first);vendor.finish(first)
            second=vendor.call(1);vendor.publish(second);vendor.finish(second)
            third=vendor.call(2)
            old=m.status('channel1')
            vendor.error(third);third['proc'].rc=1
            fourth=vendor.call(3)
            self.assertEqual(fourth['source_id'],second['source_id'])
            kept=m.status('channel1')
            self.assertEqual(kept['frame_token'],old['frame_token'])
            self.assertEqual(kept['frame_state'],'retained_verified_frame')
            self.assertIn('SYNTHETIC next-cycle failure',kept['capture_error'])
            self.assertIn('SYNTHETIC next-cycle failure',m.owner_error)
            vendor.publish(fourth)
            self.assertEqual(m.status('channel3')['capture_session_id'],fourth['session'])


if __name__=='__main__':unittest.main()
