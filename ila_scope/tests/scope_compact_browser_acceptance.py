"""Compact multi-channel card geometry + interaction acceptance (SYNTHETIC only).

  env -u PYTHONPATH PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3.12 \
    -m ila_scope.tests.scope_compact_browser_acceptance --phase after [--output DIR] [--baseline-json FILE]
Real fixture/ProfileOwner/derive_project, real HTTP handler on TCP, real Chromium.
No fake fetch, no hardware. --phase baseline only measures geometry (works on the
pre-change UI); --phase after also runs interactions and, with --baseline-json,
the >=20% actual waveform-axes display-area gate for 2 channels at 1440px.
Without --output, screenshots are hashed in memory and the JSON goes to stdout.
"""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import traceback
from ila_scope.scope_profile import ProfileOwner,derive_project
from ila_scope.tests.multi_support import fixture
from ila_scope.tests.test_scope_profile import from_project
from ila_scope.tests.scope_browser_acceptance import serve

SCENARIOS=(('two_1440',1440,1000,2),('four_1600',1600,1100,4),('narrow_520',520,1000,2),('single_1440',1440,1000,1))
# Parent acceptance requires a newly measured, source-bound baseline report.
GEOMETRY=r"""()=>{const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();return {x:+r.x.toFixed(1),y:+r.y.toFixed(1),w:+r.width.toFixed(1),h:+r.height.toFixed(1)}};
return {scrollWidth:document.documentElement.scrollWidth,innerWidth:innerWidth,cards:[...cards.values()].map(c=>{const n=c.node,img=ce(c,'plot'),m=c.view.metadata,r=img.getBoundingClientRect(),b=m.waveform_axes.bbox_px,sx=r.width/m.image_width,sy=r.height/m.image_height,t=n.querySelector('.main-area table'),tc=t.closest('.table-container'),td=t.querySelector('tbody td');
return {id:c.cid,card:R(n),plot:R(img),natural:[img.naturalWidth,img.naturalHeight],meta_image:[m.image_width,m.image_height],axes_bbox_px:b,
axes_display:{w:+((b[2]-b[0])*sx).toFixed(1),h:+((b[3]-b[1])*sy).toFixed(1),area:Math.round((b[2]-b[0])*sx*(b[3]-b[1])*sy)},aspect_ok:Math.abs(r.width/r.height-m.image_width/m.image_height)<0.01,
plot_area:Math.round(r.width*r.height),table:R(t),table_scroll_overflow:tc.scrollWidth>tc.clientWidth+1,cells_clipped:[...t.querySelectorAll('td,th')].filter(x=>x.scrollWidth>x.clientWidth+1).length,
td_font_px:td?parseFloat(getComputedStyle(td).fontSize):null,marker_rows:t.querySelectorAll('tbody tr').length,header:[...t.querySelectorAll('th')].map(x=>x.textContent),
toolbar:R(ce(c,'waveControls')),card_height_above_plot:+(r.top-n.getBoundingClientRect().top).toFixed(1),measurement_panel:R(ce(c,'measurementPanel')),
number_input_w:+ce(c,'measurementF1').getBoundingClientRect().width.toFixed(1),body_font_px:parseFloat(getComputedStyle(document.body).fontSize)}})}}"""


def setup(m,count):
    doc=from_project(m.project)
    if count==4:  # SYNTHETIC input boundary only: 4th logical channel maps the real a_i/a_q columns
        doc['channels'][3]['probes']=deepcopy(doc['channels'][0]['probes']);doc['channels'][3]['name']='SYNTHETIC a (4th view)'
    m.apply(derive_project(doc));m.profile_owner=ProfileOwner(m,doc)


def shot(page,output,name,report):
    data=page.screenshot(full_page=True)
    if output:(output/(name+'.png')).write_bytes(data)
    report['screenshots'][name]=dict(bytes=len(data),sha256=hashlib.sha256(data).hexdigest()[:16],saved=bool(output))


