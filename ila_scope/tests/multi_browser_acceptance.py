"""Real Chromium + real TCP application fixture; SYNTHETIC CSV only, no hardware.

Run from source:
 TMPDIR="$PWD/../tmp" MPLCONFIGDIR="$PWD/../tmp/mpl" /usr/bin/python3.12 \
   -m ila_scope.tests.multi_browser_acceptance --output ../multi_browser
No downloads/installs. Finally closes the browser, server, worker and fixture.
The output distinguishes environment startup blockers from assertion failures.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import threading
import time
import traceback

from ila_scope.tests.multi_support import fixture, write_synthetic


def main():
    from playwright.sync_api import sync_playwright, expect
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',required=True)
    args=parser.parse_args()
    output=Path(args.output);output.mkdir(parents=True,exist_ok=True)
    report={'fixture':'DETERMINISTIC SYNTHETIC CSV; NO HARDWARE', 'cases':[],
            'status':'RUNNING','page_errors':[],'cleanup':False}
    release=threading.Event()
    stage='fixture TCP startup'
    def record(name,**evidence):
        report['cases'].append(dict(case=name,status='PASS',**evidence))
        print('BROWSER_PASS',name,flush=True)
    try:
        with fixture(count=2,server=True) as (root,state,base):
            with sync_playwright() as pw:
                stage='Chromium startup'
                browser=pw.chromium.launch(headless=True)
                try:
                    page=browser.new_page(viewport={'width':1600,'height':1100})
                    page.on('pageerror',lambda error:report['page_errors'].append(str(error)))
                    stage='browser acceptance assertions'
                    page.goto(base,wait_until='domcontentloaded')
                    def idle(count):
                        page.wait_for_function("n=>!busy&&!polling&&document.querySelectorAll('#cards>.card').length===n&&[...document.querySelectorAll('#cards img')].every(x=>!x.hidden&&x.naturalWidth>0)",arg=count,timeout=60000)
                    def count(n):
                        page.locator('#count').fill(str(n));page.locator('#resize').click();idle(n)
                    idle(2)
                    expect(page.locator('.channel-config')).to_have_count(2)
                    expect(page.locator('#cards .card')).to_have_count(2)
                    expect(page.locator('#cards .empty:visible')).to_have_count(0)
                    data=[page.request.get(base+'/api/multi/status?channel_id=channel'+str(i)).json() for i in (1,2)]
                    assert data[0]['source_frame_id']==data[1]['source_frame_id']
                    assert [d['main_freq_hz'] for d in data]==[64000,-128000]
                    assert all(d['markers'][0]['power_dbc']<0 for d in data)
                    assert page.locator('#cards .card').nth(0).locator('tbody tr').count()>=1
                    assert page.locator('#cards .card').nth(1).locator('tbody').inner_text()!=page.locator('#cards .card').nth(0).locator('tbody').inner_text()
                    record('two_signals_shared_source_independent_spectra_and_spurs',frequencies_hz=[64000,-128000],source_frame_id=data[0]['source_frame_id'])
                    # Actual DOM geometry, not a CSS string assertion.
                    for width in (1600, 1440):
                        page.set_viewport_size({'width':width,'height':1100})
                        geometry=page.locator('#cards>.card').evaluate_all("ns=>ns.map(n=>{const p=n.querySelector('img').getBoundingClientRect(),t=n.querySelector('table').getBoundingClientRect();return {plotRight:p.right,plotTop:p.top,tableLeft:t.left,tableTop:t.top}})")
                        assert all(g['tableLeft']>=g['plotRight']-1 and abs(g['plotTop']-g['tableTop'])<2 for g in geometry),geometry
                        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                    page.set_viewport_size({'width':520,'height':1000})
                    assert page.locator('#cards>.card').first.evaluate("n=>n.querySelector('table').getBoundingClientRect().top>=n.querySelector('img').getBoundingClientRect().bottom")
                    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                    page.set_viewport_size({'width':1600,'height':1100})
                    expect(page.locator('#cards .analysis-info').first).to_contain_text('D=1')
                    expect(page.locator('#cards .analysis-info').first).to_contain_text('N=4096')
                    record('desktop_plot_left_table_right_narrow_stack_with_Fs_D_N')
                    page.locator('#autoRefresh').uncheck()
                    page.wait_for_function('!polling')
                    requests=[]
                    page.on('request',lambda r:requests.append(r.url) if '/api/multi/status?' in r.url else None)
                    page.locator('#refreshMs').fill('250');page.locator('#refreshMs').dispatch_event('change')
                    before=len(requests);page.wait_for_timeout(650);assert len(requests)==before
                    page.locator('#autoRefresh').check()
                    page.wait_for_function('polling',timeout=10000)
                    page.locator('#autoRefresh').uncheck();page.wait_for_function('!polling',timeout=60000)
                    assert len(requests)>before
                    # Hold a real handler response; no fetch mocking. Pause invalidates its callback.
                    card=page.locator('#cards>.card').first
                    snapshot=lambda:card.evaluate("n=>({src:n.querySelector('img').src,table:n.querySelector('tbody').innerHTML,identity:n.querySelector('.identity').textContent,data:{...n.dataset}})")
                    frozen=snapshot();sibling=page.locator('#cards>.card').nth(1).get_attribute('data-source-frame-id')
                    sessions={sid:st.supervisor._session_id for sid,st in state.sources.items()}
                    write_synthetic(root/'SYNTHETIC_shared.csv',bins=(96,-160))
                    entered=threading.Event();unblock=threading.Event();original_status=state.status
                    def held_status(cid,*a,**kw):
                        if cid=='channel1' and not entered.is_set():
                            entered.set();unblock.wait(20)
                        return original_status(cid,*a,**kw)
                    state.status=held_status
                    try:
                        page.evaluate('void refreshAll()')
                        assert entered.wait(5)
                        card.locator('.pause-display').click()
                        unblock.set();page.wait_for_function('!polling',timeout=60000)
                        assert snapshot()==frozen
                        assert page.locator('#cards>.card').nth(1).get_attribute('data-source-frame-id')!=sibling
                        card.locator('.pause-display').click()
                        page.wait_for_function("old=>document.querySelector('#cards>.card').dataset.sourceFrameId!==old",arg=frozen['data']['sourceFrameId'],timeout=60000)
                        assert card.evaluate("n=>['img','table'].every(q=>n.querySelector(q).dataset.frameToken===n.dataset.frameToken&&n.querySelector(q).dataset.sourceFrameId===n.dataset.sourceFrameId)")
                        assert sessions=={sid:st.supervisor._session_id for sid,st in state.sources.items()}
                    finally:
                        unblock.set();state.status=original_status
                    record('auto_refresh_interval_and_atomic_card_display_pause_real_HTTP')
                    card.locator('.pause-display').click()
                    count(1)
                    expect(page.locator('#cards .pause-display').first).to_have_attribute('aria-pressed','false')
                    count(3)
                    third=page.locator('.channel-config[data-channel="channel3"]')
                    third.locator('[data-key="name"]').fill('SYNTHETIC third preserved')
                    third.locator('[data-key="decimation"]').fill('2')
                    count(1);count(3)
                    expect(page.locator('.channel-config[data-channel="channel3"] [data-key="name"]')).to_have_value('SYNTHETIC third preserved')
                    expect(page.locator('.channel-config[data-channel="channel3"] [data-key="decimation"]')).to_have_value('2')
                    assert state.project['channels'][2]['probes']['i']['column']=='c_i'
                    record('dynamic_1_3_1_3_keeps_inactive_configuration')
                    all_data=[page.request.get(base+'/api/multi/status?channel_id=channel'+str(i)).json() for i in (1,2,3)]
                    assert all_data[0]['source_frame_id']==all_data[1]['source_frame_id']!=all_data[2]['source_frame_id']
                    assert all_data[2]['main_freq_hz']==256000
                    assert all(d['offline'] for d in all_data)
                    assert '不保证同步' in page.locator('#note').inner_text()
                    record('three_signals_two_sources_independent_frame_identities')
                    page.locator('#projectPanel').evaluate('(n)=>n.open=false')
                    boxes=page.locator('#cards>.card').evaluate_all('(ns)=>ns.map(n=>({x:n.getBoundingClientRect().x,y:n.getBoundingClientRect().y,width:n.getBoundingClientRect().width}))')
                    assert abs(boxes[0]['y']-boxes[1]['y'])<1 and boxes[2]['y']>boxes[0]['y']
                    assert boxes[0]['width']<900
                    page.screenshot(path=str(output/'wide_three_SYNTHETIC.png'),full_page=True)
                    page.set_viewport_size({'width':640,'height':1000})
                    boxes=page.locator('#cards>.card').evaluate_all('(ns)=>ns.map(n=>({x:n.getBoundingClientRect().x,y:n.getBoundingClientRect().y}))')
                    assert len({round(b['x']) for b in boxes})==1
                    assert boxes[0]['y']<boxes[1]['y']<boxes[2]['y']
                    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                    page.screenshot(path=str(output/'narrow_three_SYNTHETIC.png'),full_page=True)
                    record('grid_max_two_wide_one_narrow')
                    page.set_viewport_size({'width':1600,'height':1100})
                    count(1)
                    box=page.locator('#cards>.card').bounding_box()
                    assert box['width']>1450
                    record('one_signal_expands_full_width')
                    count(3)
                    started=threading.Event()
                    def synthetic_evm(*a):
                        started.set();release.wait(20)
                        return {'fixture':'OLD SYNTHETIC EVM MUST NOT APPEAR','evm_pct':12345,
                                'constellation_i':[1,-1],'constellation_q':[1,-1]}
                    state.jobs.worker=synthetic_evm
                    sessions={sid:st.supervisor._session_id for sid,st in state.sources.items()}
                    page.locator('#evmRate').fill('1024000')
                    page.locator('#evmStart').click()
                    page.wait_for_function('!busy&&evmJob!==null',timeout=20000)
                    assert started.wait(3)
                    page.locator('#evmChannel').select_option('channel2')
                    page.wait_for_function("!busy&&config.selected_channel==='channel2'")
                    expect(page.locator('#evmResult')).to_contain_text('旧结果已清除')
                    release.set()
                    page.wait_for_timeout(600)
                    assert '12345' not in page.locator('#evmResult').inner_text()
                    assert sessions=={sid:st.supervisor._session_id for sid,st in state.sources.items()}
                    assert page.locator('#evmPanel').count()==1
                    record('one_evm_view_selection_clears_old_completion_no_capture')
                    page.locator('#projectPanel').evaluate('(n)=>n.open=true')
                    page.locator('#saveName').fill('browser_roundtrip.json')
                    page.locator('#save').click();page.wait_for_function('!busy&&config.project_path.length>0')
                    saved=state.project_path
                    assert saved and saved.is_file()
                    page.locator('#openPath').fill(str(saved));page.locator('#open').click();idle(3)
                    page.reload();idle(3)
                    expect(page.locator('.channel-config[data-channel="channel3"] [data-key="name"]')).to_have_value('SYNTHETIC third preserved')
                    expect(page.locator('.channel-config[data-channel="channel3"] [data-key="decimation"]')).to_have_value('2')
                    record('save_reopen_reload_keeps_mappings_count_and_drafts')
                    assert not report['page_errors'],report['page_errors']
                    report['status']='PASS'
                finally:
                    release.set();browser.close()
        report['cleanup']=True
    except Exception as exc:
        release.set()
        report.update(status='BLOCKED_ENVIRONMENT' if stage in ('fixture TCP startup','Chromium startup') else 'FAIL',
                      stage=stage,error=f'{type(exc).__name__}: {exc}',traceback=traceback.format_exc())
        report['cleanup']=True # fixture and browser contexts/finally have exited
        print(report['status'],report['error'],flush=True)
    finally:
        (output/'multi_browser_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    raise SystemExit(0 if report['status']=='PASS' else 1)


if __name__=='__main__':main()
