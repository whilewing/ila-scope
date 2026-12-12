"""Spectrum sliding linear-power mean over real HTTP/AppState. Synthetic CSV only; no hardware.

The oracle (live_avg_support) is an independent numpy re-derivation: mean of the latest M frames'
linear |FFT|^2 per bin, then dBFS. A dB-mean oracle is computed only to prove the check can tell
the two apart.
"""
from __future__ import annotations

import time
import unittest
from copy import deepcopy
from urllib.parse import urlencode

import numpy as np

from ila_scope.tests import live_avg_support as S
from ila_scope.tests.test_usability_api import fixture_server, request

N = 1024
# Frames 0-3 are dominated by tone A (+100 bins); the NEWEST frame is dominated by tone B (-200).
AMP_A = [8000, 6000, 4000, 7000, 500]
AMP_B = [500, 3000, 500, 800, 12000]


def make_frames(count=5):
    return [S.tone_frame(N, [(100, AMP_A[k]), (-200, AMP_B[k])], noise_std=30.0, seed=100 + k)
            for k in range(count)]


def status(base, window=3, avg=1, extra=""):
    code, d = request(base, f"/api/status?avg={avg}&avg_window={window}{extra}")
    assert code == 200, d
    return d


def frame_spectrum(state, token):
    return np.array(state.get_frame(token).spectrum_dbfs, copy=True)


def feed(state, root, frames, window, base):
    """Publish each frame in turn, polling status with averaging on; returns the payloads."""
    out = []
    for z in frames:
        S.write_frame_csv(root / "fixture.csv", z)
        out.append(status(base, window))
    return out


