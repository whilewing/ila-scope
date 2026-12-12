"""Focused offline repair contract: real generated Tcl and application HTTP.

Vendor commands, capture process and health TCP probe are injected. No hardware.
"""
from copy import deepcopy
import os
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

import yaml

from ila_scope.tests.test_capture_stability import TclFixture
from ila_scope.tests.test_usability_api import fixture_server, request


CAPABILITIES = r'''
set ::cmode ALWAYS
set ::allowed {ALWAYS BASIC}
set ::readonly 0
set ::mismatch 0
set ::write_failure 0
set ::depth 3
set ::depth_readonly 0
set ::props(fake_probe,CAPTURE_COMPARE_VALUE) eq1'bR
set ::props(other_probe,CAPTURE_COMPARE_VALUE) eq1'b1
set ::props(fake_ila,CONTROL.CAPTURE_CONDITION) OR
set ::probe_result {fake_probe other_probe}
rename get_property fixture_get_property
proc get_property {p o} {
    if {$p eq "CONTROL.CAPTURE_MODE"} {return $::cmode}
    if {$p eq "CONTROL.DATA_DEPTH"} {return $::depth}
    if {$p eq "NAME"} {return $o}
    if {[info exists ::props($o,$p)]} {return $::props($o,$p)}
    return [fixture_get_property $p $o]
}
proc list_property {o} {
    if {$o eq "fake_ila"} {return {CONTROL.CAPTURE_MODE CONTROL.CAPTURE_CONDITION CONTROL.DATA_DEPTH}}
    if {$::readonly} {return {NAME}}
    return {NAME CAPTURE_COMPARE_VALUE}
}
proc list_property_value {p o} {return $::allowed}
rename set_property fixture_set_property
proc set_property {p v o} {
    fixture_set_property $p $v $o
    if {$::write_failure && $p eq "CAPTURE_COMPARE_VALUE"} {error INJECTED_STORAGE_TRANSPORT_FAILURE}
    if {$p eq "CONTROL.CAPTURE_MODE"} {
        if {$::readonly} {error {ERROR: [Labtoolstcl 44-156] hw_ila property 'CONTROL.CAPTURE_MODE' is read-only.}}
        if {!$::mismatch} {set ::cmode $v}
    } elseif {$p eq "CONTROL.DATA_DEPTH"} {
        if {$::depth_readonly} {error {ERROR: [Labtoolstcl 44-156] hw_ila property 'CONTROL.DATA_DEPTH' is read-only.}}
        set ::depth $v
    } else {set ::props($o,$p) $v}
}
'''


