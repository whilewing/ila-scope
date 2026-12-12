"""V0.5 synthetic offline regressions. No hardware or vendor processes."""
import shutil
import unittest

from ila_scope.tests.test_capture_stability import TclFixture


class MultiPublicationTests(unittest.TestCase):
    def test_shared_source_requires_second_pair_before_publication(self):
        tcl = TclFixture()
        try:
            tcl.csv.write_bytes(b'PREVIOUS_ACCEPTED_FRAME')
            pairs = [
                {'i': {'column': 'I', 'bits': 16}, 'q': {'column': 'Q', 'bits': 16}},
                {'i': {'column': 'second_i', 'bits': 16},
                 'q': {'column': 'second_q', 'bits': 16}},
            ]
            rc, message = tcl.run(points=3, probes=pairs[0], probe_pairs=pairs,
                                  fuse_limit=1)
            self.assertEqual(tcl.csv.read_bytes(), b'PREVIOUS_ACCEPTED_FRAME',
                             'Shared ILA must not publish when another active channel is missing')
            self.assertIn('CSV_VALIDATION missing configured I/Q column=second_i',
                          '\n'.join(tcl.stdout))
        finally:
            tcl.close()
            shutil.rmtree(tcl.work)


    def test_every_pair_every_frame_is_fully_validated_by_real_tcl(self):
        tcl = TclFixture()
        try:
            pairs = [{'i':{'column':'I','bits':16},'q':{'column':'Q','bits':16}},
                     {'i':{'column':'second_i','bits':12},'q':{'column':'second_q','bits':12}}]
            rows = ['Sample in Buffer,Sample in Window,TRIGGER,I,Q,second_i,second_q']
            rows += [f'{n},{n},{1 if n==128 else 0},0001,0002,003,004' for n in range(256)]
            good = chr(10).join(rows) + chr(10)
            # A later frame, and a row outside the legacy sampled deep-check stride.
            bad_rows = rows[:]
            fields = bad_rows[94].split(',')
            fields[-1] = '1000'  # 4096 exceeds 12 bits; row 93 is not a stride-4 sample.
            bad_rows[94] = ','.join(fields)
            bad = chr(10).join(bad_rows) + chr(10)
            self.assertEqual(tcl.eval('set csv_contents {' + good + '}')[0],0)
            self.assertEqual(tcl.eval('set bad_contents {' + bad + '}')[0],0)
            tcl.eval('rename write_hw_ila_data fixture_write; proc write_hw_ila_data {args} {if {$::attempts == 2} {set ::csv_contents $::bad_contents}; fixture_write {*}$args}')
            rc, message = tcl.run(points=256,probe_pairs=pairs,max_frames=2,fuse_limit=1)
            self.assertEqual(tcl.csv.read_bytes(),good.encode(),(rc,message,tcl.stdout))
            events=[x for x in tcl.stdout if x.startswith('ILA_SCOPE EVENT=FRAME_PUBLISHED')]
            self.assertEqual(len(events),1,tcl.stdout)
            self.assertEqual(tcl.value('attempts'),'2')
        finally:
            tcl.close()
            shutil.rmtree(tcl.work)

    def test_renderer_rejects_incompatible_shared_column_widths(self):
        from ila_scope.capture_tcl import render_capture_tcl
        pair={'i':{'column':'I','bits':16},'q':{'column':'Q','bits':16}}
        other={'i':{'column':'I','bits':12},'q':{'column':'other_Q','bits':12}}
        with self.assertRaisesRegex(ValueError,'Incompatible shared'):
            render_capture_tcl(dict(ltx_file='SYNTHETIC.ltx',csv_file='SYNTHETIC.csv',probe_pairs=[pair,other]))

from copy import deepcopy
import json
from pathlib import Path
import threading
import time
import urllib.request
import urllib.error
from unittest.mock import patch

from ila_scope.multi import (legacy_project, normalize_project, resize_project,
                             validate_source_csv)
from ila_scope.tests.multi_support import fixture, profile, write_synthetic


def request(base, path, body=None):
    if hasattr(base,'call'):
        code,raw,_=base.call('GET' if body is None else 'POST',path,body)
        return code,json.loads(raw)
    req = urllib.request.Request(base+path, data=None if body is None else json.dumps(body).encode(),
                                 headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req,timeout=10) as r:
            return r.status,json.load(r)
    except urllib.error.HTTPError as e:
        return e.code,json.load(e)


