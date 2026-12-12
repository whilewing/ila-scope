#!/usr/bin/env python3
"""Same-frame PNG + axes metadata and the read-only /api/view. Fake launcher; no hardware."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import struct
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
import yaml
from matplotlib import image as plt_image
from matplotlib.figure import Figure

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ila_scope import plotting
from ila_scope.app import AppState, make_handler

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


class FakeProc:
    def poll(self):
        return None

    def kill(self):
        pass


class FakeLauncher:
    def __call__(self, cmd, log):
        return FakeProc()


def fixture_profile():
    # raw 384 MHz / D20 -> 19.2 MSPS analysis rate (fixture numbers only).
    return {"schema_version": 2, "name": "fixture", "ltx": "fixture.ltx",
            "bitstream": "", "ila_name": "hw_ila_2",
            "probes": {"i": {"column": "fixture_i[15:0]", "bits": 16},
                       "q": {"column": "fixture_q[15:0]", "bits": 16}},
            "points": 5120, "ila_sample_rate_hz": 384e6, "decimation": 20,
            "trigger": {"mode": "immediate"}, "hw_url": "127.0.0.1:1"}


def write_capture(path: Path, rows: int = 5120, phase: float = 0.0) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Sample in Buffer", "fixture_i[15:0]", "fixture_q[15:0]"])
        w.writerow(["UNSIGNED", "HEX", "HEX"])
        for k in range(rows):
            angle = 2 * math.pi * (k // 20) / 32 + phase
            i, q = int(10000 * math.cos(angle)), int(10000 * math.sin(angle))
            w.writerow([k, f"{i & 65535:04x}", f"{q & 65535:04x}"])


@contextmanager
def fixture_server():
    with tempfile.TemporaryDirectory(prefix="ila_view_api_") as temp:
        root = Path(temp)
        path = root / "board fixture.yaml"
        path.write_text(yaml.safe_dump(fixture_profile()), encoding="utf-8")
        capture = root / "fixture.csv"
        write_capture(capture)
        state = AppState(fixture_profile(), str(path), str(capture), str(root / "work"),
                         launcher=FakeLauncher(), vivado_bat=r"C:\fixture\bin\vivado.bat",
                         auto_ensure_hw=False, access_log=str(root / "access.log"))
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield state, f"http://127.0.0.1:{server.server_port}", root
        finally:
            state.supervisor.stop_capture()
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


def request(base, path):
    try:
        response = urllib.request.urlopen(base + path, timeout=30)
    except urllib.error.HTTPError as e:
        response = e
    with response:
        content = response.read()
        if response.headers.get_content_type() == "application/json":
            content = json.loads(content)
        return response.status, content


def frame_token(base):
    code, d = request(base, "/api/status")
    assert code == 200 and d["frame_token"], d
    return d["frame_token"]


def forbid_analysis(state):
    def refuse(*args, **kwargs):
        raise AssertionError("analysis must not run for a token request")
    state.analyze = refuse
    state._analyze = refuse


def png_size(png):
    return struct.unpack(">II", png[16:24])


def test_api_view_rejects_bad_requests_with_400_and_never_reanalyzes():
    with fixture_server() as (state, base, root):
        token = frame_token(base)
        forbid_analysis(state)
        ok = "frame_token=" + token
        bad = [
            "", "frame_token=", "frame_token=a&frame_token=b", "frame_token=unknown",
            ok + "&frame_token=" + token,
            # incomplete / empty / reversed / equal / out-of-frame / sample-less ranges
            ok + "&time_start_us=1", ok + "&time_end_us=1",
            ok + "&waveform_y_min=1", ok + "&waveform_y_max=1",
            ok + "&time_start_us=&time_end_us=2", ok + "&time_start_us=1&time_end_us=",
            ok + "&time_start_us=2&time_end_us=1", ok + "&time_start_us=2&time_end_us=2",
            ok + "&waveform_y_min=5&waveform_y_max=-5", ok + "&waveform_y_min=5&waveform_y_max=5",
            ok + "&time_start_us=-1&time_end_us=2", ok + "&time_start_us=1&time_end_us=1e9",
            ok + "&time_start_us=0.01&time_end_us=0.02",
            # non-numeric, non-finite, boolean, overflow and python-only spellings
            ok + "&time_start_us=abc&time_end_us=2", ok + "&time_start_us=nan&time_end_us=2",
            ok + "&time_start_us=0&time_end_us=inf", ok + "&time_start_us=0&time_end_us=1e999",
            ok + "&time_start_us=0&time_end_us=" + "9" * 400,
            ok + "&time_start_us=0&time_end_us=" + "9" * 5000,
            ok + "&time_start_us=true&time_end_us=2", ok + "&time_start_us=1_0&time_end_us=20",
            ok + "&waveform_y_min=-nan&waveform_y_max=5", ok + "&waveform_y_min=%201&waveform_y_max=5",
            ok + "&waveform_y_min=-1e308&waveform_y_max=1e308",
            # duplicates of any view parameter
            ok + "&time_start_us=1&time_start_us=2&time_end_us=3",
            ok + "&waveform_y_min=1&waveform_y_min=2&waveform_y_max=3",
            ok + "&yscale=auto&yscale=auto",
            # spectrum Y contract is kept
            ok + "&yscale=manual&ymin=10&ymax=-180", ok + "&yscale=bogus",
            ok + "&yscale=manual&ymin=nan&ymax=10", ok + "&yscale=manual&ymin=&ymax=10",
            # analysis overrides cannot ride on a view
            ok + "&fs_mhz=1", ok + "&decimation=20", ok + "&spurs=3", ok + "&bogus=1",
        ]
        for query in bad:
            code, d = request(base, "/api/view?" + query)
            assert code == 400 and d["ok"] is False, (query[-60:], code, str(d)[:120])
        assert state.last_result._frame_token == token and list(state.frame_cache) == [token]


def test_extreme_but_finite_numbers_are_a_clean_200_or_400_never_500():
    with fixture_server() as (state, base, root):
        token = frame_token(base)
        for extra in ("&waveform_y_min=-1e300&waveform_y_max=1e300",
                      "&waveform_y_min=1e308&waveform_y_max=1.7e308",
                      "&waveform_y_min=-1e-300&waveform_y_max=1e-300",
                      "&time_start_us=-1e308&time_end_us=1e308",
                      "&time_start_us=1e-300&time_end_us=1e300",
                      "&yscale=manual&ymin=-1e308&ymax=1e308"):
            code, d = request(base, "/api/view?frame_token=" + token + extra)
            assert code in (200, 400), (extra, code, str(d)[:120])
            if code == 200:
                json.dumps(d, allow_nan=False)


def test_tick_overflow_is_400_on_both_routes_and_preserves_cached_frame():
    with fixture_server() as (state, base, root):
        token = frame_token(base)
        forbid_analysis(state)
        good = view(base, token)
        code, original_png = request(base, good["png_url"])
        assert code == 200
        before = snapshot(state.last_result)
        cache_keys = list(state.render_cache)
        reverse_index = dict(state.render_index)
        figures = plotting.plt.get_fignums()
        responses = []
        for path in ("/api/view", "/spectrum.png"):
            for params in ("waveform_y_min=0&waveform_y_max=1.79e308",
                           "yscale=manual&ymin=0&ymax=1.79e308"):
                code, body = request(base, path + "?frame_token=" + token + "&" + params)
                responses.append((path, params, code, body))
        assert all(code == 400 and isinstance(body, dict) and body["ok"] is False
                   for _, _, code, body in responses), responses
        assert plotting.plt.get_fignums() == figures, "overflow must close its Figure"
        assert list(state.render_cache) == cache_keys and state.render_index == reverse_index
        assert_unchanged(state.last_result, before)
        code, cached_png = request(base, good["png_url"])
        assert code == 200 and cached_png == original_png
        recovered = view(base, token, "&time_start_us=1&time_end_us=5")
        assert recovered["frame_token"] == token and recovered["render_token"] != good["render_token"]


def test_nonfinite_final_axes_are_rejected_before_render_publication():
    with fixture_server() as (state, base, root):
        token = frame_token(base)
        forbid_analysis(state)
        good = view(base, token)
        _, original_png = request(base, good["png_url"])
        before = snapshot(state.last_result)
        keys, index = list(state.render_cache), dict(state.render_index)
        figures = plotting.plt.get_fignums()
        responses = []
        for path in ("/api/view", "/spectrum.png"):
            for lower, upper in (("1.7976931348623155e308", "1.7976931348623157e308"),
                                 ("-1.7976931348623157e308", "-1.7976931348623155e308")):
                code, body = request(base, path + "?frame_token=" + token +
                                     "&waveform_y_min=" + lower + "&waveform_y_max=" + upper)
                responses.append((path, lower, code, body if isinstance(body, dict) else "PNG"))
        assert all(code == 400 and isinstance(body, dict) and body["ok"] is False
                   for _, _, code, body in responses), responses
        assert list(state.render_cache) == keys and state.render_index == index
        assert plotting.plt.get_fignums() == figures
        assert_unchanged(state.last_result, before)
        code, cached_png = request(base, good["png_url"])
        assert code == 200 and cached_png == original_png
        recovered = view(base, token, "&waveform_y_min=-20000&waveform_y_max=20000")
        json.dumps(recovered, allow_nan=False)
        assert recovered["frame_token"] == token


def test_png_url_reads_back_the_exact_bytes_after_the_csv_is_gone():
    with fixture_server() as (state, base, root):
        token = frame_token(base)
        code, d = request(base, "/api/view?frame_token=" + token)
        assert code == 200, d
        Path(state.csv_path).unlink()
        forbid_analysis(state)
        code, first = request(base, d["png_url"])
        assert code == 200 and first.startswith(PNG_MAGIC), (code, first[:80])
        assert png_size(first) == (d["metadata"]["image_width"], d["metadata"]["image_height"])
        code, second = request(base, d["png_url"])
        assert code == 200 and hashlib.sha256(second).digest() == hashlib.sha256(first).digest()
        code, again = request(base, "/api/view?frame_token=" + token)
        assert code == 200 and again["render_token"] == d["render_token"], again


def test_api_view_returns_token_png_url_and_final_axes_metadata():
    with fixture_server() as (state, base, root):
        token = frame_token(base)
        code, d = request(base, "/api/view?frame_token=" + token)
        assert code == 200, (code, d)
        assert d["ok"] is True and d["frame_token"] == token, d
        assert d["render_token"] and d["png_url"] == "/spectrum.png?render_token=" + d["render_token"], d
        meta = d["metadata"]
        assert meta["pixel_origin"] == "top-left", meta
        assert meta["image_width"] > 0 and meta["image_height"] > 0, meta
        left, top, right, bottom = meta["waveform_axes"]["bbox_px"]
        assert 0 <= left < right <= meta["image_width"], meta
        assert 0 <= top < bottom <= meta["image_height"], meta


@contextmanager
def counted_renders(delay_s=0.0):
    from ila_scope import app as app_module
    real = app_module.make_plot_with_metadata
    calls = []

    def spy(*args, **kwargs):
        calls.append(kwargs)
        time.sleep(delay_s)
        return real(*args, **kwargs)

    with mock.patch.object(app_module, "make_plot_with_metadata", spy):
        yield calls


def view(base, token, extra=""):
    code, d = request(base, "/api/view?frame_token=" + token + extra)
    assert code == 200, (extra, d)
    return d


def test_equivalent_requests_share_one_render_and_different_ranges_do_not():
    with fixture_server() as (state, base, root):
        token = frame_token(base)
        with counted_renders() as calls:
            first = view(base, token, "&time_start_us=1&time_end_us=5")
            same = [view(base, token, extra) for extra in (
                "&time_end_us=5.0&time_start_us=1.0&_=1", "&time_start_us=%2B1.00&time_end_us=5e0&_",
                "&_=7&time_start_us=1&time_end_us=5&yscale=auto&ymin=-5")]
            assert len(calls) == 1, calls
            assert {d["render_token"] for d in same} == {first["render_token"]}
            assert first["view_options"] == {
                "y_scale": "auto", "y_min": None, "y_max": None, "time_start_us": 1.0,
                "time_end_us": 5.0, "waveform_y_min": None, "waveform_y_max": None}
            other = view(base, token, "&time_start_us=1&time_end_us=6")
            full = view(base, token)
            manual = view(base, token, "&yscale=manual&ymin=-200&ymax=10.0")
            assert same[0] == first and len(calls) == 4
            assert len({first["render_token"], other["render_token"], full["render_token"],
                        manual["render_token"]}) == 4
            repeat = view(base, token, "&yscale=manual&ymin=-200.0&ymax=1e1")
            assert repeat["render_token"] == manual["render_token"] and len(calls) == 4
            assert manual["view_options"]["y_min"] == -200.0 and manual["view_options"]["y_max"] == 10.0
        assert other["metadata"]["waveform_axes"]["xlim_us"] == [1.0, 6.0]
        assert other["metadata"]["selection"]["first_index"] == math.ceil(1.0 * 19.2)
        assert full["metadata"]["selection"]["selected_count"] == 256
        assert state.last_result.fs_hz == 19.2e6 and state.last_result.sample_count == 256


def test_cache_is_bounded_at_eight_and_evicted_tokens_do_not_linger():
    with fixture_server() as (state, base, root):
        token = frame_token(base)
        views = [view(base, token, f"&time_start_us=0&time_end_us={1 + 0.1 * k:.1f}") for k in range(10)]
        assert len({v["render_token"] for v in views}) == 10
        assert len(state.render_cache) == 8 and len(state.render_index) == 8
        assert set(state.render_index) == {a.render_token for a in state.render_cache.values()}
        forbid_analysis(state)
        for gone in views[:2]:
            code, d = request(base, gone["png_url"])
            assert code == 400 and d["ok"] is False, (code, d)
            assert gone["render_token"] not in state.render_index
        for kept in views[2:]:
            code, png = request(base, kept["png_url"])
            assert code == 200 and png_size(png) == (kept["metadata"]["image_width"],
                                                     kept["metadata"]["image_height"])


def test_expired_frame_and_adopted_profile_expire_renders_without_switching_frames():
    with fixture_server() as (state, base, root):
        token = frame_token(base)
        keep = view(base, token, "&time_start_us=1&time_end_us=5")
        now_ns = time.time_ns()
        for k in range(9):  # a real re-analysis per new CSV generation; 8 frames are kept
            write_capture(Path(state.csv_path), phase=0.1 * (k + 1))
            os.utime(state.csv_path, ns=(now_ns + k * 10**9, now_ns + k * 10**9))
            assert request(base, "/api/status")[0] == 200
        latest = state.last_result._frame_token
        assert token not in state.frame_cache and latest != token
        forbid_analysis(state)
        code, d = request(base, keep["png_url"])
        assert code == 400 and d["ok"] is False and keep["render_token"] not in state.render_index, d
        assert request(base, "/api/view?frame_token=" + token)[0] == 400
        assert state.last_result._frame_token == latest
        fresh = view(base, latest)
        assert request(base, fresh["png_url"])[0] == 200
        with state.profile_lock:
            state.adopt_profile(fixture_profile(), state.profile_path)
        assert not state.render_cache and not state.render_index and not state.frame_cache
        code, d = request(base, fresh["png_url"])
        assert code == 400 and d["ok"] is False, d
        assert request(base, "/api/view?frame_token=" + latest)[0] == 400


def test_render_token_branch_is_exact_and_refuses_conflicting_parameters():
    with fixture_server() as (state, base, root):
        token = frame_token(base)
        d = view(base, token, "&time_start_us=1&time_end_us=5")
        rt = d["render_token"]
        forbid_analysis(state)
        code, original = request(base, "/spectrum.png?render_token=" + rt)
        assert code == 200 and original.startswith(PNG_MAGIC)
        state.profile = dict(state.profile, display={"y_scale": "manual", "y_min_dbfs": -9,
                                                      "y_max_dbfs": -8})
        with counted_renders() as calls:
            code, later = request(base, "/spectrum.png?_=5&render_token=" + rt)
            assert code == 200 and later == original and not calls
        bad = ["render_token=", "render_token=nope", "render_token=" + rt + "&render_token=" + rt,
               "render_token=" + rt + "&frame_token=" + token,
               "render_token=" + rt + "&yscale=auto", "render_token=" + rt + "&ymin=1",
               "render_token=" + rt + "&time_start_us=1&time_end_us=5",
               "render_token=" + rt + "&waveform_y_min=1&waveform_y_max=2",
               "render_token=" + rt + "&decimation=20", "render_token=" + rt + "&spurs=3",
               "render_token=" + rt + "&fs_mhz=1", "render_token=" + rt + "&bogus=1"]
        for query in bad:
            code, d = request(base, "/spectrum.png?" + query)
            assert code == 400 and d["ok"] is False, (query, code, str(d)[:100])


def test_legacy_png_paths_still_work_and_share_the_render_cache():
    with fixture_server() as (state, base, root):
        # No token: still allowed to analyze (compat).
        code, png = request(base, "/spectrum.png?decimation=20&spurs=3&yscale=auto&_=1")
        assert code == 200 and png.startswith(PNG_MAGIC)
        token = state.last_result._frame_token
        with counted_renders() as calls:
            forbid_analysis(state)
            ui = ("&decimation=20&spurs=3&yscale=manual&ymin=-220&ymax=10&_=2")
            code, a = request(base, "/spectrum.png?frame_token=" + token + ui)
            code2, b = request(base, "/spectrum.png?ymax=10&ymin=-220.0&yscale=manual&frame_token=" + token)
            assert code == code2 == 200 and a == b and len(calls) == 1, (code, code2, len(calls))
            api = view(base, token, "&yscale=manual&ymin=-220&ymax=10")
            code, c = request(base, api["png_url"])
            assert code == 200 and c == a and len(calls) == 1
            code, z = request(base, "/spectrum.png?frame_token=" + token +
                              "&time_start_us=1&time_end_us=5&waveform_y_min=-1&waveform_y_max=1")
            assert code == 200 and z.startswith(PNG_MAGIC) and z != a and len(calls) == 2
            for query in ("time_start_us=1", "time_start_us=&time_end_us=2",
                          "time_start_us=2&time_end_us=1", "time_start_us=x&time_end_us=2",
                          "yscale=manual&ymin=10&ymax=-180"):
                code, d = request(base, "/spectrum.png?frame_token=" + token + "&" + query)
                assert code == 400 and d["ok"] is False, (query, code)
        code, d = request(base, "/spectrum.png?frame_token=unknown")
        assert code == 400 and d["ok"] is False


def test_concurrent_identical_requests_render_once_and_distinct_ones_do_not_mix():
    with fixture_server() as (state, base, root):
        token = frame_token(base)
        forbid_analysis(state)
        with counted_renders(delay_s=0.3) as calls:
            with ThreadPoolExecutor(max_workers=8) as pool:
                same = list(pool.map(lambda _: view(base, token, "&time_start_us=1&time_end_us=5"),
                                     range(8)))
            assert len(calls) == 1, len(calls)
            assert len({d["render_token"] for d in same}) == 1
            assert all(d["metadata"] == same[0]["metadata"] for d in same)
            ends = [3.0, 4.0, 5.0, 6.0]
            with ThreadPoolExecutor(max_workers=8) as pool:
                mixed = list(pool.map(lambda e: view(base, token, f"&time_start_us=1&time_end_us={e}"),
                                      ends * 2))
            assert len(calls) == 4, len(calls)  # 3, 4, 6 are new; 5 is the cached 1..5 range
        for e, d in zip(ends * 2, mixed):
            assert d["metadata"]["waveform_axes"]["xlim_us"] == [1.0, e], (e, d["metadata"])
            assert d["view_options"]["time_end_us"] == e
        by_end = {}
        for e, d in zip(ends * 2, mixed):
            by_end.setdefault(e, set()).add(d["render_token"])
        assert all(len(v) == 1 for v in by_end.values()) and len({next(iter(v)) for v in by_end.values()}) == 4
        for e, d in zip(ends, mixed):
            code, png = request(base, d["png_url"])
            assert code == 200 and png_size(png) == (d["metadata"]["image_width"],
                                                     d["metadata"]["image_height"])


# --- plotting level: metadata comes from the Figure that produced the PNG ---

FS_HZ = 16e6


def make_result(n=256, fs_hz=FS_HZ, markers=True):
    n_bins = 64
    freq_hz = np.linspace(-fs_hz / 2, fs_hz / 2, n_bins, endpoint=False)
    spectrum = np.full(n_bins, -120.0)
    spectrum[40] = -10.0
    ks = np.arange(n)
    names = [SimpleNamespace(name="Main", freq_hz=float(freq_hz[40])),
             SimpleNamespace(name="Spur", freq_hz=float(freq_hz[20]))]
    return SimpleNamespace(
        freq_hz=freq_hz, spectrum_dbfs=spectrum, fs_hz=fs_hz,
        i_data=(1000 * np.sin(ks / 7.0)).astype(np.int64),
        q_data=(900 * np.cos(ks / 5.0)).astype(np.int64),
        sample_count=n, df_hz=fs_hz / n_bins,
        main_freq_hz=float(freq_hz[40]), markers=names if markers else [])


def snapshot(result):
    return {"i": result.i_data.copy(), "q": result.q_data.copy(),
            "freq": result.freq_hz.copy(), "spec": result.spectrum_dbfs.copy(),
            "markers": [(m.name, m.freq_hz) for m in result.markers],
            "scalars": (result.fs_hz, result.sample_count, result.df_hz,
                        result.main_freq_hz)}


def assert_unchanged(result, before):
    after = snapshot(result)
    for key in ("i", "q", "freq", "spec"):
        assert np.array_equal(before[key], after[key]), key
    assert before["markers"] == after["markers"] and before["scalars"] == after["scalars"]


@contextmanager
def captured_savefig():
    """Record the real Figure's waveform-axes geometry right after savefig."""
    seen = []
    original = Figure.savefig

    def wrapper(self, *args, **kwargs):
        out = original(self, *args, **kwargs)
        ax = self.axes[0]
        seen.append({"extents": [float(v) for v in ax.get_window_extent().extents],
                     "height": float(self.bbox.height), "xlim": ax.get_xlim(),
                     "ylim": ax.get_ylim(), "spectrum_lines": list(self.axes[1].lines)})
        return out

    with mock.patch.object(Figure, "savefig", wrapper):
        yield seen


