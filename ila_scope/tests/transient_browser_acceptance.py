"""Real-Chromium acceptance of the transient I/Q viewport UI. Offline fixture ONLY.

Development-only (Playwright + Chromium); deliberately not named ``test_*`` so the
default offline test run never imports it.  Starts its own isolated
``browser_fixture`` (fake launcher, no Vivado/JTAG), runs the new cases, stops the
fixture, then runs the legacy ``browser_acceptance`` against a second fixture.

Usage: python -m ila_scope.tests.transient_browser_acceptance --output DIR
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import select
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import traceback
import zlib
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout

PROJECT = Path(__file__).resolve().parents[2]
PYTHON = "/usr/bin/python3.12"
FIXTURE_URL = re.compile(r"^http://127\.0\.0\.1:(\d+)$")
ANALYSIS_PATHS = ("/api/status", "/api/health")
FRAME_PATHS = ("/api/status", "/api/health", "/api/view", "/spectrum.png")
LEGACY_EXPECTED = 15


# ---------------------------------------------------------------- fixture ---

class Fixture:
    """One isolated browser_fixture child process owned by this script."""

    def __init__(self, logdir: Path, name: str):
        self.logfile = self.proc = None
        try:
            self.logfile = (logdir / f"{name}_fixture_stderr.log").open("w", encoding="utf-8")
            self.proc = subprocess.Popen(
                [PYTHON, "-u", "-m", "ila_scope.tests.browser_fixture"], cwd=PROJECT,
                stdout=subprocess.PIPE, stderr=self.logfile, text=True)
            ready, _, _ = select.select([self.proc.stdout], [], [], 60)
            if not ready:
                raise RuntimeError("fixture did not print its first line within 60 s")
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("fixture closed stdout before printing its first line "
                                   "(see its stderr log)")
            info = json.loads(line)
            match = FIXTURE_URL.match(info["url"])
            if not match:
                raise RuntimeError(f"refusing non-loopback fixture URL {info['url']!r}")
            self.url = info["url"]
            self.port = int(match.group(1))
            self.root = Path(info["root"])
            if not (self.root.name.startswith("ila_browser_fixture_") and self.root.is_dir()
                    and self.root.parent == Path(tempfile.gettempdir())):
                raise RuntimeError(f"not an isolated fixture root: {self.root}")
            self.csv = self.root / "fixture.csv"
        except BaseException as exc:
            # Unwind everything owned so far; the original startup failure stays
            # the raised exception and carries the observed cleanup record.
            try:
                record = self.close()
            except Exception as cleanup_exc:
                record = {"returncode": self.proc.returncode if self.proc else None,
                          "port_released": None,
                          "cleanup_error": f"{type(cleanup_exc).__name__}: {cleanup_exc}"}
            try:
                exc.fixture_cleanup = record
            except Exception:
                pass
            raise

    def write_csv(self, cycles_per_frame: float = 32, rows: int = 5120):
        """Synthetic I/Q in the fixture root; main peak = 19.2 MHz / cycles_per_frame."""
        with self.csv.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["Sample in Buffer", "fixture_i[15:0]", "fixture_q[15:0]"])
            w.writerow(["UNSIGNED", "HEX", "HEX"])
            for k in range(rows):
                angle = 2 * math.pi * (k // 20) / cycles_per_frame
                w.writerow([k, f"{int(10000 * math.cos(angle)) & 65535:04x}",
                            f"{int(10000 * math.sin(angle)) & 65535:04x}"])
        later = time.time() + 5
        os.utime(self.csv, (later, later))  # a new mtime so the analysis cache misses

    def port_open(self) -> bool:
        with socket.socket() as s:
            s.settimeout(0.5)
            return s.connect_ex(("127.0.0.1", self.port)) == 0

    def close(self) -> dict:
        released = None
        try:
            if self.proc is not None and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=15)
            if hasattr(self, "port"):
                for _ in range(50):
                    if not self.port_open():
                        released = True
                        break
                    time.sleep(0.1)
                else:
                    released = False
        finally:
            if self.proc is not None and self.proc.stdout is not None:
                self.proc.stdout.close()
            if self.logfile is not None:
                self.logfile.close()
        root = getattr(self, "root", None)
        if (root and root.name.startswith("ila_browser_fixture_")
                and root.parent == Path(tempfile.gettempdir()) and root.is_dir()):
            shutil.rmtree(root, ignore_errors=True)
        return {"returncode": self.proc.returncode if self.proc is not None else None,
                "port_released": released}


# ------------------------------------------------------------------ pages ---

class PageLog:
    """Every request the page makes (path + parsed query), in order."""

    def __init__(self, page):
        self.entries = []
        self.errors = []
        page.on("request", self._request)
        page.on("pageerror", lambda e: self.errors.append(str(e)))

    def _request(self, req):
        u = urlparse(req.url)
        self.entries.append({"method": req.method, "path": u.path, "url": req.url,
                             "query": parse_qs(u.query, keep_blank_values=True)})

    def mark(self) -> int:
        return len(self.entries)

    def since(self, mark: int, paths=FRAME_PATHS):
        return [e for e in self.entries[mark:] if e["path"] in paths]


class Ctx:
    def __init__(self, browser, fixture: Fixture, output: Path):
        self.browser, self.fixture, self.output = browser, fixture, output
        self.base = fixture.url
        self.shots = output / "screenshots"
        self.shots.mkdir(parents=True, exist_ok=True)
        self.page_errors = []
        self.current_case = ""
        # One record per page log: owning case, the page, a read cursor into
        # log.errors (each observed event is reported once) and a closed flag.
        self._records = []

    def _track(self, page):
        record = {"page": page, "log": page.log, "case": self.current_case,
                  "taken": 0, "closed": False}
        self._records.append(record)
        return record

    def _record_for(self, page):
        for record in self._records:
            if record["log"] is page.log:
                return record
        return self._track(page)  # hand-built page/log: owned by the case closing it

    def _collect(self, record):
        fresh = list(record["log"].errors[record["taken"]:])
        record["taken"] += len(fresh)
        self.page_errors += [f"{record['case']}: {e}" for e in fresh]

    def _close_owned(self, record):
        """Drain gates and close the context (both always attempted), then collect
        what the teardown dispatched. Returns the cleanup failures instead of raising."""
        problems = []
        if record["closed"]:
            self._collect(record)
            return problems
        record["closed"] = True
        page = record["page"]
        try:
            for gate in getattr(page, "gates", {}).values():
                try:
                    gate.drain()
                except Exception as exc:
                    problems.append(exc)
        finally:
            try:
                page.owner_context.close()
            except Exception as exc:
                problems.append(exc)
            finally:
                self._collect(record)
        return problems

    @staticmethod
    def _raise_cleanup(problems):
        if problems:
            for extra in problems[1:]:
                problems[0].add_note(f"further cleanup failure: {type(extra).__name__}: {extra}")
            raise problems[0]

    def new_page(self, width=1440, height=1100, auto_refresh=False, init_script=None,
                 before_goto=None):
        context = self.browser.new_context(viewport={"width": width, "height": height})
        record = None
        try:
            if init_script:
                context.add_init_script(init_script)
            if before_goto:
                before_goto(context)
            page = context.new_page()
            # Startup can exceed ten seconds on the mounted workspace under load;
            # this only extends fixture setup, not the behavioral assertions below.
            page.set_default_timeout(30000)
            page.log = PageLog(page)
            page.owner_context = context
            record = self._track(page)
            page.goto(self.base, wait_until="domcontentloaded")
            wait(page, "el('plot').naturalWidth>0 && !inFlight", "first frame committed", 90000)
            wait(page, "el('healthBadge').textContent!=='自检: —'", "first health report", 30000)
            page.set_default_timeout(10000)
            if not auto_refresh:
                page.locator("#autoRefresh").uncheck()
                idle(page)
            return page
        except BaseException as original:
            # No page is returned, so nobody else can close this context.
            if record is not None:
                problems = self._close_owned(record)
            else:
                problems = []
                try:
                    context.close()
                except Exception as exc:
                    problems.append(exc)
            for problem in problems:
                original.add_note("cleanup failure closing the page context: "
                                  f"{type(problem).__name__}: {problem}")
            raise

    def close_page(self, page):
        self._raise_cleanup(self._close_owned(self._record_for(page)))

    def close_open_pages(self):
        """Close every page still open (callback forgot, or a stage is ending)."""
        problems = []
        for record in list(self._records):
            if not record["closed"]:
                problems += self._close_owned(record)
        self._raise_cleanup(problems)

    def collect_all(self):
        """Pick up events dispatched after a page's own close (e.g. browser.close)."""
        for record in self._records:
            self._collect(record)

    def screenshot(self, page, name):
        path = self.shots / f"{name}.png"
        page.screenshot(path=str(path), full_page=True)
        return str(path.relative_to(self.output))


def wait(page, expression, what, timeout=10000):
    try:
        page.wait_for_function(expression, timeout=timeout)
    except PlaywrightTimeout:
        raise AssertionError(f"page never reached: {what} [{expression}]") from None


def idle(page):
    wait(page, "!inFlight && !controlBusy", "pipeline idle", 20000)


def committed(page):
    state = page.evaluate(
        "(typeof committed!=='undefined' && committed) ? {frameToken:committed.frameToken,"
        " renderToken:committed.renderToken, metadata:committed.metadata,"
        " range:committed.range, locked:viewLocked} : null")
    assert state is not None, "page has no committed frame state (committed)"
    return state


def has_control(page, control_id):
    return page.locator("#" + control_id).count() == 1


def first(query, key):
    values = query.get(key)
    assert values and len(values) == 1, f"{key} missing/repeated in {query}"
    return values[0]


# ------------------------------------------------------------------ cases ---

CONTROL_IDS = ["viewT0", "viewT1", "applyViewBtn", "zoomInBtn", "zoomOutBtn", "panLeftBtn",
               "panRightBtn", "waveYScale", "waveYMin", "waveYMax", "restoreViewBtn",
               "lockBtn", "latestBtn"]