class CaptureCapabilities(unittest.TestCase):
    def setUp(self):
        self.tcl = TclFixture()
        self.assertEqual(self.tcl.eval(CAPABILITIES)[0], 0)

    def tearDown(self):
        self.tcl.close()
        shutil.rmtree(self.tcl.work)

    def test_readonly_always_continuous_is_verified_without_writing_mode(self):
        self.tcl.eval('set ::readonly 1; set ::allowed {ALWAYS}')
        rc, text = self.tcl.run(points=3)
        self.assertEqual(text, '__FAKE_EXIT__0', (rc, text, self.tcl.stdout))
        self.assertEqual(self.tcl.value('attempts'), '1')
        self.assertNotIn('CONTROL.CAPTURE_MODE', self.tcl.value('property_calls'))

    def test_readonly_conditional_rejected_before_arm(self):
        self.tcl.eval('set ::readonly 1; set ::allowed {ALWAYS}')
        rc, text = self.tcl.run(capture={'mode':'conditional','probe':'fake_probe','value':"eq1'bR"})
        self.assertNotEqual(rc, 0)
        self.assertEqual(self.tcl.value('attempts'), '0')
        self.assertIn('CAPTURE_SETUP', '\n'.join(self.tcl.stdout))
        self.assertFalse(self.tcl.csv.exists())

    def test_data_depth_is_written_and_read_back_before_arm(self):
        self.tcl.eval('set ::depth 65536')
        rc, text = self.tcl.run(points=3)
        self.assertEqual(text, '__FAKE_EXIT__0', (rc, text, self.tcl.stdout))
        self.assertEqual(self.tcl.value('depth'), '3')
        self.assertIn('CONTROL.DATA_DEPTH', self.tcl.value('property_calls'))

    def test_data_depth_readonly_mismatch_rejected_before_arm(self):
        self.tcl.eval('set ::depth 65536; set ::depth_readonly 1')
        rc, text = self.tcl.run(points=3)
        self.assertNotEqual(rc, 0)
        self.assertEqual(self.tcl.value('attempts'), '0')
        self.assertIn('CAPTURE_DEPTH_WRITE', '\n'.join(self.tcl.stdout))

    def test_missing_data_depth_rejected_before_arm(self):
        self.tcl.eval('proc list_property {o} {if {$o eq "fake_ila"} {return {CONTROL.CAPTURE_MODE CONTROL.CAPTURE_CONDITION}}; return {NAME CAPTURE_COMPARE_VALUE}}')
        rc, text = self.tcl.run(points=3)
        self.assertNotEqual(rc, 0)
        self.assertEqual(self.tcl.value('attempts'), '0')
        self.assertIn('CONTROL.DATA_DEPTH', '\n'.join(self.tcl.stdout))

    def test_writable_continuous_clears_every_stale_qualifier(self):
        rc, text = self.tcl.run(points=3)
        self.assertEqual(text, '__FAKE_EXIT__0', (rc, text, self.tcl.stdout))
        for p in ('fake_probe','other_probe'):
            self.assertEqual(self.tcl.value(f"props({p},CAPTURE_COMPARE_VALUE)"), "eq1'bX")
        self.assertEqual(self.tcl.value('cmode'), 'ALWAYS')

    def test_conditional_sets_only_requested_qualifier_and_verifies_basic(self):
        rc, text = self.tcl.run(points=3, capture={'mode':'conditional','probe':'fake_probe','value':"eq1'bR",'condition':'AND'})
        self.assertEqual(text, '__FAKE_EXIT__0', (rc, text, self.tcl.stdout))
        self.assertEqual(self.tcl.value('cmode'), 'BASIC')
        self.assertEqual(self.tcl.value('props(fake_ila,CONTROL.CAPTURE_CONDITION)'), 'AND')
        self.assertEqual(self.tcl.value('props(fake_probe,CAPTURE_COMPARE_VALUE)'), "eq1'bR")
        self.assertEqual(self.tcl.value('props(other_probe,CAPTURE_COMPARE_VALUE)'), "eq1'bX")
        self.assertNotIn('TRIGGER_COMPARE_VALUE', self.tcl.value('property_calls'))

    def test_effective_readback_mismatch_prevents_arm(self):
        self.tcl.eval('set ::mismatch 1')
        rc, text = self.tcl.run(capture={'mode':'conditional','probe':'fake_probe','value':"eq1'bR"})
        self.assertEqual(self.tcl.value('attempts'), '0', (rc, text, self.tcl.stdout))
        self.assertIn('READBACK', '\n'.join(self.tcl.stdout))

    def test_storage_transport_failure_is_not_suppressed(self):
        self.tcl.eval('set ::write_failure 1')
        rc, text = self.tcl.run()
        self.assertEqual(self.tcl.value('attempts'), '0', (rc, text, self.tcl.stdout))
        self.assertIn('INJECTED_STORAGE_TRANSPORT_FAILURE', '\n'.join(self.tcl.stdout))

    def test_readonly_basic_without_qualifiers_is_not_assumed_unconditional(self):
        self.tcl.eval('set ::readonly 1; set ::allowed {BASIC}; set ::cmode BASIC')
        rc,text=self.tcl.run()
        self.assertEqual(self.tcl.value('attempts'),'0',(rc,text))
        self.assertIn('cannot prove continuous storage','\n'.join(self.tcl.stdout))

    def test_continuous_after_conditional_clears_all_and_verifies_basic(self):
        rc,text=self.tcl.run(capture={'mode':'conditional','probe':'fake_probe','value':"eq1'bR"})
        self.assertEqual(text,'__FAKE_EXIT__0',(rc,text,self.tcl.stdout))
        rc,text=self.tcl.run()
        self.assertEqual(text,'__FAKE_EXIT__0',(rc,text,self.tcl.stdout))
        self.assertEqual(self.tcl.value('cmode'),'BASIC')
        for p in ('fake_probe','other_probe'):
            self.assertEqual(self.tcl.value(f'props({p},CAPTURE_COMPARE_VALUE)'),"eq1'bX")

    def test_capability_read_failure_is_not_reinterpreted_as_supported(self):
        self.tcl.eval('proc list_property {o} {error INJECTED_CAPABILITY_TRANSPORT_FAILURE}')
        rc,text=self.tcl.run()
        self.assertEqual(self.tcl.value('attempts'),'0',(rc,text))
        self.assertIn('INJECTED_CAPABILITY_TRANSPORT_FAILURE','\n'.join(self.tcl.stdout))