class MultiProjectTests(unittest.TestCase):
    def test_legacy_migration_is_copy_and_never_writes_old_file(self):
        p=profile();old=deepcopy(p);m=legacy_project(p)
        self.assertEqual(p,old)
        self.assertEqual((len(m['sources']),len(m['channels']),m['active_count']),(1,1,1))
        self.assertEqual(m['channels'][0]['probes'],p['probes'])
        with fixture() as (root,state,_):
            state.save('preview.json',state.generation)
            self.assertEqual(Path(state.legacy.profile_path).read_text(),'DO NOT AUTO WRITE LEGACY')

    def test_legacy_rate_migration_preserves_analysis_rate(self):
        p=profile();p.pop('schema_version');p.pop('ila_sample_rate_hz');p.update(fs_hz=2e6,decimation=3)
        m=legacy_project(p)
        self.assertEqual(m['sources'][0]['ila_sample_rate_hz'],6e6)
        self.assertEqual(m['channels'][0]['decimation'],3)

    def test_count_1_3_1_3_preserves_inactive_fields(self):
        with fixture(count=1) as (_,s,_):
            p=resize_project(s.project,3);p['channels'][2]['name']='保留 third'
            p['channels'][2]['decimation']=2
            p['channels'][2]['average']={'enabled':True,'window':400}
            p=resize_project(resize_project(p,1),3)
            self.assertEqual(p['channels'][2]['name'],'保留 third')
            self.assertEqual(p['channels'][2]['average']['window'],400)
            s.apply(p);self.assertEqual(s.status('channel3')['decimation'],2)

    def test_roundtrip_all_sources_and_inactive_channels_atomic_save(self):
        with fixture(count=1) as (_,s,_):
            p=deepcopy(s.project);p['channels'][2]['name']='inactive preserved'
            s.apply(p);s.save('new.json',s.generation)
            saved=json.loads(s.project_path.read_text())
            self.assertEqual(saved,s.project)
            s.apply(saved);self.assertEqual(s.project['channels'][2]['name'],'inactive preserved')
            self.assertFalse(list((s.workdir/'projects').glob('*.tmp')))

    def test_duplicate_source_identity_rejected(self):
        with fixture() as (_,s,_):
            p=deepcopy(s.project);duplicate=deepcopy(p['sources'][0]);duplicate['id']='other';p['sources'].append(duplicate)
            with self.assertRaisesRegex(ValueError,'Duplicate source identity'):normalize_project(p)

    def test_duplicate_ids_and_bad_reference_rejected(self):
        with fixture() as (_,s,_):
            for mutate in (lambda p:p['channels'][1].update(id='channel1'),
                           lambda p:p['sources'][1].update(id='source1'),
                           lambda p:p['channels'][1].update(source_id='absent'),
                           lambda p:p['sources'][0].update(id='../escape')):
                p=deepcopy(s.project);mutate(p)
                with self.assertRaises(ValueError):normalize_project(p)

    def test_incompatible_shared_width_and_acquisition_override_rejected(self):
        with fixture() as (_,s,_):
            p=deepcopy(s.project);p['channels'][1]['probes']=deepcopy(p['channels'][0]['probes'])
            for spec in p['channels'][1]['probes'].values():spec['bits']=12
            with self.assertRaisesRegex(ValueError,'Incompatible widths'):normalize_project(p)
            p=deepcopy(s.project);p['channels'][1]['points']=12
            with self.assertRaisesRegex(ValueError,'acquisition settings'):normalize_project(p)

    def test_untrusted_types_finite_values_paths_and_counts(self):
        with fixture() as (_,s,_):
            mutations=[lambda p:p.update(active_count=True),lambda p:p.update(active_count=17),
                lambda p:p['sources'][0].update(points=True),lambda p:p['sources'][0].update(ila_sample_rate_hz=float('nan')),
                lambda p:p['channels'][0]['probes']['i'].update(bits='16'),
                lambda p:p['sources'][0].update(output='../escape.csv'),
                lambda p:p['channels'][0]['average'].update(window=401),
                lambda p:p['channels'][0].update(source_id={}),lambda p:p['sources'][0].update(mode='auto')]
            for mutate in mutations:
                p=deepcopy(s.project);mutate(p)
                with self.assertRaises(ValueError):normalize_project(p)
            for filename in ('../escape.json','x/y.json','C:\\bad.json','..bad.json','old.yaml'):
                with self.assertRaises(ValueError):s.save(filename,s.generation)

    def test_invalid_apply_is_atomic_and_old_generation_rejected(self):
        with fixture() as (_,s,_):
            before=s.config();channels=s.channels
            p=deepcopy(s.project);p['channels'][0]['source_id']='missing'
            with self.assertRaises(ValueError):s.apply(p,s.generation)
            self.assertEqual(s.config(),before);self.assertIs(s.channels,channels)
            with self.assertRaises(RuntimeError):s.apply(s.project,s.generation-1)
            self.assertEqual(s.config(),before)

    def test_save_failure_preserves_previous_file_and_authoritative_config(self):
        with fixture() as (_,s,_):
            s.save('existing.json',s.generation);path=s.project_path;original=path.read_bytes();before=s.config()
            with patch('ila_scope.multi.os.replace',side_effect=OSError('fixture atomic failure')):
                with self.assertRaises(OSError):s.save('existing.json',s.generation)
            self.assertEqual(path.read_bytes(),original);self.assertEqual(s.config(),before)