class LinearPowerOracle(unittest.TestCase):
    def test_default_request_is_single_frame_and_reports_averaging_off(self):
        with fixture_server() as (state, base, root):
            S.configure_state(state)
            frame = S.tone_frame(N, [(100, 8000)], noise_std=30, seed=1)
            S.write_frame_csv(root / "fixture.csv", frame)
            code, d = request(base, "/api/status")
            self.assertEqual(code, 200, d)
            self.assertEqual(d["averaging"]["enabled"], False, d.get("averaging"))
            raw = state.get_frame(d["frame_token"])
            np.testing.assert_allclose(raw.spectrum_dbfs, S.dbfs_from_power(S.power_spectrum(frame), N),
                                       atol=1e-9)

    def test_partial_and_full_window_match_independent_linear_power_oracle(self):
        with fixture_server() as (state, base, root):
            S.configure_state(state)
            frames = make_frames()
            seen = []
            earlier = []
            for k, z in enumerate(frames):
                S.write_frame_csv(root / "fixture.csv", z)
                d = status(base, 3)
                for token, spectrum, markers in earlier:  # later frames never rewrite published snapshots
                    result = state.get_frame(token)
                    np.testing.assert_array_equal(result.spectrum_dbfs, spectrum)
                    self.assertEqual([m.as_row() for m in result.markers], markers)
                seen.append(z)
                self.assertEqual(d["averaging"]["enabled"], True)
                self.assertEqual(d["averaging"]["window"], 3)
                self.assertEqual(d["averaging"]["count"], min(k + 1, 3), d["averaging"])
                got = frame_spectrum(state, d["frame_token"])
                earlier.append((d["frame_token"], got.copy(), [m.as_row() for m in state.get_frame(d["frame_token"]).markers]))
                np.testing.assert_allclose(got, S.mean_power_dbfs(seen, 3), atol=1e-9, rtol=0)
                if len(seen) > 1:
                    wrong = S.db_mean_dbfs(seen, 3)
                    self.assertGreater(float(np.max(np.abs(wrong - got))), 1.0,
                                       "oracle must discriminate dB-mean from power-mean")

    def test_automatic_markers_follow_the_averaged_power_not_the_newest_frame(self):
        with fixture_server() as (state, base, root):
            S.configure_state(state)
            frames = make_frames()
            payloads = feed(state, root, frames, 5, base)
            d = payloads[-1]
            self.assertEqual(d["averaging"]["count"], 5)
            power = S.mean_power(frames, 5)
            dbfs = S.dbfs_from_power(power, N)
            freq = S.freq_axis(N)
            newest_main = S.main_bin(S.power_spectrum(frames[-1]))
            avg_main = S.main_bin(power)
            self.assertNotEqual(newest_main, avg_main, "fixture must separate the two peaks")
            self.assertAlmostEqual(d["main_freq_mhz"] * 1e6, freq[avg_main], places=3)
            markers = {m["name"]: m for m in d["markers"]}
            self.assertAlmostEqual(markers["Main"]["power_dbc"], dbfs[avg_main], places=9)
            self.assertAlmostEqual(markers["Main"]["power_db_rel"], dbfs[avg_main], places=9)
            center = N // 2
            self.assertAlmostEqual(markers["DC"]["power_dbc"], dbfs[center], places=9)
            image = int(np.argmin(np.abs(freq + freq[avg_main])))
            self.assertAlmostEqual(markers["Image"]["freq_hz"], freq[image], places=3)
            integrated = lambda idx: float(np.sum(power[max(0, idx - 2):idx + 3]))
            self.assertAlmostEqual(markers["Image"]["power_db_rel"],
                                   10 * np.log10(integrated(image)) - 10 * np.log10(integrated(avg_main)),
                                   places=9)
            self.assertAlmostEqual(d["main_power_db"], 10 * np.log10(integrated(avg_main)), places=9)
            spur = d["markers"][3]
            self.assertAlmostEqual(spur["freq_hz"], freq[N // 2 - 200], places=3,
                                   msg="first spur is the other tone at -200 bins")


class WireFormat(unittest.TestCase):
    def test_averaging_blocks_never_contain_null(self):
        # Regression: a null in the block broke the measurement browser suite, whose Playwright
        # argument round trip turns None into undefined and then fails a JSON.stringify equality.
        def nulls(value, path=""):
            if value is None:
                return [path]
            if isinstance(value, dict):
                return [p for k, v in value.items() for p in nulls(v, f"{path}/{k}")]
            if isinstance(value, list):
                return [p for i, v in enumerate(value) for p in nulls(v, f"{path}[{i}]")]
            return []
        with fixture_server() as (state, base, root):
            S.configure_state(state)
            S.write_frame_csv(root / "fixture.csv", make_frames()[0])
            for avg in (0, 1):
                d = status(base, 3, avg=avg)
                code, view = request(base, "/api/view?frame_token=" + d["frame_token"])
                code, m = request(base, "/api/measurements?" + urlencode({
                    "frame_token": d["frame_token"], "kind": "normal", "frequency_hz": "100000"}))
                self.assertEqual(code, 200, m)
                self.assertEqual(nulls(d["averaging"]) + nulls(view["metadata"]["averaging"])
                                 + nulls(m["averaging"]), [], avg)


class SourceIdentity(unittest.TestCase):
    def test_same_csv_polled_rendered_and_reanalyzed_counts_once(self):
        with fixture_server() as (state, base, root):
            S.configure_state(state)
            S.write_frame_csv(root / "fixture.csv", make_frames()[0])
            first = status(base, 4)
            token = first["frame_token"]
            for _ in range(4):
                again = status(base, 4)
                self.assertEqual(again["averaging"]["count"], 1)
                self.assertEqual(again["frame_token"], token)
            code, view = request(base, "/api/view?frame_token=" + token)
            self.assertEqual(code, 200, view)
            state.analyze(force=True)  # an explicit re-read of the very same file
            again = status(base, 4)
            self.assertEqual(again["averaging"]["count"], 1, again["averaging"])
            self.assertEqual(again["source_frame_id"], first["source_frame_id"])
            S.write_frame_csv(root / "fixture.csv", make_frames()[1])
            nxt = status(base, 4)
            self.assertEqual(nxt["averaging"]["count"], 2)
            self.assertNotEqual(nxt["source_frame_id"], first["source_frame_id"])

    def test_identical_content_republished_is_a_new_frame_but_polling_it_is_not(self):
        with fixture_server() as (state, base, root):
            S.configure_state(state)
            z = make_frames()[0]
            S.write_frame_csv(root / "fixture.csv", z)
            self.assertEqual(status(base, 4)["averaging"]["count"], 1)
            S.write_frame_csv(root / "fixture.csv", z)
            d = status(base, 4)
            self.assertEqual(d["averaging"]["count"], 2)
            self.assertEqual(status(base, 4)["averaging"]["count"], 2)


class InvalidControls(unittest.TestCase):
    def test_invalid_average_controls_are_rejected_before_any_state_mutation(self):
        with fixture_server() as (state, base, root):
            S.configure_state(state)
            frames = make_frames()
            feed(state, root, frames[:2], 3, base)
            good = status(base, 3)
            cache = tuple(state.frame_cache)
            bad = ["avg=1&avg_window=0", "avg=1&avg_window=-1", "avg=1&avg_window=abc",
                   "avg=1&avg_window=1.5", "avg=1&avg_window=101", "avg=1&avg_window=",
                   "avg=1&avg_window=3&avg_window=4", "avg=2&avg_window=3", "avg=1",
                   "avg_window=3", "avg=1&avg_window=1e1", "avg=1&avg_window=%2B3",
                   "avg=1&avg_window=%203", "avg=&avg_window=3", "avg=1&avg_window=nan"]
            for query in bad:
                with self.subTest(query=query):
                    code, d = request(base, "/api/status?" + query)
                    self.assertEqual(code, 400, d)
                    self.assertFalse(d["ok"])
                    code, d = request(base, "/api/health?" + query)
                    self.assertEqual(code, 400, (query, d))
            again = status(base, 3)
            self.assertEqual(again["averaging"]["count"], 2)
            self.assertEqual(again["frame_token"], good["frame_token"])
            self.assertEqual(tuple(state.frame_cache), cache)

    def test_clear_endpoint_is_post_only_and_same_origin(self):
        with fixture_server() as (state, base, root):
            S.configure_state(state)
            S.write_frame_csv(root / "fixture.csv", make_frames()[0])
            status(base, 3)
            code, d = request(base, "/api/average/clear")
            self.assertIn(code, (404, 405), d)
            self.assertEqual(status(base, 3)["averaging"]["count"], 1)


class Resets(unittest.TestCase):
    def test_clear_window_and_mode_changes_reset_without_touching_cached_snapshots(self):
        with fixture_server() as (state, base, root):
            S.configure_state(state)
            frames = make_frames()
            payloads = feed(state, root, frames[:3], 5, base)
            old = payloads[-1]
            old_spectrum = frame_spectrum(state, old["frame_token"])
            code, png_before = request(base, "/api/view?frame_token=" + old["frame_token"])
            self.assertEqual(code, 200)
            code, d = request(base, "/api/average/clear", {})
            self.assertEqual(code, 200, d)
            cleared = status(base, 5)
            self.assertEqual(cleared["averaging"]["count"], 1)
            self.assertNotEqual(cleared["frame_token"], old["frame_token"])
            self.assertEqual(cleared["source_frame_id"], old["source_frame_id"])
            np.testing.assert_array_equal(frame_spectrum(state, old["frame_token"]), old_spectrum)
            code, png_after = request(base, "/api/view?frame_token=" + old["frame_token"])
            self.assertEqual(png_after["metadata"], png_before["metadata"])
            self.assertEqual(png_after["metadata"]["averaging"]["count"], 3)
            # window change resets
            S.write_frame_csv(root / "fixture.csv", frames[3])
            self.assertEqual(status(base, 5)["averaging"]["count"], 2)
            changed = status(base, 4)
            self.assertEqual(changed["averaging"]["count"], 1)
            self.assertEqual(changed["averaging"]["window"], 4)
            # mode change resets (off -> on)
            code, off = request(base, "/api/status?avg=0&avg_window=4")
            self.assertEqual(off["averaging"]["enabled"], False)
            S.write_frame_csv(root / "fixture.csv", frames[4])
            back = status(base, 4)
            self.assertEqual(back["averaging"]["count"], 1)

    def test_identity_changes_reset_profile_iq_bits_decimation_and_fft_size(self):
        with fixture_server() as (state, base, root):
            S.configure_state(state)
            frames = make_frames()
            feed(state, root, frames[:2], 5, base)
            self.assertEqual(status(base, 5)["averaging"]["count"], 2)
            # decimation changes the grid: 2 -> N/2 bins and half the Fs
            code, d = request(base, "/api/status?avg=1&avg_window=5&decimation=2")
            self.assertEqual(code, 200, d)
            self.assertEqual(d["averaging"]["count"], 1)
            self.assertEqual(d["sample_count"], N // 2)
            code, d = request(base, "/api/status?avg=1&avg_window=5&decimation=1")
            self.assertEqual(d["averaging"]["count"], 1, "returning to D=1 must not resurrect old frames")
            # FFT length change with the same D
            S.write_frame_csv(root / "fixture.csv", S.tone_frame(2 * N, [(100, 8000)], noise_std=30, seed=7))
            d = status(base, 5)
            self.assertEqual(d["averaging"]["count"], 1)
            self.assertEqual(d["sample_count"], 2 * N)
            S.write_frame_csv(root / "fixture.csv", S.tone_frame(2 * N, [(100, 8000)], noise_std=30, seed=8))
            self.assertEqual(status(base, 5)["averaging"]["count"], 2)
            # Fs (raw rate) change
            state.profile["ila_sample_rate_hz"] = 4e6
            self.assertEqual(status(base, 5)["averaging"]["count"], 1)
            # I/Q column selection and bit width
            S.write_frame_csv(root / "fixture.csv", S.tone_frame(2 * N, [(100, 8000)], noise_std=30, seed=9))
            self.assertEqual(status(base, 5)["averaging"]["count"], 2)
            state.profile["probes"]["i"]["bits"] = 17
            state.profile["probes"]["q"]["bits"] = 17
            self.assertEqual(status(base, 5)["averaging"]["count"], 1)
            # Profile adoption (source identity)
            S.write_frame_csv(root / "fixture.csv", S.tone_frame(2 * N, [(100, 8000)], noise_std=30, seed=10))
            self.assertEqual(status(base, 5)["averaging"]["count"], 2)
            retained = (root / "fixture.csv").read_bytes()
            adopted = deepcopy(state.profile)
            adopted["points"] = 2 * N
            with state.profile_lock:
                state.adopt_profile(adopted, state.profile_path)
            code, waiting = request(base, "/api/status?avg=1&avg_window=5")
            self.assertEqual(code, 409, waiting)
            self.assertEqual(waiting["frame_state"], "waiting_new_project_frame")
            self.assertEqual((root / "fixture.csv").read_bytes(), retained)
            self.assertFalse(state.averager.frames)
            # The direct rate/width changes above altered source identity.
            # Only an actual new-session publication can resume this project.
            from ila_scope.tests.project_switch_browser import publish_session
            from ila_scope.tests.test_capture_stability import FakeProc
            state.supervisor.launcher = lambda *args: FakeProc()
            state.supervisor.start_tailer = lambda: None
            self.assertEqual(request(base, "/api/capture/start", {"n": "1"})[0], 200)
            publish_session(state)
            fresh = status(base, 5)
            self.assertEqual(fresh["averaging"]["count"], 1)
            self.assertEqual(fresh["sample_count"], 2 * N)
            self.assertEqual(fresh["fs_hz"], 4e6)
            # A genuinely unchanged adoption still resets the average while
            # retaining eligibility of the just-published session frame.
            S.write_frame_csv(root / "fixture.csv", S.tone_frame(2 * N, [(100, 8000)], noise_std=30, seed=11))
            self.assertEqual(request(base, "/api/capture/start", {"n": "1"})[0], 200)
            publish_session(state)
            self.assertEqual(status(base, 5)["averaging"]["count"], 2)
            generation = state.source_generation
            with state.profile_lock:
                state.adopt_profile(state.profile, state.profile_path)
            self.assertEqual(state.source_generation, generation)
            self.assertEqual(status(base, 5)["averaging"]["count"], 1)

    def test_changing_only_the_spur_count_recomputes_markers_without_recounting(self):
        with fixture_server() as (state, base, root):
            S.configure_state(state)
            feed(state, root, make_frames()[:3], 5, base)
            code, d = request(base, "/api/status?avg=1&avg_window=5&spurs=1")
            self.assertEqual(code, 200, d)
            self.assertEqual(d["averaging"]["count"], 3)
            self.assertEqual(len([m for m in d["markers"] if "pur" in m["name"]]), 1)
            code, d = request(base, "/api/status?avg=1&avg_window=5&spurs=4")
            self.assertEqual(d["averaging"]["count"], 3)
            self.assertEqual(len([m for m in d["markers"] if "pur" in m["name"]]), 4)


class CoherentSnapshot(unittest.TestCase):
    def test_manual_marker_delta_noise_and_reference_use_the_same_averaged_snapshot(self):
        with fixture_server() as (state, base, root):
            S.configure_state(state)
            frames = make_frames()
            d = feed(state, root, frames, 5, base)[-1]
            token = d["frame_token"]
            power = S.mean_power(frames, 5)
            dbfs = S.dbfs_from_power(power, N)
            freq = S.freq_axis(N)
            peak = S.main_bin(power)
            code, m = request(base, "/api/measurements?" + urlencode({
                "frame_token": token, "kind": "normal", "frequency_hz": freq[peak] + 1.0}))
            self.assertEqual(code, 200, m)
            self.assertAlmostEqual(m["measurement"]["level_dbfs"], dbfs[peak], places=9)
            self.assertAlmostEqual(m["reference"]["level_dbfs"], dbfs[peak], places=9)
            self.assertAlmostEqual(m["measurement"]["level_dbc"], 0.0, places=9)
            self.assertEqual(m["averaging"]["count"], 5)
            self.assertEqual(m["averaging"]["window"], 5)
            other = N // 2 - 200
            code, m = request(base, "/api/measurements?" + urlencode({
                "frame_token": token, "kind": "delta", "reference_frequency_hz": freq[peak],
                "frequency_hz": freq[other]}))
            self.assertEqual(code, 200, m)
            self.assertAlmostEqual(m["measurement"]["delta_level_db"], dbfs[other] - dbfs[peak], places=9)
            lo, hi = freq[300], freq[420]
            code, m = request(base, "/api/measurements?" + urlencode({
                "frame_token": token, "kind": "noise", "f_start_hz": lo, "f_stop_hz": hi}))
            self.assertEqual(code, 200, m)
            band = dbfs[300:420]
            w = S.hann(N)
            enbw = S.FS_HZ * float(np.sum(w * w)) / float(np.sum(w)) ** 2
            expect = 10 * np.log10(np.mean(10 ** (band / 10))) - 10 * np.log10(enbw)
            self.assertAlmostEqual(m["measurement"]["density_dbfs_hz"], expect, places=7)
            self.assertAlmostEqual(m["measurement"]["density_dbc_hz"], expect - dbfs[peak], places=7)

    def test_view_png_and_metadata_are_bound_to_the_averaged_snapshot(self):
        with fixture_server() as (state, base, root):
            S.configure_state(state)
            d = feed(state, root, make_frames()[:3], 4, base)[-1]
            code, view = request(base, "/api/view?frame_token=" + d["frame_token"])
            self.assertEqual(code, 200, view)
            avg = view["metadata"]["averaging"]
            self.assertEqual((avg["enabled"], avg["window"], avg["count"]), (True, 4, 3), avg)
            self.assertEqual(avg["method"], "linear_power_mean")
            self.assertEqual(len(avg["source_frame_ids"]), 3)
            self.assertEqual(avg["source_frame_ids"][-1], d["source_frame_id"])
            code, png = request(base, view["png_url"])
            self.assertEqual(code, 200)
            self.assertTrue(png.startswith(b"\x89PNG"))
            single = request(base, "/api/status?avg=0&avg_window=4")[1]
            code, view = request(base, "/api/view?frame_token=" + single["frame_token"])
            self.assertEqual(view["metadata"]["averaging"]["enabled"], False)


class EvmAndTransientInputStayRawSingleFrame(unittest.TestCase):
    def test_averaged_frame_carries_the_newest_unmodified_iq_and_evm_receives_it(self):
        with fixture_server() as (state, base, root):
            S.configure_state(state)
            frames = make_frames()
            seen = []

            def fake(iq, fs, settings):
                seen.append((np.array(iq, copy=True), fs))
                return {"fixture_lifecycle_only": True}
            state.evm.worker = fake
            d = feed(state, root, frames, 5, base)[-1]
            result = state.get_frame(d["frame_token"])
            np.testing.assert_array_equal(result.i_data, frames[-1].real)
            np.testing.assert_array_equal(result.q_data, frames[-1].imag)
            self.assertEqual(d["fs_hz"], S.FS_HZ)
            form = {"frame_token": "", "modulation": "QPSK", "rate_mode": "symbol_rate",
                    "rate_hz": "2000000", "alpha": "0.35", "eq_taps": "7", "remove_dc": "1"}
            # 1024 samples are too short for EVM; lifecycle needs >= 700 symbols
            S.write_frame_csv(root / "fixture.csv", S.quantize(S.qam_waveform("QPSK", nsym=2048)))
            d2 = status(base, 5)
            form["frame_token"] = d2["frame_token"]
            code, job = request(base, "/api/evm/start", form)
            self.assertEqual(code, 202, job)
            self.assertEqual(job["metadata"]["source_frame_id"], d2["source_frame_id"])
            self.assertEqual(d2["averaging"]["count"], 1, "different FFT size restarts the accumulation")
            deadline = time.monotonic() + 5
            while not seen and time.monotonic() < deadline:
                time.sleep(0.01)
            iq, fs = seen[0]
            expected = S.quantize(S.qam_waveform("QPSK", nsym=2048))
            np.testing.assert_array_equal(iq, expected)
            self.assertEqual(fs, S.FS_HZ)

    def test_clearing_or_resizing_the_window_keeps_the_raw_source_identity(self):
        with fixture_server() as (state, base, root):
            S.configure_state(state)
            S.write_frame_csv(root / "fixture.csv", make_frames()[0])
            a = status(base, 3)
            request(base, "/api/average/clear", {})
            b = status(base, 3)
            c = status(base, 6)
            off = request(base, "/api/status")[1]
            self.assertEqual({a["source_frame_id"], b["source_frame_id"], c["source_frame_id"],
                              off["source_frame_id"]}, {a["source_frame_id"]})
            self.assertEqual(len({a["frame_token"], b["frame_token"], c["frame_token"]}), 3)


class HardwareAndBudgetBoundaries(unittest.TestCase):
    def test_average_requests_never_start_capture_or_scan_and_n_budget_is_not_the_window(self):
        with fixture_server() as (state, base, root):
            S.configure_state(state)
            calls = []
            state.supervisor.start_capture = lambda *a, **k: calls.append(("start", a, k))
            state.supervisor.stop_capture = lambda *a, **k: calls.append(("stop", a, k)) or {"ok": True}
            state.scan_runner = lambda *a, **k: calls.append(("scan", a, k))
            feed(state, root, make_frames()[:3], 3, base)
            request(base, "/api/average/clear", {})
            request(base, "/api/health?avg=1&avg_window=3")
            self.assertEqual(calls, [])
            self.assertEqual(state.supervisor.status()["state"], "IDLE")
            self.assertNotIn("avg", state.supervisor.status())

    def test_window_bounds_accept_one_and_one_hundred(self):
        with fixture_server() as (state, base, root):
            S.configure_state(state)
            S.write_frame_csv(root / "fixture.csv", make_frames()[0])
            for window in (1, 100):
                self.assertEqual(status(base, window)["averaging"]["window"], window)


if __name__ == "__main__":
    unittest.main()
