"""Real Chromium/HTTP configuration-flow tests, shared with native EXE checks."""
import argparse
import json
from pathlib import Path
import traceback


def exercise(page, base, out, cases=None):
    cases = [] if cases is None else cases
    page.goto(base)
    page.wait_for_function('cfg&&!busy&&!polling')
    page.locator('#autoRefresh').uncheck()
    page.locator('#profilePanel').evaluate('(n)=>n.open=true')
    hidden_before = page.evaluate('structuredClone(cfg.profile.channels.slice(cfg.profile.active_count))')
    configs = page.locator('.channel-config')
    configs.nth(0).locator('[data-key=ila_sample_rate_hz]').fill('61.44')
    configs.nth(1).locator('[data-key=ila_sample_rate_hz]').fill('19.2')
    for index, value in enumerate(('2', '4')):
        page.locator('.analysis-box').nth(index).locator('[data-a=decimation]').fill(value)
    page.locator('#applyProfileBtn').click()
    page.wait_for_function('!busy&&!polling&&cfg.profile.channels[0].ila_sample_rate_hz===61440000')
    assert not page.evaluate('cfg.profile.common.setup_required')
    values = page.locator('[data-a=config_fs]').evaluate_all('(ns)=>ns.map(n=>Number(n.value))')
    assert values == [30.72, 4.8], ('Configured Fs must appear before any frame', values)
    assert page.locator('[data-a=fs]').evaluate_all('(ns)=>ns.map(n=>n.value)') == ['', '']
    assert page.evaluate('[...cards.values()].every(c=>!c.status)')
    cases.append(dict(case='explicit_apply_shows_independent_configured_Fs_without_claiming_a_frame', status='PASS'))
    page.screenshot(path=str(out / 'configured_no_frame_SYNTHETIC.png'), full_page=True)
    # Draft edits and rejected values cannot masquerade as applied configuration.
    configs.nth(0).locator('[data-key=ila_sample_rate_hz]').fill('122.88')
    assert float(page.locator('[data-a=config_fs]').first.input_value()) == 30.72
    configs.nth(0).locator('[data-key=ila_sample_rate_hz]').fill('-1')
    generation = page.evaluate('cfg.generation')
    page.locator('#applyProfileBtn').click()
    page.wait_for_function('!busy&&!polling')
    assert page.evaluate('cfg.generation') == generation
    assert float(page.locator('[data-a=config_fs]').first.input_value()) == 30.72
    assert configs.nth(0).locator('[data-key=ila_sample_rate_hz]').input_value() == '-1'
    configs.nth(0).locator('[data-key=ila_sample_rate_hz]').fill('122.88')
    page.locator('#applyProfileBtn').click()
    page.wait_for_function('!busy&&!polling&&cfg.profile.channels[0].ila_sample_rate_hz===122880000')
    assert [float(x) for x in page.locator('[data-a=config_fs]').evaluate_all('(ns)=>ns.map(n=>n.value)')] == [61.44, 4.8]
    cases.append(dict(case='unapplied_and_invalid_Fs_do_not_replace_accepted_values_and_retry_preserves_other_channel', status='PASS'))
    box = page.locator('.analysis-box').first
    box.locator('[data-a=decimation]').fill('auto')
    box.locator('.apply-analysis').click()
    page.wait_for_function("!busy&&!polling&&cfg.profile.channels[0].decimation==='auto'")
    assert box.locator('[data-a=config_fs]').input_value() == ''
    assert '待新帧判定' in box.locator('[data-a=config_fs]').get_attribute('placeholder')
    assert box.locator('[data-a=fs]').input_value() == ''
    assert float(page.locator('[data-a=config_fs]').nth(1).input_value()) == 4.8
    box.locator('[data-a=decimation]').fill('4')
    box.locator('.apply-analysis').click()
    page.wait_for_function('!busy&&!polling&&cfg.profile.channels[0].decimation===4')
    assert float(box.locator('[data-a=config_fs]').input_value()) == 30.72
    cases.append(dict(case='auto_without_frame_is_unknown_and_numeric_D_updates_only_its_configured_Fs', status='PASS'))
    starts = []
    page.on('request', lambda r: starts.append(r.url) if '/api/scope/capture/start' in r.url else None)
    q = configs.nth(1).locator('[data-key="probes.q.column"]')
    original_q = q.input_value()
    q.fill('')
    page.locator('#applyProfileBtn').click()
    page.wait_for_function('!busy&&!polling&&cfg.profile.common.setup_required')
    assert '通道 2' in page.locator('#configurationState').inner_text()
    assert 'Q 列' in page.locator('#configurationState').inner_text()
    page.locator('#captureNBtn').click()
    page.wait_for_function('!busy&&!polling')
    assert 'Q 列' in page.locator('#message').inner_text()
    assert not starts
    page.screenshot(path=str(out / 'missing_field_SYNTHETIC.png'), full_page=True)
    q.fill(original_q)
    page.locator('#applyProfileBtn').click()
    page.wait_for_function('!busy&&!polling&&!cfg.profile.common.setup_required')
    cases.append(dict(case='incomplete_nonfirst_channel_is_named_and_no_capture_request_escapes', status='PASS'))
    page.locator('#profilePanel .manual-path').evaluate('(n)=>n.open=true')
    saved = out / 'one_saved.yaml'
    page.locator('#profileTarget').fill(str(saved))
    page.locator('#savePathBtn').click()
    page.wait_for_function('!busy&&!polling&&cfg.profile_path.endsWith("one_saved.yaml")')
    import yaml
    accepted = yaml.safe_load(saved.read_text(encoding='utf-8'))
    assert not accepted['common']['setup_required']
    assert [c['ila_sample_rate_hz'] for c in accepted['channels'][:2]] == [122880000, 19200000]
    assert [c['decimation'] for c in accepted['channels'][:2]] == [4, 4]
    assert accepted['channels'][2:] == hidden_before
    page.reload()
    page.wait_for_function('cfg&&!busy&&!polling')
    page.locator('#autoRefresh').uncheck()
    assert [float(x) for x in page.locator('[data-a=config_fs]').evaluate_all('(ns)=>ns.map(n=>n.value)')] == [30.72, 4.8]
    assert page.locator('[data-a=fs]').evaluate_all('(ns)=>ns.map(n=>n.value)') == ['', '']
    cases.append(dict(case='one_Profile_save_and_browser_reload_preserve_confirmation_and_Fs_before_first_frame', status='PASS'))
    # Exercise actual parser/PNG commits separately, never synthetic "live" publication.
    from ila_scope.tests.multi_support import write_synthetic
    csv_path = out / 'SYNTHETIC_shared.csv'
    write_synthetic(csv_path)
    offline = page.evaluate('structuredClone(cfg.profile)')
    for c in offline['channels']:
        c.update(mode='offline', csv_path=str(csv_path), ila_sample_rate_hz=4096000, decimation=1)
    target = out / 'SYNTHETIC_offline.yaml'
    target.write_text(yaml.safe_dump(offline), encoding='utf-8')
    page.locator('#profilePanel').evaluate('(n)=>n.open=true')
    page.locator('#profilePanel .manual-path').evaluate('(n)=>n.open=true')
    page.locator('#profileTarget').fill(str(target))
    page.locator('#openPathBtn').click()
    page.wait_for_function('!busy&&!polling&&[...cards.values()].every(c=>c.status&&c.view)', timeout=60000)
    assert [float(x) for x in page.locator('[data-a=config_fs]').evaluate_all('(ns)=>ns.map(n=>n.value)')] == [4.096, 4.096]
    assert [float(x) for x in page.locator('[data-a=fs]').evaluate_all('(ns)=>ns.map(n=>n.value)')] == [4.096, 4.096]
    box = page.locator('.analysis-box').first
    box.locator('[data-a=decimation]').fill('2')
    box.locator('.apply-analysis').click()
    page.wait_for_function("!busy&&!polling&&cards.get('channel1').status?.decimation===2", timeout=60000)
    assert float(box.locator('[data-a=fs]').input_value()) == 2.048
    assert float(box.locator('[data-a=config_fs]').input_value()) == 2.048
    assert float(page.locator('[data-a=fs]').nth(1).input_value()) == 4.096
    assert not starts
    page.locator('#profilePanel').evaluate('(n)=>n.open=false')
    page.screenshot(path=str(out / 'actual_frame_Fs_SYNTHETIC.png'), full_page=True)
    cases.append(dict(case='real_offline_frames_fill_frame_Fs_separately_and_per_channel_D_remains_independent', status='PASS'))
    return cases


