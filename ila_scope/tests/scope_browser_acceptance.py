"""Revision 02 real TCP / Chromium, deterministic SYNTHETIC fixtures only.

  env -u PYTHONPATH PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3.12 \
    -m ila_scope.tests.scope_browser_acceptance --output ../scope_browser
No fake fetch, no Vivado/JTAG, no download. Owned threads/browser close in finally.
"""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import threading
import traceback
from http.server import ThreadingHTTPServer
from ila_scope.app import make_handler
from ila_scope.multi_http import make_multi_handler
from ila_scope.scope_profile import ProfileOwner,derive_project,normalize_scope
from ila_scope.tests.multi_support import fixture,write_synthetic
from ila_scope.tests.test_scope_profile import from_project
from ila_scope.tests.multi_scan_support import install_scan_fixture

@contextmanager
def serve(m):
    httpd=ThreadingHTTPServer(('127.0.0.1',0),make_multi_handler(make_handler(m.legacy),m))
    t=threading.Thread(target=httpd.serve_forever,daemon=True);t.start()
    try:yield 'http://127.0.0.1:'+str(httpd.server_port)
    finally:httpd.shutdown();httpd.server_close();t.join(5);assert not t.is_alive()


def main():
    from playwright.sync_api import sync_playwright,expect
    ap=argparse.ArgumentParser();ap.add_argument('--output',required=True);output=Path(ap.parse_args().output);output.mkdir(parents=True,exist_ok=True)
    report=dict(fixture='SYNTHETIC CSV/LTX + reviewed FixtureScan; NO HARDWARE',cases=[],page_errors=[],status='RUNNING')
    stage='fixture TCP startup';release=threading.Event()
    def record(name):report['cases'].append(dict(case=name,status='PASS'));print('BROWSER_PASS',name,flush=True)
    try:
        with fixture(count=2) as (root,m,_):
            doc=from_project(m.project);m.apply(derive_project(doc));m.profile_owner=ProfileOwner(m,doc)
            with serve(m) as base:
                with sync_playwright() as pw:
                    stage='Chromium startup';browser=pw.chromium.launch(headless=True)
                    try:
                        page=browser.new_page(viewport=dict(width=1600,height=1100));page.on('pageerror',lambda e:report['page_errors'].append(str(e)))
                        stage='revision 02 browser assertions';page.goto(base)
                        def idle(n):page.wait_for_function("n=>cfg&&!busy&&!polling&&cards.size===n&&[...cards.values()].every(c=>c.status&&c.view)",arg=n,timeout=60000)
                        def resize(n):page.locator('#channelCount').fill(str(n));page.locator('#resizeBtn').click();idle(n)
                        idle(2)
                        assert page.evaluate("[...cards.values()].every(c=>!c.status.averaging.enabled&&averagingCoherent(c.view.metadata.averaging,c.status.averaging))")
                        spectra=page.evaluate("[...cards.values()].map(c=>({f:c.status.main_freq_hz,source:c.status.source_frame_id}))")
                        assert [s['f'] for s in spectra]==[64000,-128000]
                        assert spectra[0]['source']==spectra[1]['source']
                        assert page.locator('.channel-card').nth(0).locator('[data-el=mt]').inner_text()!=page.locator('.channel-card').nth(1).locator('[data-el=mt]').inner_text()
                        page.locator('#autoRefresh').uncheck();page.wait_for_function('!polling')
                        requests=[];page.on('request',lambda r:requests.append(r.url) if '/api/scope/status?' in r.url else None)
                        page.locator('#refreshMs').fill('250');page.locator('#refreshMs').dispatch_event('change')
                        page.wait_for_timeout(550);assert not requests
                        page.locator('#autoRefresh').check();page.wait_for_function('polling',timeout=10000)
                        page.locator('#autoRefresh').uncheck();page.wait_for_function('!polling',timeout=60000);assert requests
                        sessions={sid:st.supervisor._session_id for sid,st in m.sources.items()}
                        page.locator('#stopBtn').click();page.wait_for_function('!busy&&frozen')
                        page.locator('#resumeAutoBtn').click();page.wait_for_function('!frozen&&!polling')
                        assert sessions=={sid:st.supervisor._session_id for sid,st in m.sources.items()}
                        page.locator('#autoRefresh').uncheck()
                        record('independent_real_tones_spurs_shared_raw_frame_and_global_refresh_controls')
                        order=page.locator('#scopePage').evaluate("n=>[...n.children].map(n=>n.id)")
                        assert order==['spectrumConfig','waveformPanel','healthPanel','profilePanel'],order
                        expect(page.locator('#evmPage')).to_be_hidden()
                        assert page.evaluate("getComputedStyle(document.body).backgroundColor")=='rgb(250, 247, 241)'
                        assert page.locator('#healthPanel').count()==1 and page.locator('#profilePanel').count()==1
                        assert page.locator('#commonConfig [data-key=ila_sample_rate_hz]').count()==0
                        assert page.locator('#analysisConfigs [data-a=decimation]').count()==2
                        record('V04_light_layout_vertical_order_single_health_Profile_and_separate_EVM')
                        for width in (1600,1440):
                            page.set_viewport_size(dict(width=width,height=1100))
                            geometry=page.locator('.channel-card').evaluate_all("ns=>ns.map(n=>{const p=n.querySelector('[data-el=plot]').getBoundingClientRect(),t=n.querySelector('.main-area table').getBoundingClientRect();return {right:p.right,left:t.left,py:p.top,ty:t.top}})")
                            assert all(g['left']>=g['right']-1 and abs(g['py']-g['ty'])<2 for g in geometry),geometry
                        page.set_viewport_size(dict(width=520,height=1000));assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                        assert page.locator('.channel-card').first.evaluate("n=>n.querySelector('.main-area table').getBoundingClientRect().top>=n.querySelector('[data-el=plot]').getBoundingClientRect().bottom")
                        page.set_viewport_size(dict(width=1600,height=1100));record('real_geometry_max_two_cards_plot_left_table_right_narrow_one_column')
                        page.locator('#profilePanel').evaluate('(n)=>n.open=true')
                        resize(1)
                        assert page.locator('.channel-card').first.bounding_box()['width']>1400
                        resize(3)
                        third=page.locator('.channel-config').nth(2);third.locator('[data-key=name]').fill('SYNTHETIC preserved third')
                        resize(1);resize(3)
                        expect(page.locator('.channel-config').nth(2).locator('[data-key=name]')).to_have_value('SYNTHETIC preserved third')
                        geometry=page.locator('.channel-card').evaluate_all('(ns)=>ns.map(n=>({x:n.getBoundingClientRect().x,y:n.getBoundingClientRect().y}))')
                        assert abs(geometry[0]['y']-geometry[1]['y'])<1 and geometry[2]['y']>geometry[0]['y']
                        signals=page.evaluate('[...cards.values()].map(c=>c.status)')
                        assert signals[2]['main_freq_hz']==256000 and signals[2]['source_frame_id']!=signals[0]['source_frame_id']
                        record('dynamic_1_3_1_3_preserves_hidden_Profile_definitions')
                        card=page.locator('.channel-card').nth(1);control=lambda name:card.locator('[data-el="'+name+'"]')
                        before=page.locator('.channel-card').first.get_attribute('data-frame-token')
                        control('zoomInBtn').click()
                        page.wait_for_function("cards.get('channel2').locked&&cards.get('channel2').opts.time_start_us!==undefined")
                        pinned=card.get_attribute('data-frame-token');assert pinned
                        assert page.locator('.channel-card').first.get_attribute('data-frame-token')==before
                        control('measurementF1').fill('-0.128');control('measureBtn').click()
                        expect(control('measurementResults')).to_be_visible()
                        assert control('measurementResults').get_attribute('data-frame-token')==pinned
                        control('measurementKind').select_option('noise');control('noiseStart').fill('0.1');control('noiseStop').fill('0.2');control('measureBtn').click()
                        expect(control('noiseMeasureTable')).to_be_visible();expect(control('measurementInfo')).to_contain_text('ENBW')
                        frozen=control('plot').get_attribute('src');table=control('mt').inner_text()
                        control('viewT0').fill('bad');control('applyViewBtn').click();expect(control('viewMsg')).to_contain_text('有限十进制')
                        assert control('plot').get_attribute('src')==frozen and control('mt').inner_text()==table
                        # Real pointer drag maps through actual PNG metadata and CSS geometry.
                        plot=control('plot');plot.scroll_into_view_if_needed();box=plot.bounding_box();meta=page.evaluate("cards.get('channel2').view.metadata")
                        b=meta['waveform_axes']['bbox_px'];sx=box['width']/meta['image_width'];sy=box['height']/meta['image_height']
                        x=box['x']+(b[0]+.25*(b[2]-b[0]))*sx;y=box['y']+(b[1]+.25*(b[3]-b[1]))*sy
                        page.mouse.move(x,y);page.mouse.down();page.mouse.move(x+.4*(b[2]-b[0])*sx,y+.4*(b[3]-b[1])*sy,steps=6);page.mouse.up()
                        page.wait_for_function("cards.get('channel2').opts.waveform_y_min!==undefined")
                        assert card.get_attribute('data-frame-token')==pinned
                        record('independent_pinned_zoom_drag_lock_Marker_Noise_and_invalid_input_preserves_display')
                        # Delay an actual channel-2 handler response across a channel-1 edit.
                        # The older full server payload must never overwrite channel 1's D.
                        accepted=threading.Event();finish_response=threading.Event();original_channel=m.profile_owner.channel
                        def delayed_channel(cid,*args,**kwargs):
                            result=original_channel(cid,*args,**kwargs)
                            if cid=='channel2':accepted.set();finish_response.wait(20)
                            return result
                        m.profile_owner.channel=delayed_channel
                        try:
                            page.evaluate("void viewAction(cards.get('channel2'),{time_start_us:20,time_end_us:80})")
                            assert accepted.wait(5)
                            first_analysis=page.locator('.analysis-box').first
                            first_analysis.locator('[data-a=decimation]').fill('2');first_analysis.locator('.apply-analysis').click()
                            page.wait_for_function("!busy&&cfg.profile.channels[0].decimation===2")
                            finish_response.set()
                            page.wait_for_function("cfg.profile.channels[1].view.time_start_us===20")
                            assert page.evaluate('cfg.profile.channels[0].decimation')==2
                        finally:finish_response.set();m.profile_owner.channel=original_channel
                        record('late_other_card_response_cannot_overwrite_channel_analysis_settings')
                        # Gate a REAL status result outside ProfileOwner's lock.
                        # Apply/Refresh while old polling is active must queue one
                        # replacement even though automatic refresh is unchecked.
                        page.locator('#autoRefresh').uncheck();page.wait_for_function('!polling&&!busy')
                        status_entered=threading.Event();status_release=threading.Event()
                        original_status=m.profile_owner.status;status_calls=[]
                        def delayed_status(cid):
                            result=original_status(cid)
                            if cid=='channel1':
                                status_calls.append(result['frame_token'])
                                if len(status_calls)==1:
                                    status_entered.set()
                                    if not status_release.wait(30):raise RuntimeError('SYNTHETIC status gate not released')
                            return result
                        m.profile_owner.status=delayed_status
                        try:
                            page.evaluate('void refreshAll()');assert status_entered.wait(10)
                            first_analysis=page.locator('.analysis-box').first
                            first_analysis.locator('[data-a=decimation]').fill('4');first_analysis.locator('.apply-analysis').click()
                            page.wait_for_function("!busy&&polling&&cfg.profile.channels[0].decimation===4&&cards.get('channel1').status===null")
                            # The sibling global manual refresh shares the same queue.
                            page.locator('#refreshBtn').click();page.locator('#refreshBtn').click()
                            status_release.set()
                            page.wait_for_function("!polling&&!busy&&cards.get('channel1').status?.decimation===4&&cards.get('channel1').view?.frame_token===cards.get('channel1').status.frame_token",timeout=60000)
                            assert not page.locator('#autoRefresh').is_checked()
                            assert len(status_calls)==2,status_calls
                        finally:status_release.set();m.profile_owner.status=original_status
                        record('explicit_apply_and_manual_refresh_coalesce_after_real_old_status_without_auto')
                        # D/spurs/averaging changes only their own channel.
                        analysis=page.locator('.analysis-box').first
                        other=card.get_attribute('data-frame-token')
                        analysis.locator('[data-a=decimation]').fill('2');analysis.locator('[data-a=num_spurs]').fill('7');analysis.locator('[data-a=enabled]').check();analysis.locator('[data-a=window]').fill('400');analysis.locator('.apply-analysis').click()
                        page.wait_for_function('!busy');page.evaluate('void refreshAll()');page.wait_for_function("cards.get('channel1').status?.decimation===2")
                        assert card.get_attribute('data-frame-token')==other
                        expect(analysis.locator('.avg-status')).to_contain_text('1 / 400')
                        assert page.evaluate("averagingCoherent(cards.get('channel1').view.metadata.averaging,cards.get('channel1').status.averaging)")
                        record('per_channel_D_spurs_average_and_other_pinned_frame_unchanged')
                        # Deliberately fail a non-first acquisition, keeping first source real.
                        Path(m.profile_owner.document['channels'][2]['csv_path']).unlink()
                        page.locator('#healthBtn').click();expect(page.locator('#overall')).to_have_text('FAIL',timeout=30000)
                        expect(page.locator('#ht')).to_contain_text('SYNTHETIC preserved third')
                        assert page.locator('#healthPanel').count()==1
                        write_synthetic(root/'SYNTHETIC_split.csv',pairs=('c',),bins=(256,),amps=(3000,))
                        record('unified_health_reports_deliberately_failed_nonfirst_channel')
                        page.locator('#profilePanel .manual-path').evaluate('(n)=>n.open=true')
                        page.locator('#profileTarget').fill(str(root/'ONE_Profile.yaml'));page.locator('#savePathBtn').click();page.wait_for_function("!busy&&cfg.profile_path.endsWith('ONE_Profile.yaml')")
                        assert (root/'ONE_Profile.yaml').is_file();page.locator('#reloadProfileBtn').click();page.wait_for_function('!busy')
                        page.reload();idle(3);page.locator('#autoRefresh').uncheck()
                        assert page.locator('.analysis-box').first.locator('[data-a=decimation]').input_value()=='2'
                        page.locator('#profilePanel').evaluate('(n)=>n.open=true')
                        expect(page.locator('.channel-config').nth(2).locator('[data-key=name]')).to_have_value('SYNTHETIC preserved third')
                        record('one_Profile_disk_save_reload_and_browser_reload_preserves_settings')
                        # One real Jobs worker; late old selection must never paint new page.
                        started=threading.Event()
                        def old_result(*args):started.set();release.wait(20);return {'SYNTHETIC_OLD_RESULT':12345}
                        m.jobs.worker=old_result
                        page.locator('#evmTab').click();expect(page.locator('#scopePage')).to_be_hidden();expect(page.locator('#evmPage')).to_be_visible()
                        page.locator('#evmUpdateMode').select_option('manual');page.locator('#evmRate').fill('0.768');page.locator('#evmAlpha').fill('0.35')
                        page.locator('#evmRun').click();assert started.wait(5)
                        sessions={sid:st.supervisor._session_id for sid,st in m.sources.items()}
                        page.locator('#evmChannel').select_option('channel2');page.wait_for_function("!busy&&cfg.selected_channel==='channel2'")
                        release.set();page.wait_for_function('!evmBusy',timeout=30000)
                        expect(page.locator('#evmResults')).to_be_hidden();assert '12345' not in page.locator('#evmMsg').inner_text()
                        assert sessions=={sid:st.supervisor._session_id for sid,st in m.sources.items()}
                        record('separate_EVM_active_selector_one_worker_late_result_rejected_no_capture')
                        page.locator('#scopeTab').click();page.screenshot(path=str(output/'main_wide_SYNTHETIC.png'),full_page=True)
                        assert not report['page_errors'],report['page_errors']
                        # First configuration scan uses the same real handler, no CSV dependency.
                        ltx,scanner=install_scan_fixture(root,m);doc=from_project(m.project);m.profile_owner.document=normalize_scope(doc)
                        page.reload();page.wait_for_function('cfg&&!busy&&!polling');page.locator('#autoRefresh').uncheck();page.locator('#profilePanel').evaluate('(n)=>n.open=true')
                        page.locator('#commonConfig [data-key=ltx]').fill(str(ltx));page.locator('#scanBtn').click();page.wait_for_function('!busy&&scanData!==null',timeout=30000)
                        expect(page.locator('#scanMsg')).to_contain_text('SYNTHETIC_SERIAL');expect(page.locator('#scanOut')).to_contain_text('SYNTHETIC diagnostic note')
                        assert len(scanner.calls)==1
                        page.locator('#confirmScanBtn').click()
                        channel=page.locator('.channel-config').first
                        def choose(key,value):
                            inp=channel.locator('[data-key="'+key+'"]');wrap=inp.locator('..');wrap.locator('.combo-toggle').click();wrap.locator('.combo-option').filter(has_text=value).first.click()
                        choose('ila_name','hw_ila_9');expect(channel.locator('[data-key="probes.i.column"]')).to_have_value('')
                        choose('probes.i.column','a_i[31:16]');choose('probes.q.column','a_q[31:16]');expect(channel.locator('[data-key="probes.i.bits"]')).to_have_value('16')
                        choose('ila_name','hw_ila_10');expect(channel.locator('[data-key="probes.i.column"]')).to_have_value('')
                        choose('probes.i.column','alt_i[7:0]');choose('probes.q.column','alt_q[7:0]')
                        expect(channel.locator('[data-key="probes.i.bits"]')).to_have_value('8');assert float(channel.locator('[data-key=ila_sample_rate_hz]').input_value()) == 4.096;assert channel.locator('[data-key=ila_sample_rate_hz]').get_attribute('data-unit') == 'msps'
                        page.locator('#commonConfig [data-key=device]').fill('other_device');expect(channel.locator('[data-key="probes.i.column"]')).to_have_value('')
                        assert not report['page_errors'],report['page_errors'];record('one_global_scan_all_cores_exact_editable_candidates_ambiguity_and_identity_invalidation')
                        page.screenshot(path=str(output/'first_scan_SYNTHETIC.png'),full_page=True);report['status']='PASS'
                    except Exception:
                        try:
                            report['page_state']=page.evaluate("({polling,busy,frozen,epoch,cards:[...cards.values()].map(c=>({id:c.cid,rev:c.rev,locked:c.locked,status:c.status,view:c.view,message:c.node.querySelector('.short-status')?.textContent}))})")
                            page.screenshot(path=str(output/'failure_SYNTHETIC.png'),full_page=True)
                        except Exception as diagnostic_error:report['diagnostic_error']=str(diagnostic_error)
                        raise
                    finally:release.set();browser.close()
        report['cleanup']=True
    except Exception as exc:
        release.set();report.update(status='BLOCKED_ENVIRONMENT' if stage in ('fixture TCP startup','Chromium startup') else 'FAIL',stage=stage,error=f'{type(exc).__name__}: {exc}',traceback=traceback.format_exc(),cleanup=True)
    (output/'scope_browser_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2));print(json.dumps(report,ensure_ascii=False,indent=2))
    raise SystemExit(0 if report['status']=='PASS' else 1)

if __name__=='__main__':main()