def case_controls_present(ctx):
    page = ctx.new_page()
    try:
        missing = [i for i in CONTROL_IDS if not has_control(page, i)]
        assert not missing, f"missing transient controls: {missing}"
        spectrum_label = page.locator("label:has(#yScale)").inner_text()
        assert "频谱纵轴" in spectrum_label, spectrum_label
        assert "不停止采集" in page.locator("#lockState").inner_text()
        assert "不释放 JTAG" in page.locator("#lockState").inner_text()
        # The PNG is never CSS-stretched beyond its own pixels to fake detail.
        shown_width, natural = page.evaluate(
            "[el('plot').getBoundingClientRect().width, el('plot').naturalWidth]")
        assert 0 < shown_width <= natural + 0.5, (shown_width, natural)
        shot = ctx.screenshot(page, "initial_desktop")
        return {"controls": CONTROL_IDS, "spectrum_label": spectrum_label,
                "img_css_width": shown_width, "png_width": natural, "screenshot": shot}
    finally:
        ctx.close_page(page)


def case_apply_time_uses_same_frame_view(ctx):
    page = ctx.new_page()
    try:
        before = committed(page)
        info_before = page.locator("#info").inner_text()
        rows_before = page.locator("#mt").inner_text()
        mark = page.log.mark()
        page.locator("#viewT0").fill("2")
        page.locator("#viewT1").fill("6")
        page.locator("#applyViewBtn").click()
        wait(page, f"committed.renderToken!=={json.dumps(before['renderToken'])} && !inFlight",
             "view committed")
        reqs = page.log.since(mark)
        paths = [r["path"] for r in reqs]
        assert paths == ["/api/view", "/spectrum.png"], paths
        view, png = reqs
        assert first(view["query"], "frame_token") == before["frameToken"]
        assert first(view["query"], "time_start_us") == "2"
        assert first(view["query"], "time_end_us") == "6"
        extra = set(view["query"]) - {"frame_token", "yscale", "time_start_us", "time_end_us"}
        assert not extra, f"view request carries analysis/other params: {extra}"
        after = committed(page)
        assert after["frameToken"] == before["frameToken"]
        assert set(png["query"]) <= {"render_token", "_"}, png["query"]
        assert first(png["query"], "render_token") == after["renderToken"]
        xlim = after["metadata"]["waveform_axes"]["xlim_us"]
        assert xlim == [2.0, 6.0], xlim
        assert page.locator("#plot").evaluate("e => e.src.startsWith('blob:')")
        assert page.locator("#plot").evaluate("e => e.naturalWidth") == after["metadata"]["image_width"]
        assert page.locator("#info").inner_text() == info_before
        assert page.locator("#mt").inner_text() == rows_before
        return {"requests": [r["url"] for r in reqs], "frame_token": after["frameToken"],
                "render_token": after["renderToken"], "xlim_us": xlim,
                "selection": after["metadata"]["selection"]}
    finally:
        ctx.close_page(page)


def apply_view(page, t0="", t1="", y_mode="auto", y0="", y1=""):
    if page.locator("#viewT0").is_enabled():  # a single-sample frame disables the time fields
        page.locator("#viewT0").fill(t0)
        page.locator("#viewT1").fill(t1)
    page.locator("#waveYScale").select_option(y_mode)
    if y_mode == "manual":
        page.locator("#waveYMin").fill(y0)
        page.locator("#waveYMax").fill(y1)
    page.locator("#applyViewBtn").click()


def commit_input(page, selector, value):
    """Type into an input and leave it, so the browser fires exactly one real change event."""
    field = page.locator(selector)
    field.fill(value)
    field.press("Tab")


def wait_view_committed(page, old_render_token):
    wait(page, f"committed.renderToken!=={json.dumps(old_render_token)} && !inFlight",
         "a new same-frame view was committed")
    return committed(page)


def case_waveform_y_manual_and_auto(ctx):
    page = ctx.new_page()
    try:
        before = committed(page)
        mark = page.log.mark()
        apply_view(page, y_mode="manual", y0="-5000", y1="5000")
        manual = wait_view_committed(page, before["renderToken"])
        view = page.log.since(mark, ("/api/view",))[0]
        assert first(view["query"], "waveform_y_min") == "-5000"
        assert first(view["query"], "waveform_y_max") == "5000"
        assert "time_start_us" not in view["query"] and "time_end_us" not in view["query"]
        assert manual["metadata"]["waveform_axes"]["ylim_code"] == [-5000.0, 5000.0]
        mark = page.log.mark()
        apply_view(page, y_mode="auto")
        auto = wait_view_committed(page, manual["renderToken"])
        view = page.log.since(mark, ("/api/view",))[0]
        assert "waveform_y_min" not in view["query"] and "waveform_y_max" not in view["query"], view["query"]
        assert auto["metadata"]["waveform_axes"]["ylim_code"] != [-5000.0, 5000.0]
        assert [r["path"] for r in page.log.since(mark)] == ["/api/view", "/spectrum.png"]
        return {"manual_ylim_code": manual["metadata"]["waveform_axes"]["ylim_code"],
                "auto_ylim_code": auto["metadata"]["waveform_axes"]["ylim_code"]}
    finally:
        ctx.close_page(page)


# (t0, t1, y_mode, y0, y1, text the actionable error must contain)
INVALID_INPUTS = [
    ("", "5", "auto", "", "", "成对"),
    ("2", "", "auto", "", "", "成对"),
    ("abc", "5", "auto", "", "", "十进制"),
    ("NaN", "5", "auto", "", "", "十进制"),
    ("1", "Infinity", "auto", "", "", "十进制"),
    ("1", "inf", "auto", "", "", "十进制"),
    ("1", "1e999", "auto", "", "", "范围"),
    ("6", "2", "auto", "", "", "小于"),
    ("3", "3", "auto", "", "", "小于"),
    ("-1", "5", "auto", "", "", "帧内"),
    ("2", "99", "auto", "", "", "帧内"),
    ("", "", "manual", "", "10", "上限"),
    ("", "", "manual", "5", "1", "小于"),
    ("", "", "manual", "NaN", "5", "十进制"),
    ("", "", "manual", "-1e308", "1e308", "跨度"),
]


def case_numeric_validation_keeps_picture(ctx):
    page = ctx.new_page()
    try:
        before = committed(page)
        src = page.locator("#plot").get_attribute("src")
        evidence = []
        for t0, t1, mode, y0, y1, expect in INVALID_INPUTS:
            page.evaluate("message('viewMsg','')")
            mark = page.log.mark()
            apply_view(page, t0, t1, mode, y0, y1)
            page.wait_for_timeout(150)
            text = page.locator("#viewMsg").inner_text()
            sent = page.log.since(mark)
            assert not sent, f"invalid input {(t0, t1, mode, y0, y1)} still sent {[r['url'] for r in sent]}"
            assert "fail" in page.locator("#viewMsg").get_attribute("class").split(), (t0, t1, text)
            assert expect in text, f"{(t0, t1, mode, y0, y1)}: expected {expect!r} in {text!r}"
            assert page.locator("#plot").get_attribute("src") == src
            assert committed(page)["renderToken"] == before["renderToken"]
            evidence.append({"input": [t0, t1, mode, y0, y1], "message": text})
        # Well-formed but no real sample inside: the backend refuses, the picture stays.
        page.evaluate("message('viewMsg','')")
        mark = page.log.mark()
        apply_view(page, "3.0000001", "3.0000002")
        wait(page, "!inFlight && el('viewMsg').classList.contains('fail')", "backend rejection shown")
        assert [r["path"] for r in page.log.since(mark)] == ["/api/view"]
        assert "No analyzed sample" in page.locator("#viewMsg").inner_text()
        assert page.locator("#plot").get_attribute("src") == src
        assert committed(page)["renderToken"] == before["renderToken"]
        evidence.append({"input": ["3.0000001", "3.0000002"],
                         "message": page.locator("#viewMsg").inner_text()})
        return {"rejected": evidence}
    finally:
        ctx.close_page(page)


def close(a, b, tol=1e-9):
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def oracle_x(kind, axis, frame, period):
    """Independent restatement of the spec: half about the centre, double, half-window pan.

    Returns the expected window, ``"full"`` for the whole frame, or ``axis`` itself when
    nothing can move (frame edge / one-sample-period floor)."""
    lo, hi = axis
    first_t, last_t = frame
    width, centre = hi - lo, (lo + hi) / 2
    if kind == "in":
        if width <= period * (1 + 1e-9):
            return list(axis)
        new_w = max(width / 2, period)
    elif kind == "out":
        new_w = width * 2
    else:
        new_w = width
    if new_w >= last_t - first_t:
        return "full"
    start = centre - new_w / 2 if kind in ("in", "out") else lo + (width / 2 if kind == "right" else -width / 2)
    start = min(max(start, first_t), last_t - new_w)
    return [start, start + new_w]