class ProjectSwitchHTTP(unittest.TestCase):
    def test_health_invalidates_cached_success_when_current_capture_fails_after_a_frame(self):
        with fixture_server() as (state, base, root):
            state.supervisor.start_tailer = lambda: None
            self.assertEqual(request(base, '/api/capture/start', {})[0], 200)
            sup = state.supervisor
            sup.publication_path.write_bytes(Path(state.csv_path).read_bytes())
            published = 'ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=1'
            sup.feed_log_line(published)
            with sup.log_path.open('a') as f:
                f.write('=== ila_capture_loop (generic, read-only) ===\n' + published + '\n')
            offline_hw = {'id':'hw_server','name':'fixture','ok':None,'message':'not probed','fix':''}
            with patch('ila_scope.app.hw_server_check', return_value=offline_hw) as hw:
                _, healthy = request(base, '/api/health')
                self.assertTrue(next(l for l in healthy['layers'] if l['id']=='capture_log')['ok'])
                error = '[ERROR] CAPTURE idx=2 FAIL: stage=upload current transport failed'
                sup.feed_log_line(error)
                with sup.log_path.open('a') as f:
                    f.write(error + '\n')
                _, failed = request(base, '/api/health')
                layer = next(l for l in failed['layers'] if l['id']=='capture_log')
                self.assertFalse(layer['ok'], failed)
                self.assertIn('current transport failed', layer['message'])
                self.assertEqual(failed['overall'], 'fail')
                self.assertEqual(sup.frames_seen, 1)
                self.assertEqual(hw.call_count, 2, 'a current error must invalidate the health cache')

    def test_health_recovers_only_after_a_new_successful_publication(self):
        with fixture_server() as (state, base, root):
            sup = state.supervisor
            sup.start_tailer = lambda: None
            self.assertEqual(request(base, '/api/capture/start', {})[0], 200)
            sup.publication_path.write_bytes(Path(state.csv_path).read_bytes())
            error = '[ERROR] CAPTURE idx=1 FAIL: stage=upload transient transfer error'
            sup.feed_log_line(error)
            published = 'ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=2'
            sup.feed_log_line(published)
            with sup.log_path.open('a') as f:
                f.write(error + '\n' + published + '\n')
            with patch('ila_scope.app.hw_server_check', return_value={
                    'id':'hw_server','name':'fixture','ok':None,'message':'not probed','fix':''}):
                _, report = request(base, '/api/health')
            self.assertTrue(next(l for l in report['layers'] if l['id']=='capture_log')['ok'], report)
            self.assertIn(error, sup.log_path.read_text(), 'the historical error must remain in the log')

    def test_current_session_frame_clears_wait_and_health_uses_same_source(self):
        with fixture_server() as (state,base,root):
            self.assertEqual(request(base,'/api/profile',{'ltx':'B.ltx'})[0],200)
            state.supervisor.start_tailer=lambda:None
            self.assertEqual(request(base,'/api/capture/start',{'n':'1'})[0],200)
            self.assertEqual(request(base,'/api/status')[0],409)
            original=Path(state.csv_path).read_bytes()
            state.supervisor.publication_path.write_bytes(original)
            state.supervisor.feed_log_line('ILA_SCOPE EVENT=FRAME_PUBLISHED frames=1 attempt=1')
            self.assertEqual(request(base,'/api/status')[0],200)
            Path(state.csv_path).write_text('unrelated shared writer\n')
            with patch('ila_scope.app.hw_server_check',return_value={'id':'hw_server','name':'fixture','ok':False,'message':'offline fake hardware','fix':''}):
                code,health=request(base,'/api/health')
            self.assertEqual(code,200)
            columns=next(l for l in health['layers'] if l['id']=='columns')
            self.assertTrue(columns['ok'],health)

    def test_project_switch_retains_disk_but_refuses_it_even_with_same_columns(self):
        for same_columns in (False, True):
            with self.subTest(same_columns=same_columns), fixture_server() as (state, base, root):
                code, old = request(base, '/api/status')
                self.assertEqual(code, 200)
                original = Path(state.csv_path).read_bytes()
                new = deepcopy(state.profile); new['ltx'] = 'project_B.ltx'
                if not same_columns:
                    new['probes']['i']['column'] = 'new_i[21:0]'
                    new['probes']['q']['column'] = 'new_q[21:0]'
                    new['probes']['i']['bits'] = new['probes']['q']['bits'] = 22
                path = root/'B.yaml'; path.write_text(yaml.safe_dump(new))
                self.assertEqual(request(base, '/api/profile/open', {'path':str(path)})[0], 200)
                before = state.supervisor.status()
                for touched in (False, True):
                    if touched: os.utime(state.csv_path, None)
                    code, d = request(base, '/api/status')
                    self.assertEqual(code, 409, d)
                    self.assertEqual(d['frame_state'], 'waiting_new_project_frame')
                    self.assertNotIn('frame_token', d)
                with patch('ila_scope.app.hw_server_check', side_effect=AssertionError('waiting health must not probe hardware')):
                    code, health = request(base, '/api/health')
                self.assertEqual(code, 200)
                self.assertEqual(health['frame_state'], 'waiting_new_project_frame')
                self.assertNotIn('missing column', str(health).lower())
                self.assertEqual(state.supervisor.status(), before)
                self.assertEqual(Path(state.csv_path).read_bytes(), original)
                self.assertEqual(request(base, '/api/view?frame_token='+old['frame_token'])[0], 400)

    def test_same_identity_save_reload_and_display_change_keep_explicit_offline_data(self):
        with fixture_server() as (state, base, root):
            self.assertEqual(request(base, '/api/status')[0], 200)
            self.assertEqual(request(base, '/api/profile', {'name':'new display name','y_scale':'auto'})[0], 200)
            self.assertEqual(request(base, '/api/profile/open', {'path':state.profile_path})[0], 200)
            self.assertEqual(request(base, '/api/status')[0], 200)

    def test_capture_failure_wins_over_stale_csv_column_failure(self):
        with fixture_server() as (state, base, root):
            self.assertEqual(request(base, '/api/profile', {'ltx':'B.ltx','i_col':'new_i[15:0]'})[0], 200)
            state.supervisor.start_tailer = lambda: None
            self.assertEqual(request(base, '/api/capture/start', {})[0], 200)
            raw = "ERROR: [Labtoolstcl 44-156] CONTROL.CAPTURE_MODE is read-only"
            state.supervisor.feed_log_line(raw)
            code, d = request(base, '/api/status')
            self.assertEqual(code, 409, d)
            self.assertEqual(d['frame_state'], 'capture_failed')
            self.assertIn(raw, d['error'])