class MultiFrameTests(unittest.TestCase):
    def test_shared_pair_same_raw_frame_independent_tones_and_absolute_dbfs(self):
        with fixture() as (_,s,_):
            a,b,c=[s.status('channel'+str(i)) for i in (1,2,3)]
            self.assertEqual(a['source_frame_id'],b['source_frame_id'])
            self.assertNotEqual(a['source_frame_id'],c['source_frame_id'])
            self.assertEqual([x['main_freq_hz'] for x in (a,b,c)],[64000,-128000,256000])
            self.assertTrue(all(x['markers'][0]['power_dbc'] < -1 for x in (a,b,c)))
            self.assertNotEqual(a['frame_token'],b['frame_token'])
            self.assertIs(s.channels['channel1'].supervisor,s.channels['channel2'].supervisor)
            self.assertIsNot(s.channels['channel1'].supervisor,s.channels['channel3'].supervisor)

    def test_graph_spurs_identity_and_no_channel_token_substitution(self):
        with fixture() as (_,s,_):
            a=s.status('channel1');v=s.view('channel1',a['frame_token'],s.generation,{})
            for key in ('channel_id','source_id','config_id','source_frame_id','frame_token','generation'):
                self.assertEqual(a[key],v[key])
            self.assertTrue(s.png('channel1',v['render_token'],s.generation).startswith(b'\x89PNG'))
            with self.assertRaises(ValueError):s.view('channel2',a['frame_token'],s.generation,{})
            with self.assertRaises(ValueError):s.png('channel2',v['render_token'],s.generation)

    def test_project_switch_invalidates_frames_renders_averages(self):
        with fixture() as (_,s,_):
            a=s.status('channel1');v=s.view('channel1',a['frame_token'],s.generation,{})
            old=s.generation;p=deepcopy(s.project);p['channels'][0]['decimation']=2;s.apply(p)
            with self.assertRaises(ValueError):s.view('channel1',a['frame_token'],old,{})
            with self.assertRaises(ValueError):s.png('channel1',v['render_token'],old)
            self.assertFalse(s.channels['channel1'].averager.frames)
            self.assertEqual(s.status('channel1')['decimation'],2)

    def test_source_missing_second_pair_fails_all_attached_never_mirrors(self):
        with fixture() as (_,s,_):
            s.status('channel1')
            src=s._source('source1');write_synthetic(src['csv_path'],pairs=('a',),bins=(64,),amps=(12000,))
            for cid in ('channel1','channel2'):
                with self.assertRaisesRegex(ValueError,'Missing configured'):s.status(cid)
            self.assertEqual(s.status('channel3')['main_freq_hz'],256000)

    def test_truncated_and_bad_hex_in_any_channel_rejected(self):
        with fixture() as (_,s,_):
            src=s._source('source1');raw=Path(src['csv_path']).read_bytes();channels=s.project['channels'][:2]
            for bad in (raw.rsplit(b'\n',2)[0]+b'\n',raw.replace(b'1770',b'XXXX',1)):
                with self.assertRaises(ValueError):validate_source_csv(bad,src,channels)

    def test_complete_row_and_width_validation_not_sampled(self):
        with fixture() as (_,s,_):
            src=s._source('source1');rows=Path(src['csv_path']).read_text().splitlines()
            fields=rows[219].split(',');fields[-1]='10000';rows[219]=','.join(fields)
            with self.assertRaisesRegex(ValueError,'exceeds'):validate_source_csv('\n'.join(rows).encode(),src,s.project['channels'][:2])

    def test_live_never_falls_back_to_old_offline_csv(self):
        with fixture(live=True) as (_,s,_):
            from ila_scope.app import FrameUnavailable
            for cid in ('channel1','channel2','channel3'):
                with self.assertRaises(FrameUnavailable):s.status(cid)

    def test_live_session_publication_is_source_specific(self):
        with fixture(live=True) as (root,s,_):
            sup=s.sources['source1'].supervisor;sup._session_id=1
            sup.publication_path=root/'published.csv';sup.publication_path.write_bytes((root/'SYNTHETIC_shared.csv').read_bytes())
            with self.assertRaises(Exception):s.status('channel1')
            sup.frames_seen=1
            self.assertEqual(s.status('channel1')['capture_session_id'],1)
            self.assertEqual(s.status('channel2')['source_id'],'source1')
            from ila_scope.app import FrameUnavailable
            with self.assertRaises(FrameUnavailable):s.status('channel3')

    def test_snapshot_is_immutable_and_averaging_distinct_frames_only(self):
        with fixture() as (_,s,_):
            p=deepcopy(s.project);p['channels'][0]['average']={'enabled':True,'window':400};s.apply(p)
            a=s.status('channel1');old=s.snapshots['source1']['path'];raw=old.read_bytes()
            self.assertEqual(s.status('channel1')['averaging']['count'],1)
            src=s._source('source1');write_synthetic(src['csv_path'],bins=(128,-128))
            b=s.status('channel1');self.assertEqual(b['averaging']['count'],2)
            self.assertNotEqual(a['source_frame_id'],b['source_frame_id']);self.assertEqual(old.read_bytes(),raw)

    def test_inactive_channel_cannot_be_read(self):
        with fixture(count=1) as (_,s,_):
            with self.assertRaisesRegex(ValueError,'inactive'):s.status('channel2')