def darkest_pixel(png, axis, near, along):
    """Index of the darkest pixel within 6 px of ``near`` on one row/column of the PNG."""
    gray = plt_image.imread(io.BytesIO(png))[..., :3].mean(axis=2)
    line = gray[near - 6:near + 7, along] if axis == "row" else gray[along, near - 6:near + 7]
    assert line.min() < 0.3, ("no dark spine", axis, near, line)
    return near - 6 + int(np.argmin(line))


def test_metadata_is_the_savefig_figure_geometry_in_top_left_pixels():
    result = make_result()
    before = snapshot(result)
    with captured_savefig() as seen:
        png, meta = plotting.make_plot_with_metadata(result)
    assert len(seen) == 1, "metadata must not need a second drawing"
    figure = seen[0]
    json.dumps(meta, allow_nan=False)
    assert (meta["image_width"], meta["image_height"]) == png_size(png) == (1400, 700)
    left, top, right, bottom = meta["waveform_axes"]["bbox_px"]
    x0, y0, x1, y1 = figure["extents"]
    for got, want in ((left, x0), (top, figure["height"] - y1),
                      (right, x1), (bottom, figure["height"] - y0)):
        assert abs(got - want) < 1e-6, (meta["waveform_axes"], figure)
    assert top < bottom and left < right and bottom < 700 / 2 + 60, meta  # upper subplot
    assert meta["waveform_axes"]["xlim_us"] == list(figure["xlim"])
    assert meta["waveform_axes"]["ylim_code"] == list(figure["ylim"])
    last_us = 255 / FS_HZ * 1e6
    assert meta["waveform_axes"]["xlim_us"] == [0.0, last_us]
    assert meta["frame"] == {"sample_count": 256, "analysis_fs_hz": FS_HZ,
                             "time_range_us": [0.0, last_us]}
    assert meta["selection"] == {"first_index": 0, "last_index": 255, "selected_count": 256,
                                 "displayed_count": 256, "minmax_reduced": False}
    # The axes frame really sits at the reported pixels (black spines, y down).
    row, col = int(top + 0.37 * (bottom - top)), int(left + 0.37 * (right - left))
    for axis, edge, along in (("row", top, col), ("row", bottom, col),
                              ("col", left, row), ("col", right, row)):
        found = darkest_pixel(png, axis, int(edge), along)
        assert abs(found - edge) <= 1.5, (axis, edge, found, meta["waveform_axes"])
    assert_unchanged(result, before)
    assert plotting.make_plot(result) == png