def case_zoom_pan_restore(ctx):
    page = ctx.new_page()
    try:
        state = committed(page)
        frame = state["metadata"]["frame"]["time_range_us"]
        period = 1e6 / state["metadata"]["frame"]["analysis_fs_hz"]
        steps = []

        def press(button, kind):
            before = committed(page)
            axis = before["metadata"]["waveform_axes"]["xlim_us"]
            expected = oracle_x(kind, axis, frame, period)
            if expected == "full" and close(axis[0], frame[0]) and close(axis[1], frame[1]):
                expected = list(axis)
            mark = page.log.mark()
            page.locator("#" + button).click()
            if expected != "full" and close(expected[0], axis[0]) and close(expected[1], axis[1]):
                page.wait_for_timeout(200)
                assert not page.log.since(mark), f"{kind} at the boundary must not send a request"
                return before, None
            after = wait_view_committed(page, before["renderToken"])
            got = after["metadata"]["waveform_axes"]["xlim_us"]
            paths = [r["path"] for r in page.log.since(mark)]
            assert paths == ["/api/view", "/spectrum.png"], paths
            view = page.log.since(mark, ("/api/view",))[0]["query"]
            assert first(view, "frame_token") == before["frameToken"]
            if expected == "full":
                expected = list(frame)
                assert "time_start_us" not in view and "time_end_us" not in view, view
            else:
                assert close(float(first(view, "time_start_us")), expected[0])
                assert close(float(first(view, "time_end_us")), expected[1])
            assert close(got[0], expected[0]) and close(got[1], expected[1]), (kind, axis, expected, got)
            assert got[0] >= frame[0] - 1e-9 and got[1] <= frame[1] + 1e-9 and got[1] > got[0]
            steps.append({"action": kind, "from": axis, "to": got})
            return after, got

        press("zoomInBtn", "in")
        press("zoomInBtn", "in")
        press("panRightBtn", "right")
        press("zoomOutBtn", "out")
        for _ in range(8):  # drive to the right edge: width is kept at the boundary
            _, got = press("panRightBtn", "right")
            if got is None:
                break
        edge = committed(page)["metadata"]["waveform_axes"]["xlim_us"]
        assert close(edge[1], frame[1]), edge
        for _ in range(12):
            _, got = press("panLeftBtn", "left")
            if got is None:
                break
        edge = committed(page)["metadata"]["waveform_axes"]["xlim_us"]
        assert close(edge[0], frame[0]), edge
        smallest = None
        for _ in range(14):  # zoom to the floor: never a zero-width window
            _, got = press("zoomInBtn", "in")
            if got is None:
                break
            smallest = got
        final = committed(page)
        width = final["metadata"]["waveform_axes"]["xlim_us"][1] - final["metadata"]["waveform_axes"]["xlim_us"][0]
        assert width >= period * (1 - 1e-6), (width, period)
        assert final["metadata"]["selection"]["selected_count"] >= 1
        # Zoom out far enough and the window is the whole frame again.
        for _ in range(14):
            _, got = press("zoomOutBtn", "out")
            if got is None:
                break
        # Restore: panorama of the same locked frame, no new status.
        press("zoomInBtn", "in")
        locked = committed(page)
        assert locked["locked"] is True
        mark = page.log.mark()
        page.locator("#restoreViewBtn").click()
        restored = wait_view_committed(page, locked["renderToken"])
        reqs = page.log.since(mark)
        assert [r["path"] for r in reqs] == ["/api/view", "/spectrum.png"], reqs
        assert "time_start_us" not in reqs[0]["query"] and "time_end_us" not in reqs[0]["query"]
        assert restored["locked"] is True, "restore must not unlock the display"
        assert restored["frameToken"] == locked["frameToken"]
        full = restored["metadata"]["waveform_axes"]["xlim_us"]
        assert close(full[0], frame[0]) and close(full[1], frame[1])
        assert page.locator("#viewT0").input_value() == "" and page.locator("#viewT1").input_value() == ""
        shot = ctx.screenshot(page, "restored_panorama_desktop")
        return {"frame_time_range_us": frame, "sample_period_us": period, "steps": steps,
                "min_window_us": smallest, "screenshot": shot}
    finally:
        ctx.close_page(page)


def case_lock_blocks_new_frames_until_return_latest(ctx):
    page = ctx.new_page(auto_refresh=True)
    try:
        page.locator("#refreshMs").fill("250")
        page.locator("#refreshMs").dispatch_event("change")
        wait(page, "!inFlight", "idle")
        initial = committed(page)
        # Auto-refresh can legally commit between Python/Playwright calls before
        # the real view click. Observe that action's entry atomically, without
        # pausing the timer or changing the action/locking implementation.
        page.evaluate("""() => {
          window.__lockCaseBaseline=null;
          const originalAction=viewAction;
          viewAction=function(){
            if(!window.__lockCaseBaseline){
              window.__lockCaseBaseline={
                frame:{frameToken:committed.frameToken,renderToken:committed.renderToken},
                info:el('info').innerText,rows:el('mt').innerText};
            }
            return originalAction.apply(this,arguments);
          };
        }""")
        apply_view(page, "2", "6")
        locked = wait_view_committed(page, initial["renderToken"])
        baseline = page.evaluate("window.__lockCaseBaseline")
        assert baseline is not None, "real view action entry was not observed"
        before = baseline["frame"]
        info_before, rows_before = baseline["info"], baseline["rows"]
        assert "main=0.600000 MHz" in info_before
        assert locked["frameToken"] == before["frameToken"], "view action changed its entry frame"
        assert locked["locked"] is True
        ctx.screenshot(page, "locked_zoomed_desktop")
        ctx.fixture.write_csv(cycles_per_frame=16)  # newer frame (1.2 MHz) appears on disk
        mark = page.log.mark()
        page.wait_for_timeout(2000)  # eight refresh periods
        assert page.locator("#autoRefresh").is_checked(), "auto-refresh preference must survive a lock"
        assert not page.log.since(mark), [r["url"] for r in page.log.since(mark)]
        assert not [e for e in page.log.entries[mark:] if e["method"] == "POST"]
        assert page.locator("#info").inner_text() == info_before
        assert page.locator("#mt").inner_text() == rows_before
        assert committed(page)["frameToken"] == before["frameToken"]
        assert "不停止采集" in page.locator("#lockState").inner_text()
        assert "不释放 JTAG" in page.locator("#lockState").inner_text()
        mark = page.log.mark()
        page.locator("#latestBtn").click()
        wait(page, f"committed.frameToken!=={json.dumps(before['frameToken'])} && !inFlight",
             "newest frame committed")
        latest = committed(page)
        paths = [r["path"] for r in page.log.since(mark)][:3]
        assert paths == ["/api/status", "/api/view", "/spectrum.png"], paths
        assert "main=1.200000 MHz" in page.locator("#info").inner_text()
        assert latest["locked"] is False
        assert latest["range"] == {"t0": None, "t1": None, "y0": None, "y1": None}
        assert page.locator("#viewT0").input_value() == ""
        # Auto-refresh resumes by itself once the display is unlocked again.
        mark = page.log.mark()
        wait(page, "true", "tick")
        page.wait_for_timeout(1500)
        assert [r for r in page.log.since(mark) if r["path"] == "/api/status"], "auto-refresh did not resume"
        # An explicit lock freezes the display without any capture control request.
        page.locator("#lockBtn").click()
        mark = page.log.mark()
        page.wait_for_timeout(1200)
        assert not page.log.since(mark)
        assert committed(page)["locked"] is True
        assert not [e for e in page.log.entries if e["path"].startswith("/api/capture")]
        return {"locked_frame": before["frameToken"], "latest_frame": latest["frameToken"],
                "locked_info": info_before, "latest_info": page.locator("#info").inner_text()}
    finally:
        ctx.close_page(page)


def case_analysis_change_drops_locked_view(ctx):
    page = ctx.new_page()
    try:
        before = committed(page)
        apply_view(page, "2", "6")
        wait_view_committed(page, before["renderToken"])
        mark = page.log.mark()
        commit_input(page, "#decim", "10")
        wait(page, f"committed.frameToken!=={json.dumps(before['frameToken'])} && !inFlight",
             "frame for D=10 committed")
        after = committed(page)
        status = page.log.since(mark, ("/api/status",))[0]
        assert first(status["query"], "decimation") == "10"
        assert after["locked"] is False
        assert after["range"] == {"t0": None, "t1": None, "y0": None, "y1": None}
        assert after["metadata"]["frame"]["sample_count"] == 512
        assert close(after["metadata"]["frame"]["analysis_fs_hz"], 38.4e6)
        assert page.locator("#viewT0").input_value() == ""
        assert page.locator("#fsMhz").input_value() == "38.4"
        # Spurs is an analysis parameter too: it also ends a locked view.
        apply_view(page, "2", "6")
        zoomed = wait_view_committed(page, after["renderToken"])
        assert zoomed["locked"] is True
        mark = page.log.mark()
        commit_input(page, "#spursN", "5")
        wait(page, "!inFlight && viewLocked===false", "spurs change returned to the latest frame")
        status = page.log.since(mark, ("/api/status",))[0]
        assert first(status["query"], "spurs") == "5"
        assert committed(page)["range"] == {"t0": None, "t1": None, "y0": None, "y1": None}
        return {"old_sample_count": before["metadata"]["frame"]["sample_count"],
                "new_sample_count": 512, "new_fs_hz": after["metadata"]["frame"]["analysis_fs_hz"],
                "spurs_status_query": status["url"]}
    finally:
        ctx.close_page(page)


def patch_single_sample(route):
    """Synthetic UI boundary only: analysis requires >=16 real samples. Pair status/view
    counts at one; the real PNG stays untouched and is not evidence of an N=1 analysis."""
    response = route.fetch()
    body = response.json()
    if route.request.url.partition("?")[0].endswith("/api/status"):
        body["sample_count"] = 1
    elif body.get("ok"):
        m = body["metadata"]
        m["frame"].update(sample_count=1, time_range_us=[0.0, 0.0])
        m["waveform_axes"]["xlim_us"] = [-0.0260416, 0.0260416]
        m["selection"].update(first_index=0, last_index=0, selected_count=1, displayed_count=1,
                              minmax_reduced=False)
    route.fulfill(response=response, json=body)