class MultiEvmTests(unittest.TestCase):
    def form(self,s,cid='channel1'):
        a=s.status(cid)
        return {k:[str(v)] for k,v in dict(channel_id=cid,generation=s.generation,
            selection_generation=s.selection_generation,frame_token=a['frame_token'],modulation='QPSK',
            rate_mode='symbol_rate',rate_hz=1024000,alpha=.35,eq_taps=0,remove_dc=1).items()}

    def test_one_shared_jobs_and_selection_does_not_capture(self):
        with fixture() as (_,s,_):
            for st in [s.legacy,*s.sources.values(),*s.channels.values()]:self.assertIs(st.evm,s.jobs)
            sessions=[st.supervisor._session_id for st in s.sources.values()]
            s.select('channel2',s.generation)
            self.assertEqual(sessions,[st.supervisor._session_id for st in s.sources.values()])

    def test_selection_blocks_old_completion_and_second_worker(self):
        with fixture() as (_,s,_):
            entered,release=threading.Event(),threading.Event()
            def worker(*args):entered.set();release.wait(5);return {'synthetic_only':True}
            s.jobs.worker=worker
            try:
                job=s.evm_start(self.form(s));self.assertTrue(entered.wait(2))
                s.select('channel2',s.generation)
                with self.assertRaisesRegex(RuntimeError,'EVM'):s.evm_start(self.form(s,'channel2'))
                with self.assertRaisesRegex(ValueError,'previous selection'):s.evm_status(job['job_id'])
                release.set()
                for _ in range(100):
                    if not s.jobs.active:break
                    time.sleep(.01)
                with self.assertRaises(ValueError):s.evm_status(job['job_id'])
            finally:release.set()

    def test_project_switch_blocks_old_job_even_when_selection_id_same(self):
        with fixture() as (_,s,_):
            s.jobs.worker=lambda *a:{'synthetic_only':True}
            job=s.evm_start(self.form(s));s.apply(s.project)
            with self.assertRaises(ValueError):s.evm_status(job['job_id'])

    def test_no_frame_selected_channel_cannot_reuse_sibling(self):
        with fixture(live=True) as (_,s,_):
            with self.assertRaises(Exception):s.evm_start(self.form(s))

