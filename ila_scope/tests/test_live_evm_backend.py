"""Live EVM backend contract + static page contract (real HTTP/AppState; offline; no hardware).

Real Chromium lifecycle coverage lives in browser_live_avg.py (parent work root); the cases
here pin the server facts the page scheduler relies on and the controls the page must expose.
Controlled-barrier tests are lifecycle tests and say so; numeric EVM tests call production measure.
"""
from __future__ import annotations

import threading
import time
import unittest

from ila_scope.app import INDEX_HTML
from ila_scope.tests import live_avg_support as S
from ila_scope.tests.test_evm import form, wait_job
from ila_scope.tests.test_usability_api import fixture_server, request


def publish_qpsk(state, root, seed=1, nsym=2048):
    S.configure_state(state)
    S.write_frame_csv(root / "fixture.csv", S.quantize(S.qam_waveform("QPSK", nsym=nsym, seed=seed)))


class JobTiming(unittest.TestCase):
    def test_real_measure_reports_compute_time_and_frame_identity(self):
        with fixture_server() as (state, base, root):
            publish_qpsk(state, root)
            code, frame = request(base, "/api/status")
            self.assertEqual(code, 200, frame)
            code, job = request(base, "/api/evm/start", form(frame["frame_token"]))
            self.assertEqual(code, 202, job)
            self.assertEqual(job["metadata"]["source_frame_id"], frame["source_frame_id"])
            done = wait_job(base, job["job_id"])
            self.assertEqual(done["state"], "DONE", done)
            self.assertIsInstance(done["compute_ms"], float)
            self.assertGreater(done["compute_ms"], 0.0)
            self.assertLessEqual(done["compute_ms"] / 1000.0, done["finished_at"] - done["started_at"] + 0.05)
            self.assertLess(done["result"]["evm_pct"], 2)
            self.assertEqual(done["result"]["input_samples"], frame["sample_count"])

    def test_error_terminal_state_also_reports_compute_time(self):
        with fixture_server() as (state, base, root):
            publish_qpsk(state, root)

            def boom(iq, fs, settings):
                raise RuntimeError("controlled backend failure (lifecycle, not numeric)")
            state.evm.worker = boom
            _, frame = request(base, "/api/status")
            code, job = request(base, "/api/evm/start", form(frame["frame_token"]))
            self.assertEqual(code, 202, job)
            done = wait_job(base, job["job_id"])
            self.assertEqual(done["state"], "ERROR")
            self.assertIsInstance(done["compute_ms"], float)
            self.assertIsNone(state.evm.active)

    def test_busy_start_is_a_409_and_does_not_replace_the_owned_job(self):
        with fixture_server() as (state, base, root):
            publish_qpsk(state, root)
            entered, release = threading.Event(), threading.Event()

            def held(iq, fs, settings):
                entered.set()
                release.wait(10)
                return {"fixture_lifecycle_only": True}
            state.evm.worker = held
            _, frame = request(base, "/api/status")
            try:
                code, job = request(base, "/api/evm/start", form(frame["frame_token"]))
                self.assertEqual(code, 202, job)
                self.assertTrue(entered.wait(5))
                for _ in range(3):
                    code, busy = request(base, "/api/evm/start", form(frame["frame_token"]))
                    self.assertEqual(code, 409, busy)
                self.assertEqual(state.evm.active, job["job_id"])
                code, running = request(base, "/api/evm/status?job_id=" + job["job_id"])
                self.assertEqual(running["state"], "RUNNING")
            finally:
                release.set()
                deadline = time.monotonic() + 5
                while state.evm.active and time.monotonic() < deadline:
                    time.sleep(0.01)
            self.assertIsNone(state.evm.active)


class PageContract(unittest.TestCase):
    def test_average_controls_exist_with_safe_defaults_and_n_stays_a_budget(self):
        self.assertRegex(INDEX_HTML, r'<input[^>]*type="checkbox"[^>]*id="avgEnable"(?![^>]*checked)[^>]*>')
        self.assertRegex(INDEX_HTML, r'<input[^>]*id="avgWindow"[^>]*value="5"')
        self.assertRegex(INDEX_HTML, r'min="1"[^>]*max="100"|max="100"[^>]*min="1"')
        for element in ("avgClearBtn", "avgStatus", "avgHelp"):
            self.assertIn('id="%s"' % element, INDEX_HTML)
        self.assertIn('id="nframes"', INDEX_HTML)
        self.assertIn("不是平均", INDEX_HTML, "capture-N budget must still say it is not an average")
        self.assertIn("线性功率", INDEX_HTML)
        self.assertIn("稀释", INDEX_HTML)

    def test_evm_has_an_explicit_auto_manual_control_and_separate_timing_readouts(self):
        self.assertRegex(INDEX_HTML, r'<select[^>]*id="evmUpdateMode"')
        for element in ("evmLiveStatus", "evmTiming", "evmRun"):
            self.assertIn('id="%s"' % element, INDEX_HTML)
        self.assertIn("分析当前帧", INDEX_HTML)
        for text in ("计算耗时", "显示间隔", "设置的刷新间隔"):
            self.assertIn(text, INDEX_HTML)

    def test_every_gate_closing_transition_marks_in_flight_automatic_jobs_stale(self):
        # Static pin of the hooks; the behaviour itself is proven in real Chromium by browser_live_avg.py
        # (barrier_transition_round_trips). Each closing transition must bump the gate generation.
        import re as _re
        for anchor in (r"function freeze\(reason\)\{\s*if\(typeof evmTransition", r"function setLock\(on\)\{if\(on&&!viewLocked&&typeof evmTransition",
                       r"autoRefresh'\)\.checked&&typeof evmTransition", r"!evm&&!el\('evmPage'\)\.hidden\)evmTransition",
                       r"if\(!evmAuto\(\)\)evmTransition", r"ctx\.gateGen!==evmGateGen", r"ctx\.gateGen=evmGateGen"):
            self.assertRegex(INDEX_HTML, anchor)
        self.assertIn("evmDecimSeen", INDEX_HTML)
        self.assertIn("invalidateEvm('抽取 D 已改变", INDEX_HTML)

    def test_page_exposes_read_only_commit_telemetry(self):
        self.assertIn("performance.now()", INDEX_HTML)
        self.assertRegex(INDEX_HTML, r"telemetry")


if __name__ == "__main__":
    unittest.main()
