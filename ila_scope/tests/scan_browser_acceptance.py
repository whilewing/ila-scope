"""Real Chromium/HTTP acceptance of the hardware-scan workflow. Offline fixture only.

The scan "process" is ``browser_fixture.FixtureScan`` (installed as
``AppState.scan_runner`` inside the fixture child): no Vivado, JTAG, board or user
process is ever touched, and the real ``/api/scan`` handler, ``run_scan``, Tcl
renderer and parser all run. Scripted results and the in-flight barrier are driven
through ``/_fixture/action``; every barrier is released in ``finally``.

Usage: python -m ila_scope.tests.scan_browser_acceptance --output DIR
"""
from __future__ import annotations

import argparse
import hashlib
import json
import threading
import time
import traceback
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import yaml
from playwright.sync_api import sync_playwright

from ila_scope.tests.test_scan_workflow import TARGET, TARGET_B, make_log
from ila_scope.tests.test_usability_api import fixture_profile
from ila_scope.tests.transient_browser_acceptance import Ctx, Fixture

ROOT = Path(__file__).resolve().parents[2]
SOURCES = ("ila_scope/app.py", "ila_scope/ui.py", "ila_scope/scan.py", "ila_scope/scan_tcl.py",
           "ila_scope/tests/browser_fixture.py", "ila_scope/tests/test_scan_workflow.py",
           "ila_scope/tests/scan_browser_acceptance.py")
FIXTURE_CORE = (("hw_ila_2", 5120, (("fixture_i[15:0]", 16), ("fixture_q[15:0]", 16), ("rx_valid", 1))),)
TWO_PAIRS = (("hw_ila_2", 5120, (("rx0_i[15:0]", 16), ("rx0_q[15:0]", 16),
                                 ("rx1_i[15:0]", 16), ("rx1_q[15:0]", 16), ("rx_valid", 1))),)


def binding():
    return {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in SOURCES}


def http(base, path, data=None):
    req = urllib.request.Request(base + path, data=urllib.parse.urlencode(data).encode() if data is not None else None)
    try:
        response = urllib.request.urlopen(req, timeout=20)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        return response.status, json.loads(response.read())


