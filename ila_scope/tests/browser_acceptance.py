"""Real Chromium acceptance against browser_fixture ONLY; no hardware.

Requires the development-only Playwright package and installed Chromium.
Usage: python -m ila_scope.tests.browser_acceptance --fixture-url URL --output DIR
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

from playwright.sync_api import sync_playwright, expect
import yaml
from ila_scope.tests.test_usability_api import fixture_profile
from ila_scope.version import APP_VERSION


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture-url", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    base = args.fixture_url.rstrip("/")
    with urllib.request.urlopen(base + "/_fixture/info") as response:
        fixture = json.load(response)
    root = Path(fixture["root"])
    assert root.name.startswith("ila_browser_fixture_") and root.is_dir(), "Not an isolated offline fixture"
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    results = []
    errors = []
    requests = Counter()
    expected_cases = 15

    def record(name, **evidence):
        results.append({"case": name, "status": "PASS", **evidence})
        (output / "browser_acceptance.json").write_text(json.dumps(
            {"browser": "real isolated Chromium", "expected_cases": expected_cases,
             "cases": results, "page_errors": errors}, ensure_ascii=False, indent=2), encoding="utf-8")
        print("BROWSER_PASS", name, flush=True)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1100})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda req: requests.update([urllib.parse.urlparse(req.url).path]))
        page.on("dialog", lambda dialog: dialog.accept())  # only fixture overwrite confirmations

        def action(name, path=""):
            response = page.request.post(base + "/_fixture/action",
                                         form={"action": name, "path": str(path)})
            assert response.ok, response.text()
            return response.json()

        def idle():
            page.wait_for_function("!inFlight && !controlBusy", timeout=30000)

        def refresh():
            idle()
            page.locator("#refreshBtn").click()
            idle()

        def save():
            with page.expect_response(lambda r: r.url.endswith("/api/profile") and r.request.method == "POST") as pending:
                page.locator("#saveProfileBtn").click()
            assert pending.value.ok, pending.value.text()
            page.wait_for_function("document.querySelector('#profmsg').className==='ok'")
            idle()

        try:
            page.goto(base, wait_until="domcontentloaded")
            page.wait_for_function("el('plot').naturalWidth>0 && !inFlight", timeout=30000)
            expect(page.locator("#appVersion")).to_have_text("v" + APP_VERSION)
            expect(page.locator("#serverAddress")).to_have_text("地址 " + base)
            identity = page.request.get(base + "/api/instance")
            assert identity.ok
            instance = identity.json()
            assert instance["version"] == APP_VERSION
            assert instance["port"] == urllib.parse.urlparse(base).port
            assert identity.headers["x-ila-scope-pid"] == str(instance["pid"])
            record("visible_instance_identity", version=APP_VERSION,
                   port=instance["port"], pid=instance["pid"])
            expect(page.locator("#fsMhz")).to_have_value("19.2")
            assert page.locator("#fsMhz").get_attribute("readonly") is not None
            assert "main=0.600000 MHz" in page.locator("#info").inner_text()
            assert page.locator("#mt tr").count() >= 3
            record("raw_rate_and_fft_axis", raw_msps=384, decimation=20, analysis_msps=19.2, peak_mhz=0.6)

            page.locator("#profilePanel > summary").click()
            expect(page.locator("#f_trigger_probe")).to_be_disabled()
            page.locator("#f_trigger_mode").select_option("value")
            expect(page.locator("#f_trigger_probe")).to_be_enabled()
            page.locator("#f_trigger_probe").fill("fixture_ready")
            page.locator("#f_trigger_value").select_option("eq1'bF")
            page.locator("#f_trigger_value").select_option("custom")
            expect(page.locator("#f_trigger_custom")).to_be_visible()
            page.locator("#f_trigger_custom").fill("eq16'h0001")
            page.locator("#f_trigger_value").select_option("eq1'bR")
            record("trigger_dropdown_presets_and_custom")

            idle()
            summary_text = page.locator("#healthSummary").inner_text()
            assert "未检查 4" in summary_text, summary_text
            assert page.locator("#ht tr").count() == 6, page.locator("#ht tr").count()
            assert page.locator("#ht tr.ok").count() >= 1
            assert page.locator("#ht tr.skip").count() == 0
            page.locator("#showSkipped").check()
            page.wait_for_function("document.querySelectorAll('#ht tr').length === 10", timeout=30000)
            idle()
            assert page.locator("#ht tr").count() == 10, page.locator("#ht tr").count()
            assert page.locator("#ht tr.skip").count() == 4
            assert "4项未检查" in page.locator("#healthBadge").inner_text()
            # ila_trigger is derived from the capture log, so it must be checked.
            assert page.locator("#ht tr:has-text('ILA 触发') td:nth-child(2)").inner_text() == "通过"
            page.locator("#showSkipped").uncheck()
            idle()
            record("health_colours_and_collapsed_unwired_layers",
                   checked=6, skipped=4, total=10)

            custom = root / "中文 custom board.yaml"
            action("dialog_save", custom)
            with page.expect_response(lambda r: "/api/profile/save-as" in r.url) as response:
                page.locator("#saveAsBtn").click()
            expect(page.locator("#profilePath")).to_have_value(str(custom))
            idle()
            assert custom.is_file()
            saved = yaml.safe_load(custom.read_text(encoding="utf-8"))
            assert saved["trigger"]["mode"] == "value" and saved["trigger"]["value"] == "eq1'bR"
            record("unicode_save_as_via_native_dialog", filename=custom.name)

            merged = {**fixture_profile(), "name": "Opened in place", "public_extension": "preserved"}
            merged_path = root / "my other board.yaml"
            merged_path.write_text(yaml.safe_dump(merged), encoding="utf-8")
            action("dialog_open", merged_path)
            with page.expect_response(lambda r: "/api/profile/open" in r.url) as opened:
                page.locator("#openProfileBtn").click()
            assert opened.value.ok, opened.value.text()
            expect(page.locator("#f_name")).to_have_value("Opened in place")
            expect(page.locator("#profilePath")).to_have_value(str(merged_path))
            idle()
            assert not (root / "profiles").exists(), "open must not copy into profiles/"
            record("single_open_action_activates_selected_file", filename=merged_path.name)

            page.locator("#yScale").select_option("manual")
            idle()
            page.locator("#yMin").fill("-220")
            page.locator("#yMax").fill("10")
            # The spectrum Y range now rides on the same-frame /api/view request.
            with page.expect_response(lambda r: "/api/view?" in r.url and "ymin=-220" in r.url
                                      and "ymax=10" in r.url and "yscale=manual" in r.url) as manual_plot:
                refresh()
            assert manual_plot.value.ok
            assert manual_plot.value.json()["view_options"]["y_min"] == -220
            expect(page.locator("#yMin")).to_be_enabled()
            assert "main=0.600000 MHz" in page.locator("#info").inner_text()
            page.locator("#autoYBtn").click()
            idle()
            expect(page.locator("#yMin")).to_be_disabled()
            record("manual_deep_floor_and_restore_auto", manual_dbfs=[-220, 10])

            page.locator("#f_ila_sample_rate_mhz").fill("192")
            expect(page.locator("#fsMhz")).to_have_value("19.2")
            save()
            expect(page.locator("#fsMhz")).to_have_value("9.6")
            assert "main=0.300000 MHz" in page.locator("#info").inner_text()
            page.locator("#f_ila_sample_rate_mhz").fill("384")
            save()
            expect(page.locator("#fsMhz")).to_have_value("19.2")
            record("unsaved_rate_is_not_applied_and_saved_rate_propagates")

            page.locator("#nframes").fill("1")
            page.locator("#captureNBtn").click()
            idle()
            page.reload(wait_until="domcontentloaded")
            page.wait_for_function("el('plot').naturalWidth>0 && !inFlight", timeout=30000)
            action("completion_pending")
            refresh()
            assert page.locator("#autoRefresh").is_checked(), "COMPLETING must keep polling until child exit is confirmed"
            expect(page.locator("#saveAsBtn")).to_be_disabled()
            record("finite_capture_waits_for_process_tree_exit")

            action("completion_exit")
            refresh()
            assert not page.locator("#autoRefresh").is_checked()
            assert "不是平均" in page.locator("#plotState").inner_text()
            assert "IDLE" in page.locator("#jtagBadge").inner_text()
            record("finite_capture_freezes_only_after_confirmed_exit", page_reload_during_capture=True)

            page.locator("#startBtn").click()
            idle()
            page.locator("#refreshMs").fill("500")
            page.locator("#refreshMs").dispatch_event("change")
            page.locator("#stopBtn").click()
            idle()
            assert not page.locator("#autoRefresh").is_checked()
            assert "确认退出" in page.locator("#plotState").inner_text()
            before = dict(requests)
            source = page.locator("#plot").get_attribute("src")
            page.wait_for_timeout(1200)  # prove quiescence for >2 refresh periods
            for path in ("/api/status", "/api/view", "/spectrum.png", "/api/health"):
                assert requests[path] == before.get(path, 0), (path, before, requests)
            assert page.locator("#plot").get_attribute("src") == source
            record("release_stops_all_automatic_refresh", quiet_ms=1200, configured_interval_ms=500)

            page.locator("#startBtn").click()
            idle()
            action("deny_stop")
            page.locator("#stopBtn").click()
            idle()
            assert not page.locator("#autoRefresh").is_checked()
            assert "不能认为 JTAG 已释放" in page.locator("#capstat").inner_text()
            assert page.request.get(base + "/_fixture/info").json()["capture"]["state"] == "STOPPING"
            action("allow_stop")
            page.locator("#stopBtn").click()
            idle()
            assert "确认退出" in page.locator("#plotState").inner_text()
            record("failed_release_is_not_reported_as_success")

            action("stale")
            refresh()
            assert "过期" in page.locator("#warns").inner_text()
            assert "旧数据" in page.locator("#plotState").inner_text()
            record("stale_frame_is_explicit")

            if not page.locator("#profilePanel").evaluate("e => e.open"):
                page.locator("#profilePanel > summary").click()
            page.screenshot(path=str(output / "desktop.png"), full_page=True)
            page.set_viewport_size({"width": 420, "height": 900})
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 2")
            page.screenshot(path=str(output / "narrow.png"), full_page=True)
            record("responsive_layout_no_horizontal_overflow", width=420)

            assert not errors, errors
            record("no_javascript_page_errors", errors=errors)
            assert len(results) == expected_cases
            print(f"BROWSER_ACCEPTANCE_OK cases={len(results)}", flush=True)
        finally:
            try:
                info = page.request.get(base + "/_fixture/info").json()
                if info["capture"]["state"] != "IDLE":
                    action("allow_stop")
                    page.request.post(base + "/api/capture/stop", form={})
            finally:
                browser.close()


if __name__ == "__main__":
    main()