# AppState can be exercised even where the sandbox forbids socket creation.
from contextlib import contextmanager
import csv
import math
import tempfile
from ila_scope.app import AppState
from ila_scope.tests.test_usability_api import fixture_profile
from ila_scope.tests.test_capture_stability import FakeProc


@contextmanager
def state_fixture(**kwargs):
    with tempfile.TemporaryDirectory(prefix='ila_switch_state_') as td:
        root=Path(td);csv_path=root/'live.csv';p=fixture_profile()
        p.update(points=256,decimation=1)
        with csv_path.open('w',newline='') as f:
            w=csv.writer(f);w.writerow(['Sample in Buffer','Sample in Window','TRIGGER','fixture_i[15:0]','fixture_q[15:0]'])
            for k in range(256):
                a=2*math.pi*k/32
                w.writerow([k,k,int(k==16),f'{int(10000*math.cos(a))&65535:04x}',f'{int(10000*math.sin(a))&65535:04x}'])
        state=AppState(p,str(root/'A.yaml'),str(csv_path),str(root/'work'),launcher=lambda *a:FakeProc(),
                       vivado_bat=r'C:\OFFLINE_FIXTURE\bin\vivado.bat',auto_ensure_hw=False,**kwargs)
        state.supervisor.start_tailer=lambda:None
        try: yield state,root
        finally: state.supervisor.stop_capture()