def test_external_tight_savefig_setting_cannot_crop_reported_pixel_geometry():
    from matplotlib import rc_context, rcParams

    original_bbox = rcParams["savefig.bbox"]
    with rc_context({"savefig.bbox": "tight"}):
        with captured_savefig() as seen:
            png, meta = plotting.make_plot_with_metadata(make_result())
        assert rcParams["savefig.bbox"] == "tight", "renderer must not change global configuration"
        assert len(seen) == 1, "must preserve single-render metadata"
        assert png_size(png) == (1400, 700), "external rcParams must not crop the image"
        assert (meta["image_width"], meta["image_height"]) == png_size(png)
        left, top, right, bottom = meta["waveform_axes"]["bbox_px"]
        row = int(top + 0.37 * (bottom - top))
        col = int(left + 0.37 * (right - left))
        for axis, edge, along in (("row", top, col), ("row", bottom, col),
                                  ("col", left, row), ("col", right, row)):
            found = darkest_pixel(png, axis, int(edge), along)
            assert abs(found - edge) <= 1.5, (axis, edge, found, meta["waveform_axes"])
    assert rcParams["savefig.bbox"] == original_bbox


def test_single_sample_reports_real_range_not_the_padded_axis_limits():
    result = make_result(n=1)
    png, meta = plotting.make_plot_with_metadata(result)
    json.dumps(meta, allow_nan=False)
    period_us = 1e6 / FS_HZ
    assert meta["frame"]["time_range_us"] == [0.0, 0.0] and meta["frame"]["sample_count"] == 1
    assert meta["waveform_axes"]["xlim_us"] == [-0.5 * period_us, 0.5 * period_us]
    assert meta["selection"] == {"first_index": 0, "last_index": 0, "selected_count": 1,
                                 "displayed_count": 1, "minmax_reduced": False}