def case_single_sample_blocks_time_actions(ctx):
    def install_single_sample_contract(context):
        context.route("**/api/status?*", patch_single_sample)
        context.route("**/api/view*", patch_single_sample)
    page = ctx.new_page(before_goto=install_single_sample_contract)
    try:
        state = committed(page)
        assert state["metadata"]["frame"]["sample_count"] == 1
        for control in ("viewT0", "viewT1", "zoomInBtn", "zoomOutBtn", "panLeftBtn", "panRightBtn"):
            assert page.locator("#" + control).is_disabled(), control + " must be disabled"
        assert page.locator("#restoreViewBtn").is_enabled()
        assert "单样本" in page.locator("#viewMsg").inner_text()
        mark = page.log.mark()
        apply_view(page, y_mode="manual", y0="-100", y1="100")
        wait_view_committed(page, state["renderToken"])
        view = page.log.since(mark, ("/api/view",))[0]["query"]
        assert "time_start_us" not in view and "time_end_us" not in view
        assert first(view, "waveform_y_min") == "-100"
        restored_from = committed(page)
        mark = page.log.mark()
        page.locator("#restoreViewBtn").click()
        wait_view_committed(page, restored_from["renderToken"])
        view = page.log.since(mark, ("/api/view",))[0]["query"]
        assert not ({"time_start_us", "time_end_us", "waveform_y_min", "waveform_y_max"} & set(view))
        assert not page.log.errors, page.log.errors
        return {"time_range_us": state["metadata"]["frame"]["time_range_us"],
                "padded_xlim_us": state["metadata"]["waveform_axes"]["xlim_us"]}
    finally:
        ctx.close_page(page)


RECORDER = """
window.__rec = [];
['pointerdown', 'pointermove', 'pointerup'].forEach(function (t) {
  document.addEventListener(t, function (e) {
    window.__rec.push({t: t, x: e.clientX, y: e.clientY, id: e.pointerId});
  }, true);
});
"""


def plot_rect(page):
    page.locator("#plot").scroll_into_view_if_needed()
    return page.evaluate("(() => {const r = el('plot').getBoundingClientRect();"
                         " return {x: r.left, y: r.top, width: r.width, height: r.height};})()")


def css_point(meta, rect, image_x, image_y):
    """Viewport CSS point of an image pixel, from the real img rect and the PNG size."""
    return (rect["x"] + image_x * rect["width"] / meta["image_width"],
            rect["y"] + image_y * rect["height"] / meta["image_height"])


def axes_point(meta, rect, fx, fy):
    left, top, right, bottom = meta["waveform_axes"]["bbox_px"]
    return css_point(meta, rect, left + fx * (right - left), top + fy * (bottom - top))


def drag_oracle(meta, rect, down, up):
    """Expected view range for a drag between two *recorded* event positions (Y reversed)."""
    sx, sy = meta["image_width"] / rect["width"], meta["image_height"] / rect["height"]
    left, top, right, bottom = meta["waveform_axes"]["bbox_px"]
    x0, x1 = (min(max((p["x"] - rect["x"]) * sx, left), right) for p in (down, up))
    y0, y1 = (min(max((p["y"] - rect["y"]) * sy, top), bottom) for p in (down, up))
    xl, yl = meta["waveform_axes"]["xlim_us"], meta["waveform_axes"]["ylim_code"]
    frame = meta["frame"]["time_range_us"]
    t = lambda x: xl[0] + (x - left) / (right - left) * (xl[1] - xl[0])
    code = lambda y: yl[1] - (y - top) / (bottom - top) * (yl[1] - yl[0])
    return {"t0": max(t(min(x0, x1)), frame[0]), "t1": min(t(max(x0, x1)), frame[1]),
            "y0": code(max(y0, y1)), "y1": code(min(y0, y1)),
            "css_box": {"x": rect["x"] + min(x0, x1) / sx, "y": rect["y"] + min(y0, y1) / sy,
                        "width": abs(x1 - x0) / sx, "height": abs(y1 - y0) / sy}}


def mouse_drag(page, start, end, hold=None):
    """Real mouse drag; ``hold`` runs while the button is still down."""
    page.mouse.move(*start)
    page.mouse.down()
    mid = ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
    page.mouse.move(*mid, steps=3)
    page.mouse.move(*end, steps=3)
    if hold:
        hold()
    page.mouse.up()


def recorded(page):
    rec = page.evaluate("window.__rec")
    downs = [r for r in rec if r["t"] == "pointerdown"]
    ups = [r for r in rec if r["t"] == "pointerup"]
    assert downs and ups, rec
    return downs[-1], ups[-1], rec


def assert_drag_request(page, mark, state_before, oracle):
    reqs = page.log.since(mark)
    assert [r["path"] for r in reqs] == ["/api/view", "/spectrum.png"], [r["url"] for r in reqs]
    query = reqs[0]["query"]
    assert first(query, "frame_token") == state_before["frameToken"]
    for name, key in (("time_start_us", "t0"), ("time_end_us", "t1"),
                      ("waveform_y_min", "y0"), ("waveform_y_max", "y1")):
        assert close(float(first(query, name)), oracle[key], 1e-6), (name, query[name], oracle[key])
    return reqs


def drag_once(ctx, page, start_f, end_f, tag):
    """Drag across fractions of the waveform axes; verify overlay, one request, coordinates."""
    state = committed(page)
    meta = state["metadata"]
    rect = plot_rect(page)
    start, end = axes_point(meta, rect, *start_f), axes_point(meta, rect, *end_f)
    page.evaluate("window.__rec = []")
    mark = page.log.mark()
    seen = {}

    def while_down():
        down, last, _ = recorded_partial(page)
        seen["box"] = page.locator("#dragBox").bounding_box()
        seen["visible"] = page.locator("#dragBox").is_visible()
        seen["capture"] = page.evaluate("el('plot').hasPointerCapture(%d)" % down["id"])
        seen["moved_requests"] = [r["url"] for r in page.log.since(mark)]
        seen["expected_live"] = drag_oracle(meta, rect, down, last)
        seen["pointer_events"] = page.evaluate("getComputedStyle(el('dragBox')).pointerEvents")

    mouse_drag(page, start, end, hold=while_down)
    down, up, _ = recorded(page)
    oracle = drag_oracle(meta, rect, down, up)
    assert seen["visible"], "overlay must be visible while dragging"
    assert seen["capture"], "pointer capture must be held while dragging"
    assert seen["pointer_events"] == "none", "overlay must not intercept the mouse"
    assert not seen["moved_requests"], f"pointermove must only draw: {seen['moved_requests']}"
    live = seen["expected_live"]["css_box"]
    for key in ("x", "y", "width", "height"):
        assert abs(seen["box"][key] - live[key]) <= 1.5, (key, seen["box"], live)
    wait_view_committed(page, state["renderToken"])
    reqs = assert_drag_request(page, mark, state, oracle)
    after = committed(page)
    xlim = after["metadata"]["waveform_axes"]["xlim_us"]
    assert close(xlim[0], oracle["t0"], 1e-6) and close(xlim[1], oracle["t1"], 1e-6), (xlim, oracle)
    assert after["locked"] is True
    assert not page.locator("#dragBox").is_visible()
    return {"drag": tag, "css_start": start, "css_end": end, "recorded_down": down,
            "recorded_up": up, "img_rect": rect, "bbox_px": meta["waveform_axes"]["bbox_px"],
            "image_size": [meta["image_width"], meta["image_height"]],
            "expected": {k: oracle[k] for k in ("t0", "t1", "y0", "y1")},
            "requests": [r["url"] for r in reqs], "frame_token": after["frameToken"],
            "render_token": after["renderToken"], "actual_xlim_us": xlim,
            "actual_ylim_code": after["metadata"]["waveform_axes"]["ylim_code"]}


def recorded_partial(page):
    rec = page.evaluate("window.__rec")
    downs = [r for r in rec if r["t"] == "pointerdown"]
    moves = [r for r in rec if r["t"] == "pointermove"]
    assert downs and moves, rec
    return downs[-1], moves[-1], rec


def case_drag_box_forward_reverse_and_clamped(ctx):
    page = ctx.new_page(init_script=RECORDER)
    try:
        evidence = [drag_once(ctx, page, (0.2, 0.25), (0.6, 0.75), "forward")]
        ctx.screenshot(page, "after_forward_drag_desktop")
        evidence.append(drag_once(ctx, page, (0.85, 0.8), (0.3, 0.2), "reverse_in_zoomed_view"))
        # Release far outside the axes: clamped to the axes edges, never beyond the data.
        state = committed(page)
        meta = state["metadata"]
        rect = plot_rect(page)
        left, top, right, bottom = meta["waveform_axes"]["bbox_px"]
        start = axes_point(meta, rect, 0.4, 0.4)
        end = css_point(meta, rect, right + 0.6 * (meta["image_width"] - right),
                        bottom + 0.2 * (meta["image_height"] - bottom))
        page.evaluate("window.__rec = []")
        mark = page.log.mark()
        mouse_drag(page, start, end)
        down, up, _ = recorded(page)
        oracle = drag_oracle(meta, rect, down, up)
        wait_view_committed(page, state["renderToken"])
        assert_drag_request(page, mark, state, oracle)
        xlim = meta["waveform_axes"]["xlim_us"]
        assert close(oracle["t1"], min(xlim[1], meta["frame"]["time_range_us"][1]))
        assert close(oracle["y0"], meta["waveform_axes"]["ylim_code"][0])
        evidence.append({"drag": "released_outside_axes_clamped", "expected": {
            k: oracle[k] for k in ("t0", "t1", "y0", "y1")}})
        return {"drags": evidence}
    finally:
        ctx.close_page(page)


def assert_quiet_drag(page, start, end, what, key_after=None):
    """A drag that must be ignored: no overlay at any point, no request, same picture."""
    state = committed(page)
    src = page.locator("#plot").get_attribute("src")
    mark = page.log.mark()
    boxes = []
    page.mouse.move(*start)
    page.mouse.down()
    page.mouse.move(*end, steps=5)
    boxes.append(page.locator("#dragBox").is_visible())
    if key_after:
        key_after()
    page.mouse.up()
    page.wait_for_timeout(250)
    assert not any(boxes), f"{what}: overlay appeared"
    assert not page.log.since(mark), f"{what}: sent {[r['url'] for r in page.log.since(mark)]}"
    assert not page.locator("#dragBox").is_visible()
    assert page.locator("#plot").get_attribute("src") == src
    assert committed(page)["renderToken"] == state["renderToken"]
    return {"case": what}


