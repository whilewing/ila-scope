"""Actual Chromium + real scheduler/log tailer/HTTP; vendor ONLY is SYNTHETIC."""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import socket
import traceback

from ila_scope.tests.test_capture_continuity import vendor_fixture,wait_for
from ila_scope.tests.test_scope_profile import from_project
from ila_scope.tests.scope_browser_acceptance import serve
from ila_scope.scope_profile import ProfileOwner


def main():
    from playwright.sync_api import sync_playwright,expect
    ap=argparse.ArgumentParser();ap.add_argument('--output',required=True)
    out=Path(ap.parse_args().output);out.mkdir(parents=True,exist_ok=False)
    source=Path(__file__).resolve().parents[2]
    def binding():return {str(p.relative_to(source)):hashlib.sha256(p.read_bytes()).hexdigest() for p in source.rglob('*') if p.is_file()}
    before=binding();report=dict(scope='SYNTHETIC vendor, REAL scheduler/supervisor/HTTP/Chromium; NO HARDWARE',
        cases=[],page_errors=[],cleanup=False,status='RUNNING',source_binding=before)
    stage='fixture';port=None;root=None;vendor=None
    def record(name,**detail):
        report['cases'].append(dict(case=name,status='PASS',**detail));print('BROWSER_PASS',name,flush=True)
    try:
        with vendor_fixture(count=3,scope=True) as (root,m,vendor):
            owner=m.profile_owner
            owner.channel('channel1',dict(average=dict(enabled=True,window=5)),m.generation)
            m.start(0)
            first=vendor.call(0);vendor.publish(first);vendor.finish(first)
            second=vendor.call(1);vendor.publish(second);vendor.finish(second)
            third=vendor.call(2)
            assert not getattr(owner,'displayed',{}),'No browser/status admission before rollover'
            with serve(m) as base:
                port=int(base.rsplit(':',1)[1])
                with sync_playwright() as pw:
                    browser=pw.chromium.launch(headless=True)
                    try:
                        page=browser.new_page(viewport=dict(width=1600,height=1100))
                        page.on('pageerror',lambda e:report['page_errors'].append(str(e)))
                        mutations=[];page.on('request',lambda r:mutations.append(r.url) if r.method=='POST' else None)
                        stage='late-opening page admits retained source publication'
                        page.goto(base)
                        page.wait_for_function("cfg&&!polling&&cards.size===3&&[...cards.values()].every(c=>c.status&&c.view)",timeout=60000)
                        card1=page.locator('[data-channel=channel1].channel-card')
                        card2=page.locator('[data-channel=channel2].channel-card')
                        expect(card1.locator('.short-status')).to_contain_text('已验证保留帧')
                        assert page.evaluate("cards.get('channel1').status.capture_session_id") == first['session']
                        assert page.evaluate("cards.get('channel1').status.jtag.frames_seen") == 0
                        assert page.evaluate("cards.get('channel1').status.averaging.count") == 1
                        page.screenshot(path=str(out/'late_retained.png'),full_page=True)
                        record(stage,publication_session=first['session'],current_session=third['session'])

                        stage='new publication replaces unlocked card; locked sibling and averaging stay coherent'
                        card2.locator('[data-el=lockBtn]').click()
                        locked=page.evaluate("cards.get('channel2').status.frame_token")
                        old=page.evaluate("cards.get('channel1').status.source_frame_id")
                        page.locator('#refreshMs').fill('250');page.locator('#refreshMs').dispatch_event('change')
                        vendor.publish(third,bins=(192,-128))
                        # With averaging enabled, old/new equal-power tones can
                        # tie for Main. Bind the new raw input, not that peak.
                        page.wait_for_function("([old,locked])=>!polling&&cards.get('channel1').status.source_frame_id!==old&&cards.get('channel1').status.averaging.count===2&&cards.get('channel2').status.frame_token===locked",arg=[old,locked],timeout=60000)
                        assert page.evaluate("cards.get('channel1').status.averaging.count") == 2
                        frame=m.channels['channel1'].get_frame(page.evaluate("cards.get('channel1').status.frame_token"))
                        csv_value=int(third['publication'].read_text().splitlines()[3].split(',')[3],16)
                        if csv_value>=32768:csv_value-=65536
                        assert frame.i_data[1]==csv_value
                        assert page.evaluate("[...cards.values()].every(c=>c.status.frame_token===c.view.frame_token&&c.node.dataset.frameToken===c.status.frame_token&&ce(c,'mt').dataset.frameToken===c.status.frame_token&&averagingCoherent(c.view.metadata.averaging,c.status.averaging))")
                        vendor.finish(third)
                        fourth=vendor.call(3);vendor.publish(fourth,bins=(256,));vendor.finish(fourth)
                        fifth=vendor.call(4)
                        page.wait_for_function("!polling&&cards.get('channel1').status.frame_state==='retained_verified_frame'",timeout=60000)
                        assert page.evaluate("cards.get('channel2').status.frame_token") == locked
                        page.screenshot(path=str(out/'new_frame_locked_sibling.png'),full_page=True)
                        record(stage,average_count=2,locked_frame=locked)

                        stage='failed empty next batch keeps verified display and visible current error'
                        before_error=page.evaluate("({token:cards.get('channel1').status.frame_token,table:ce(cards.get('channel1'),'mt').textContent})")
                        vendor.error(fifth,'SYNTHETIC current-cycle failure')
                        expect(card1.locator('[data-el=viewMsg]')).to_contain_text('SYNTHETIC current-cycle failure',timeout=60000)
                        assert page.evaluate("cards.get('channel1').status.frame_token") == before_error['token']
                        assert card1.locator('[data-el=mt]').text_content()==before_error['table']
                        assert 'fail' in card1.locator('[data-el=viewMsg]').get_attribute('class')
                        page.screenshot(path=str(out/'current_error_retained.png'),full_page=True)
                        record(stage,current_error='SYNTHETIC current-cycle failure',kept_token=before_error['token'])

                        stage='stop freezes display; auto resumes only reads without relaunch'
                        page.locator('#stopBtn').click();page.wait_for_function('!busy&&!polling&&frozen',timeout=60000)
                        assert not page.locator('#autoRefresh').is_checked()
                        count=len(vendor.calls);tokens=page.evaluate("[...cards.values()].map(c=>c.status.frame_token)")
                        page.locator('#autoRefresh').check();page.wait_for_function('!busy&&!polling&&!frozen',timeout=60000)
                        assert len(vendor.calls)==count
                        assert page.evaluate("[...cards.values()].map(c=>c.status.frame_token)") == tokens
                        assert not any('/capture/start' in u for u in mutations)
                        record(stage,vendor_launches=count,browser_capture_start_posts=0)

                        stage='design switch rejects old shared files and old displayed tokens'
                        page.locator('#autoRefresh').uncheck();page.wait_for_function('!polling')
                        old_files={str(c['publication']):hashlib.sha256(c['publication'].read_bytes()).hexdigest() for c in vendor.calls if c['publication'].is_file()}
                        document=deepcopy(owner.document);document['common']['device']='SYNTHETIC_OTHER_DEVICE'
                        applied=owner.apply(document,m.generation)
                        page.evaluate('r=>adopt(r)',applied)
                        page.evaluate('()=>refreshAll()')
                        assert page.evaluate("[...cards.values()].every(c=>c.status===null&&ce(c,'plot').hidden)")
                        assert all(hashlib.sha256(Path(p).read_bytes()).hexdigest()==h for p,h in old_files.items())
                        assert not m.serial_retained
                        page.screenshot(path=str(out/'design_switch_rejected.png'),full_page=True)
                        record(stage,old_publication_files_unchanged=len(old_files))
                        assert len(report['cases'])==5 and not report['page_errors']
                    finally:browser.close()
        report['cleanup']=not root.exists() and all(c['proc'].poll() is not None for c in vendor.calls)
        with socket.socket() as probe:
            probe.settimeout(1);report['listener_released']=probe.connect_ex(('127.0.0.1',port))!=0
        assert report['cleanup'] and report['listener_released']
        assert before==binding(),'Source changed during browser acceptance'
        report['status']='PASS'
    except BaseException:
        report['status']='FAIL';report['cases'].append(dict(case=stage,status='FAIL',traceback=traceback.format_exc()))
        report['cleanup']=bool(root and not root.exists())
        if port:
            with socket.socket() as probe:report['listener_released']=probe.connect_ex(('127.0.0.1',port))!=0
        print(traceback.format_exc(),flush=True)
    report['screenshots']={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in out.glob('*.png')}
    (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps({k:v for k,v in report.items() if k not in ('source_binding','cases')},ensure_ascii=False),flush=True)
    raise SystemExit(0 if report['status']=='PASS' else 1)


if __name__=='__main__':main()