class ProjectSwitchState(unittest.TestCase):
    def test_identical_columns_cannot_revalidate_old_csv_by_touch_or_unrelated_writer(self):
        with state_fixture() as (state,root):
            state.analyze();original=Path(state.csv_path).read_bytes()
            new=deepcopy(state.profile);new['ltx']='B.ltx'
            state.adopt_profile(new,root/'B.yaml')
            for action in ('retained','touch','rewrite'):
                if action=='touch':os.utime(state.csv_path,None)
                if action=='rewrite':Path(state.csv_path).write_bytes(original)
                with self.assertRaisesRegex(RuntimeError,'等待|waiting'):
                    state.analyze()
            self.assertEqual(Path(state.csv_path).read_bytes(),original)
            self.assertFalse(state.frame_cache)

    def test_identity_boundaries_and_same_identity_save(self):
        for field,value in [('ltx','B.ltx'),('bitstream','B.bit'),('jtag_serial','B'),('device','xc7z045_1'),('ila_name','hw_ila_3'),('points',512),('capture',{'mode':'conditional','probe':'valid','value':"eq1'bR"})]:
            with self.subTest(field=field),state_fixture() as (state,root):
                state.analyze();new=deepcopy(state.profile);new[field]=value
                state.adopt_profile(new,root/'B.yaml')
                with self.assertRaisesRegex(RuntimeError,'等待|waiting'):state.analyze()
        with state_fixture() as (state,root):
            state.analyze();new=deepcopy(state.profile);new.update(name='display only',display={'y_scale':'auto'})
            state.adopt_profile(new,root/'renamed.yaml');state.save_profile()
            self.assertEqual(state.analyze().sample_count,256)