def case_drag_ignored_or_cancelled(ctx):
    page = ctx.new_page(init_script=RECORDER)
    try:
        meta = committed(page)["metadata"]
        rect = plot_rect(page)
        left, top, right, bottom = meta["waveform_axes"]["bbox_px"]
        evidence = []
        # Start in the lower (spectrum) axes, in the margins outside any axes.
        lower = css_point(meta, rect, (left + right) / 2, bottom + 0.75 * (meta["image_height"] - bottom))
        lower_end = css_point(meta, rect, right - 40, meta["image_height"] - 10)
        evidence.append(assert_quiet_drag(page, lower, lower_end, "start_in_spectrum_axes"))
        margin = css_point(meta, rect, left * 0.4, (top + bottom) / 2)
        margin_end = css_point(meta, rect, right - 40, (top + bottom) / 2 + 30)
        evidence.append(assert_quiet_drag(page, margin, margin_end, "start_left_of_axes"))
        # Too small (a stray click or a 2 px wobble) → no request, explained.
        a = axes_point(meta, rect, 0.5, 0.5)
        mark = page.log.mark()
        page.mouse.move(*a)
        page.mouse.down()
        page.mouse.move(a[0] + 2, a[1] + 2)
        page.mouse.up()
        page.wait_for_timeout(250)
        assert not page.log.since(mark)
        evidence.append({"case": "click_without_drag"})
        page.mouse.move(*a)
        page.mouse.down()
        page.mouse.move(a[0] + 60, a[1] + 2, steps=4)  # wide but only 2 px tall
        page.mouse.up()
        page.wait_for_timeout(250)
        assert not page.log.since(mark)
        assert "太小" in page.locator("#viewMsg").inner_text()
        evidence.append({"case": "too_thin_selection", "message": page.locator("#viewMsg").inner_text()})
        # pointercancel after a real drag start: overlay removed, nothing released into a request.
        b = axes_point(meta, rect, 0.7, 0.7)

        def cancel():
            pid = page.evaluate("window.__rec.filter(r => r.t==='pointerdown').pop().id")
            assert page.locator("#dragBox").is_visible(), "drag should be live before the cancel"
            page.evaluate("el('plot').dispatchEvent(new PointerEvent('pointercancel',"
                          "{pointerId: %d, bubbles: true}))" % pid)
            assert not page.locator("#dragBox").is_visible(), "pointercancel must hide the overlay"

        page.mouse.move(*a)
        page.mouse.down()
        page.mouse.move(*b, steps=5)
        cancel()
        page.mouse.up()
        page.wait_for_timeout(250)
        assert not page.log.since(mark)
        evidence.append({"case": "pointercancel"})
        # Escape cancels too.
        page.mouse.move(*a)
        page.mouse.down()
        page.mouse.move(*b, steps=5)
        assert page.locator("#dragBox").is_visible()
        page.keyboard.press("Escape")
        assert not page.locator("#dragBox").is_visible()
        page.mouse.up()
        page.wait_for_timeout(250)
        assert not page.log.since(mark)
        evidence.append({"case": "escape"})
        # Native image dragging is suppressed and the overlay is click-through.
        assert page.evaluate("el('plot').draggable") is False
        assert page.evaluate("el('plot').dispatchEvent(new DragEvent('dragstart',{cancelable:true,bubbles:true})) === false")
        assert page.evaluate("getComputedStyle(el('plot')).touchAction") == "none"
        return {"ignored": evidence}
    finally:
        ctx.close_page(page)


def case_drag_cancelled_by_resize_and_new_generation(ctx):
    page = ctx.new_page(init_script=RECORDER)
    try:
        state = committed(page)
        meta = state["metadata"]
        rect = plot_rect(page)
        a, b = axes_point(meta, rect, 0.2, 0.2), axes_point(meta, rect, 0.6, 0.6)
        evidence = []
        # (1) resize while the button is down.
        mark = page.log.mark()
        page.mouse.move(*a)
        page.mouse.down()
        page.mouse.move(*b, steps=5)
        assert page.locator("#dragBox").is_visible()
        page.set_viewport_size({"width": 1300, "height": 1100})
        page.wait_for_timeout(100)
        assert not page.locator("#dragBox").is_visible(), "resize must cancel the drag"
        page.mouse.up()
        page.wait_for_timeout(250)
        assert not page.log.since(mark), [r["url"] for r in page.log.since(mark)]
        evidence.append({"case": "resize"})
        # (2) another view generation commits while the drag is open: the old rectangle,
        # drawn on the old metadata, must not be published against the new axes.
        page.set_viewport_size({"width": 1440, "height": 1100})
        page.wait_for_timeout(100)
        state = committed(page)
        meta = state["metadata"]
        rect = plot_rect(page)
        a, b = axes_point(meta, rect, 0.2, 0.2), axes_point(meta, rect, 0.6, 0.6)
        page.mouse.move(*a)
        page.mouse.down()
        page.mouse.move(*b, steps=5)
        assert page.locator("#dragBox").is_visible()
        mark = page.log.mark()
        page.evaluate("zoomView('in')")
        wait_view_committed(page, state["renderToken"])
        assert not page.locator("#dragBox").is_visible(), "a new generation must cancel the drag"
        page.mouse.up()
        page.wait_for_timeout(300)
        views = page.log.since(mark, ("/api/view",))
        assert len(views) == 1, [r["url"] for r in views]  # only the zoom, never the stale rectangle
        evidence.append({"case": "new_generation", "view_requests": [r["url"] for r in views]})
        # (3) Freeze and (4) an explicit return to the latest frame also end an open drag.
        for call in ("freeze('test freeze')", "returnLatest()"):
            wait(page, "!inFlight", "idle before the next drag")
            state = committed(page)
            meta = state["metadata"]
            rect = plot_rect(page)
            a, b = axes_point(meta, rect, 0.2, 0.2), axes_point(meta, rect, 0.6, 0.6)
            page.mouse.move(*a)
            page.mouse.down()
            page.mouse.move(*b, steps=5)
            assert page.locator("#dragBox").is_visible()
            mark = page.log.mark()
            page.evaluate(call)
            assert not page.locator("#dragBox").is_visible(), f"{call} must cancel the drag"
            page.mouse.up()
            wait(page, "!inFlight", f"{call} settled")
            page.wait_for_timeout(200)
            views = page.log.since(mark, ("/api/view",))
            assert all("time_start_us" not in v["query"] for v in views), [v["url"] for v in views]
            evidence.append({"case": call, "requests": [r["url"] for r in page.log.since(mark)]})
        return {"cancelled": evidence}
    finally:
        ctx.close_page(page)


def case_drag_narrow_viewport(ctx):
    page = ctx.new_page(width=420, height=900, init_script=RECORDER)
    try:
        meta = committed(page)["metadata"]
        rect = plot_rect(page)
        assert rect["width"] < meta["image_width"] * 0.5, "420 px viewport must scale the PNG down"
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 2")
        ctx.screenshot(page, "narrow_420_before_drag")
        evidence = [drag_once(ctx, page, (0.15, 0.2), (0.7, 0.8), "forward_420px")]
        evidence.append(drag_once(ctx, page, (0.9, 0.9), (0.2, 0.1), "reverse_420px"))
        ctx.screenshot(page, "narrow_420_after_drag")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 2")
        return {"viewport": [420, 900], "css_img_width": rect["width"],
                "png_width": meta["image_width"], "drags": evidence}
    finally:
        ctx.close_page(page)


# --------------------------------------------------------------- races ------

BLOB_COUNTER = """
(function () {
  var create = URL.createObjectURL.bind(URL), revoke = URL.revokeObjectURL.bind(URL);
  window.__blobs = new Set();
  URL.createObjectURL = function (b) { var u = create(b); window.__blobs.add(u); return u; };
  URL.revokeObjectURL = function (u) { window.__blobs.delete(u); return revoke(u); };
})();
"""
# Harness-only: make Abort a no-op so late promises can only be stopped by the page's own
# generation check (never injected into the product page source).
NO_ABORT = "AbortController.prototype.abort = function () {};"


