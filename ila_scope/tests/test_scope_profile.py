"""Revision 02: one real YAML Profile; SYNTHETIC data only, no hardware."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
import yaml
from ila_scope.profile import load_profile
from ila_scope.tests.multi_support import profile


def document():
    p=profile()
    common={k:p[k] for k in ('ltx','hw_url','jtag_serial','device')}
    common.update(bitstream='',jtag_freq_hz=0,setup_required=False)
    c={k:deepcopy(p[k]) for k in ('ila_name','points','ila_sample_rate_hz','probes','decimation','trigger','capture')}
    c.update(id='channel1',name='SYNTHETIC A',mode='offline',csv_path='',num_spurs=3,
             average=dict(enabled=False,window=5))
    return dict(schema_version=4,name='ONE SYNTHETIC Profile',common=common,active_count=1,
                channels=[c],evm=dict(selected_channel='channel1',settings={}))

class OneProfile(unittest.TestCase):
    def test_one_yaml_is_loadable_as_extended_profile_without_autowrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'ONE_SYNTHETIC.yaml'
            raw=yaml.safe_dump(document());path.write_text(raw)
            loaded=load_profile(path)
            self.assertEqual(loaded['schema_version'],4)
            self.assertEqual(loaded['channels'][0]['ila_sample_rate_hz'],4096000)
            self.assertEqual(path.read_text(),raw)

from contextlib import contextmanager
import json
from unittest.mock import Mock,patch
from ila_scope.scope_profile import ProfileOwner,derive_project,scope_document,bootstrap_profile
from ila_scope.multi import MultiState,SOURCE_FIELDS,CHANNEL_FIELDS
from ila_scope.app import AppState
from ila_scope.tests.multi_support import fixture,MemoryHTTP


def from_project(project):
    common={k:deepcopy(project['sources'][0][k]) for k in ('ltx','hw_url','jtag_serial','device','bitstream','jtag_freq_hz','setup_required') if k in project['sources'][0]}
    channels=[]
    for ch in project['channels']:
        src=next(s for s in project['sources'] if s['id']==ch['source_id'])
        c={k:deepcopy(src[k]) for k in ('ila_name','points','ila_sample_rate_hz','trigger','capture','mode','csv_path') if k in src}
        c.update({k:deepcopy(ch[k]) for k in CHANNEL_FIELDS+('id','name','average') if k in ch});channels.append(c)
    return dict(schema_version=4,name=project['name'],common=common,active_count=project['active_count'],channels=channels,evm=dict(selected_channel=channels[0]['id'],settings={}))

@contextmanager
def scope_fixture(count=3):
    with fixture(count=count) as (root,m,_):
        doc=from_project(m.project);m.apply(derive_project(doc));owner=ProfileOwner(m,doc);m.profile_owner=owner
        yield root,owner,MemoryHTTP(m)

class ProfileLifecycle(unittest.TestCase):
    def test_save_read_restart_one_disk_file_and_hidden_definitions(self):
        with scope_fixture() as (root,o,_):
            doc=deepcopy(o.document);doc['channels'][1]['decimation']=2
            doc['channels'][1]['measurement']=dict(kind='noise',a_mhz=-0.3,b_mhz=0.2)
            doc['evm']['selected_channel']='channel2'
            o.apply(doc,o.multi.generation)
            o.resize(o.document,1,o.multi.generation)
            path=str(root/'ONE_Profile.yaml');o.file('save-as',o.multi.generation,o.document,path)
            saved=load_profile(path)
            self.assertEqual(saved['active_count'],1);self.assertEqual(len(saved['channels']),3)
            self.assertEqual(saved['channels'][1]['decimation'],2)
            original=Path(o.multi.legacy.profile_path).read_bytes()
            base=AppState(bootstrap_profile(saved),path,'',str(root/'restart'),auto_ensure_hw=False,live_csv=False)
            m=MultiState(base,derive_project(saved));again=ProfileOwner(m,saved)
            try:
                again.resize(again.document,3,m.generation)
                self.assertEqual(again.document['channels'][1]['measurement']['kind'],'noise')
                self.assertEqual(again.path,path)
                self.assertEqual(m.status('channel2')['analysis_fs_hz'],2048000)
                self.assertEqual(Path(path).read_bytes(),original)
            finally:m.shutdown()

    def test_old_yaml_load_never_writes_and_explicit_save_uses_same_path(self):
        with scope_fixture(1) as (root,o,_):
            path=root/'OLD.yaml';path.write_text(yaml.safe_dump(profile()));before=path.read_bytes()
            o.file('open',o.multi.generation,path=str(path))
            self.assertEqual(path.read_bytes(),before);self.assertEqual(o.document['active_count'],1)
            o.file('save',o.multi.generation,o.document)
            self.assertEqual(o.path,str(path));self.assertEqual(load_profile(path)['schema_version'],4)
            self.assertTrue(list(root.glob('OLD.yaml.bak.*')))

    def test_dialog_cancellation_and_disk_failure_leave_identity_unchanged(self):
        with scope_fixture() as (_,o,_):
            before=o.config();o.multi.legacy.dialog_provider=Mock();o.multi.legacy.dialog_provider.open_path.return_value=None
            self.assertTrue(o.file('open',o.multi.generation,dialog=True)['cancelled'])
            self.assertEqual(o.config(),before)
            with patch('ila_scope.profile_io.save_profile_file',side_effect=OSError('SYNTHETIC disk failure')):
                with self.assertRaises(OSError):o.file('save-as',o.multi.generation,o.document,'unwritten.yaml')
            self.assertEqual(o.config(),before)

class GroupAndWindowBehavior(unittest.TestCase):
    def test_compatible_same_core_reuses_one_csv_full_pair_and_distinct_D(self):
        with scope_fixture() as (_,o,_):
            self.assertEqual(len(o.multi.sources),2)
            a=o.multi.status('channel1');b=o.multi.status('channel2')
            self.assertEqual(a['source_frame_id'],b['source_frame_id'])
            token=b['frame_token'];frame=o.multi.channels['channel2'].get_frame(token)
            o.channel('channel1',dict(decimation=2,num_spurs=6,average=dict(enabled=True,window=400)),o.multi.generation)
            self.assertIs(o.multi.channels['channel2'].get_frame(token),frame)
            self.assertEqual(o.multi.status('channel1')['analysis_fs_hz'],2048000)
            self.assertEqual(o.multi.status('channel2')['analysis_fs_hz'],4096000)
            self.assertEqual(o.multi.status('channel1')['averaging']['count'],1)
            self.assertEqual(o.multi.status('channel1')['averaging']['count'],1)

    def test_same_core_distinct_configs_are_independent_serial_sources(self):
        with scope_fixture() as (_,o,_):
            first=deepcopy(o.document['channels'][0])
            for key,value in [('points',2048),('trigger',dict(mode='value',probe='valid',value="eq1'b1")),('capture',dict(mode='conditional',probe='valid',value="eq1'b1")),('ila_sample_rate_hz',8000000)]:
                doc=deepcopy(o.document);doc['channels'][1][key]=value
                o.apply(doc,o.multi.generation)
                self.assertEqual(o.document['channels'][0],first)
                self.assertNotEqual(o.multi.project['channels'][0]['source_id'],o.multi.project['channels'][1]['source_id'])
                self.assertFalse(o.multi.owner_status()['busy'])

    def test_one_health_table_includes_failed_nonfirst_and_deduplicates_shared_checks(self):
        with scope_fixture() as (_,o,_):
            Path(o.document['channels'][2]['csv_path']).unlink()
            result=o.health()
            self.assertEqual(result['overall'],'fail')
            self.assertEqual(sum(r['id']=='hw_server' for r in result['layers']),1)
            self.assertTrue(any(r.get('channel_id')=='channel3' and r['ok'] is False for r in result['layers']))
            self.assertTrue(any(r.get('channel_id')=='channel1' and r['ok'] is True for r in result['layers']))

    def test_real_handler_marker_noise_and_view_bind_own_pinned_frame(self):
        with scope_fixture() as (_,o,api):
            s=o.status('channel2');gen=o.multi.generation
            def post(route,**kw):
                code,raw,_=api.call('POST','/api/scope/'+route,dict(channel_id='channel2',frame_token=s['frame_token'],generation=gen,**kw))
                self.assertEqual(code,200,raw);return json.loads(raw)
            marker=post('measurements',kind='normal',frequency_hz=-128000)
            noise=post('measurements',kind='noise',f_start_hz=100000,f_stop_hz=200000)
            self.assertEqual(marker['frame_token'],s['frame_token']);self.assertEqual(noise['frame_token'],s['frame_token'])
            self.assertGreater(noise['measurement']['enbw_hz'],0)
            self.assertFalse(any('dbm' in key.lower() for key in noise['measurement']))
            self.assertIn('not dBm',noise['scope'])
            query=f"channel_id=channel2&frame_token={s['frame_token']}&generation={gen}&time_start_us=10&time_end_us=100"
            code,raw,_=api.call('GET','/api/scope/view?'+query)
            self.assertEqual(code,200,raw);self.assertEqual(json.loads(raw)['frame_token'],s['frame_token'])

    def test_invalid_native_number_and_untrusted_outputs_are_atomic(self):
        with scope_fixture() as (_,o,_):
            before=o.config()
            for value in (float('nan'),True,'2'):
                with self.assertRaises((ValueError,TypeError)):o.channel('channel1',dict(num_spurs=value),o.multi.generation)
                self.assertEqual(o.config(),before)
            doc=deepcopy(o.document);doc['channels'][0]['output']='../escape.csv'
            with self.assertRaises(ValueError):o.apply(doc,o.multi.generation)
            self.assertEqual(o.config(),before)

class ScanAndEvmContract(unittest.TestCase):
    def test_single_common_scan_enumerates_exact_all_core_choices_without_csv(self):
        from ila_scope.tests.multi_scan_support import install_scan_fixture
        with fixture(count=1) as (root,m,_):
            ltx,scanner=install_scan_fixture(root,m)
            doc=from_project(m.project);m.apply(derive_project(doc));o=ProfileOwner(m,doc);m.profile_owner=o
            api=MemoryHTTP(m);common=deepcopy(o.document['common']);common['ltx']=str(ltx)
            before=o.config()
            code,raw,_=api.call('POST','/api/scope/scan',dict(common=common,generation=m.generation))
            result=json.loads(raw);self.assertEqual(code,200,result)
            self.assertEqual(len(scanner.calls),1)
            self.assertEqual([c['name'] for c in result['scan']['cores']],['hw_ila_9','hw_ila_10'])
            self.assertEqual(result['scan']['cores'][0]['iq_status'],'ambiguous')
            self.assertEqual(result['column_choices']['hw_ila_9'][0]['value'],'a_i[31:16]')
            self.assertEqual(result['column_choices']['hw_ila_10'][0]['bits'],8)
            self.assertEqual(o.config(),before)

    def test_selected_evm_one_worker_and_late_result_rejected(self):
        import threading,time
        from ila_scope.evm import Jobs
        with scope_fixture() as (_,o,_):
            entered=threading.Event();release=threading.Event()
            def worker(*args):entered.set();release.wait(5);return {'SYNTHETIC':'OLD'}
            jobs=Jobs();jobs.worker=worker;o.multi.jobs=jobs
            for state in o.multi.channels.values():state.evm=jobs
            s=o.multi.status('channel1');g=o.multi.generation;sel=o.multi.selection_generation
            form=dict(channel_id=['channel1'],generation=[str(g)],selection_generation=[str(sel)],frame_token=[s['frame_token']],modulation=['QPSK'],rate_mode=['symbol_rate'],rate_hz=['1024000'],alpha=['0.35'],eq_taps=['0'],remove_dc=['1'])
            sessions={sid:st.supervisor._session_id for sid,st in o.multi.sources.items()}
            try:
                job=o.multi.evm_start(form);self.assertTrue(entered.wait(2))
                o.select('channel2',g)
                with self.assertRaisesRegex(ValueError,'previous selection'):o.multi.evm_status(job['job_id'])
                self.assertEqual(sessions,{sid:st.supervisor._session_id for sid,st in o.multi.sources.items()})
                self.assertEqual(len({id(st.evm) for st in o.multi.channels.values()}),1)
            finally:release.set()

    def test_dialog_holds_same_owner_and_cancel_preserves_generation(self):
        import threading
        with scope_fixture() as (_,o,_):
            entered=threading.Event();release=threading.Event();finished=threading.Event();results=[]
            class Dialog:
                def open_path(self,*args):entered.set();release.wait(5);return None
            o.multi.legacy.dialog_provider=Dialog();before=o.config()
            t=threading.Thread(target=lambda:results.append(o.file('open',o.multi.generation,dialog=True)))
            def competing():
                with o.multi.lock:finished.set()
            t.start()
            try:
                self.assertTrue(entered.wait(2));other=threading.Thread(target=competing);other.start()
                self.assertFalse(finished.wait(.05))
            finally:release.set();t.join(5);other.join(5)
            self.assertTrue(results[0]['cancelled']);self.assertEqual(o.config(),before)

class ApplicationRestart(unittest.TestCase):
    def test_main_restarts_from_the_same_saved_extended_Profile(self):
        import sys
        from ila_scope.app import main
        with scope_fixture() as (root,o,_):
            path=str(root/'restart_ONE.yaml');o.file('save-as',o.multi.generation,o.document,path)
            owners=[]
            def remember(m,doc):
                result=ProfileOwner(m,doc);owners.append(result);return result
            argv=['ila_scope','--profile',path,'--workdir',str(root/'actual_restart'),'--no-browser']
            with patch.object(sys,'argv',argv),patch('ila_scope.app.bind_server',return_value=(Mock(),19000)),patch('ila_scope.scope_profile.ProfileOwner',side_effect=remember):
                main()
            self.assertEqual(owners[0].path,path)
            self.assertEqual(owners[0].document['active_count'],3)
            self.assertEqual(owners[0].document['channels'][2]['ila_name'],'hw_ila_2')

class PinnedSerialFrames(unittest.TestCase):
    def test_displayed_frame_remains_readonly_after_next_serial_cycle_not_new_data(self):
        with scope_fixture() as (_,o,_):
            s=o.status('channel2');token=s['frame_token'];generation=o.multi.generation
            st=o.multi.channels['channel2'];old=o.displayed_frame('channel2',token,generation)[1]
            # A real serial cycle clears live channel caches. This must not
            # destroy the explicitly displayed read-only lock snapshot.
            st.frame_cache.clear();st.last_result=st.last_key=None
            view=o.view('channel2',token,generation,{'time_start_us':['10'],'time_end_us':['100']})
            self.assertEqual(view['frame_token'],token)
            self.assertEqual(view['source_frame_id'],s['source_frame_id'])
            self.assertTrue(o.png('channel2',view['render_token'],generation).startswith(b'\x89PNG'))
            result=o.measurements('channel2',token,generation,dict(frame_token=[token],kind=['normal'],frequency_hz=['-128000']))
            self.assertEqual(result['measurement']['actual_frequency_hz'],-128000)
            self.assertEqual(o.status('channel2')['source_frame_id'],s['source_frame_id'])
            o.channel('channel2',dict(decimation=2),generation)
            with self.assertRaisesRegex(ValueError,'expired'):o.displayed_frame('channel2',token,generation)

class DefaultPageContract(unittest.TestCase):
    def test_actual_default_handler_uses_V04_vertical_sections_and_hidden_EVM_page(self):
        from html.parser import HTMLParser
        with scope_fixture(1) as (_,o,api):
            code,body,_=api.call('GET','/')
            self.assertEqual(code,200)
            class Outline(HTMLParser):
                def __init__(self):super().__init__();self.items=[]
                def handle_starttag(self,tag,attrs):
                    attrs=dict(attrs)
                    if attrs.get('id') in ('spectrumConfig','waveformPanel','healthPanel','profilePanel','evmPage','scopeTab','evmTab'):
                        self.items.append((tag,attrs))
            page=Outline();page.feed(body.decode())
            names=[a['id'] for _,a in page.items]
            self.assertEqual(names,['scopeTab','evmTab','spectrumConfig','waveformPanel','healthPanel','profilePanel','evmPage'])
            evm=next(a for _,a in page.items if a['id']=='evmPage')
            self.assertIn('hidden',evm)
            self.assertNotIn('multi_project.json',body.decode())

class EffectiveAcquisitionGrouping(unittest.TestCase):
    def test_inactive_fields_do_not_split_compatible_acquisition_but_still_validate(self):
        with scope_fixture() as (_,o,_):
            doc=deepcopy(o.document)
            first,second=doc['channels'][:2]
            second['trigger']=dict(mode='immediate',probe='unused_trigger',value="eq1'b0",force_now=False)
            second['capture']=dict(mode='continuous',probe='unused_storage',value="eq1'bR",condition='AND')
            second['ila_sample_rate_hz']=float(first['ila_sample_rate_hz'])
            error=None
            try:project=derive_project(doc)
            except ValueError as exc:error=str(exc)
            self.assertIsNone(error,'Inactive settings must not create a false hardware conflict: '+str(error))
            self.assertEqual(len(project['sources']),2)
            self.assertEqual(project['channels'][0]['source_id'],project['channels'][1]['source_id'])
            o.apply(doc,o.multi.generation)
            self.assertEqual(o.status('channel1')['source_frame_id'],o.status('channel2')['source_frame_id'])
            # When returning to live mode, retained offline paths are not outputs
            # and must not split one compatible physical acquisition.
            live=deepcopy(doc)
            live['channels'][0]['mode']=live['channels'][1]['mode']='live'
            live['channels'][1]['csv_path']='different_retained_offline.csv'
            compiled=derive_project(live)
            self.assertEqual(compiled['channels'][0]['source_id'],compiled['channels'][1]['source_id'])
            # Canonical grouping must not hide invalid dormant input fields.
            invalid=deepcopy(doc);invalid['channels'][1]['capture']['condition']='XOR'
            with self.assertRaises(ValueError):derive_project(invalid)