class PublicationProvenance(unittest.TestCase):
    def test_session_publication_not_mtime_or_shared_writer_resumes_analysis(self):
        with state_fixture() as (state,root):
            old=state.analyze();old_csv=Path(state.csv_path).read_text()
            new=deepcopy(state.profile);new['ltx']='B.ltx';state.adopt_profile(new,root/'B.yaml')
            sup=state.supervisor
            self.assertTrue(sup.start_capture(state.csv_path,max_frames=1)['ok'])
            # Even a new private file is ineligible until its publication event.
            sup.publication_path.write_text(old_csv)
            with self.assertRaisesRegex(RuntimeError,'等待'):state.analyze()
            sup.publication_path.unlink()
            tcl=TclFixture()
            try:
                self.assertEqual(tcl.eval('set csv_contents {'+old_csv+'}')[0],0)
                rc,text=tcl.eval(sup.tcl_path.read_text())
                self.assertEqual(text,'__FAKE_EXIT__0',(rc,text,tcl.stdout))
                self.assertTrue(sup.publication_path.is_file())
                for line in tcl.stdout:sup.feed_log_line(line)
                fresh=state.analyze()
                self.assertNotEqual(fresh._frame_token,old._frame_token)
                self.assertEqual(fresh.sample_count,256)
                self.assertEqual(Path(fresh.csv_path),sup.publication_path)
                # A completely unrelated writer cannot replace the eligible source.
                Path(state.csv_path).write_text('unrelated shared CSV,not current data\n')
                self.assertIs(state.analyze(),fresh)
                sup.proc.rc=0
                self.assertEqual(sup.status()['state'],'IDLE')
                state.save_profile()
                self.assertEqual(state.analyze().sample_count,256)
            finally:
                tcl.close();shutil.rmtree(tcl.work)

    def test_restart_rejects_unknown_shared_live_but_explicit_offline_works(self):
        with state_fixture(live_csv=True) as (state,root):
            with self.assertRaisesRegex(RuntimeError,'等待'):state.analyze()
        with state_fixture(live_csv=False) as (state,root):
            self.assertEqual(state.analyze().sample_count,256)

    def test_current_capture_error_is_actionable_and_old_session_is_revoked(self):
        with state_fixture() as (state,root):
            new=deepcopy(state.profile);new['ltx']='B.ltx';state.adopt_profile(new,root/'B.yaml')
            sup=state.supervisor;sup.start_capture(state.csv_path)
            raw='ERROR: [Labtoolstcl 44-156] CONTROL.CAPTURE_MODE is read-only'
            sup.feed_log_line(raw)
            with self.assertRaisesRegex(RuntimeError,'44-156') as caught:state.analyze()
            self.assertEqual(caught.exception.frame_state,'capture_failed')
            self.assertIn(raw,state.unavailable_health(caught.exception)['frame_error'])
            sup.stop_capture()
            again=deepcopy(new);again['ltx']='A.ltx';state.adopt_profile(again,root/'A.yaml')
            with self.assertRaisesRegex(RuntimeError,'等待') as caught:state.analyze()
            self.assertEqual(caught.exception.frame_state,'waiting_new_project_frame')

class HarmlessProfileRoundTrip(unittest.TestCase):
    def test_ui_form_defaults_and_numeric_spelling_do_not_invalidate_source(self):
        from ila_scope.app import apply_profile_form
        with state_fixture() as (state,root):
            state.analyze()
            new,errors=apply_profile_form(state.profile,{
                'ila_sample_rate_hz':[str(float(state.profile['ila_sample_rate_hz']))],
                'trigger_mode':['immediate'],'trigger_probe':[''],'trigger_value':["eq1'bR"],
                'capture_mode':['continuous'],'capture_probe':[''],'capture_value':["eq1'bR"],
                'name':['renamed display'],'y_scale':['auto']})
            self.assertEqual(errors,[])
            state.adopt_profile(new,root/'roundtrip.yaml')
            self.assertEqual(state.analyze().sample_count,256)
            self.assertEqual(state.source_generation,0)