def make_png(width: int, height: int) -> bytes:
    """A valid white RGB PNG of the given size (decodes fine, but is the wrong size)."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    raw = b"".join(b"\x00" + b"\xff\xff\xff" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


TINY_PNG = make_png(1, 1)


class Gate:
    """Intercepts one endpoint. 'hold' fetches the real response but delivers it only when
    the test releases it, so an *old* response can arrive after newer work finished."""

    def __init__(self, context, pattern):
        self.mode, self.held, self.mutate, self.error = "pass", [], None, "late boom"
        context.route(pattern, self._handle)

    def _handle(self, route):
        if self.mode == "hold":
            self.held.append((route, route.fetch()))
        elif self.mode == "fail":
            route.fulfill(status=500, json={"ok": False, "error": self.error})
        elif self.mode == "mutate":
            self.mutate(route)
        else:
            route.continue_()

    def drain(self):
        """Deliver anything a failed case left held, so closing the page is quiet."""
        self.mode = "pass"
        while self.held:
            route, response = self.held.pop()
            try:
                route.fulfill(response=response)
            except Exception:
                pass

    def wait_held(self, page, count=1):
        for _ in range(200):
            if len(self.held) >= count:
                return
            page.wait_for_timeout(50)
        raise AssertionError(f"gate never held {count} response(s)")

    def release(self, page, index=0, failure=False):
        route, response = self.held.pop(index)
        if failure:
            route.fulfill(status=500, json={"ok": False, "error": self.error})
        else:
            route.fulfill(response=response)
        page.wait_for_timeout(400)


def gated_page(ctx, init_script=BLOB_COUNTER, **kwargs):
    gates = {}

    def install(context):
        gates["status"] = Gate(context, "**/api/status*")
        gates["view"] = Gate(context, "**/api/view*")
        gates["png"] = Gate(context, "**/spectrum.png*")
        gates["start"] = Gate(context, "**/api/capture/start")

    page = ctx.new_page(init_script=init_script, before_goto=install, **kwargs)
    page.gates = gates
    return page, gates


def live_blobs(page):
    return page.evaluate("window.__blobs.size")


def snapshot(page):
    return page.evaluate("({info: el('info').textContent, rows: el('mt').textContent,"
                         " src: el('plot').getAttribute('src'), token: committed.frameToken,"
                         " render: committed.renderToken, fs: el('fsMhz').value})")


def case_rapid_actions_latest_wins(ctx):
    page, gates = gated_page(ctx)
    gate = gates["view"]
    try:
        before = committed(page)
        gate.mode = "hold"
        apply_view(page, "2", "6")
        gate.wait_held(page)
        gate.mode = "pass"
        apply_view(page, "8", "10")
        newest = wait_view_committed(page, before["renderToken"])
        assert newest["metadata"]["waveform_axes"]["xlim_us"] == [8.0, 10.0]
        shown = snapshot(page)
        gate.release(page)  # the older request answers last
        assert snapshot(page) == shown, "a late older view overwrote the newest one"
        assert "fail" not in page.locator("#viewMsg").get_attribute("class").split()
        # Presses accumulate on the newest *requested* window, not on the old axes.
        page.locator("#restoreViewBtn").click()
        full = wait_view_committed(page, newest["renderToken"])
        frame = full["metadata"]["frame"]["time_range_us"]
        gate.mode = "hold"
        page.locator("#zoomInBtn").click()
        gate.wait_held(page)
        gate.mode = "pass"
        page.locator("#zoomInBtn").click()
        wait(page, f"committed.renderToken!=={json.dumps(full['renderToken'])} && !inFlight",
             "second zoom committed")
        got = committed(page)["metadata"]["waveform_axes"]["xlim_us"]
        span = frame[1] - frame[0]
        want = [frame[0] + span * 3 / 8, frame[0] + span * 5 / 8]
        assert close(got[0], want[0]) and close(got[1], want[1]), (got, want)
        shown = snapshot(page)
        gate.release(page)
        assert snapshot(page) == shown
        assert live_blobs(page) == 1, f"object URLs leaked: {live_blobs(page)}"
        return {"final_xlim_us": got, "expected_xlim_us": want, "live_object_urls": live_blobs(page)}
    finally:
        ctx.close_page(page)


def case_late_old_responses_cannot_overwrite(ctx):
    evidence = []
    for kind in ("status", "view", "png"):
        for outcome in ("success", "failure"):
            page, gates = gated_page(ctx)
            gate = gates[kind]
            try:
                old = snapshot(page)
                assert "main=0.600000" in old["info"]
                gate.mode = "hold"
                page.locator("#latestBtn").click()
                gate.wait_held(page)
                gate.mode = "pass"
                ctx.fixture.write_csv(cycles_per_frame=16)  # the newer frame: 1.2 MHz
                mark = page.log.mark()
                page.locator("#latestBtn").click()
                wait(page, f"committed.frameToken!=={json.dumps(committed(page)['frameToken'])} && !inFlight",
                     "newer frame committed")
                newest = snapshot(page)
                assert "main=1.200000" in newest["info"]
                mark = page.log.mark()
                gate.release(page, failure=(outcome == "failure"))
                assert snapshot(page) == newest, f"{kind}/{outcome}: late response changed the page"
                assert not page.log.since(mark), (
                    f"{kind}/{outcome}: stale response triggered {[r['url'] for r in page.log.since(mark)]}")
                body = page.evaluate("document.body.innerText")
                assert "late boom" not in body, f"{kind}/{outcome}: late error leaked to the page"
                assert "读取失败" not in page.locator("#plotState").inner_text()
                assert live_blobs(page) == 1, f"{kind}/{outcome}: object URLs {live_blobs(page)}"
                assert page.evaluate("!inFlight")
                evidence.append({"late": f"{kind}/{outcome}", "info_after": newest["info"],
                                 "frame_token": newest["token"], "render_token": newest["render"]})
            finally:
                ctx.close_page(page)
                ctx.fixture.write_csv()
    return {"scenarios": evidence}


def fail_view_with(edit):
    def mutate(route):
        response = route.fetch()
        body = response.json()
        edit(body)
        route.fulfill(response=response, json=body)
    return mutate


def case_failed_candidate_keeps_previous_frame(ctx):
    page, gates = gated_page(ctx)
    try:
        # (a) The PNG is slow: nothing new may show until it is decoded, then all at once.
        page.evaluate("""window.__snaps = [];
          window.__observer = new MutationObserver(function () {
            window.__snaps.push({info: el('info').textContent.indexOf('main=1.200000') >= 0,
              rows: el('mt').textContent, src: el('plot').getAttribute('src'),
              token: committed.frameToken});
          });
          window.__observer.observe(document.body, {subtree: true, childList: true,
                                                     attributes: true, characterData: true});""")
        old = snapshot(page)
        ctx.fixture.write_csv(cycles_per_frame=16)
        gates["png"].mode = "hold"
        mark = page.log.mark()
        page.locator("#latestBtn").click()
        gates["png"].wait_held(page)
        paths = [r["path"] for r in page.log.since(mark)]
        assert paths[:3] == ["/api/status", "/api/view", "/spectrum.png"], paths
        waiting = snapshot(page)
        assert waiting == old, "page changed before the new picture was decoded"
        gates["png"].mode = "pass"
        gates["png"].release(page)
        new = snapshot(page)
        assert "main=1.200000" in new["info"] and new["src"] != old["src"] and new["rows"] != old["rows"]
        snaps = page.evaluate("window.__observer.disconnect(), window.__snaps")
        for s in snaps:
            consistent = (s["info"] == (s["src"] != old["src"]) == (s["token"] != old["token"])
                          == (s["rows"] != old["rows"]))
            assert consistent, f"torn publish observed: {s}"
        evidence = [{"scenario": "slow_png_atomic", "mutation_snapshots": len(snaps),
                     "old_info": old["info"], "new_info": new["info"]}]
        # (b) failing candidates: every one leaves the shown frame untouched and says so.
        failures = [
            ("png_http_500", "png", "fail", None, "HTTP 500"),
            ("png_garbage_bytes", "png", "mutate",
             lambda route: route.fulfill(status=200, body=b"definitely not a png",
                                         content_type="image/png"), "解码"),
            ("png_wrong_size", "png", "mutate",
             lambda route: route.fulfill(status=200, body=TINY_PNG, content_type="image/png"), "尺寸"),
            ("view_other_frame", "view", "mutate",
             fail_view_with(lambda b: b.update(frame_token="0" * 32)), "不是请求的那一帧"),
            ("view_bad_metadata", "view", "mutate",
             fail_view_with(lambda b: b["metadata"].pop("waveform_axes")), "元数据无效"),
            ("view_http_500", "view", "fail", None, "late boom"),
            ("status_http_500", "status", "fail", None, "late boom"),
        ]
        for name, kind, mode, mutate, expect in failures:
            ctx.fixture.write_csv(cycles_per_frame=8)  # a different candidate (2.4 MHz, on an FFT bin)
            shown = snapshot(page)
            gate = gates[kind]
            gate.mode, gate.mutate = mode, mutate
            page.locator("#latestBtn").click()
            wait(page, "!inFlight", f"{name} finished")
            gate.mode = "pass"
            assert snapshot(page) == shown, f"{name}: the shown frame changed on failure"
            visible = page.evaluate("document.getElementById('warns').innerText + ' ' +"
                                    " document.getElementById('plotState').innerText")
            assert expect in visible, f"{name}: expected {expect!r} in {visible!r}"
            assert "旧帧" in page.locator("#plotState").inner_text(), name
            assert live_blobs(page) == 1, f"{name}: object URLs {live_blobs(page)}"
            evidence.append({"scenario": name, "page_text": visible,
                             "kept_info": shown["info"], "kept_frame_token": shown["token"]})
        # (c) and the page recovers on the next good refresh.
        page.locator("#latestBtn").click()
        wait(page, "!inFlight", "recovered")
        assert "main=2.400000" in page.locator("#info").inner_text()
        evidence.append({"scenario": "recovered", "info": page.locator("#info").inner_text()})
        return {"scenarios": evidence}
    finally:
        ctx.close_page(page)


def case_rate_changes_commit_with_decoded_frame(ctx):
    """A changed analysis setting must not relabel the old PNG before commit."""
    evidence, violations = [], []
    for outcome in ("success", "failure"):
        page, gates = gated_page(ctx)
        try:
            old = snapshot(page)
            assert old["fs"] == "19.2"
            gates["png"].mode = "hold"
            commit_input(page, "#decim", "10")
            gates["png"].wait_held(page)
            pending = snapshot(page)
            if pending != old:
                violations.append({"phase": "pending_" + outcome, "old": old,
                                   "observed": pending})
            gates["png"].mode = "pass"
            gates["png"].release(page, failure=outcome == "failure")
            idle(page)
            after = snapshot(page)
            if outcome == "failure":
                if after != old:
                    violations.append({"phase": "failed", "old": old, "observed": after})
                assert "旧帧" in page.locator("#plotState").inner_text()
            else:
                assert after["token"] != old["token"] and after["src"] != old["src"]
                assert after["fs"] == "38.4" and "分析 Fs=38.4 MSPS" in after["info"]
                assert committed(page)["metadata"]["frame"]["analysis_fs_hz"] == 38.4e6
            evidence.append({"outcome": outcome, "old_fs": old["fs"],
                             "pending_fs": pending["fs"], "final_fs": after["fs"],
                             "old_token": old["token"], "final_token": after["token"]})
        finally:
            ctx.close_page(page)
    assert not violations, "Fs readout changed before the matching PNG committed: " + json.dumps(violations)
    return {"scenarios": evidence}


def case_locked_view_failures_keep_picture(ctx):
    page, gates = gated_page(ctx)
    try:
        before = committed(page)
        apply_view(page, "2", "6")
        good = wait_view_committed(page, before["renderToken"])
        shown = snapshot(page)
        expired = {"ok": False, "error": "Frame expired; refresh status before requesting its plot"}
        render_gone = {"ok": False, "error": "Render expired or unknown; request /api/view again"}
        scenarios = [
            ("view_frame_expired", "view",
             lambda route: route.fulfill(status=400, json=expired), "过期"),
            ("png_render_expired", "png",
             lambda route: route.fulfill(status=400, json=render_gone), "过期"),
            ("png_http_500", "png",
             lambda route: route.fulfill(status=500, json={"ok": False, "error": "late boom"}), "HTTP 500"),
            ("png_wrong_size", "png",
             lambda route: route.fulfill(status=200, body=TINY_PNG, content_type="image/png"), "尺寸"),
        ]
        evidence = []
        for name, kind, mutate, expect in scenarios:
            gate = gates[kind]
            gate.mode, gate.mutate = "mutate", mutate
            page.evaluate("message('viewMsg','')")
            apply_view(page, "1", "3")
            wait(page, "!inFlight", f"{name} finished")
            gate.mode = "pass"
            text = page.locator("#viewMsg").inner_text()
            assert snapshot(page) == shown, f"{name}: picture/metadata changed on failure"
            assert committed(page)["range"] == good["range"] and committed(page)["locked"] is True
            assert "fail" in page.locator("#viewMsg").get_attribute("class").split(), name
            assert expect in text, f"{name}: {text!r}"
            if name.endswith("expired"):  # an expired frame/render is fixed by reloading the latest
                assert "返回最新帧" in text, f"{name}: no actionable hint in {text!r}"
            assert page.locator("#viewT0").input_value() == "1", "typed range must stay editable"
            assert live_blobs(page) == 1, f"{name}: object URLs {live_blobs(page)}"
            evidence.append({"scenario": name, "message": text})
        apply_view(page, "1", "3")  # and the very same request works once the fault is gone
        wait_view_committed(page, good["renderToken"])
        assert committed(page)["metadata"]["waveform_axes"]["xlim_us"] == [1.0, 3.0]
        return {"scenarios": evidence}
    finally:
        ctx.close_page(page)


def case_freeze_profile_and_config_invalidate_old_work(ctx):
    evidence = []
    # Abort is neutralised in this page, so only the generation check can keep late
    # responses out; that is the contract ("Abort is not a substitute").
    page, gates = gated_page(ctx, init_script=BLOB_COUNTER + NO_ABORT)
    try:
        view = gates["view"]
        before = committed(page)
        view.mode = "hold"
        apply_view(page, "2", "6")
        view.wait_held(page)
        view.mode = "pass"
        shown = snapshot(page)
        page.locator("#stopBtn").click()  # freeze + release (fake fixture)
        wait(page, "!controlBusy", "release finished")
        view.release(page)
        assert snapshot(page) == shown, "a view answered after freeze was committed"
        assert not page.locator("#autoRefresh").is_checked()
        evidence.append({"scenario": "freeze_then_late_view", "kept_render": shown["render"]})
        # Late live status after freeze.
        status = gates["status"]
        status.mode = "hold"
        page.locator("#latestBtn").click()
        status.wait_held(page)
        status.mode = "pass"
        ctx.fixture.write_csv(cycles_per_frame=16)
        page.locator("#stopBtn").click()
        wait(page, "!controlBusy", "second release finished")
        mark = page.log.mark()
        status.release(page)
        assert snapshot(page) == shown
        assert not page.log.since(mark)
        evidence.append({"scenario": "freeze_then_late_status"})
    finally:
        ctx.close_page(page)
        ctx.fixture.write_csv()
    # Profile save while a view is in flight.
    page, gates = gated_page(ctx, init_script=BLOB_COUNTER + NO_ABORT)
    try:
        view = gates["view"]
        before = committed(page)
        view.mode = "hold"
        apply_view(page, "2", "6")
        view.wait_held(page)
        view.mode = "pass"
        page.locator("#profilePanel > summary").click()
        page.locator("#saveProfileBtn").click()
        wait(page, f"committed.frameToken!==undefined && !inFlight && !viewLocked"
                   f" && el('profmsg').className==='ok'", "profile saved and new frame shown")
        settled = snapshot(page)
        state = committed(page)
        assert state["range"] == {"t0": None, "t1": None, "y0": None, "y1": None}
        view.release(page)
        assert snapshot(page) == settled, "a view started before the Profile change was committed"
        assert page.evaluate("viewLocked") is False
        evidence.append({"scenario": "profile_change_then_late_view",
                         "xlim_us": state["metadata"]["waveform_axes"]["xlim_us"]})
    finally:
        ctx.close_page(page)
    # Analysis parameter change (D) while a view is in flight, and while a drag is open.
    page, gates = gated_page(ctx, init_script=BLOB_COUNTER + NO_ABORT + RECORDER)
    try:
        view = gates["view"]
        before = committed(page)
        view.mode = "hold"
        apply_view(page, "2", "6")
        view.wait_held(page)
        view.mode = "pass"
        commit_input(page, "#decim", "10")
        wait(page, f"committed.metadata.frame.sample_count===512 && !inFlight", "D=10 frame shown")
        settled = snapshot(page)
        view.release(page)
        assert snapshot(page) == settled, "a view of the D=20 frame overwrote the D=10 frame"
        assert page.evaluate("viewLocked") is False
        assert close(committed(page)["metadata"]["frame"]["analysis_fs_hz"], 38.4e6)
        evidence.append({"scenario": "D_change_then_late_view", "fs_hz": 38.4e6})
        # An open drag dies with the configuration change; its rectangle is never published.
        meta = committed(page)["metadata"]
        rect = plot_rect(page)
        a, b = axes_point(meta, rect, 0.2, 0.2), axes_point(meta, rect, 0.6, 0.6)
        page.mouse.move(*a)
        page.mouse.down()
        page.mouse.move(*b, steps=5)
        assert page.locator("#dragBox").is_visible()
        mark = page.log.mark()
        page.evaluate("el('decim').value='20'; el('decim').dispatchEvent(new Event('change'))")
        assert not page.locator("#dragBox").is_visible(), "config change must cancel the drag"
        page.mouse.up()
        wait(page, "!inFlight && committed.metadata.frame.sample_count===256", "D=20 frame shown")
        views = page.log.since(mark, ("/api/view",))
        assert views and all("time_start_us" not in v["query"] for v in views), [v["url"] for v in views]
        evidence.append({"scenario": "config_change_cancels_drag",
                         "requests": [r["url"] for r in page.log.since(mark)]})
        return {"scenarios": evidence}
    finally:
        ctx.close_page(page)


def case_zoom_does_not_cancel_capture_post(ctx):
    page, gates = gated_page(ctx)
    start = gates["start"]
    try:
        # Hold the capture-start response (fake fixture launcher) mid-flight.
        start.mode = "hold"
        before = committed(page)
        page.locator("#startBtn").click()
        start.wait_held(page)
        assert page.evaluate("controlBusy") is True
        apply_view(page, "2", "6")  # a display action while the POST is outstanding
        wait_view_committed(page, before["renderToken"])
        start.mode = "pass"
        start.release(page)
        wait(page, "!controlBusy", "capture start returned")
        text = page.locator("#capstat").inner_text()
        assert "启动失败" not in text, text
        assert "Abort" not in page.locator("#warns").inner_text()
        assert "成功帧" in text
        # Resuming capture is an explicit "back to the latest frame": the display lock ends.
        wait(page, "!inFlight", "latest frame after resume")
        assert page.evaluate("viewLocked") is False
        assert committed(page)["range"] == {"t0": None, "t1": None, "y0": None, "y1": None}
        assert "最新" in (page.locator("#startBtn").get_attribute("title") or ""), \
            "the resume-capture button must say it returns to the latest frame"
        return {"capstat": text, "jtag_badge": page.locator("#jtagBadge").inner_text()}
    finally:
        try:
            page.locator("#stopBtn").click()
            wait(page, "!controlBusy && !inFlight", "fixture capture stopped")
        finally:
            ctx.close_page(page)


NEW_CASES = [
    ("controls_present_and_spectrum_axis_labelled", case_controls_present),
    ("apply_time_uses_same_frame_view_only", case_apply_time_uses_same_frame_view),
    ("waveform_y_manual_and_auto", case_waveform_y_manual_and_auto),
    ("numeric_validation_keeps_picture", case_numeric_validation_keeps_picture),
    ("zoom_pan_restore_from_actual_axes", case_zoom_pan_restore),
    ("lock_blocks_new_frames_until_return_latest", case_lock_blocks_new_frames_until_return_latest),
    ("analysis_change_drops_locked_view", case_analysis_change_drops_locked_view),
    ("single_sample_blocks_time_actions", case_single_sample_blocks_time_actions),
    ("drag_box_forward_reverse_and_clamped", case_drag_box_forward_reverse_and_clamped),
    ("drag_ignored_or_cancelled", case_drag_ignored_or_cancelled),
    ("drag_cancelled_by_resize_and_new_generation", case_drag_cancelled_by_resize_and_new_generation),
    ("drag_narrow_viewport_420px", case_drag_narrow_viewport),
    ("rapid_actions_latest_wins", case_rapid_actions_latest_wins),
    ("late_old_responses_cannot_overwrite", case_late_old_responses_cannot_overwrite),
    ("failed_candidate_keeps_previous_frame", case_failed_candidate_keeps_previous_frame),
    ("rate_changes_commit_with_decoded_frame", case_rate_changes_commit_with_decoded_frame),
    ("locked_view_failures_keep_picture", case_locked_view_failures_keep_picture),
    ("freeze_profile_and_config_invalidate_old_work", case_freeze_profile_and_config_invalidate_old_work),
    ("zoom_does_not_cancel_capture_post", case_zoom_does_not_cancel_capture_post),
]


# ------------------------------------------------------------------- main ---

def _split_json_evidence(evidence: dict):
    """Return (JSON-safe fields, rejected fields) of one callback's evidence.

    A rejected field keeps the original exception text/traceback and a repr of
    the offending key/value, so one bad value cannot discard the machine report.
    """
    safe, rejected = {}, []
    for key, value in evidence.items():
        try:
            json.dumps({key: value}, ensure_ascii=False)
            safe[key] = value
        except Exception as exc:
            try:
                shown = repr(value)
            except Exception as repr_exc:
                shown = f"<repr failed: {type(repr_exc).__name__}: {repr_exc}>"
            rejected.append({"key": repr(key), "value_repr": shown,
                             "message": f"{type(exc).__name__}: {exc}",
                             "trace": traceback.format_exc()})
    return safe, rejected


def run_new_cases(output: Path, results: list, page_errors: list, fixture_info: dict):
    try:
        fixture = Fixture(output, "new")
    except BaseException as exc:
        fixture_info.update(getattr(exc, "fixture_cleanup", None) or {})
        raise
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            ctx = None
            try:
                ctx = Ctx(browser, fixture, output)
                for name, fn in NEW_CASES:
                    ctx.current_case = name
                    entry, status = {}, "PASS"
                    interrupted = None  # SystemExit/KeyboardInterrupt: saved as this case's ERROR, then re-raised
                    started = time.time()
                    try:
                        safe, rejected = _split_json_evidence(dict(fn(ctx) or {}))
                        entry.update(safe)
                        if rejected:  # non-JSON evidence: this case is ERROR, the report is still written
                            status = "ERROR"
                            entry.update(message=rejected[0]["message"], trace=rejected[0]["trace"],
                                         rejected_evidence=rejected)
                    except AssertionError as exc:
                        status = "FAIL"
                        entry.update(message=str(exc),
                                     trace=traceback.format_exc())
                    except Exception as exc:  # environment / harness problem, not a target assertion
                        status = "ERROR"
                        entry.update(message=f"{type(exc).__name__}: {exc}",
                                     trace=traceback.format_exc())
                    except BaseException as exc:  # never lets a callback end the run as success
                        interrupted = exc
                        status = "ERROR"
                        entry.update(message=f"{type(exc).__name__}: {exc}",
                                     trace=traceback.format_exc())
                    finally:
                        try:
                            ctx.close_open_pages()
                        except BaseException as exc:  # never turns a real result into PASS
                            entry.update(cleanup_error=f"{type(exc).__name__}: {exc}",
                                         cleanup_trace=traceback.format_exc())
                            if not isinstance(exc, Exception) and interrupted is None:
                                interrupted = exc
                            if status == "PASS":
                                status = "ERROR"
                                entry["message"] = f"page cleanup failed: {type(exc).__name__}: {exc}"
                    entry.update(case=name, status=status, seconds=round(time.time() - started, 2))
                    results.append(entry)
                    print("TRANSIENT_" + entry["status"], name, entry.get("message", ""), flush=True)
                    if interrupted is not None:
                        raise interrupted  # main reports the stage; later callbacks are not run
                    fixture.write_csv()  # every case starts from the pristine synthetic CSV
            finally:
                try:
                    if ctx is not None:
                        ctx.close_open_pages()
                finally:
                    try:
                        browser.close()
                    finally:
                        if ctx is not None:
                            ctx.collect_all()
                            page_errors.extend(ctx.page_errors)
    finally:
        fixture_info.update(fixture.close())


def run_legacy(output: Path) -> dict:
    legacy_dir = output / "legacy"
    legacy_dir.mkdir(parents=True, exist_ok=True)
    report = legacy_dir / "browser_acceptance.json"
    report.unlink(missing_ok=True)  # Only this invocation may contribute case evidence.
    fixture = Fixture(output, "legacy")
    errors = []

    def record(stage, exc):
        errors.append({"stage": stage, "type": type(exc).__name__, "message": str(exc),
                       "traceback": traceback.format_exc()})

    # returncode stays None unless a real process exit was observed (a timeout
    # or launch failure is not an exit code).
    returncode = None
    interrupted = None  # non-Exception BaseException seen at a boundary; evidence is kept
    try:
        with (legacy_dir / "raw.log").open("w", encoding="utf-8") as log:
            proc = subprocess.run(
                [PYTHON, "-u", "-m", "ila_scope.tests.browser_acceptance",
                 "--fixture-url", fixture.url, "--output", str(legacy_dir)],
                cwd=PROJECT, stdout=log, stderr=subprocess.STDOUT, timeout=900)
        returncode = proc.returncode
    except BaseException as exc:
        if not isinstance(exc, Exception):
            interrupted = exc
        record("legacy_process", exc)
    finally:
        closed = {"returncode": None, "port_released": None}
        try:
            closed = fixture.close()
        except BaseException as exc:
            if not isinstance(exc, Exception) and interrupted is None:
                interrupted = exc
            record("legacy_fixture_cleanup", exc)
    cases = []
    if report.is_file():
        try:
            loaded = json.loads(report.read_text(encoding="utf-8")).get("cases", [])
            if not isinstance(loaded, list) or not all(
                    isinstance(c, dict) and "case" in c for c in loaded):
                raise ValueError("legacy report 'cases' is not a list of case records")
            cases = loaded
        except Exception as exc:
            record("legacy_report_parse", exc)
    # executed counts persisted (completed/observed) case records only; missing
    # records are reported as a suite/reporting error, not invented failures.
    executed = len(cases)
    passed = sum(1 for c in cases if c.get("status") == "PASS")
    failures = executed - passed
    missing = max(0, LEGACY_EXPECTED - executed)
    errored = 1 if returncode != 0 or executed != LEGACY_EXPECTED or errors else 0
    result = {"expected": LEGACY_EXPECTED, "executed": executed, "passed": passed,
              "failed": failures, "errored": errored, "returncode": returncode,
              "count_basis": "persisted_case_records", "missing": missing,
              "cases": [c["case"] for c in cases], "fixture": closed, "errors": errors}
    if interrupted is not None:
        result["interrupted"] = type(interrupted).__name__
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    results, page_errors, fixture_info = [], [], {}
    new_errors, stage_failed = [], False

    def record(stage, exc):
        traceback.print_exc()
        return {"stage": stage, "type": type(exc).__name__, "message": str(exc),
                "traceback": traceback.format_exc()}

    legacy = None
    try:
        run_new_cases(output, results, page_errors, fixture_info)
    except BaseException as exc:  # SystemExit/KeyboardInterrupt still reach the report and final gate
        stage_failed = True
        new_errors.append(record("new_cases", exc))
        # legacy was never launched: report it as NOT_RUN, not as invented results
        legacy = {"expected": LEGACY_EXPECTED, "executed": 0, "passed": 0, "failed": 0,
                  "errored": 0, "returncode": None, "count_basis": "persisted_case_records",
                  "missing": LEGACY_EXPECTED, "cases": [], "fixture": None,
                  "status": "NOT_RUN", "errors": []}
    if legacy is None:
        try:
            legacy = run_legacy(output)
        except BaseException as exc:
            stage_failed = True
            legacy = {"expected": LEGACY_EXPECTED, "executed": 0, "passed": 0, "failed": 0,
                      "errored": 1, "returncode": None,
                      "count_basis": "persisted_case_records", "missing": LEGACY_EXPECTED,
                      "cases": [], "fixture": getattr(exc, "fixture_cleanup", None),
                      "status": "STAGE_EXCEPTION",
                      "errors": [record("legacy", exc)]}
    new_passed = sum(r["status"] == "PASS" for r in results)
    new_failed = sum(r["status"] == "FAIL" for r in results)
    new_errored = sum(r["status"] == "ERROR" for r in results)
    new_n = len(results)
    if (new_n != len(NEW_CASES) or new_n == 0 or new_errors
            or new_passed + new_failed + new_errored != new_n
            or [r["case"] for r in results] != [name for name, _ in NEW_CASES]):
        new_errored += 1

    def cleanup_bad(fx):
        # Cleanup must be observed: port released and an integer exit code
        # (negative SIGTERM exit is valid); missing/unknown never passes.
        if not isinstance(fx, dict):
            return True
        rc = fx.get("returncode")
        return (fx.get("port_released") is not True
                or not isinstance(rc, int) or isinstance(rc, bool))

    if cleanup_bad(fixture_info):
        new_errored += 1
    if legacy.get("status") not in ("NOT_RUN", "STAGE_EXCEPTION") and cleanup_bad(legacy.get("fixture")):
        legacy["errored"] += 1
    summary = {"suite": "transient_browser_acceptance", "browser": "real isolated Chromium",
               "new": {"expected": len(NEW_CASES), "executed": len(results),
                       "passed": new_passed, "failed": new_failed, "errored": new_errored, "cases": results,
                       "fixture": fixture_info, "errors": new_errors},
               "legacy": legacy, "page_errors": page_errors}
    report_errors = 0
    try:
        (output / "transient_browser_acceptance.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    except BaseException:  # incl. SystemExit(0): the report is lost, counts and the gate must still run
        report_errors += 1
        print("REPORT_WRITE_FAILED: transient_browser_acceptance.json is missing or incomplete",
              file=sys.stderr, flush=True)
        traceback.print_exc()
        sys.stderr.flush()
    total = new_n + legacy["executed"]
    failures = new_failed + legacy["failed"]
    errors = new_errored + legacy["errored"] + report_errors
    print(f"NEW_TESTS_EXECUTED={new_n} FAILURES={new_failed} ERRORS={new_errored}", flush=True)
    print(f"LEGACY_TESTS_EXECUTED={legacy['executed']} FAILURES={legacy['failed']} "
          f"ERRORS={legacy['errored']}", flush=True)
    print(f"TESTS_EXECUTED={total} FAILURES={failures} ERRORS={errors}", flush=True)
    if failures == 0 and errors == 0 and new_passed == len(NEW_CASES) and not page_errors:
        raise SystemExit(0)
    raise SystemExit(2 if stage_failed else 1)


if __name__ == "__main__":
    main()