class MultiOwnershipTests(unittest.TestCase):
    def prepare(self,s,*,unknown=False,fail=False,hold=False):
        calls=[];entered=threading.Event();release=threading.Event()
        class Proc:
            rc=None
            def poll(self):return self.rc
            def kill(self):self.rc=-9
        for sid,st in s.sources.items():
            sup=st.supervisor
            def start(csv_win,max_frames=None,ensure_hw=False,hw_starter=None,sid=sid,sup=sup):
                calls.append((sid,csv_win,str(sup.workdir),max_frames));sup.proc=Proc()
                sup.state='OURS';entered.set()
                def finish():
                    if hold:release.wait(5)
                    sup.proc.rc=0;sup.state='ERROR' if fail and sid=='source1' else 'IDLE'
                    if fail and sid=='source1':sup.last_error='SYNTHETIC source failure'
                threading.Thread(target=finish,daemon=True).start()
                return {'ok':True}
            sup.start_capture=start
            sup._tree_exited=lambda sup=sup,sid=sid: not (unknown and sid=='source1' and sup.proc is not None) and (sup.proc is None or sup.proc.poll() is not None)
            def stop(reason='',sup=sup):
                if sup.proc:sup.proc.kill()
                ok=sup._tree_exited();sup.state='IDLE' if ok else 'STOPPING'
                return {'ok':ok}
            sup.stop_capture=stop
        return calls,entered,release

    def test_sources_isolated_and_serial_shared_ila_captured_once(self):
        with fixture(live=True) as (_,s,_):
            calls,_,_=self.prepare(s);s.start(2);s.capture_thread.join(3)
            self.assertFalse(s.capture_thread.is_alive())
            self.assertEqual([c[0] for c in calls],['source1','source2'])
            self.assertEqual(len({c[1] for c in calls}),2);self.assertEqual(len({c[2] for c in calls}),2)
            self.assertEqual([c[3] for c in calls],[2,2])
            self.assertEqual(len(s.sources['source1'].profile['probe_pairs']),2)

    def test_source_failure_continues_only_after_positive_release(self):
        with fixture(live=True) as (_,s,_):
            calls,_,_=self.prepare(s,fail=True);s.start();s.capture_thread.join(3)
            self.assertEqual([c[0] for c in calls],['source1','source2'])
            self.assertIn('SYNTHETIC source failure',s.owner_error)
            self.assertEqual(s.sources['source1'].supervisor.frames_seen,0)
            self.assertEqual(s.sources['source2'].supervisor.frames_seen,0)

    def test_unknown_release_fails_closed_no_next_source_or_scan_or_config(self):
        with fixture(live=True) as (_,s,_):
            calls,_,_=self.prepare(s,unknown=True,fail=True);s.start();s.capture_thread.join(3)
            self.assertEqual([c[0] for c in calls],['source1'])
            self.assertIn('unknown',s.owner_error)
            for fn in (lambda:s.start(),lambda:s.apply(s.project),lambda:s.scan('source2',s.generation)):
                with self.assertRaises(RuntimeError):fn()

    def test_capture_config_scan_start_race_admission_and_shutdown(self):
        with fixture(live=True) as (_,s,_):
            calls,entered,release=self.prepare(s,hold=True)
            try:
                s.start(0);self.assertTrue(entered.wait(2))
                before=s.config()
                for fn in (lambda:s.start(),lambda:s.apply(s.project),lambda:s.scan('source2',s.generation)):
                    with self.assertRaises(RuntimeError):fn()
                self.assertEqual(s.config(),before)
                s.shutdown();self.assertTrue(s.closed);self.assertFalse(s.capture_thread.is_alive())
                self.assertEqual([c[0] for c in calls],['source1'])
                with self.assertRaises(RuntimeError):s.start()
            finally:release.set()

    def test_scan_holds_same_owner_and_unknown_scan_exit_stays_closed(self):
        from ila_scope.tests.browser_fixture import FixtureScan
        with fixture(live=True) as (_,s,_):
            p=deepcopy(s.project);p['sources'][0].update(jtag_serial='SYNTHETIC_SERIAL',device='xc7z045_1');s.apply(p)
            scan=FixtureScan();scan.hold=True;s.legacy.scan_runner=scan
            result=[]
            worker=threading.Thread(target=lambda:result.append(s.scan('source1',s.generation)))
            worker.start()
            try:
                self.assertTrue(scan.entered.wait(3))
                for fn in (lambda:s.start(),lambda:s.apply(s.project),lambda:s.scan('source2',s.generation)):
                    with self.assertRaises(RuntimeError):fn()
            finally:scan.release.set();worker.join(5)
            self.assertFalse(worker.is_alive());self.assertTrue(result[0]['ok'])
            s.scan_unconfirmed=scan.tree_gone.is_set
            with self.assertRaisesRegex(RuntimeError,'Scan process tree'):s.start()
            scan.tree_gone.set();s.apply(s.project)


