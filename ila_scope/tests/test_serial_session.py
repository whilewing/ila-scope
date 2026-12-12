"""Persistent serial scope captures. Vendor-only SYNTHETIC; never JTAG."""
from contextlib import contextmanager
from copy import deepcopy
import os
from pathlib import Path
import unittest
import threading
from unittest.mock import patch

from ila_scope.scope_profile import ProfileOwner,derive_project
from ila_scope.tests.test_scope_profile import from_project
from ila_scope.tests.multi_support import fixture,write_synthetic
from ila_scope.tests.test_capture_continuity import VendorProcess,wait_for

@contextmanager
def three_groups():
    with fixture(count=3,live=True) as (root,m,_):
        doc=from_project(m.project)
        for c,probe in zip(doc['channels'][:2],('rx0_clk','rx1_clk')):
            c['capture']=dict(mode='conditional',probe=probe,value="eq1'bR",condition='AND')
        doc['channels'][2]['points']=2048
        m.apply(derive_project(doc));m.profile_owner=ProfileOwner(m,doc)
        calls=[]
        def launch(cmd,log_path):
            p=VendorProcess()
            calls.append(dict(proc=p,tcl=Path(cmd[cmd.index('-source')+1]).read_text(),log=Path(log_path)))
            return p
        for st in m.sources.values():st.supervisor.launcher=launch
        try:yield root,m,calls
        finally:
            m.stop()
            if m.capture_thread:m.capture_thread.join(5)
            assert not m.capture_thread or not m.capture_thread.is_alive()
            for sup in [s.supervisor for s in m.sources.values()]+[getattr(m,'serial_supervisor',None)]:
                if sup and sup._tailer:sup._tailer.join(5);assert not sup._tailer.is_alive()
            assert all(x['proc'].poll() is not None for x in calls)

def publish(m,call,sid,n,bin_value=64):
    st=m.sources[sid];sup=st.supervisor
    pairs=list(dict.fromkeys(p['i']['column'].removesuffix('_i') for p in sup.profile['probe_pairs']))
    tmp=Path(sup.publication_path).with_suffix('.SYNTHETIC.tmp')
    write_synthetic(tmp,rows=sup.profile['points'],pairs=tuple(pairs),bins=(bin_value,)*len(pairs),amps=(12000,)*len(pairs))
    os.replace(tmp,sup.publication_path)
    with call['log'].open('a') as f:f.write(f'ILA_SCOPE GROUP={sid} EVENT=FRAME_PUBLISHED frames={n} attempt={n}\n')
    wait_for(lambda:sup.frames_seen==n)