def interactions(page,report):
    from playwright.sync_api import expect
    done=report['interactions']
    card=page.locator('.channel-card').nth(1);first=page.locator('.channel-card').first
    c=lambda n,k=card:k.locator('[data-el="'+n+'"]')
    t1=first.get_attribute('data-frame-token')
    # Disclosure open/close: manual ranges are folded, frequent controls stay visible.
    settings=c('viewSettings');assert settings.count()==1 and not settings.evaluate('n=>n.open')
    for n in ('zoomInBtn','zoomOutBtn','panLeftBtn','panRightBtn','restoreViewBtn','lockBtn','latestBtn','measureBtn','measurementKind','measurementF1','lockState'):
        expect(c(n)).to_be_visible()
    expect(c('viewT0')).to_be_hidden();settings.locator('summary').click()
    for n in ('viewT0','viewT1','waveYScale','applyViewBtn','yScale','yMin','autoYBtn'):expect(c(n)).to_be_visible()
    settings.locator('summary').click();expect(c('viewT0')).to_be_hidden();done.append('disclosure_open_close')
    # Keyboard: Shift+Tab moves within the toolbar with a visible focus ring; Enter toggles disclosure.
    c('zoomOutBtn').focus();page.keyboard.press('Shift+Tab')
    ring=page.evaluate("(()=>{const a=document.activeElement;return {el:a.dataset.el,fv:a.matches(':focus-visible'),outline:getComputedStyle(a).outlineStyle}})()")
    assert ring['el']=='zoomInBtn' and ring['fv'] and ring['outline']!='none',ring
    settings.locator('summary').focus();page.keyboard.press('Enter');assert settings.evaluate('n=>n.open')
    page.keyboard.press('Enter');assert not settings.evaluate('n=>n.open')
    unlabeled=page.evaluate("[...document.querySelectorAll('.channel-card input,.channel-card select')].filter(n=>!n.closest('label')&&!n.getAttribute('aria-label')).map(n=>n.dataset.el)")
    assert not unlabeled,unlabeled;done.append('keyboard_focus_visible_labels')
    # Independent zoom/lock on card 2; card 1 untouched; restore then latest.
    c('zoomInBtn').click();page.wait_for_function("cards.get('channel2').locked&&cards.get('channel2').opts.time_start_us!==undefined")
    assert page.evaluate("!cards.get('channel1').locked") and first.get_attribute('data-frame-token')==t1
    assert c('lockBtn').is_disabled() and not c('lockBtn',first).is_disabled()
    c('restoreViewBtn').click();page.wait_for_function("cards.get('channel2').opts.time_start_us===undefined&&!cards.get('channel2').locked&&!polling&&!!cards.get('channel2').view")
    c('latestBtn').click();page.wait_for_function("!cards.get('channel2').locked&&!polling&&!!cards.get('channel2').view&&document.querySelector('#autoRefresh').checked")
    done.append('independent_zoom_restore_latest')
    # Second-card lock, Marker + Noise, frame binding of card/plot/table/results.
    c('lockBtn').click();page.wait_for_function("cards.get('channel2').locked&&!cards.get('channel1').locked")
    c('measurementF1').fill('-0.128');c('measureBtn').click();expect(c('measurementResults')).to_be_visible()
    cells=c('measurementRows').locator('td').all_inner_texts();assert len(cells)==4 and abs(float(cells[1])+0.128)<0.002,cells
    hdr=c('markerMeasureTable').locator('th').all_inner_texts()
    assert any('dBFS' in h for h in hdr) and any('dBc' in h for h in hdr) and not any('Note' in h or '备注' in h for h in hdr),hdr
    assert c('markerMeasureTable').evaluate("t=>[...t.querySelectorAll('td,th')].filter(x=>x.scrollWidth>x.clientWidth+1).length")==0
    c('measurementKind').select_option('noise');c('noiseStart').fill('0.1');c('noiseStop').fill('0.2');c('measureBtn').click()
    expect(c('noiseMeasureTable')).to_be_visible();expect(c('measurementInfo')).to_contain_text('ENBW')
    tok=page.evaluate("cards.get('channel2').status.frame_token")
    for n in ('plot','mt','measurementResults'):assert c(n).get_attribute('data-frame-token')==tok,n
    assert card.get_attribute('data-frame-token')==tok and page.evaluate("cards.get('channel2').locked&&!cards.get('channel1').locked")
    done.append('second_card_lock_marker_noise_frame_binding')
    # Opening/closing disclosures is layout-only: lock/frame/view state unchanged.
    state="[...cards.values()].map(c=>[c.locked,c.status.frame_token,JSON.stringify(c.opts)])"
    before=page.evaluate(state)
    c('viewSettings').locator('summary').click();c('measurementHelp').locator('summary').click()
    assert before==page.evaluate(state);done.append('disclosure_has_no_state_side_effect')


