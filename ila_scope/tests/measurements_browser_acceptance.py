"""Real Chromium/HTTP measurement acceptance; offline synthetic I/Q only."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import traceback
import unittest
from pathlib import Path

import numpy as np
from playwright.sync_api import sync_playwright

from ila_scope.tests.transient_browser_acceptance import Ctx, Fixture

ROOT = Path(__file__).resolve().parents[2]
SOURCES = ("ila_scope/app.py", "ila_scope/ui.py", "ila_scope/measurements.py",
           "ila_scope/tests/measurements_browser_acceptance.py")


def binding():
    return {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in SOURCES}


class MeasurementBrowserTests(unittest.TestCase):
    ctx = None

    def setUp(self):
        self.ctx.current_case = self.id()
        self.page = self.ctx.new_page()

    def tearDown(self):
        self.ctx.close_page(self.page)
        self.assertEqual(self.page.log.errors, [])

    def test_delta_marker_displays_two_same_frame_bins_and_signed_difference(self):
        page = self.page
        self.assertEqual(page.locator('#measurementKind option[value="delta"]').count(), 1,
                         "delta measurement UI is missing")
        page.locator("#measurementKind").select_option("delta")
        page.locator("#measurementF1").fill("-0.72")
        page.locator("#measurementF2").fill("0.72")
        with page.expect_response(lambda r: "/api/measurements?" in r.url) as response:
            page.locator("#measureBtn").click()
        payload = response.value.json()
        self.assertEqual(response.value.status, 200)
        page.wait_for_function("measurementResult && measurementResult.kind==='delta'")
        self.assertEqual(page.locator("#measurementRows tr").count(), 2)
        self.assertGreater(payload["measurement"]["delta_frequency_hz"], 0)
        text = page.locator("#measurementDelta").inner_text()
        self.assertIn("M2−M1", text)
        self.assertIn("Δf", text)
        self.assertIn("ΔL", text)
        self.assertEqual(page.evaluate("measurementResult"), payload)
        self.ctx.screenshot(page, "delta_marker")

    def test_noise_ui_shows_two_sided_density_bandwidth_and_display_only_formula(self):
        page = self.page
        self.assertEqual(page.locator('#measurementKind option[value="noise"]').count(), 1,
                         "Noise UI is missing")
        before = page.evaluate("({token:committed.frameToken,src:el('plot').src,info:el('info').textContent})")
        page.locator("#measurementKind").select_option("noise")
        page.locator("#noiseStart").fill("0.3")
        page.locator("#noiseStop").fill("0.9")
        mark = page.log.mark()
        with page.expect_response(lambda r: "/api/measurements?" in r.url) as response:
            page.locator("#measureBtn").click()
        payload = response.value.json()
        self.assertEqual(response.value.status, 200)
        page.wait_for_function("measurementResult && measurementResult.kind==='noise'")
        text = page.locator("#noiseMeasureTable").inner_text()
        self.assertIn("dBFS/Hz", text)
        self.assertIn("dBc/Hz", text)
        self.assertNotIn("dBm/Hz", text)
        self.assertIn("ENBW", page.locator("#measurementInfo").inner_text())
        self.assertIn("复数双边", page.locator("#measurementInfo").inner_text())
        self.assertIn("ENBW", page.locator("#noiseFormulaText").text_content())
        self.assertEqual(page.evaluate("measurementResult"), payload)
        self.assertEqual(page.evaluate("({token:committed.frameToken,src:el('plot').src,info:el('info').textContent})"), before)
        self.assertFalse(page.log.since(mark))
        self.assertFalse([r for r in page.log.entries[mark:] if r["method"] != "GET"])
        self.ctx.screenshot(page, "noise_marker")

    def _normal(self, frequency="0.72"):
        self.page.locator("#measurementKind").select_option("normal")
        self.page.locator("#measurementF1").fill(frequency)
        self.page.locator("#measureBtn").click()
        self.page.wait_for_function("measurementResult && measurementResult.kind==='normal'")

    def _hold_decoded_measurement(self):
        self.page.evaluate("""() => {
          var original=request;window.measurementHeld=false;window.measurementHoldDone=false;
          request=async function(path,options,bucket,timeoutMs){
            var data=await original(path,options,bucket,timeoutMs);
            if(path.startsWith('/api/measurements?')&&!window.measurementHeld){
              window.measurementHeld=true;
              data=await new Promise(function(resolve){window.releaseMeasurement=function(){resolve(data);};});
              window.measurementHoldDone=true;
            }
            return data;
          };
        }""")

    def _snapshot(self):
        return self.page.evaluate("""({token:committed.frameToken,src:el('plot').src,
          info:el('info').textContent,mt:el('mt').innerHTML,epoch:uiEpoch,locked:viewLocked,
          sequence:measurementSeq,result:measurementResult,rows:el('measurementRows').innerHTML,
          measurementInfo:el('measurementInfo').textContent})""")

    def _grid_invalid_inputs(self):
        return (
            ("normal", {"measurementF1": "100"}),
            ("normal", {"measurementF1": "-100"}),
            ("delta", {"measurementF1": "100", "measurementF2": "0.72"}),
            ("delta", {"measurementF1": "0.72", "measurementF2": "-100"}),
            ("noise", {"noiseStart": "0.31", "noiseStop": "0.32"}),
            ("noise", {"noiseStart": "-20", "noiseStop": "-10"}),
            ("noise", {"noiseStart": "10", "noiseStop": "20"}),
        )

    def _enter_measurement(self, kind, fields):
        self.page.locator("#measurementKind").select_option(kind)
        for field, value in fields.items():
            self.page.locator("#" + field).fill(value)
        self.page.locator("#measureBtn").click()

    def test_grid_rejection_preserves_unlocked_display_and_last_readout(self):
        self._normal()
        self.page.evaluate("returnLatest()")
        before = self._snapshot()
        self.assertFalse(before["locked"])
        self.assertIsNotNone(before["result"])
        for kind, fields in self._grid_invalid_inputs():
            with self.subTest(kind=kind, fields=fields):
                mark = self.page.log.mark()
                self._enter_measurement(kind, fields)
                self.assertEqual(self._snapshot(), before)
                self.assertFalse([r for r in self.page.log.entries[mark:]
                                  if r["path"] == "/api/measurements"])
                self.assertFalse(self.page.log.since(mark))
                self.assertIn("meta fail", self.page.locator("#measurementMsg").get_attribute("class"))

    def test_grid_rejection_does_not_cancel_valid_pending_measurement(self):
        for index, (kind, fields) in enumerate(self._grid_invalid_inputs()):
            if index:
                self.ctx.close_page(self.page)
                self.page = self.ctx.new_page()
            self._hold_decoded_measurement()
            self.page.locator("#measurementF1").fill("0.72")
            self.page.locator("#measureBtn").click()
            self.page.wait_for_function("measurementHeld")
            before = self._snapshot()
            mark = self.page.log.mark()
            try:
                with self.subTest(kind=kind, fields=fields, phase="preflight"):
                    self._enter_measurement(kind, fields)
                    self.assertEqual(self._snapshot(), before)
                    self.assertFalse([r for r in self.page.log.entries[mark:]
                                      if r["path"] == "/api/measurements"])
            finally:
                self.page.evaluate("releaseMeasurement()")
                self.page.wait_for_function("measurementHoldDone")
                self.page.evaluate("() => new Promise(requestAnimationFrame)")
            with self.subTest(kind=kind, fields=fields, phase="valid_completion"):
                result = self.page.evaluate("measurementResult")
                self.assertIsNotNone(result, "invalid edit must not discard the decoded valid result")
                self.assertEqual(result["measurement"]["requested_frequency_hz"], 720000)
                self.assertEqual(result["frame_token"], before["token"])

    def test_grid_preflight_accepts_even_odd_edges_and_half_open_noise(self):
        for n in (256, 255):
            self.ctx.fixture.write_csv(rows=n * 20)
            self.page.evaluate("returnLatest()")
            frame = self.page.evaluate("committed.metadata.frame")
            self.assertEqual(frame["sample_count"], n)
            freq = np.fft.fftshift(np.fft.fftfreq(n, d=1.0 / frame["analysis_fs_hz"]))
            df = float((freq[-1] - freq[0]) / (n - 1))
            tol = 1e-6 * df
            # Stay one representable MHz value inside the strict marker edges.
            first = str(float(np.nextafter(freq[0] / 1e6, np.inf)))
            last = str(float(np.nextafter(freq[-1] / 1e6, -np.inf)))
            cases = (
                ("normal", {"measurementF1": first}),
                ("normal", {"measurementF1": last}),
                ("delta", {"measurementF1": first, "measurementF2": last}),
                ("noise", {"noiseStart": "0", "noiseStop": str(df / 1e6)}),
                ("noise", {"noiseStart": str((freq[0] - tol / 2) / 1e6),
                           "noiseStop": str((freq[-1] + df + tol / 2) / 1e6)}),
            )
            for kind, fields in cases:
                with self.subTest(n=n, kind=kind, fields=fields):
                    with self.page.expect_response(lambda r: "/api/measurements?" in r.url) as response:
                        self._enter_measurement(kind, fields)
                    payload = response.value.json()
                    self.assertEqual(response.value.status, 200, payload)
                    self.page.wait_for_function(
                        "data => JSON.stringify(measurementResult)===JSON.stringify(data)", arg=payload)
                    if kind == "normal":
                        expected = float(freq[0] if fields["measurementF1"] == first else freq[-1])
                        self.assertEqual(payload["measurement"]["actual_frequency_hz"], expected)
                    elif kind == "delta":
                        self.assertEqual(payload["reference_marker"]["actual_frequency_hz"], float(freq[0]))
                        self.assertEqual(payload["current_marker"]["actual_frequency_hz"], float(freq[-1]))
                    else:
                        start = float(fields["noiseStart"]) * 1e6
                        stop = float(fields["noiseStop"]) * 1e6
                        picked = freq[(freq >= start - tol) & (freq < stop - tol)]
                        self.assertEqual(payload["measurement"]["bin_count"], len(picked))
                        self.assertEqual(payload["measurement"]["actual_first_frequency_hz"], float(picked[0]))
                        self.assertEqual(payload["measurement"]["actual_last_frequency_hz"], float(picked[-1]))

    def test_invalid_frequency_preflight_preserves_frame_lock_epoch_and_measurement(self):
        page = self.page
        before = self._snapshot()
        mark = page.log.mark()
        for value in ("", "abc", "NaN", "Infinity", "1e309", "1e303"):
            with self.subTest(value=value):
                page.locator("#measurementF1").fill(value)
                page.locator("#measureBtn").click()
                self.assertEqual(self._snapshot(), before)
        self.assertFalse([r for r in page.log.entries[mark:] if r["path"] == "/api/measurements"])

    def test_invalid_edit_does_not_cancel_valid_pending_measurement(self):
        page = self.page
        self._hold_decoded_measurement()
        page.locator("#measurementF1").fill("0.72")
        page.locator("#measureBtn").click()
        page.wait_for_function("measurementHeld")
        before = self._snapshot()
        page.locator("#measurementF1").fill("abc")
        page.locator("#measureBtn").click()
        self.assertEqual(self._snapshot(), before)
        page.evaluate("releaseMeasurement()")
        page.wait_for_function("measurementResult && measurementResult.measurement.requested_frequency_hz===720000")

    def test_newer_measurement_wins_over_older_decoded_response(self):
        page = self.page
        self._hold_decoded_measurement()
        page.locator("#measurementF1").fill("0.72")
        page.locator("#measureBtn").click()
        page.wait_for_function("measurementHeld")
        page.locator("#measurementF1").fill("1.2")
        page.locator("#measureBtn").click()
        page.wait_for_function("measurementResult && measurementResult.measurement.requested_frequency_hz===1200000")
        before = self._snapshot()
        page.evaluate("releaseMeasurement()")
        page.wait_for_function("measurementHoldDone")
        page.evaluate("() => new Promise(requestAnimationFrame)")
        self.assertEqual(self._snapshot(), before)

    def test_new_frame_discards_pending_old_frame_measurement(self):
        page = self.page
        self._hold_decoded_measurement()
        page.locator("#measurementF1").fill("0.72")
        page.locator("#measureBtn").click()
        page.wait_for_function("measurementHeld")
        old_token = page.evaluate("committed.frameToken")
        self.ctx.fixture.write_csv(cycles_per_frame=16)
        page.evaluate("returnLatest()")
        self.assertNotEqual(page.evaluate("committed.frameToken"), old_token)
        page.evaluate("releaseMeasurement()")
        page.wait_for_function("measurementHoldDone")
        page.evaluate("() => new Promise(requestAnimationFrame)")
        self.assertIsNone(page.evaluate("measurementResult"))
        self.assertTrue(page.locator("#measurementResults").is_hidden())

    def test_same_frame_zoom_preserves_full_resolution_measurement(self):
        page = self.page
        self._normal()
        result = page.evaluate("measurementResult")
        token = page.evaluate("committed.frameToken")
        mark = page.log.mark()
        page.evaluate("zoomView('in')")
        self.assertEqual(page.evaluate("committed.frameToken"), token)
        self.assertEqual(page.evaluate("measurementResult"), result)
        self.assertFalse([r for r in page.log.entries[mark:] if r["path"] == "/api/measurements"])

    def test_expired_frame_rejection_keeps_old_readout_and_never_falls_back(self):
        page = self.page
        self._normal()
        before = self._snapshot()
        for spurs in range(9):
            response = page.request.get(self.ctx.base + f"/api/status?decimation=20&spurs={spurs}")
            self.assertEqual(response.status, 200)
        mark = page.log.mark()
        with page.expect_response(lambda r: "/api/measurements?" in r.url) as response:
            page.locator("#measureBtn").click()
        self.assertEqual(response.value.status, 400)
        page.wait_for_function("el('measurementMsg').textContent.includes('返回最新帧')")
        after = self._snapshot()
        # A valid retry owns a new request id, but may not replace any displayed data.
        after["sequence"] = before["sequence"]
        self.assertEqual(after, before)
        self.assertFalse(page.log.since(mark))

    def test_wrong_frame_and_nonfinite_response_keep_last_valid_measurement(self):
        page = self.page
        self._normal()
        before = self._snapshot()
        page.evaluate("""() => {
          var original=request;window.badMeasurementField='frame';
          request=async function(path,options,bucket,timeoutMs){
            var data=await original(path,options,bucket,timeoutMs);
            if(path.startsWith('/api/measurements?')){
              if(window.badMeasurementField==='frame')data.frame_token='WRONG_FRAME';
              else data.measurement.level_dbfs=null;
            }
            return data;
          };
        }""")
        for fault in ("frame", "level"):
            with self.subTest(fault=fault):
                page.evaluate("value => {window.badMeasurementField=value;}", fault)
                page.locator("#measureBtn").click()
                page.wait_for_function("el('measurementMsg').textContent.startsWith('测量未更新')")
                after = self._snapshot()
                after["sequence"] = before["sequence"]
                self.assertEqual(after, before)

    def test_normal_marker_uses_visible_frame_and_preserves_image(self):
        page = self.page
        self.assertEqual(page.locator("#measureBtn").count(), 1, "manual measurement UI is missing")
        before = page.evaluate("({token:committed.frameToken,src:el('plot').src,info:el('info').textContent})")
        page.locator("#measurementF1").fill("0.72")
        with page.expect_response(lambda r: "/api/measurements?" in r.url) as response:
            page.locator("#measureBtn").click()
        payload = response.value.json()
        self.assertEqual(response.value.status, 200)
        page.wait_for_function("el('measurementResults').dataset.frameToken===committed.frameToken && !el('measurementResults').hidden")
        self.assertEqual(payload["frame_token"], before["token"])
        self.assertEqual(payload["kind"], "normal")
        self.assertEqual(page.locator("#measurementRows tr").count(), 1)
        self.assertIn("dBFS", page.locator("#markerMeasureTable").inner_text())
        self.assertIn("dBc", page.locator("#markerMeasureTable").inner_text())
        self.assertIn("主峰 bin", page.locator("#measurementInfo").inner_text())
        after = page.evaluate("({token:committed.frameToken,src:el('plot').src,info:el('info').textContent})")
        self.assertEqual(after, before)
        self.assertTrue(page.evaluate("viewLocked"))
        self.ctx.screenshot(page, "normal_marker")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    before = binding()
    result = unittest.TestResult()
    expected = unittest.defaultTestLoader.loadTestsFromTestCase(MeasurementBrowserTests).countTestCases()
    fixture = ctx = None
    cleanup = None
    stage_errors = []
    try:
        fixture = Fixture(output, "measurement")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                ctx = Ctx(browser, fixture, output)
                MeasurementBrowserTests.ctx = ctx
                unittest.defaultTestLoader.loadTestsFromTestCase(MeasurementBrowserTests).run(result)
            finally:
                try:
                    if ctx:
                        ctx.close_open_pages()
                finally:
                    browser.close()
                    if ctx:
                        ctx.collect_all()
    except BaseException:
        stage_errors.append(traceback.format_exc())
    finally:
        if fixture:
            try:
                cleanup = fixture.close()
            except BaseException:
                stage_errors.append(traceback.format_exc())
    after = binding()
    page_errors = ctx.page_errors if ctx else []
    accepted = (result.testsRun == expected and result.wasSuccessful() and not stage_errors
                and not page_errors and before == after and cleanup is not None
                and cleanup["returncode"] in (-15, 0) and cleanup["port_released"] is True)
    report = {"accepted": accepted, "expected": expected, "executed": result.testsRun,
              "failures": [{"id": t.id(), "traceback": tb} for t, tb in result.failures],
              "errors": [{"id": t.id(), "traceback": tb} for t, tb in result.errors],
              "page_errors": page_errors, "stage_errors": stage_errors, "cleanup": cleanup,
              "source_before": before, "source_after": after, "source_unchanged": before == after,
              "scope": "real Chromium/HTTP; synthetic signed-HEX fixture; no hardware/Windows"}
    print(json.dumps(report, ensure_ascii=False), flush=True)
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    raise SystemExit(0 if accepted else 1)


if __name__ == "__main__":
    main()