class MultiHttpTests(unittest.TestCase):
    def test_default_multi_page_and_legacy_mutation_bypass_rejected(self):
        with fixture(server="memory") as (_,s,base):
            code,raw,_=base.call('GET','/');page=raw.decode();self.assertEqual(code,200)
            self.assertIn('id="cards"',page);self.assertNotIn('<iframe',page)
            before=s.config()
            for route in ('/api/capture/start','/api/scan','/api/profile','/api/evm/start'):
                code,data=request(base,route,{})
                self.assertEqual(code,409);self.assertIn('Multi mode',data['error'])
            self.assertEqual(before,s.config())

    def test_http_reject_invalid_config_and_accept_authoritative_only(self):
        with fixture(server="memory") as (_,s,base):
            before=s.config();bad=deepcopy(s.project);bad['active_count']=False
            code,data=request(base,'/api/multi/config',{'generation':s.generation,'project':bad})
            self.assertEqual(code,400);self.assertEqual(s.config(),before)
            code,data=request(base,'/api/multi/resize',{'generation':s.generation,'count':1})
            self.assertEqual(code,200);self.assertEqual(data['project']['active_count'],1)
            self.assertEqual(len(data['project']['channels']),3)

    def test_http_save_open_and_csv_upload_real_content(self):
        with fixture(server="memory") as (root,s,base):
            code,data=request(base,'/api/multi/save',{'generation':s.generation,'filename':'roundtrip.json'})
            self.assertEqual(code,200);saved=data['project_path']
            code,data=request(base,'/api/multi/open',{'generation':s.generation,'path':saved})
            self.assertEqual(code,200);self.assertEqual(data['project'],s.project)
            code,data=request(base,'/api/multi/offline',{'generation':s.generation,'source_id':'source1',
                'content':(root/'SYNTHETIC_shared.csv').read_text()})
            self.assertEqual(code,200,data)
            self.assertEqual(s.status('channel2')['main_freq_hz'],-128000)

    def test_bad_upload_preserves_authoritative_config_and_old_snapshot(self):
        with fixture(server="memory") as (_,s,base):
            old=s.status('channel1');before=s.config()
            code,data=request(base,'/api/multi/offline',{'generation':s.generation,'source_id':'source1','content':'I,Q\n0,0\n'})
            self.assertEqual(code,400);self.assertEqual(before,s.config())
            self.assertEqual(old['frame_token'],s.status('channel1')['frame_token'])

    def test_http_status_plot_tokens_bind_same_channel(self):
        with fixture(server="memory") as (_,s,base):
            code,a=request(base,'/api/multi/status?channel_id=channel2')
            self.assertEqual(code,200);self.assertEqual(a['main_freq_hz'],-128000)
            code,v=request(base,f"/api/multi/view?channel_id=channel2&generation={s.generation}&frame_token={a['frame_token']}")
            self.assertEqual(code,200);self.assertEqual(a['source_frame_id'],v['source_frame_id'])
            code,err=request(base,f"/api/multi/view?channel_id=channel1&generation={s.generation}&frame_token={a['frame_token']}")
            self.assertEqual(code,400)

