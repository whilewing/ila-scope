"""Real TCP/Chromium first-configuration flow; reviewed FixtureScan + synthetic LTX.

Run: /usr/bin/python3.12 -m ila_scope.tests.multi_scan_browser_acceptance --output ../scan_browser
Set TMPDIR and MPLCONFIGDIR under the allowed D: task directory. No hardware,
network mocking, package download or long-lived daemon. All owned resources close.
"""
import argparse
import json
import traceback
from pathlib import Path
from ila_scope.tests.multi_support import fixture
from ila_scope.tests.multi_scan_support import install_scan_fixture


def main():
    from playwright.sync_api import sync_playwright, expect
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True)
    output=Path(parser.parse_args().output);output.mkdir(parents=True,exist_ok=True)
    report=dict(fixture='SYNTHETIC LTX + reviewed FixtureScan; NO HARDWARE',status='RUNNING',cases=[],page_errors=[])
    stage='fixture TCP startup'
    try:
        with fixture(count=1,server=True) as (root,state,base):
            ltx,scanner=install_scan_fixture(root,state);before=state.config()
            with sync_playwright() as pw:
                stage='Chromium startup';browser=pw.chromium.launch(headless=True)
                try:
                    page=browser.new_page(viewport=dict(width=1440,height=1100))
                    page.on('pageerror',lambda e:report['page_errors'].append(str(e)))
                    stage='scan browser assertions';page.goto(base)
                    page.wait_for_function('config!==null&&!busy&&!polling')
                    page.locator('#autoRefresh').uncheck()
                    source=page.locator('.source-config').first
                    field=lambda key:source.locator('[data-key="'+key+'"]')
                    field('ltx').fill(str(ltx));source.locator('.scan').click()
                    page.wait_for_function('!busy&&scanChoices.size===1',timeout=30000)
                    expect(source.locator('.scanInfo')).to_contain_text('SYNTHETIC_SERIAL')
                    expect(source.locator('.scanInfo')).to_contain_text('xc7z045_1')
                    expect(source.locator('.scanInfo')).to_contain_text('SYNTHETIC diagnostic note')
                    assert state.config()==before
                    source.locator('.confirm-scan').click()
                    expect(field('jtag_serial')).to_have_value('SYNTHETIC_SERIAL')
                    expect(field('device')).to_have_value('xc7z045_1')
                    def choose(scope,key,value):
                        inp=scope.locator('[data-key="'+key+'"]')
                        expect(inp).to_have_attribute('role','combobox')
                        wrap=inp.locator('..');wrap.locator('.combo-toggle').click()
                        wrap.locator('.combo-option').filter(has_text=value).first.click()
                    choose(source,'ila_name','hw_ila_9')
                    channel=page.locator('.channel-config').first
                    expect(channel.locator('[data-key="probes.i.column"]')).to_have_value('')
                    expect(channel.locator('[data-key="probes.q.column"]')).to_have_value('')
                    expect(channel.locator('.note')).to_contain_text('ambiguous')
                    choose(channel,'probes.i.column','a_i[31:16]')
                    choose(channel,'probes.q.column','a_q[31:16]')
                    expect(channel.locator('[data-key="probes.i.bits"]')).to_have_value('16')
                    choose(source,'trigger.probe','valid_a');choose(source,'capture.probe','valid_a')
                    # Select another actual core before applying; don't reuse its predecessor's I/Q.
                    choose(source,'ila_name','hw_ila_10')
                    expect(channel.locator('[data-key="probes.i.column"]')).to_have_value('')
                    expect(channel.locator('[data-key="probes.q.column"]')).to_have_value('')
                    expect(field('points')).to_have_value('2048')
                    choose(channel,'probes.i.column','alt_i[7:0]')
                    choose(channel,'probes.q.column','alt_q[7:0]')
                    expect(channel.locator('[data-key="probes.i.bits"]')).to_have_value('8')
                    choose(source,'trigger.probe','valid_b');choose(source,'capture.probe','valid_b')
                    expect(field('ila_sample_rate_hz')).to_have_value('4096000')
                    # One input per editable field; no second select used as a substitute.
                    assert source.locator('select[data-key="ila_name"]').count()==0
                    field('device').fill('other_device')
                    expect(channel.locator('[data-key="probes.i.column"]')).to_have_value('')
                    expect(source.locator('.scanInfo')).to_contain_text('旧候选失效')
                    field('device').fill('xc7z045_1')
                    source.locator('.scan').click();page.wait_for_function('!busy&&scanChoices.size===1')
                    choose(source,'ila_name','hw_ila_10')
                    choose(channel,'probes.i.column','alt_i[7:0]');choose(channel,'probes.q.column','alt_q[7:0]')
                    generation=state.generation
                    page.locator('#apply').click();page.wait_for_function('g=>!busy&&config.generation>g',arg=generation)
                    assert state.project['sources'][0]['ila_name']=='hw_ila_10'
                    assert state.project['channels'][0]['probes']['i']==dict(column='alt_i[7:0]',bits=8)
                    assert state.project['sources'][0]['ila_sample_rate_hz']==4096000
                    assert len(scanner.calls)==2
                    assert all(not s.supervisor._session_id for s in state.sources.values())
                    assert not report['page_errors'],report['page_errors']
                    page.screenshot(path=str(output/'first_scan_SYNTHETIC.png'),full_page=True)
                    report.update(status='PASS',cases=['draft scan diagnostics and explicit identity confirmation','editable exact core/IQ/probe choices and no ambiguous autopick','core and identity invalidation; Fs unchanged; apply without capture'])
                finally:browser.close()
        report['cleanup']=True
    except Exception as exc:
        report.update(status='BLOCKED_ENVIRONMENT' if stage in ('fixture TCP startup','Chromium startup') else 'FAIL',stage=stage,error=f'{type(exc).__name__}: {exc}',traceback=traceback.format_exc(),cleanup=True)
    (output/'scan_browser_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps(report,ensure_ascii=False,indent=2))
    raise SystemExit(0 if report['status']=='PASS' else 1)

if __name__=='__main__':main()
