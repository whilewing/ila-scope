"""Real Chromium + application handler project-switch regression; offline only.

Run separately from all-suite, using the existing fixture_server and TclFixture.
The report distinguishes a fixture/dependency failure from a product assertion.
"""
import argparse
import csv
import io
import json
from pathlib import Path
import shutil
import socket
from urllib.parse import urlparse
from unittest.mock import patch

from ila_scope.tests.test_capture_stability import FakeProc, TclFixture
from ila_scope.tests.test_usability_api import fixture_server
from ila_scope.tests import live_avg_support as S
from ila_scope.app import design_identity


def publish_session(state):
    """Run the actual Supervisor-generated Tcl with fake vendor commands."""
    rows=list(csv.reader(Path(state.csv_path).read_text().splitlines()))
    # Existing browser CSV has Sample in Buffer, I, Q. Add the vendor window
    # and trigger columns for the real pre-publication capture validation.
    stream=io.StringIO();writer=csv.writer(stream)
    writer.writerow([rows[0][0],'Sample in Window','TRIGGER',*rows[0][1:]])
    writer.writerow(['UNSIGNED','UNSIGNED','UNSIGNED','HEX','HEX'])
    for row in rows[2:]:writer.writerow([row[0],row[0],int(row[0]=='16'),*row[1:]])
    tcl=TclFixture()
    try:
        assert tcl.eval('set csv_contents {'+stream.getvalue()+'}')[0]==0
        rc,text=tcl.eval(state.supervisor.tcl_path.read_text())
        assert text=='__FAKE_EXIT__0',(rc,text,tcl.stdout)
        for line in tcl.stdout:state.supervisor.feed_log_line(line)
        # This fixture's poll() reads rc; completion remains the Supervisor's
        # own DONE_FRAMES + published-count + natural-exit decision.
        assert isinstance(state.supervisor.proc, FakeProc)
        state.supervisor.proc.rc=0
        assert state.supervisor.status()['state']=='IDLE'
    finally:
        tcl.close();shutil.rmtree(tcl.work)