class ScanBrowserTests(unittest.TestCase):
    ctx = None

    # ------------------------------------------------------------ plumbing ---
    def setUp(self):
        self.ctx.current_case = self.id()
        self.threads = []
        self.page = self.ctx.new_page()
        self.page.evaluate("document.getElementById('profilePanel').open=true")
        self.original_path = self.page.evaluate("el('profilePath').value")

    def tearDown(self):
        problems = []
        try:
            self.act(action="scan_release")
            self.act(action="scan_tree_gone")  # a case may leave the fake tree "unconfirmed"; cleanup says it is gone
            for thread in self.threads:
                thread.join(15)
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and self.info()["scan"]["active"]:
                time.sleep(0.05)
            if self.info()["scan"]["active"]:
                problems.append("scan gate still closed after the case")
            if self.info()["capture"]["state"] != "IDLE":
                http(self.ctx.base, "/api/capture/stop", {})
            if self.page.evaluate("el('profilePath').value") != self.original_path:
                http(self.ctx.base, "/api/profile/open", {"path": self.original_path})
        finally:
            self.ctx.close_page(self.page)
        self.assertEqual(self.page.log.errors, [])
        self.assertEqual(problems, [])

    def act(self, **fields):
        return http(self.ctx.base, "/_fixture/action", fields)[1]

    def info(self):
        return http(self.ctx.base, "/_fixture/info")[1]

    def script(self, stdout, stderr="", returncode=0):
        self.act(action="scan_script", stdout=stdout, stderr=stderr, returncode=str(returncode))

    def hold(self):
        self.act(action="scan_hold")

    def wait_entered(self):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if self.act(action="scan_entered")["entered"]:
                return
            time.sleep(0.05)
        self.fail("scan never reached the (fake) process boundary")

    def settle(self):
        """Server scan gate closed again and the page is no longer busy."""
        self.page.wait_for_function("!scanBusy")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and self.info()["scan"]["active"]:
            time.sleep(0.05)
        self.assertIsNone(self.info()["scan"]["active"])

    def fill(self, **values):
        for key, value in values.items():
            self.page.locator("#f_" + key).fill(str(value))

    def form(self, *keys):
        return {k: self.page.locator("#f_" + k).input_value() for k in keys}

    def scan_posts(self, mark):
        return [e for e in self.page.log.entries[mark:] if e["path"] == "/api/scan"]

    def click_scan(self):
        with self.page.expect_response(lambda r: r.url.endswith("/api/scan")) as response:
            self.page.locator("#scanBtn").click()
        return response.value

    def server_profile(self):
        return http(self.ctx.base, "/api/profile")[1]

    # --------------------------------------------------------------- cases ---
    def test_01_successful_scan_fills_draft_only_and_leaves_rate_and_probes_manual(self):
        page = self.page
        self.script(make_log(cores=FIXTURE_CORE))
        self.fill(i_col="old_i", q_col="old_q", points="100", ltx="E:/draft/new design.ltx")
        before_profile = self.server_profile()
        before = self.form("ila_sample_rate_mhz", "trigger_probe", "capture_probe", "jtag_serial")
        mark = page.log.mark()
        response = self.click_scan()
        self.assertEqual(response.status, 200)
        payload = response.json()
        self.assertIs(payload["ok"], True)
        self.assertEqual(payload["request"]["ltx"], "E:/draft/new design.ltx")
        self.settle()
        self.assertEqual(self.form("i_col", "q_col", "i_bits", "q_bits", "points", "device"),
                         {"i_col": "fixture_i[15:0]", "q_col": "fixture_q[15:0]", "i_bits": "16",
                          "q_bits": "16", "points": "5120", "device": "xc7z045_1"})
        self.assertEqual(self.form("ila_sample_rate_mhz", "trigger_probe", "capture_probe", "jtag_serial"), before)
        self.assertIn("{E:/draft/new design.ltx}", self.info()["scan"]["last_tcl"])
        self.assertEqual(page.evaluate("comboState.f_capture_probe.items.length"), 1)  # 1-bit probes are only offered
        self.assertEqual(self.server_profile(), before_profile, "scan must not save anything")
        self.assertEqual([e for e in page.log.entries[mark:] if e["method"] == "POST" and e["path"] != "/api/scan"], [])
        self.assertIn("人工确认", page.locator("#scanMsg").inner_text())
        self.ctx.screenshot(page, "scan_ok")

    def test_02_ambiguous_pairs_are_not_defaulted_and_a_manual_pair_survives(self):
        page = self.page
        self.script(make_log(cores=TWO_PAIRS))
        self.fill(i_col="old_i", q_col="old_q")
        self.click_scan()
        self.settle()
        self.assertEqual(self.form("i_col", "q_col"), {"i_col": "old_i", "q_col": "old_q"})
        self.assertIn("不自动选首路", page.locator("#scanMsg").inner_text())
        self.script(make_log(cores=TWO_PAIRS))
        self.fill(i_col="rx1_i[15:0]", q_col="rx1_q[15:0]")
        self.click_scan()
        self.settle()
        self.assertEqual(self.form("i_col", "q_col"), {"i_col": "rx1_i[15:0]", "q_col": "rx1_q[15:0]"})
        self.assertIn("保留现有", page.locator("#scanMsg").inner_text())

    def test_03_failed_scans_show_diagnostics_and_never_touch_the_form(self):
        page = self.page
        cases = (("nonzero exit", make_log(cores=FIXTURE_CORE), "ERROR: [Common 17-69] boom-stderr", 1),
                 ("no DONE", make_log(cores=FIXTURE_CORE, done=False), "", 0),
                 ("zero cores", make_log(cores=()), "", 0))
        for label, stdout, stderr, code in cases:
            with self.subTest(label):
                self.fill(i_col="sentinel_i", q_col="sentinel_q", points="4321")
                self.script(stdout, stderr, code)
                self.click_scan()
                self.settle()
                self.assertEqual(self.form("i_col", "q_col", "points", "device"),
                                 {"i_col": "sentinel_i", "q_col": "sentinel_q", "points": "4321", "device": ""})
                self.assertIn("未成功", page.locator("#scanMsg").inner_text())
                self.assertTrue(page.locator("#scanOut").is_visible())
                self.assertIsNone(page.evaluate("lastScan"))
                if stderr:
                    self.assertIn("boom-stderr", page.locator("#scanOut").inner_text())

    def test_04_http_409_from_a_busy_server_is_shown_and_never_applied(self):
        page = self.page
        self.hold()
        runner = threading.Thread(target=lambda: http(self.ctx.base, "/api/scan", {}), daemon=True)
        self.threads.append(runner)
        runner.start()
        self.wait_entered()
        self.fill(points="4321")
        response = self.click_scan()
        self.assertEqual(response.status, 409)
        page.wait_for_function("!scanBusy")
        self.assertIn("未成功", page.locator("#scanMsg").inner_text())
        self.assertIn("already running", page.locator("#scanMsg").inner_text())
        self.assertEqual(self.form("points", "device"), {"points": "4321", "device": ""})
        self.assertIsNone(page.evaluate("lastScan"))

    def test_05_button_and_program_entry_share_one_gate(self):
        page = self.page
        mark = page.log.mark()
        calls_before = self.info()["scan"]["calls"]  # the fixture is shared: compare, don't expect 0
        page.evaluate("capStart()")
        page.wait_for_function("captureLive")
        self.assertTrue(page.locator("#scanBtn").is_disabled())
        self.assertIsNone(page.evaluate("ilaScope.scan()"))
        self.assertFalse(self.scan_posts(mark), "program entry must be refused like the button")
        self.assertEqual(self.info()["scan"]["calls"], calls_before)
        page.evaluate("capStop()")
        page.wait_for_function("!captureLive && !controlBusy")
        self.assertFalse(page.locator("#scanBtn").is_disabled())
        for flag in ("captureUnknown", "profileUnknown", "profileBusy", "controlBusy"):
            with self.subTest(flag=flag):
                page.evaluate(f"{flag}=true;syncProfileButtons()")
                try:
                    self.assertTrue(page.locator("#scanBtn").is_disabled())
                    self.assertIsNone(page.evaluate("ilaScope.scan()"))
                    self.assertFalse(self.scan_posts(mark))
                finally:
                    page.evaluate(f"{flag}=false;syncProfileButtons()")
        self.assertFalse(page.locator("#scanBtn").is_disabled())

    def test_06_scan_in_flight_blocks_capture_and_profile_entries_and_a_reload_discards_the_late_result(self):
        page = self.page
        self.hold()
        page.locator("#scanBtn").click()
        self.wait_entered()
        self.assertTrue(page.evaluate("scanBusy"))
        for control in ("startBtn", "captureNBtn", "saveProfileBtn", "saveAsBtn", "openProfileBtn", "openPathBtn", "scanBtn"):
            self.assertTrue(page.locator("#" + control).is_disabled(), control)
        mark = page.log.mark()
        page.evaluate("capStart()")
        page.evaluate("changeProfile('/api/profile',{name:'blocked'})")
        self.assertEqual([e for e in page.log.entries[mark:] if e["method"] == "POST"], [])
        code, body = http(self.ctx.base, "/api/capture/start", {})
        self.assertEqual(code, 409, body)
        page.evaluate("loadProf(false)")  # reload while the scan is still running
        self.fill(points="4321")
        self.act(action="scan_release")
        self.settle()
        page.wait_for_timeout(300)
        self.assertEqual(self.form("points", "device", "i_col"),
                         {"points": "4321", "device": "", "i_col": "fixture_i[15:0]"})
        self.assertIsNone(page.evaluate("lastScan"))
        self.assertNotIn("已选择", page.locator("#scanMsg").inner_text())

    def test_07_late_result_after_a_form_edit_cannot_overwrite_the_form(self):
        page = self.page
        self.fill(points="4321", i_col="sentinel_i")
        self.hold()
        page.locator("#scanBtn").click()
        self.wait_entered()
        self.fill(ltx="E:/edited/while/scanning.ltx")
        self.act(action="scan_release")
        self.settle()
        self.assertEqual(self.form("points", "i_col", "device", "ltx"),
                         {"points": "4321", "i_col": "sentinel_i", "device": "",
                          "ltx": "E:/edited/while/scanning.ltx"})
        self.assertIsNone(page.evaluate("lastScan"))

    def test_08_snapshot_goes_stale_on_context_or_profile_change_and_forces_a_rescan(self):
        page = self.page
        self.script(make_log(cores=FIXTURE_CORE))
        self.fill(i_col="old_i", q_col="old_q")
        self.click_scan()
        self.settle()
        self.assertFalse(page.evaluate("ilaScope.scanState().stale"))
        # Only exact CSV-backed I/Q names are candidates; the 1-bit clock is not.
        self.assertEqual(page.evaluate("comboState.f_i_col.items.length + comboState.f_q_col.items.length"), 2)
        self.fill(jtag_serial="0001")
        self.assertTrue(page.evaluate("ilaScope.scanState().stale"))
        self.assertEqual(page.evaluate("comboState.f_i_col.items.length + comboState.f_q_col.items.length"), 0)
        self.fill(i_col="manual_i")
        self.assertFalse(page.evaluate("applyCore('hw_ila_2')"))
        self.assertEqual(self.form("i_col"), {"i_col": "manual_i"})
        self.assertIn("旧快照", page.locator("#scanMsg").inner_text())
        # Back to the old values: a stale snapshot never becomes live again.
        self.fill(jtag_serial="")
        self.assertTrue(page.evaluate("ilaScope.scanState().stale"))
        # A profile switch also invalidates a fresh scan.
        self.script(make_log(cores=FIXTURE_CORE))
        self.click_scan()
        self.settle()
        self.assertFalse(page.evaluate("ilaScope.scanState().stale"))
        other = Path(self.ctx.fixture.root, "other board.yaml")
        profile = fixture_profile()
        profile.update(name="other", ltx="other.ltx")
        other.write_text(yaml.safe_dump(profile), encoding="utf-8")
        page.evaluate("path => changeProfile('/api/profile/open', {path: path})", str(other))
        page.wait_for_function("el('f_ltx').value==='other.ltx' && !profileBusy")
        self.assertTrue(page.evaluate("ilaScope.scanState().stale"))
        self.assertEqual(page.evaluate("comboState.f_i_col.items.length + comboState.f_q_col.items.length"), 0)

    def test_09_multiple_targets_offer_candidates_without_choosing_one(self):
        page = self.page
        log = ("SCAN|TARGETS|" + TARGET + "," + TARGET_B + "\n"
               "SCAN|ERROR|target_ambiguous|2 JTAG targets and no jtag_serial selected\n")
        self.script(log, "", 2)
        self.click_scan()
        self.settle()
        text = page.locator("#scanOut").inner_text()
        self.assertIn("候选目标", text)
        self.assertIn("SYNTHETIC_SERIAL", text)
        self.assertIn("SYNTHETIC_SERIAL_2", text)
        self.assertEqual(self.form("jtag_serial", "device"), {"jtag_serial": "", "device": ""})
        self.assertEqual(page.evaluate("comboState.f_jtag_serial.items.length"), 2)
        self.assertIsNone(page.evaluate("lastScan"))
        # The person picks one; the next scan carries it into the (fake) Tcl.
        self.script(make_log(targets=(TARGET, TARGET_B), target=TARGET_B, cores=FIXTURE_CORE))
        self.fill(jtag_serial="SYNTHETIC_SERIAL_2")
        self.click_scan()
        self.settle()
        self.assertIn("{SYNTHETIC_SERIAL_2}", self.info()["scan"]["last_tcl"])
        self.assertFalse(page.evaluate("ilaScope.scanState().stale"))

    def test_11_unconfirmed_scan_exit_keeps_capture_and_profile_closed_until_confirmed(self):
        page = self.page
        self.act(action="scan_script", stdout=make_log(cores=FIXTURE_CORE, done=False), stderr="first stderr",
                 returncode="0", unconfirmed="1")
        self.fill(points="4321")
        self.click_scan()
        self.settle_ui()
        self.assertIn("未成功", page.locator("#scanMsg").inner_text())
        self.assertIn("exit_unconfirmed", page.locator("#scanOut").inner_text())
        self.assertIn("first stderr", page.locator("#scanOut").inner_text())
        self.assertEqual(self.form("points", "device"), {"points": "4321", "device": ""})
        self.assertTrue(self.info()["scan"]["active"], "server gate must stay closed")
        # The page does not know the server refuses: the real server answers 409 to the entries.
        code, body = http(self.ctx.base, "/api/capture/start", {})
        self.assertEqual(code, 409, body)
        self.assertEqual(self.info()["capture"]["state"], "IDLE")
        code, body = http(self.ctx.base, "/api/profile", {"name": "blocked"})
        self.assertEqual(code, 409, body)
        self.assertEqual(http(self.ctx.base, "/api/profile")[0], 200)
        # Confirmed gone -> a normal scan is admitted again and applies.
        self.script(make_log(cores=FIXTURE_CORE))
        self.act(action="scan_tree_gone")
        self.click_scan()
        self.settle()
        self.assertIn("已选择", page.locator("#scanMsg").inner_text())
        self.assertIsNone(self.info()["scan"]["active"])

    def settle_ui(self):
        self.page.wait_for_function("!scanBusy")

    def test_10_profile_save_open_switch_round_trip_the_scan_relevant_fields(self):
        page = self.page
        saved = Path(self.ctx.fixture.root, "round trip.yaml")
        fields = {"ltx": "E:/x/round trip.ltx", "jtag_serial": "SYNTHETIC_SERIAL", "device": "xc7z045_1",
                  "ila_name": "hw_ila_2", "points": "4096", "i_col": "rx_i[11:0]", "q_col": "rx_q[11:0]",
                  "i_bits": "12", "q_bits": "12"}
        self.fill(**fields)
        page.evaluate("path => changeProfile('/api/profile/save-as', Object.assign(collectProfile(), {path: path}))", str(saved))
        page.wait_for_function("el('profilePath').value.endsWith('round trip.yaml') && !profileBusy")
        on_disk = yaml.safe_load(saved.read_text(encoding="utf-8"))
        self.assertEqual((on_disk["ltx"], on_disk["jtag_serial"], on_disk["device"], on_disk["ila_name"], on_disk["points"]),
                         ("E:/x/round trip.ltx", "SYNTHETIC_SERIAL", "xc7z045_1", "hw_ila_2", 4096))
        self.assertEqual((on_disk["probes"]["i"], on_disk["probes"]["q"]),
                         ({"column": "rx_i[11:0]", "bits": 12}, {"column": "rx_q[11:0]", "bits": 12}))
        server = self.server_profile()["profile"]
        self.assertEqual((server["ltx"], server["jtag_serial"], server["device"], server["points"]),
                         ("E:/x/round trip.ltx", "SYNTHETIC_SERIAL", "xc7z045_1", 4096))
        self.assertEqual(self.form(*fields), fields)
        page.evaluate("path => changeProfile('/api/profile/open', {path: path})", self.original_path)
        page.wait_for_function("el('f_ltx').value==='fixture.ltx' && !profileBusy")
        self.assertEqual(self.form("ltx", "jtag_serial", "device", "points", "i_col"),
                         {"ltx": "fixture.ltx", "jtag_serial": "", "device": "", "points": "5120", "i_col": "fixture_i[15:0]"})
        page.evaluate("path => changeProfile('/api/profile/open', {path: path})", str(saved))
        page.wait_for_function("el('f_ltx').value==='E:/x/round trip.ltx' && !profileBusy")
        self.assertEqual(self.form(*fields), fields)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    before = binding()
    names = unittest.defaultTestLoader.getTestCaseNames(ScanBrowserTests)
    expected_ids = [f"{ScanBrowserTests.__module__}.ScanBrowserTests.{n}" for n in names]

    class Recorder(unittest.TestResult):
        started: list = []

        def startTest(self, test):
            super().startTest(test)
            self.started.append(test.id())

    result = Recorder()
    result.started = []
    fixture = ctx = None
    cleanup = None
    contexts = []
    case_cleanup = []
    stage_errors = []
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                for name in names:
                    # Starting/stopping capture and adopting another design
                    # intentionally revoke offline-frame eligibility. Each case
                    # must start in its own real AppState, never re-adopt stale
                    # shared CSV just to satisfy the next page's first-frame gate.
                    fixture = Fixture(output, name)
                    ctx = Ctx(browser, fixture, output)
                    contexts.append(ctx)
                    ScanBrowserTests.ctx = ctx
                    try:
                        unittest.TestSuite([ScanBrowserTests(name)]).run(result)
                    finally:
                        try:
                            ctx.close_open_pages()
                        finally:
                            case_cleanup.append({"id": name, **fixture.close()})
                            fixture = None
            finally:
                try:
                    if ctx:
                        ctx.close_open_pages()
                finally:
                    browser.close()
                    for context in contexts:
                        context.collect_all()
    except BaseException:
        stage_errors.append(traceback.format_exc())
    finally:
        if fixture:
            try:
                case_cleanup.append({"id": names[len(case_cleanup)], **fixture.close()})
            except BaseException:
                stage_errors.append(traceback.format_exc())
        cleanup = {"cases": case_cleanup,
                   "port_released": len(case_cleanup) == len(names) and all(c["port_released"] is True for c in case_cleanup),
                   "all_exits_expected": len(case_cleanup) == len(names) and all(c["returncode"] in (-15, 0) for c in case_cleanup)}
    after = binding()
    page_errors = [error for context in contexts for error in context.page_errors]
    failed = {t.id(): "FAIL" for t, _ in result.failures}
    failed.update({t.id(): "ERROR" for t, _ in result.errors})
    cases = [{"id": i, "status": failed.get(i, "PASS") if i in result.started else "NOT_RUN"} for i in expected_ids]
    accepted = (result.started == expected_ids and result.testsRun == len(expected_ids) and result.wasSuccessful()
                and not stage_errors and not page_errors and before == after and cleanup is not None
                and cleanup["all_exits_expected"] is True and cleanup["port_released"] is True)
    report = {"accepted": accepted, "expected": len(expected_ids), "executed": result.testsRun,
              "ordered_case_ids_match": result.started == expected_ids, "cases": cases,
              "failures": [{"id": t.id(), "traceback": tb} for t, tb in result.failures],
              "errors": [{"id": t.id(), "traceback": tb} for t, tb in result.errors],
              "page_errors": page_errors, "stage_errors": stage_errors, "cleanup": cleanup,
              "source_before": before, "source_after": after, "source_unchanged": before == after,
              "scope": "real Chromium/HTTP; fake scan runner in the fixture child; no hardware/Vivado/Windows"}
    print(json.dumps(report, ensure_ascii=False), flush=True)
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    raise SystemExit(0 if accepted else 1)


if __name__ == "__main__":
    main()
