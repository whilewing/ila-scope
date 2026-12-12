"""Real HTTP/Chromium regressions for V0.5 UI review; synthetic only."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import traceback

from ila_scope.scope_profile import ProfileOwner, derive_project
from ila_scope.tests.multi_support import fixture
from ila_scope.tests.multi_scan_support import install_scan_fixture
from ila_scope.tests.scope_browser_acceptance import serve
from ila_scope.tests.test_scope_profile import from_project


def main():
    from playwright.sync_api import sync_playwright
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', required=True)
    out = Path(parser.parse_args().output)
    out.mkdir(parents=True, exist_ok=False)
    report = dict(status='RUNNING', fixture='SYNTHETIC; NO HARDWARE', cases=[], page_errors=[])
    try:
        with fixture(count=1) as (root, multi, _):
            ltx, scanner = install_scan_fixture(root, multi)
            doc = from_project(multi.project)
            multi.apply(derive_project(doc))
            multi.profile_owner = ProfileOwner(multi, doc)
            with serve(multi) as base, sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True)
                try:
                    page = browser.new_page(viewport=dict(width=1550, height=1100))
                    page.on('pageerror', lambda error: report['page_errors'].append(str(error)))
                    page.goto(base)
                    page.wait_for_function('cfg&&!busy')
                    page.locator('#autoRefresh').uncheck()
                    page.locator('#profilePanel').evaluate('(n)=>n.open=true')
                    transport = page.locator('#commonConfig [data-key=jtag_freq_hz]')
                    assert transport.evaluate("n=>!!n.closest('details')?.classList.contains('jtag-settings')"), 'JTAG is an advanced transport setting, not Fs'
                    assert page.locator('.jtag-settings').get_attribute('open') is None
                    page.locator('#commonConfig [data-key=ltx]').fill(str(ltx))
                    page.locator('#scanBtn').click()
                    page.wait_for_function('!busy&&scanData?.scan?.cores.length===2')
                    for key in ('jtag_serial', 'device'):
                        identity = page.locator('#commonConfig [data-key=' + key + ']')
                        group = identity.locator('..')
                        group.locator('.combo-toggle').click()
                        group.locator('[role=option]').first.click()
                        assert page.evaluate('!!validScan()'), 'Completing the actual scanned target must preserve candidates'
                    report['cases'].append(dict(case='complete_actual_scanned_serial_and_device_without_rescan', status='PASS'))
                    page.locator('#confirmScanBtn').click()
                    core = page.locator('#channelConfigs [data-key=ila_name]')
                    core.fill('hw_ila_9')
                    core.press('Tab')
                    target = root / 'SYNTHETIC_saved.yaml'
                    page.locator('.manual-path').evaluate('(n)=>n.open=true')
                    page.locator('#profileTarget').fill(str(target))
                    page.locator('#savePathBtn').click()
                    page.wait_for_function("!busy&&cfg.profile_path.endsWith('SYNTHETIC_saved.yaml')")
                    assert target.is_file()
                    group = page.locator('#channelConfigs [data-key="probes.i.column"]').locator('..')
                    group.locator('.combo-toggle').click()
                    values = group.locator('[role=option]').evaluate_all('(ns)=>ns.map(n=>n.dataset.value)')
                    assert 'a_i[31:16]' in values, ('Saved Profile lost scan candidates', values)
                    assert not page.evaluate('acquisitionDirty')
                    assert len(scanner.calls) == 1
                    report['cases'].append(dict(case='scan_confirm_save_preserves_exact_candidates_and_confirms_draft', status='PASS'))
                    page.screenshot(path=str(out / 'saved_scan_candidates.png'), full_page=True)
                    rate = page.locator('#channelConfigs [data-key=ila_sample_rate_hz]')
                    assert float(rate.input_value()) == doc['channels'][0]['ila_sample_rate_hz'] / 1e6, 'Raw rate must use V0.4 MSPS units'
                    assert 'MSPS' in rate.locator('..').inner_text()
                    for iq in ('i', 'q'):
                        page.locator(f'#channelConfigs [data-key="probes.{iq}.column"]').fill(f'a_{iq}[31:16]')
                    rate.fill('1.000001')
                    assert page.evaluate('draft.channels[0].ila_sample_rate_hz') == 1000001, 'MSPS conversion must not perturb integer Hz'
                    assert page.evaluate('[1000001,2048000.1,61440000.12345679,1.2345678901234567,1e-300,1e300].every(v=>Number(scaleDecimal(scaleDecimal(v,-6),6))===v)'), 'Decimal text shift must preserve original Hz, including fractional and exponent notation'
                    page.locator('#saveProfileBtn').click()
                    page.wait_for_function('!busy&&cfg.profile.channels[0].ila_sample_rate_hz===1000001')
                    assert multi.profile_owner.document['channels'][0]['ila_sample_rate_hz'] == 1000001
                    assert rate.input_value() == '1.000001'
                    rate.fill(rate.input_value())
                    assert page.evaluate('draft.channels[0].ila_sample_rate_hz') == 1000001
                    rate.fill(str(doc['channels'][0]['ila_sample_rate_hz'] / 1e6))
                    report['cases'].append(dict(case='exact_MSPS_Hz_input_save_and_same_value_roundtrip', status='PASS'))
                    page.locator('#channelConfigs [data-key=points]').fill('2048')
                    before_identity = page.evaluate('structuredClone(draft)')
                    for container, key in (('#commonConfig', 'jtag_serial'), ('#commonConfig', 'device'), ('#channelConfigs', 'ila_name')):
                        identity = page.locator(container + ' [data-key=' + key + ']')
                        value = identity.input_value()
                        group = identity.locator('..')
                        group.locator('.combo-toggle').click()
                        group.locator('[role=option]').filter(has_text=value).first.click()
                        assert page.evaluate('!!validScan()'), 'Reselecting current identity must retain scan: ' + key
                        assert page.evaluate('draft') == before_identity, 'Reselecting identity must not clear mapping or reset points: ' + key
                    report['cases'].append(dict(case='same_serial_device_and_core_reselection_preserves_candidates_mapping_and_depth', status='PASS'))
                    assert not page.evaluate('cfg.profile.common.setup_required'), 'Explicit save must confirm a complete configuration'
                    page.locator('#channelCount').fill('2')
                    page.locator('#resizeBtn').click()
                    page.wait_for_function('!busy&&cfg.profile.active_count===2')
                    configs = page.locator('.channel-config')
                    configs.nth(1).locator('[data-key=ila_sample_rate_hz]').fill('12.288')
                    configs.nth(1).locator('[data-key=points]').fill('2048')
                    configs.nth(1).locator('[data-key="capture.mode"]').select_option('conditional')
                    configs.nth(1).locator('[data-key="capture.probe"]').fill('valid_a')
                    for iq in ('i', 'q'):
                        configs.nth(1).locator(f'[data-key="probes.{iq}.column"]').fill(f'b_{iq}[15:0]')
                    page.locator('.analysis-box').nth(1).locator('[data-a=decimation]').fill('2')
                    capture_calls = []
                    original_start = multi.start
                    def capture_boundary(n=0):
                        capture_calls.append(n)
                        return dict(ok=True)
                    multi.start = capture_boundary
                    try:
                        page.locator('#captureNBtn').click()
                        page.wait_for_function('!busy')
                        assert not capture_calls, 'Unconfirmed edits must not reach capture'
                        page.locator('#saveProfileBtn').click()
                        page.wait_for_function('!busy&&!acquisitionDirty&&cfg.profile.channels[1].ila_sample_rate_hz===12288000')
                        assert len(multi.sources) == 2
                        assert multi.profile_owner.document['channels'][0]['ila_sample_rate_hz'] == doc['channels'][0]['ila_sample_rate_hz']
                        assert multi.profile_owner.document['channels'][1]['decimation'] == 2
                        assert not page.locator('#message').inner_text(), 'Successful save must clear stale rejection'
                        page.locator('#confirmScanBtn').click()
                        assert not page.evaluate('acquisitionDirty'), 'Confirming the same scan is not a config edit'
                        page.locator('#nframes').fill('1')
                        page.locator('#captureNBtn').click()
                        page.wait_for_function('!busy')
                        assert capture_calls == [1], capture_calls
                    finally:
                        multi.start = original_start
                    report['cases'].append(dict(case='independent_Fs_D_Capture_MSPS_save_and_real_HTTP_draft_admission_no_hardware', status='PASS'))
                    page.locator('#commonConfig [data-key=device]').fill('SYNTHETIC_OTHER_DEVICE')
                    assert not page.evaluate('validScan()'), 'Real identity change must revoke candidates'
                    report['cases'].append(dict(case='hardware_identity_change_invalidates_previous_scan', status='PASS'))
                finally:
                    browser.close()
        report['cleanup'] = True
        report['status'] = 'PASS' if not report['page_errors'] else 'FAIL'
    except BaseException as error:
        report.update(status='FAIL', error=f'{type(error).__name__}: {error}', traceback=traceback.format_exc())
    finally:
        (out / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False), flush=True)
    raise SystemExit(0 if report['status'] == 'PASS' else 1)


if __name__ == '__main__':
    main()
