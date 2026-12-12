"""Run the real Scope and Multi viewers without native cloning or secure HTTP."""
from pathlib import Path
import yaml
from playwright.sync_api import sync_playwright, expect
from ila_scope.tests.multi_support import fixture
from ila_scope.tests.test_scope_profile import from_project
from ila_scope.scope_profile import ProfileOwner, derive_project
from ila_scope.tests.scope_browser_acceptance import serve

BROWSER_ARGS = ['--host-resolver-rules=MAP ila-scope.test 127.0.0.1', '--no-proxy-server']


def open_compat(browser, base):
    page = browser.new_page()
    page.add_init_script('delete window.structuredClone')
    page.goto(base.replace('127.0.0.1','ila-scope.test'))
    assert page.evaluate("!isSecureContext && typeof structuredClone==='undefined' && typeof crypto.randomUUID==='undefined'")
    return page


def scope_case(browser, base, profile_path, channels=2):
    page = open_compat(browser, base)
    errors = []
    page.on('pageerror', lambda err:errors.append(str(err)))
    try:
        page.wait_for_function("document.querySelector('.short-status')?.textContent.includes('MSPS') || document.querySelector('#message').textContent.includes('structuredClone')",timeout=15000)
        assert 'structuredClone' not in page.locator('#message').text_content(), page.locator('#message').text_content()
        expect(page.locator('.channel-card')).to_have_count(channels)
        page.locator('#autoRefresh').uncheck()
        page.locator('#profilePanel').evaluate('(n)=>n.open=true')
        with page.expect_response(lambda r:r.url.endswith('/api/scope/profile/save') and r.request.method=='POST') as response:
            page.locator('#saveProfileBtn').click()
        assert response.value.ok, response.value.text()
        saved = yaml.safe_load(Path(profile_path).read_text(encoding='utf8'))
        assert saved['active_count']==channels
        page.wait_for_function('!busy&&!polling')
        generation=page.evaluate('cfg.generation')
        page.locator('.channel-config').first.locator('[data-key=points]').fill('')
        page.locator('#channelCount').fill(str(channels+2))
        page.locator('#resizeBtn').click()
        expect(page.locator('.channel-config')).to_have_count(channels+2,timeout=5000)
        ids=page.evaluate('draft.channels.map(c=>c.id)')
        assert len(ids)==len(set(ids))==channels+2 and page.evaluate('cfg.generation')==generation
        assert yaml.safe_load(Path(profile_path).read_text(encoding='utf8'))==saved and not errors, errors
        print('PASS_SCOPE load/render/save/resize (no clone, ordinary HTTP)',flush=True)
    finally:page.close()


def multi_case(browser,base):
    page=open_compat(browser,base)
    try:
        page.wait_for_function("document.querySelector('#message').textContent.includes('structuredClone') || typeof draft==='object' && draft?.sources?.length",timeout=12000)
        assert 'structuredClone' not in page.locator('#message').text_content(),page.locator('#message').text_content()
        page.locator('#autoRefresh').uncheck()
        count=page.evaluate('draft.sources.length')
        page.locator('#addSource').evaluate('(n)=>n.click()')
        page.wait_for_function('n=>draft.sources.length===n',arg=count+1,timeout=5000)
        ids=page.evaluate('draft.sources.map(s=>s.id)')
        assert len(ids)==len(set(ids))==count+1
        print('PASS_MULTI load/add source (no clone, ordinary HTTP)',flush=True)
    finally:page.close()


if __name__=='__main__':
    with sync_playwright() as pw, fixture(count=2) as (_,m,_):
        browser=pw.chromium.launch(args=BROWSER_ARGS)
        try:
            with serve(m) as base:multi_case(browser,base)
            doc=from_project(m.project);m.apply(derive_project(doc));m.profile_owner=ProfileOwner(m,doc)
            with serve(m) as base:scope_case(browser,base,m.profile_owner.path)
        finally:browser.close()