def main():
    from playwright.sync_api import sync_playwright
    ap=argparse.ArgumentParser();ap.add_argument('--output',required=True);args=ap.parse_args()
    out=Path(args.output);out.mkdir(parents=True,exist_ok=False)
    report={'status':'NOT_RUN','expected_checks':8,'checks':[],'page_errors':[],
            'hardware':'NOT_RUN','browser_launched':False,'cleanup':{}}
    def record(name):
        report['checks'].append(name);print('BROWSER_PASS',name,flush=True)
    server_port=fixture_root=None
    try:
        with fixture_server() as (state,base,root), sync_playwright() as pw:
            server_port=int(base.rsplit(':',1)[1])
            fixture_root=root
            # Inject the existing synthetic QPSK fixture before any frame is
            # adopted. This is fixture initialization, not a Profile switch.
            S.configure_state(state)
            samples=S.quantize(S.qam_waveform())
            state.profile['points']=len(samples)
            state._design_identity=design_identity(state.profile)
            S.write_frame_csv(state.csv_path,samples)
            browser=pw.chromium.launch(headless=True)
            report['browser_launched']=True
            try:
                page=browser.new_page(viewport={'width':1440,'height':1100})
                page.on('pageerror',lambda e:report['page_errors'].append(str(e)))
                network=[];page.on('request',lambda r:network.append(urlparse(r.url).path))
                state.supervisor.launcher=lambda *args:FakeProc()
                state.supervisor.start_tailer=lambda:None
                with patch('ila_scope.app.hw_server_check',return_value={'id':'hw_server','name':'fixture','ok':False,'message':'offline fake hardware','fix':''}):
                    page.goto(base,wait_until='domcontentloaded')
                    page.wait_for_function('committed && !inFlight',timeout=30000)
                    old=page.evaluate('committed.frameToken')
                    page.evaluate("el('autoRefresh').checked=false; if(timer)clearTimeout(timer)")
                    original=Path(state.csv_path).read_bytes()
                    record('project_A_frame_rendered')
                    page.evaluate("el('f_name').value='display name'; saveProf()")
                    page.wait_for_function('committed && !configStale && !inFlight && !profileBusy',timeout=30000)
                    assert state.source_generation==0
                    record('same_identity_ui_save_keeps_data')
                    # Establish a real old-project EVM and Marker snapshot.
                    page.evaluate("el('evmUpdateMode').value='manual';el('evmRate').value='2';el('evmAlpha').value='0.35';el('evmEq').value='0';selectPage('evm');analyzeEvm()")
                    page.wait_for_function('evmCommitted && !evmBusy',timeout=60000)
                    page.evaluate("selectPage('scope');el('measurementF1').value='0';measureFrame()")
                    page.wait_for_function('measurementResult!==null',timeout=30000)
                    page.evaluate('health()')
                    assert page.locator('#ht tr').count()>0, 'establish old-project health before switching'
                    page.evaluate("el('f_ltx').value='project_B.ltx'; saveProf()")
                    page.wait_for_function('!profileBusy && !inFlight',timeout=30000)
                    page.screenshot(path=str(out/'after_switch.png'),full_page=True)
                    assert page.evaluate('committed===null')
                    assert page.locator('#plot').is_hidden()
                    assert page.locator('#evmResults').is_hidden()
                    assert page.locator('#measurementResults').is_hidden()
                    assert '等待' in page.locator('#plotState').inner_text()
                    assert page.locator('#ht tr').count()==0, 'old-project health rows must be revoked'
                    assert '等待' in page.locator('#healthSummary').inner_text()
                    assert '待检查' in page.locator('#healthBadge').inner_text()
                    assert Path(state.csv_path).read_bytes()==original
                    record('project_B_wait_hides_old_plot_evm_marker_retains_csv')
                    boundary=len(network)
                    page.evaluate('go();analyzeEvm();measureFrame()');page.wait_for_function('!inFlight')
                    assert '/api/view' not in network[boundary:]
                    assert '/api/evm/start' not in network[boundary:]
                    record('waiting_never_submits_old_frame_to_view_or_evm')
                    page.evaluate("el('nframes').value='1';capN()")
                    state.supervisor.feed_log_line('ERROR: [Labtoolstcl 44-156] CONTROL.CAPTURE_MODE is read-only')
                    page.evaluate('go()');page.wait_for_function('!inFlight')
                    assert '44-156' in page.locator('#info').inner_text()
                    assert page.evaluate('committed===null')
                    record('capture_failure_actionable_before_first_frame')
                    page.evaluate('capStop()')
                    page.evaluate("el('nframes').value='1';capN()")
                    publish_session(state)
                    page.evaluate("el('autoRefresh').checked=false;if(timer)clearTimeout(timer);go()")
                    page.wait_for_function('committed && !configStale && !inFlight',timeout=30000)
                    assert page.evaluate('committed.frameToken')!=old
                    assert page.locator('#plot').is_visible()
                    page.evaluate("selectPage('evm');analyzeEvm()")
                    page.wait_for_function('evmCommitted && !evmBusy',timeout=60000)
                    assert page.evaluate('evmCommitted.metadata.frame_token')==page.evaluate('committed.frameToken')
                    page.evaluate("selectPage('scope')")
                    page.screenshot(path=str(out/'fresh_session.png'),full_page=True)
                    record('generated_tcl_current_session_publication_resumes_plot')
                    fresh=page.evaluate('committed.frameToken')
                    Path(state.csv_path).write_text('unrelated shared writer\n')
                    page.evaluate('go()');page.wait_for_function('!inFlight')
                    assert page.evaluate('committed.frameToken')==fresh
                    record('unrelated_shared_writer_cannot_replace_current_frame')
                    assert not report['page_errors'],report['page_errors']
                    record('no_page_errors')
                    report.update(status='PASS',old_frame=old,fresh_frame=fresh,requests=network)
            finally:
                browser.close();report['cleanup']['browser_closed']=True
    except BaseException as exc:
        report.update(status='FAIL' if report['browser_launched'] else 'NOT_RUN',error=repr(exc))
        raise
    finally:
        # The fixture_server context has unwound even when a check raises.
        # Record observed cleanup facts; do not claim an unobserved thread join.
        cleanup_errors=[]
        if fixture_root is not None:
            removed=not fixture_root.exists()
            report['cleanup']['temporary_directory_removed']=removed
            if not removed:cleanup_errors.append('fixture temporary directory remains')
        if server_port is not None:
            try:
                with socket.socket() as probe:
                    probe.settimeout(1)
                    released=probe.connect_ex(('127.0.0.1',server_port))!=0
                report['cleanup']['port_released']=released
                if not released:cleanup_errors.append('fixture HTTP port still listening')
            except OSError as exc:
                cleanup_errors.append('port cleanup check failed: '+repr(exc))
        report['cleanup']['errors']=cleanup_errors
        if cleanup_errors:report['status']='FAIL'
        report['executed_checks']=len(report['checks'])
        (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        if cleanup_errors and 'error' not in report:
            raise AssertionError('; '.join(cleanup_errors))
    print(json.dumps(report,ensure_ascii=False))


if __name__=='__main__':
    main()