class SerialSessionTests(unittest.TestCase):
    def test_three_distinct_groups_refresh_in_one_owned_process_and_session(self):
        with three_groups() as (_,m,calls):
            self.assertEqual(len(m.sources),3)
            m.start(0);wait_for(lambda:calls)
            first=next(iter(m.sources.values())).supervisor
            self.assertEqual(first.target_frames,0,'Multi-group continuous capture must not restart Vivado per frame')
            wait_for(lambda:all(s.supervisor.proc is calls[0]['proc'] for s in m.sources.values()))
            old={}
            for n in (1,2):
                for sid in m.sources:
                    publish(m,calls[0],sid,n,64*n)
                for c in m.project['channels']:
                    data=m.status(c['id'])
                    self.assertEqual(data['jtag']['frames_seen'],n)
                    self.assertEqual(data['capture_session_id'],1)
                    self.assertEqual(data['raw_rows'],m._source(c['source_id'])['points'])
                    if n==2:self.assertNotEqual(data['source_frame_id'],old[c['id']])
                    old[c['id']]=data['source_frame_id']
            self.assertEqual(len(set(old.values())),3,'Different capture conditions must never share a frame')
            self.assertEqual(len(calls),1)
            self.assertTrue(m.owner_status()['busy'])

    def test_failed_group_keeps_marked_old_frame_then_recovers_without_losing_other_groups(self):
        with three_groups() as (_,m,calls):
            m.start(0);wait_for(lambda:calls and all(s.supervisor.proc for s in m.sources.values()))
            sid=next(iter(m.sources));sup=m.sources[sid].supervisor
            publish(m,calls[0],sid,1)
            old=m.status('channel1')
            with calls[0]['log'].open('a') as f:
                f.write(f'ILA_SCOPE GROUP={sid} ERROR failures=1 retry_at_ms=1234567890000 fused=0 detail=CAPTURE idx=2 FAIL: stage=upload SYNTHETIC transient\n')
            wait_for(lambda:sup.last_error)
            kept=m.status('channel1')
            self.assertEqual(kept['frame_token'],old['frame_token'])
            self.assertEqual(kept['frame_state'],'retained_verified_frame')
            self.assertIn('SYNTHETIC transient',kept['capture_error'])
            self.assertEqual(kept['jtag']['capture_group']['retry_state'],'retry_wait')
            for other in list(m.sources)[1:]:publish(m,calls[0],other,1)
            publish(m,calls[0],sid,2,128)
            new=m.status('channel1')
            self.assertNotEqual(new['frame_token'],old['frame_token'])
            self.assertIsNone(new['capture_error'])
            self.assertEqual(new['frame_state'],'current_verified_frame')
            self.assertEqual(len(calls),1)

    def test_member_stop_never_holds_member_lock_while_waiting_for_root(self):
        with three_groups() as (_,m,calls):
            m.start(0);wait_for(lambda:calls and m.serial_supervisor and m.serial_supervisor.tail_ready.is_set())
            root=m.serial_supervisor;member=next(iter(m.sources.values())).supervisor
            entered=threading.Event();original=root.stop_capture
            def stop(*a,**kw):entered.set();return original(*a,**kw)
            with patch.object(root,'stop_capture',side_effect=stop):
                with root._lock:
                    worker=threading.Thread(target=member.stop_capture)
                    worker.start();self.assertTrue(entered.wait(2))
                    acquired=member._lock.acquire(timeout=.2)
                    if acquired:member._lock.release()
                worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertTrue(acquired,'Root parser locks root then member; stop must not invert this order')

    def test_native_error_is_source_local_and_recovery_clears_owner_error(self):
        with three_groups() as (_,m,calls):
            m.start(0);wait_for(lambda:calls and all(s.supervisor.proc for s in m.sources.values()))
            sid=next(iter(m.sources));sup=m.sources[sid].supervisor
            with calls[0]['log'].open('a') as f:
                f.write(f'ILA_SCOPE GROUP={sid} STARTED attempt=1\nERROR: SYNTHETIC native vendor error\n')
            wait_for(lambda:sup.last_error)
            self.assertTrue(all(s.supervisor.last_error is None for other,s in m.sources.items() if other!=sid))
            publish(m,calls[0],sid,1)
            wait_for(lambda:m.owner_error is None)
            self.assertIsNone(m.serial_supervisor.last_error,'Recovered native diagnostics must not leave the root falsely failed')

    def test_persistent_stop_unknown_release_blocks_reconfigure_then_same_sources_can_restart(self):
        with three_groups() as (_,m,calls):
            m.start(0);wait_for(lambda:calls and m.serial_supervisor and m.serial_supervisor.tail_ready.is_set())
            root=m.serial_supervisor
            root.stop_timeout_s=0
            with patch.object(root.process_adapter,'exited',return_value=False):
                self.assertFalse(m.stop()['ok'])
                with self.assertRaisesRegex(RuntimeError,'release is unknown'):m.apply(m.project)
                self.assertEqual(len(calls),1)
            wait_for(lambda:not m.capture_thread.is_alive())
            self.assertTrue(m.stop()['ok'])
            m.start(0);wait_for(lambda:len(calls)==2)
            self.assertTrue(all(s.supervisor._session_id==2 for s in m.sources.values()))
            self.assertIsNot(calls[0]['proc'],calls[1]['proc'])

    def test_failed_profile_save_restores_persistent_frame_admission(self):
        with three_groups() as (directory,m,calls):
            m.start(0);wait_for(lambda:calls and all(s.supervisor.proc for s in m.sources.values()))
            for sid in m.sources:publish(m,calls[0],sid,1)
            before=m.profile_owner.status('channel1')
            m.stop();m.capture_thread.join(5)
            with patch('ila_scope.profile_io.save_profile_file',side_effect=OSError('SYNTHETIC save rejected')):
                with self.assertRaisesRegex(OSError,'save rejected'):
                    m.profile_owner.file('save-as',m.generation,m.profile_owner.document,str(directory/'not_written.yaml'))
            self.assertEqual(m.profile_owner.status('channel1')['frame_token'],before['frame_token'])
            self.assertFalse((directory/'not_written.yaml').exists())

if __name__=='__main__':unittest.main()
