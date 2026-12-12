"""Real HTTP/Chromium control lifecycle; SYNTHETIC offline input, NO HARDWARE."""
import argparse
import json
from pathlib import Path
import traceback


def exercise(page, base, out, cases=None):
    import yaml
    from ila_scope.tests.multi_support import write_synthetic
    cases = [] if cases is None else cases
    page.goto(base)
    page.wait_for_function('cfg&&!busy&&!polling')
    page.locator('#autoRefresh').uncheck()
    page.locator('#profilePanel').evaluate('(n)=>n.open=true')
    page.locator('#profilePanel .manual-path').evaluate('(n)=>n.open=true')
    doc = page.evaluate('structuredClone(cfg.profile)')
    assert len(doc['channels']) >= 2
    doc['active_count'] = 2
    doc['evm']['selected_channel'] = doc['channels'][0]['id']
    csv = out / 'SYNTHETIC_controls.csv'
    write_synthetic(csv)
    for index, c in enumerate(doc['channels'][:2]):
        pair = ('a', 'b')[index]
        c.update(mode='offline', csv_path=str(csv), ila_sample_rate_hz=4096000,
                 points=4096, decimation=1,
                 probes={iq:dict(column=pair+'_'+iq, bits=16) for iq in ('i','q')},
                 trigger=dict(mode='immediate',probe='SYNTHETIC_trigger_'+pair,value="eq1'bR"),
                 capture=dict(mode='continuous',probe='SYNTHETIC_clock_'+pair,value="eq1'bR",condition='AND'))
    target = out / 'SYNTHETIC_controls.yaml'
    target.write_text(yaml.safe_dump(doc), encoding='utf-8')
    page.locator('#profileTarget').fill(str(target))
    page.locator('#openPathBtn').click()
    page.wait_for_function('!busy&&!polling&&cards.size===2&&[...cards.values()].every(c=>c.status&&c.view)',timeout=60000)
    configs = page.locator('.channel-config')
    first = configs.nth(0)
    capture = first.locator('select[data-key="capture.value"]')
    assert capture.count() == 1, 'Capture must use V0.4 preset selector, not raw text input'
    assert capture.locator('option').evaluate_all('(ns)=>ns.map(n=>n.value)') == ["eq1'bR","eq1'bF","eq1'b1","eq1'b0","eq1'bX",'custom']
    trigger = first.locator('select[data-key="trigger.value"]')
    assert trigger.locator('option').evaluate_all('(ns)=>ns.map(n=>n.value)') == ["eq1'bR","eq1'bF","eq1'b1","eq1'b0",'custom']
    first.locator('[data-key="capture.mode"]').select_option('conditional')
    capture.select_option("eq1'bF")
    assert page.evaluate('draft.channels[0].capture.value') == "eq1'bF"
    assert page.evaluate('draft.channels[1].capture.value') == "eq1'bR"
    capture.select_option('custom')
    custom = first.locator('[data-custom-value="capture.value"]')
    assert custom.is_visible()
    custom.fill("eq8'hA5")
    capture.select_option("eq1'bR")
    assert not custom.is_visible()
    capture.select_option('custom')
    assert custom.input_value() == "eq8'hA5"
    assert page.evaluate('draft.channels[0].capture.value') == "eq8'hA5"
    saved = out / 'SYNTHETIC_controls_saved.yaml'
    page.locator('#profileTarget').fill(str(saved))
    page.locator('#savePathBtn').click()
    page.wait_for_function('!busy&&!polling&&cfg.profile_path.endsWith("SYNTHETIC_controls_saved.yaml")')
    persisted = yaml.safe_load(saved.read_text(encoding='utf-8'))
    assert persisted['channels'][0]['capture']['value'] == "eq8'hA5"
    assert persisted['channels'][1]['capture']['value'] == "eq1'bR"
    page.reload()
    page.wait_for_function('cfg&&!busy&&!polling')
    page.locator('#autoRefresh').uncheck()
    page.locator('#profilePanel').evaluate('(n)=>n.open=true')
    assert first.locator('select[data-key="capture.value"]').input_value() == 'custom'
    assert first.locator('[data-custom-value="capture.value"]').input_value() == "eq8'hA5"
    cases.append(dict(case='V04_presets_and_custom_roundtrip_without_sentinel_or_cross_channel_overwrite',status='PASS'))
    page.screenshot(path=str(out / 'conditions_SYNTHETIC.png'), full_page=True)
    def gates(section, kind, enabled):
        for key in (kind+'.probe', kind+'.value'):
            assert section.locator('[data-key="'+key+'"]').is_enabled() == enabled, (kind,key,enabled)
        probe = section.locator('[data-key="'+kind+'.probe"]')
        assert probe.locator('..').locator('.combo-toggle').is_enabled() == enabled, 'Disabled probe arrow must also be disabled'
        choice = section.locator('[data-key="'+kind+'.value"]')
        assert section.locator('[data-custom-value="'+kind+'.value"]').is_enabled() == (enabled and choice.input_value()=='custom')
        if kind=='capture':
            assert section.locator('[data-key="capture.condition"]').is_enabled() == enabled
    gates(first,'trigger',False)
    gates(first,'capture',True)
    gates(configs.nth(1),'trigger',False)
    gates(configs.nth(1),'capture',False)
    captured = first.locator('[data-key="capture.probe"]').input_value()
    first.locator('[data-key="capture.mode"]').select_option('continuous')
    gates(first,'capture',False)
    first.locator('[data-key="trigger.mode"]').select_option('value')
    gates(first,'trigger',True)
    gates(configs.nth(1),'trigger',False)
    assert first.locator('[data-key="capture.probe"]').input_value() == captured
    assert first.locator('[data-custom-value="capture.value"]').input_value() == "eq8'hA5"
    before_generation = page.evaluate('cfg.generation')
    first.locator('[data-key="ila_sample_rate_hz"]').fill('-1')
    page.locator('#applyProfileBtn').click()
    page.wait_for_function('!busy&&!polling')
    assert page.evaluate('cfg.generation') == before_generation
    gates(first,'trigger',True)
    gates(first,'capture',False)
    gates(configs.nth(1),'trigger',False)
    first.locator('[data-key="ila_sample_rate_hz"]').fill('4.096')
    for button in ('#applyProfileBtn','#saveProfileBtn','#reloadProfileBtn'):
        page.locator(button).click()
        page.wait_for_function('!busy&&!polling')
        gates(first,'trigger',True)
        gates(first,'capture',False)
        gates(configs.nth(1),'trigger',False)
        gates(configs.nth(1),'capture',False)
    for count in ('1','2'):
        page.locator('#channelCount').fill(count)
        page.locator('#resizeBtn').click()
        page.wait_for_function('n=>!busy&&!polling&&cfg.profile.active_count===n',arg=int(count))
        gates(first,'trigger',True)
        gates(first,'capture',False)
    first.locator('[data-key="capture.mode"]').select_option('conditional')
    gates(first,'capture',True)
    assert first.locator('[data-key="capture.probe"]').input_value() == captured
    assert first.locator('[data-custom-value="capture.value"]').input_value() == "eq8'hA5"
    first.locator('[data-key="trigger.mode"]').select_option('immediate')
    gates(first,'trigger',False)
    cases.append(dict(case='per_channel_mode_gates_survive_rejection_apply_save_reload_and_resize_without_losing_values',status='PASS'))
    page.screenshot(path=str(out / 'mode_gates_SYNTHETIC.png'), full_page=True)
    starts = []
    page.on('request',lambda r:starts.append(r.url) if '/api/scope/capture/start' in r.url else None)
    page.locator('#refreshMs').fill('250')
    page.locator('#refreshMs').dispatch_event('change')
    page.locator('#autoRefresh').check()
    page.wait_for_function('!busy&&!polling&&[...cards.values()].every(c=>c.status&&c.view)')
    page.locator('#stopBtn').click()
    page.wait_for_function('!busy&&!polling&&frozen')
    assert not page.locator('#autoRefresh').is_checked(), 'Frozen display must not claim auto refresh is enabled'
    shown = page.evaluate('[...cards.values()].map(c=>({frame:c.status.source_frame_id,plot:ce(c,"plot").src,table:ce(c,"mt").textContent}))')
    replacement = out / 'SYNTHETIC_next.csv'
    write_synthetic(replacement,bins=(96,-192))
    replacement.replace(csv)
    page.wait_for_timeout(650)
    assert shown == page.evaluate('[...cards.values()].map(c=>({frame:c.status.source_frame_id,plot:ce(c,"plot").src,table:ce(c,"mt").textContent}))')
    page.locator('#autoRefresh').check()
    page.wait_for_function('!frozen&&[...cards.values()].every(c=>c.status&&c.view)&&[...cards.values()][0].status.main_freq_hz===96000&&[...cards.values()][1].status.main_freq_hz===-192000',timeout=15000)
    assert all(a['frame']!=b for a,b in zip(shown,page.evaluate('[...cards.values()].map(c=>c.status.source_frame_id)')))
    assert page.locator('#resumeAutoBtn').is_hidden()
    assert page.evaluate('[...cards.values()].every(c=>c.node.dataset.frameToken===c.status.frame_token&&ce(c,"plot").dataset.frameToken===c.status.frame_token&&ce(c,"mt").dataset.frameToken===c.status.frame_token&&c.view.frame_token===c.status.frame_token)')
    # Global resume must NOT silently unlock a deliberately pinned channel.
    page.locator('.channel-card').first.locator('[data-el=lockBtn]').click()
    pinned = page.locator('.channel-card').first.get_attribute('data-frame-token')
    page.locator('#autoRefresh').uncheck()
    write_synthetic(replacement,bins=(128,-256))
    replacement.replace(csv)
    page.locator('#autoRefresh').check()
    page.wait_for_function('[...cards.values()][1].status.main_freq_hz===-256000',timeout=15000)
    assert page.locator('.channel-card').first.get_attribute('data-frame-token') == pinned
    assert page.evaluate('[...cards.values()][0].locked')
    page.locator('.channel-card').first.locator('[data-el=latestBtn]').click()
    page.wait_for_function('[...cards.values()][0].status.main_freq_hz===128000',timeout=15000)
    assert not starts, 'Resuming display must never restart capture/JTAG'
    page.locator('#autoRefresh').uncheck()
    page.wait_for_function('!busy&&!polling')
    page.locator('#profilePanel').evaluate('(n)=>n.open=false')
    cases.append(dict(case='freeze_then_auto_resume_commits_new_frames_for_all_channels_without_starting_capture_or_unlocking_pinned_channel',status='PASS'))
    page.screenshot(path=str(out / 'resumed_frames_SYNTHETIC.png'), full_page=True)
    return cases