def test_zoom_manual_y_and_restore_use_exact_source_times_and_leave_analysis_alone():
    result = make_result(n=20000)
    before = snapshot(result)
    t = lambda k: k / FS_HZ * 1e6  # D1's exact source of time
    with captured_savefig() as seen:
        full_png, full = plotting.make_plot_with_metadata(result)
        zoom_png, zoom = plotting.make_plot_with_metadata(
            result, time_start_us=t(1500), time_end_us=t(2499),
            waveform_y_min=-1500, waveform_y_max=1500)
        again_png, again = plotting.make_plot_with_metadata(result)
    assert full["selection"] == {"first_index": 0, "last_index": 19999, "selected_count": 20000,
                                 "displayed_count": full["selection"]["displayed_count"],
                                 "minmax_reduced": True}
    assert 0 < full["selection"]["displayed_count"] <= 8192
    assert zoom["selection"] == {"first_index": 1500, "last_index": 2499, "selected_count": 1000,
                                 "displayed_count": 1000, "minmax_reduced": False}
    assert zoom["waveform_axes"]["xlim_us"] == [t(1500), t(2499)]
    assert zoom["waveform_axes"]["ylim_code"] == [-1500.0, 1500.0]
    assert zoom["frame"] == full["frame"], "frame facts do not depend on the viewport"
    assert zoom_png != full_png and zoom["waveform_axes"]["bbox_px"] != []
    assert again == full and again_png == full_png, "restoring the full frame is exact"
    spectra = [[line.get_ydata().copy() for line in s["spectrum_lines"]] for s in seen]
    for other in spectra[1:]:
        assert len(other) == len(spectra[0]) and all(
            np.array_equal(a, b) for a, b in zip(spectra[0], other)), "spectrum artists changed"
    assert_unchanged(result, before)


def test_failed_and_successful_renders_close_figures_and_release_the_plot_lock():
    result = make_result()
    start = set(plotting.plt.get_fignums())
    plotting.make_plot_with_metadata(result)
    assert set(plotting.plt.get_fignums()) == start
    for kwargs in ({"time_start_us": 1.0}, {"time_start_us": 0.0, "time_end_us": 1e9}):
        try:
            plotting.make_plot_with_metadata(result, **kwargs)
        except ValueError:
            pass
        else:
            raise AssertionError(kwargs)
    with mock.patch.object(plotting, "_place_marker_labels", side_effect=RuntimeError("late")):
        try:
            plotting.make_plot_with_metadata(result)
        except RuntimeError:
            pass
        else:
            raise AssertionError("late failure swallowed")
    assert set(plotting.plt.get_fignums()) == start
    out = []
    worker = threading.Thread(target=lambda: out.append(plotting.make_plot_with_metadata(result)))
    worker.start()
    worker.join(timeout=30)
    assert out and out[0][0].startswith(PNG_MAGIC), "plot lock still held"