class IntegrationFixtures(unittest.TestCase):
    def test_average_changed_source_waits_for_publication_and_same_identity_adopt_works(self):
        import numpy as np
        from ila_scope.averaging import AverageRequest
        from ila_scope.app import FrameUnavailable
        from ila_scope.tests.project_switch_browser import publish_session
        from ila_scope.tests import live_avg_support as S
        with state_fixture() as (state, root):
            average = AverageRequest(True, 5)
            for seed in (1, 2):
                S.write_frame_csv(state.csv_path, S.tone_frame(256, [(20, 8000)], noise_std=30, seed=seed))
                current = state.analyze(average=average)
            self.assertEqual(current._averaging['count'], 2)
            state.profile['ila_sample_rate_hz'] = 4e6
            self.assertEqual(state.analyze(average=average)._averaging['count'], 1)
            state.profile['probes']['i']['bits'] = state.profile['probes']['q']['bits'] = 17
            self.assertEqual(state.analyze(average=average)._averaging['count'], 1)
            retained = Path(state.csv_path).read_bytes()
            state.adopt_profile(state.profile, state.profile_path)
            with self.assertRaises(FrameUnavailable) as caught:
                state.analyze(average=average)
            self.assertEqual(caught.exception.frame_state, 'waiting_new_project_frame')
            self.assertEqual(Path(state.csv_path).read_bytes(), retained)
            self.assertFalse(state.averager.frames)
            sup = state.supervisor
            for count, seed in enumerate((3, 4), 1):
                # The shared writer emits 16-bit HEX. Positive codes preserve
                # the same numeric values when this Profile selects 17 bits.
                samples = S.tone_frame(256, [(20, 8000)], noise_std=30, seed=seed) + 9000 * (1 + 1j)
                S.write_frame_csv(state.csv_path, samples)
                self.assertTrue(sup.start_capture(state.csv_path, max_frames=1)['ok'])
                publish_session(state)
                current = state.analyze(average=average)
                self.assertEqual(current._averaging['count'], count)
            generation = state.source_generation
            state.adopt_profile(state.profile, state.profile_path)
            current = state.analyze(average=average)
            self.assertEqual(state.source_generation, generation)
            self.assertEqual(current._averaging['count'], 1)
            self.assertEqual(current.fs_hz, 4e6)
            np.testing.assert_allclose(current.spectrum_dbfs,
                                       S.dbfs_from_power(S.power_spectrum(samples), 256, bits=17),
                                       atol=1e-9, rtol=0)

    def test_native_offline_reopen_retains_raw_div_d_without_weakening_live_restart(self):
        from ila_scope.app import FrameUnavailable
        from ila_scope.profile import load_profile
        from ila_scope.tests import live_avg_support as S
        with state_fixture() as (state, root):
            state.analyze()
            S.write_frame_csv(state.csv_path, S.tone_frame(512, [(20, 8000)]))
            retained = Path(state.csv_path).read_bytes()
            new = deepcopy(state.profile)
            new.update(ila_name='hw_ila_2', ila_sample_rate_hz=384e6, decimation=2, points=512)
            state.adopt_profile(new, state.profile_path)
            state.save_profile()
            with self.assertRaises(FrameUnavailable):
                state.analyze()
            self.assertEqual(Path(state.csv_path).read_bytes(), retained)
            profile = load_profile(state.profile_path)
            for live in (True, False):
                reopened = AppState(profile, state.profile_path, state.csv_path,
                                    str(root / ('live' if live else 'offline')),
                                    launcher=lambda *args: FakeProc(), auto_ensure_hw=False,
                                    live_csv=live)
                if live:
                    with self.assertRaises(FrameUnavailable):
                        reopened.analyze()
                else:
                    frame = reopened.analyze()
                    self.assertEqual(reopened.profile['ila_name'], 'hw_ila_2')
                    self.assertEqual(frame.sample_count, 256)
                    self.assertEqual(frame.fs_hz, 192000000)
                    self.assertEqual(frame._ila_sample_rate_hz, 384000000)
                self.assertIsNone(reopened.supervisor.proc)

    def test_browser_publication_helper_completes_the_owned_protocol(self):
        from ila_scope.tests.project_switch_browser import publish_session
        from ila_scope.tests import live_avg_support as S
        with state_fixture() as (state, root):
            S.write_frame_csv(state.csv_path, S.tone_frame(256, [(20, 8000)]))
            sup = state.supervisor
            self.assertTrue(sup.start_capture(state.csv_path, max_frames=1)['ok'])
            publish_session(state)
            self.assertEqual(sup.status()['state'], 'IDLE')
            self.assertEqual(sup.status()['stop_reason'], 'n_frames_done')
            self.assertEqual(sup.frames_seen, 1)
            self.assertEqual(sup.proc.poll(), 0)
            self.assertEqual(sup.proc.kill_calls, 0)
            self.assertTrue(sup.publication_path.is_file())
            self.assertEqual(state.analyze().sample_count, 256)


if __name__ == "__main__":
    unittest.main(verbosity=2)
