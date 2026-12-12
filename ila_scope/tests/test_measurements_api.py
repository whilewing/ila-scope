"""Frame-bound read-only measurements over real HTTP; synthetic signed-HEX input."""
from __future__ import annotations

import unittest
from urllib.parse import urlencode

import numpy as np

from ila_scope.tests.test_usability_api import fixture_server, request


class MeasurementAPITests(unittest.TestCase):
    def test_bad_measurement_queries_reject_without_reanalysis_or_cache_changes(self):
        with fixture_server() as (state, base, root):
            frame = state.analyze()
            base_query = [("frame_token", frame._frame_token), ("kind", "normal"), ("frequency_hz", "0")]
            invalid = [
                base_query[:-1], base_query[:-1] + [("frequency_hz", "")],
                base_query[:-1] + [("frequency_hz", "nan")],
                base_query[:-1] + [("frequency_hz", "inf")],
                base_query[:-1] + [("frequency_hz", "True")],
                base_query[:-1] + [("frequency_hz", "1_0")],
                base_query[:-1] + [("frequency_hz", "1e309")],
                base_query + [("frequency_hz", "1")],
                base_query + [("decimation", "2")],
                [("frame_token", "missing"), ("kind", "normal"), ("frequency_hz", "0")],
                [("frame_token", frame._frame_token), ("kind", "noise"), ("f_start_hz", "0"), ("f_stop_hz", "0")],
                [("frame_token", frame._frame_token), ("kind", "delta"), ("frequency_hz", "0")],
            ]
            (root / "fixture.csv").unlink()
            cached, key = tuple(state.frame_cache), state.last_key
            capture = state.supervisor.status().copy()
            for index, query in enumerate(invalid):
                with self.subTest(query=index):
                    code, data = request(base, "/api/measurements?" + urlencode(query))
                    self.assertEqual(code, 400, data)
                    self.assertFalse(data["ok"])
                    self.assertIs(state.last_result, frame)
                    self.assertEqual(tuple(state.frame_cache), cached)
                    self.assertEqual(state.last_key, key)
                    self.assertFalse(state.render_cache)
                    self.assertEqual(state.supervisor.status(), capture)

    def test_delta_uses_two_bins_from_the_same_cached_frame_without_csv(self):
        with fixture_server() as (state, base, root):
            frame = state.analyze()
            token = frame._frame_token
            first, second = 32, 139
            first_request = float(frame.freq_hz[first] + 0.3 * frame.df_hz)
            second_request = float(frame.freq_hz[second] - 0.2 * frame.df_hz)
            (root / "fixture.csv").unlink()
            code, data = request(base, "/api/measurements?" + urlencode({
                "frame_token": token, "kind": "delta",
                "reference_frequency_hz": first_request,
                "frequency_hz": second_request,
            }))
            self.assertEqual(code, 200, data)
            self.assertEqual(data["frame_token"], token)
            self.assertEqual(data["reference_marker"]["bin_index"], first)
            self.assertEqual(data["current_marker"]["bin_index"], second)
            self.assertAlmostEqual(data["measurement"]["delta_frequency_hz"],
                                   float(frame.freq_hz[second] - frame.freq_hz[first]))
            self.assertAlmostEqual(data["measurement"]["delta_level_db"],
                                   float(frame.spectrum_dbfs[second] - frame.spectrum_dbfs[first]))
            self.assertIs(state.last_result, frame)
            self.assertFalse((root / "fixture.csv").exists())

    def test_noise_density_matches_two_sided_scipy_oracle_for_cached_hann_frame(self):
        from scipy.signal import periodogram

        with fixture_server() as (state, base, root):
            frame = state.analyze()
            start, stop = float(frame.freq_hz[132]), float(frame.freq_hz[144])
            window = np.hanning(frame.sample_count)
            normalized = (frame.i_data + 1j * frame.q_data) / 32767.0
            frequencies, density = periodogram(normalized, fs=frame.fs_hz, window=window,
                                               detrend=False, return_onesided=False,
                                               scaling="density")
            frequencies, density = np.fft.fftshift(frequencies), np.fft.fftshift(density)
            picked = (frequencies >= start) & (frequencies < stop)
            expected = float(10 * np.log10(np.mean(density[picked])))
            expected_enbw = float(frame.fs_hz * np.sum(window ** 2) / np.sum(window) ** 2)
            (root / "fixture.csv").unlink()
            code, data = request(base, "/api/measurements?" + urlencode({
                "frame_token": frame._frame_token, "kind": "noise",
                "f_start_hz": start, "f_stop_hz": stop,
            }))
            self.assertEqual(code, 200, data)
            self.assertEqual(data["frame_token"], frame._frame_token)
            self.assertEqual(data["window"], "hann")
            measured = data["measurement"]
            self.assertEqual(measured["bin_count"], int(np.count_nonzero(picked)))
            self.assertAlmostEqual(measured["enbw_hz"], expected_enbw, places=8)
            self.assertAlmostEqual(measured["density_dbfs_hz"], expected, places=10)
            self.assertAlmostEqual(measured["density_dbc_hz"],
                                   expected - data["reference"]["level_dbfs"], places=10)
            self.assertAlmostEqual(measured["band_power_dbfs"],
                                   expected + 10 * np.log10(np.count_nonzero(picked) * frame.df_hz),
                                   places=10)
            self.assertIn("ENBW", data["formulas"]["density_dbfs_hz"])
            self.assertIn("two-sided", data["scope"])
            self.assertIs(state.last_result, frame)

    def test_normal_marker_reads_requested_full_resolution_frame_without_mutation(self):
        with fixture_server() as (state, base, _root):
            frame = state.analyze()
            token = frame._frame_token
            frequencies = frame.freq_hz.copy()
            levels = frame.spectrum_dbfs.copy()
            key = state.last_key
            cached = tuple(state.frame_cache)
            capture_state = state.supervisor.status().copy()
            main_index = int(np.argmin(np.abs(frequencies - frame.main_freq_hz)))
            # Request between bins: report the actual lower/nearest bin, not interpolation.
            index = main_index + 3
            requested = float(frequencies[index] + 0.2 * frame.df_hz)
            code, data = request(base, "/api/measurements?" + urlencode({
                "frame_token": token, "kind": "normal", "frequency_hz": requested,
            }))
            self.assertEqual(code, 200, data)
            self.assertEqual(data["frame_token"], token)
            self.assertEqual(data["kind"], "normal")
            marker = data["measurement"]
            self.assertEqual(marker["bin_index"], index)
            self.assertEqual(marker["actual_frequency_hz"], float(frequencies[index]))
            self.assertEqual(marker["requested_frequency_hz"], requested)
            self.assertAlmostEqual(marker["level_dbfs"], float(levels[index]), places=12)
            self.assertAlmostEqual(marker["level_dbc"], float(levels[index] - levels[main_index]), places=12)
            self.assertAlmostEqual(marker["resolution_hz"], frame.df_hz, places=8)
            self.assertEqual(data["reference"]["kind"], "main_peak_bin")
            self.assertEqual(data["reference"]["level_dbfs"], float(levels[main_index]))
            self.assertIs(state.last_result, frame)
            self.assertEqual(state.last_key, key)
            self.assertEqual(tuple(state.frame_cache), cached)
            self.assertFalse(state.render_cache)
            np.testing.assert_array_equal(frame.freq_hz, frequencies)
            np.testing.assert_array_equal(frame.spectrum_dbfs, levels)
            self.assertEqual(state.supervisor.status(), capture_state)


if __name__ == "__main__":
    unittest.main()