class MultiNearbyRegressionTests(unittest.TestCase):
    def test_same_mtime_size_changed_content_invalidates_legacy_dsp_cache(self):
        import os
        with fixture() as (root,s,_):
            st=s.legacy
            a=st.analyze();path=Path(st.csv_path);before=path.stat()
            write_synthetic(path,bins=(128,-128))
            self.assertEqual(path.stat().st_size,before.st_size)
            os.utime(path,ns=(before.st_atime_ns,before.st_mtime_ns))
            b=st.analyze()
            self.assertEqual(a.main_freq_hz,64000);self.assertEqual(b.main_freq_hz,128000)
            self.assertNotEqual(a._source_frame_id,b._source_frame_id)

    def test_live_analysis_control_change_reuses_only_unchanged_owned_source(self):
        with fixture(live=True) as (root,s,_):
            sup=s.sources['source1'].supervisor;sup._session_id=1;sup.frames_seen=1
            sup.publication_path=root/'valid_owned.csv';sup.publication_path.write_bytes((root/'SYNTHETIC_shared.csv').read_bytes())
            s.status('channel1')
            p=deepcopy(s.project);p['channels'][0]['num_spurs']=5
            s.apply(p,s.generation,preserve_sources=True)
            self.assertIs(s.sources['source1'].supervisor,sup)
            self.assertEqual(s.status('channel1')['capture_session_id'],1)
            p=deepcopy(s.project);p['sources'][0]['ila_name']='hw_ila_new'
            s.apply(p,s.generation,preserve_sources=True)
            from ila_scope.app import FrameUnavailable
            with self.assertRaises(FrameUnavailable):s.status('channel1')

    def test_scan_shutdown_cancels_owned_fake_batch_and_confirms_exit(self):
        import subprocess,sys,tempfile
        from ila_scope.scan import default_scan_runner
        with tempfile.TemporaryDirectory(prefix='ila_scan_cancel_SYNTHETIC_') as temp:
            cancel=threading.Event();entered=threading.Event();caught=[]
            script=Path(temp)/'owned_fake.py'
            marker=Path(temp)/'started'
            script.write_text('from pathlib import Path\nimport time\nPath('+repr(str(marker))+').write_text("SYNTHETIC")\ntime.sleep(30)\n')
            def run():
                try:default_scan_runner([sys.executable,str(script)],30,cancel_event=cancel)
                except Exception as exc:caught.append(exc)
            worker=threading.Thread(target=run);worker.start()
            try:
                for _ in range(200):
                    if marker.exists():break
                    time.sleep(.01)
                self.assertTrue(marker.exists());cancel.set();worker.join(5)
                self.assertFalse(worker.is_alive());self.assertEqual(len(caught),1)
                self.assertIn('cancelled',str(caught[0]))
            finally:cancel.set();worker.join(5)

class MultiGuardTests(unittest.TestCase):
    def test_template_setup_required_blocks_capture_without_launch(self):
        with fixture(live=True) as (_,s,_):
            p=deepcopy(s.project);p['sources'][0]['setup_required']=True;s.apply(p)
            with self.assertRaisesRegex(ValueError,'未配置'):s.start()
            self.assertIsNone(s.capture_thread)

    def test_old_frame_is_rejected_when_live_session_no_longer_has_publication(self):
        with fixture(live=True) as (root,s,_):
            sup=s.sources['source1'].supervisor;sup._session_id=1;sup.frames_seen=1
            sup.publication_path=root/'owned.csv';sup.publication_path.write_bytes((root/'SYNTHETIC_shared.csv').read_bytes())
            a=s.status('channel1');sup._session_id=2;sup.frames_seen=0;sup.publication_path=root/'absent.csv'
            from ila_scope.app import FrameUnavailable
            with self.assertRaises(FrameUnavailable):s.view('channel1',a['frame_token'],s.generation,{})

    def test_offline_health_never_probes_hw_server_and_measurements_bind_frame(self):
        with fixture(server='memory') as (_,s,base):
            with patch('ila_scope.health.hw_server_check',side_effect=AssertionError('No hardware in offline fixture')):
                code,data=request(base,'/api/multi/health?channel_id=channel1')
            self.assertEqual(code,200,data)
            layer=next(x for x in data['report']['layers'] if x['id']=='hw_server')
            self.assertIsNone(layer['ok'])
            a=s.status('channel1')
            code,m=request(base,'/api/multi/measurements',dict(channel_id='channel1',generation=s.generation,
                frame_token=a['frame_token'],kind='normal',frequency_hz=64000))
            self.assertEqual(code,200,m)
            self.assertEqual(m['source_frame_id'],a['source_frame_id'])
            self.assertEqual(m['frame_token'],a['frame_token'])

    def test_http_config_requires_generation_and_forbids_cross_origin_mutation(self):
        with fixture(server='memory') as (_,s,base):
            before=s.config()
            code,_=request(base,'/api/multi/config',dict(project=s.project))
            self.assertEqual(code,400)
            code,_,_=base.call('POST','/api/multi/resize',dict(generation=s.generation,count=1),{'Origin':'http://foreign.invalid'})
            self.assertEqual(code,403);self.assertEqual(s.config(),before)