def main():
    from playwright.sync_api import sync_playwright
    from ila_scope.tests.multi_support import fixture
    from ila_scope.tests.test_scope_profile import from_project
    from ila_scope.scope_profile import ProfileOwner,derive_project
    from ila_scope.tests.scope_browser_acceptance import serve
    ap=argparse.ArgumentParser();ap.add_argument('--output',required=True)
    out=Path(ap.parse_args().output).resolve();out.mkdir(parents=True,exist_ok=False)
    report=dict(status='RUNNING',cases=[],page_errors=[],fixture='SYNTHETIC OFFLINE; NO HARDWARE',expected=3)
    try:
        with fixture(count=2) as (_,multi,_):
            doc=from_project(multi.project);multi.apply(derive_project(doc));multi.profile_owner=ProfileOwner(multi,doc)
            with serve(multi) as base,sync_playwright() as pw:
                browser=pw.chromium.launch(headless=True)
                try:
                    page=browser.new_page(viewport=dict(width=1550,height=1000))
                    page.on('pageerror',lambda e:report['page_errors'].append(str(e)))
                    exercise(page,base,out,report['cases'])
                    assert not multi.owner_status()['busy']
                finally:browser.close()
        assert len(report['cases'])==report['expected'] and not report['page_errors']
        report.update(status='PASS',cleanup=True)
    except BaseException as exc:report.update(status='FAIL',error=f'{type(exc).__name__}: {exc}',traceback=traceback.format_exc())
    finally:
        (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        print(json.dumps(report,ensure_ascii=False),flush=True)
    raise SystemExit(0 if report['status']=='PASS' else 1)

if __name__=='__main__':main()