def main():
    from playwright.sync_api import sync_playwright
    ap=argparse.ArgumentParser();ap.add_argument('--phase',choices=('baseline','after'),required=True)
    ap.add_argument('--output');ap.add_argument('--baseline-json')
    a=ap.parse_args();output=Path(a.output) if a.output else None
    if a.phase=='after' and not a.baseline_json:
        ap.error('--phase after requires a real --baseline-json report')
    if output:output.mkdir(parents=True,exist_ok=True)
    report=dict(phase=a.phase,fixture='SYNTHETIC CSV; NO HARDWARE',scenarios={},screenshots={},interactions=[],page_errors=[],checks={},status='RUNNING')
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True)
            try:
                for name,w,h,count in SCENARIOS:
                    with fixture(count=max(count,2)) as (root,m,_):
                        setup(m,count)
                        with serve(m) as base:
                            page=browser.new_page(viewport=dict(width=w,height=h))
                            page.on('pageerror',lambda e,n=name:report['page_errors'].append(n+': '+str(e)))
                            try:
                                page.goto(base)
                                if count==1:  # single channel through the real resize handler
                                    page.wait_for_function("cfg&&!busy&&!polling&&cards.size===2&&[...cards.values()].every(c=>c.view)",timeout=60000)
                                    page.locator('#channelCount').fill('1');page.locator('#resizeBtn').click()
                                page.wait_for_function("n=>cfg&&!busy&&!polling&&cards.size===n&&[...cards.values()].every(c=>c.status&&c.view&&!ce(c,'plot').hidden)",arg=count,timeout=60000)
                                page.locator('#autoRefresh').uncheck();page.wait_for_function('!polling&&!busy')
                                page.wait_for_function("[...cards.values()].every(c=>ce(c,'plot').complete&&ce(c,'plot').naturalWidth>0)")
                                report['scenarios'][name]=page.evaluate(GEOMETRY);shot(page,output,a.phase+'_'+name,report)
                                if a.phase=='after' and name=='two_1440':
                                    interactions(page,report);shot(page,output,'after_two_1440_interacted',report)
                            finally:page.close()
            finally:browser.close()
        s=report['scenarios'];chk=report['checks']
        chk['no_horizontal_overflow']={k:v['scrollWidth']<=v['innerWidth'] for k,v in s.items()}
        chk['aspect_preserved']={k:all(c['aspect_ok'] and c['natural']==c['meta_image'] for c in v['cards']) for k,v in s.items()}
        chk['table_not_clipped']={k:all(not c['table_scroll_overflow'] and c['cells_clipped']==0 for c in v['cards']) for k,v in s.items()}
        chk['max_two_per_row']={k:max(sum(1 for d in v['cards'] if abs(d['card']['y']-c['card']['y'])<1) for c in v['cards'])<=2 for k,v in s.items()}
        ok=all(all(x.values()) for x in chk.values()) and not report['page_errors']
        if a.phase=='after':ok=ok and len(report['interactions'])==5
        assert set(s)=={name for name,_,_,_ in SCENARIOS}, 'Missing geometry scenario'
        assert all(len(s[name]['cards'])==count for name,_,_,count in SCENARIOS), 'Wrong channel count'
        if a.phase=='after':
            baseline=json.loads(Path(a.baseline_json).read_text(encoding='utf-8'))
            assert baseline['phase']=='baseline' and baseline['status']=='PASS', 'Baseline did not pass'
            b={k:[c['axes_display']['area'] for c in v['cards']] for k,v in baseline['scenarios'].items()}
            assert set(b)==set(s) and all(len(b[k])==len(s[k]['cards']) for k in s), 'Baseline geometry mismatch'
            gain={k:[round(n['axes_display']['area']/o-1,4) for n,o in zip(s[k]['cards'],b[k])] for k in s}
            chk['axes_area_gain_vs_baseline']=gain;chk['gain_two_1440_ge_20pct']=min(gain['two_1440'])>=0.20
            ok=ok and chk['gain_two_1440_ge_20pct']
        report['status']='PASS' if ok else 'FAIL'
    except Exception as exc:
        report.update(status='FAIL',error=f'{type(exc).__name__}: {exc}',traceback=traceback.format_exc())
    report['cleanup']='pages/browser closed and HTTP server thread joined in finally (serve asserts)'
    text=json.dumps(report,ensure_ascii=False,indent=1)
    if output:(output/('compact_'+a.phase+'_report.json')).write_text(text,encoding='utf-8')
    for k,v in report['scenarios'].items():
        for c in v['cards']:print('GEOM',a.phase,k,c['id'][:12],'plot=%sx%s'%(c['plot']['w'],c['plot']['h']),'axes=%sx%s area=%s'%(c['axes_display']['w'],c['axes_display']['h'],c['axes_display']['area']),
            'table=%sx%s'%(c['table']['w'],c['table']['h']),'toolbar_h=%s'%c['toolbar']['h'],'above_plot=%s'%c['card_height_above_plot'],'card_h=%s'%c['card']['h'],'meas_h=%s'%c['measurement_panel']['h'],'num_w=%s'%c['number_input_w'],'td=%spx'%c['td_font_px'],'scrollW=%s/%s'%(v['scrollWidth'],v['innerWidth']))
    print('SUMMARY',json.dumps({k:report[k] for k in ('phase','status','checks','interactions','page_errors','screenshots','cleanup','error') if k in report},ensure_ascii=False))
    if report.get('traceback'):print(report['traceback'])
    raise SystemExit(0 if report['status']=='PASS' else 1)


if __name__=='__main__':main()