class MultiContinuousFailureTests(unittest.TestCase):
    def test_continuous_start_failure_is_not_an_unbounded_launch_retry(self):
        with fixture(live=True) as (_,s,_):
            calls=[]
            for sid,st in s.sources.items():
                def fail(*a,sid=sid,**kw):calls.append(sid);return {'ok':False,'error':'SYNTHETIC failed launch'}
                st.supervisor.start_capture=fail
            s.start(0);s.capture_thread.join(3)
            self.assertFalse(s.capture_thread.is_alive())
            self.assertEqual(calls,['source1','source2'])

class MultiNewMappingTests(unittest.TestCase):
    def test_new_channel_waits_for_explicit_mapping_instead_of_mirroring(self):
        from ila_scope.multi import resize_project,legacy_project
        with fixture(count=1) as (root,s,_):
            p=resize_project(legacy_project(profile(),str(root/'SYNTHETIC_shared.csv'),offline=True),2)
            self.assertEqual(p['channels'][1]['probes']['i']['column'],'',
                             'New channel must not silently mirror channel one')
            self.assertEqual(p['channels'][1]['probes']['q']['column'],'')
            s.apply(p)
            with self.assertRaisesRegex(ValueError,'mapping'):
                s.status(p['channels'][1]['id'])
            self.assertEqual(len(s.channels),2)
            with self.assertRaisesRegex(ValueError,'mapping'):s.start()
            p['channels'][1]['probes']={'i':{'column':'b_i','bits':16},'q':{'column':'b_q','bits':16}}
            s.apply(p)
            self.assertEqual(s.status(p['channels'][1]['id'])['main_freq_hz'],-128000)

class MultiCliTests(unittest.TestCase):
    def test_cli_csv_is_live_until_offline_flag_is_explicit(self):
        import sys
        import yaml
        from unittest.mock import Mock
        from ila_scope.app import main,AppState
        with fixture() as (root,s,_):
            path=root/'SYNTHETIC_cli.yaml'
            path.write_text(yaml.safe_dump(profile()))
            for offline in (False,True):
                argv=['ila-scope','--profile',str(path),'--csv',str(root/'SYNTHETIC_shared.csv'),
                      '--workdir',str(root/('cli_offline' if offline else 'cli_live')),'--no-browser']
                if offline:argv.append('--offline-csv')
                server=Mock()
                with patch.object(sys,'argv',argv), patch('ila_scope.app.AppState',wraps=AppState) as factory, patch('ila_scope.app.bind_server',return_value=(server,19002)):
                    main()
                self.assertEqual(factory.call_args.kwargs['live_csv'],not offline)
                server.serve_forever.assert_called_once()

class MultiIdentityAliasTests(unittest.TestCase):
    def test_auto_selector_cannot_alias_an_explicit_same_ila_source(self):
        with fixture(live=True) as (_,s,_):
            p=deepcopy(s.project)
            p['sources'][1].update(ila_name='hw_ila_1',jtag_serial='',device='')
            with self.assertRaisesRegex(ValueError,'identity'):
                normalize_project(p)