def main():
    from playwright.sync_api import sync_playwright
    from ila_scope.tests.multi_support import fixture
    from ila_scope.tests.test_scope_profile import from_project
    from ila_scope.scope_profile import ProfileOwner, derive_project
    from ila_scope.tests.scope_browser_acceptance import serve
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', required=True)
    out = Path(ap.parse_args().output).resolve()
    out.mkdir(parents=True, exist_ok=False)
    report = dict(status='RUNNING', cases=[], page_errors=[], fixture='SYNTHETIC; NO HARDWARE')
    try:
        with fixture(count=2, live=True) as (_, multi, _):
            doc = from_project(multi.project)
            doc['common']['setup_required'] = True
            multi.apply(derive_project(doc))
            multi.profile_owner = ProfileOwner(multi, doc)
            with serve(multi) as base, sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True)
                try:
                    page = browser.new_page(viewport=dict(width=1550, height=1000))
                    page.on('pageerror', lambda e: report['page_errors'].append(str(e)))
                    exercise(page, base, out, report['cases'])
                    assert not multi.owner_status()['busy']
                finally:
                    browser.close()
        assert len(report['cases']) == 6
        report.update(status='PASS', cleanup=True, expected=6)
        assert not report['page_errors']
    except BaseException as exc:
        report.update(status='FAIL', error=f'{type(exc).__name__}: {exc}', traceback=traceback.format_exc())
    finally:
        (out / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False), flush=True)
    raise SystemExit(0 if report['status'] == 'PASS' else 1)


if __name__ == '__main__':
    main()
