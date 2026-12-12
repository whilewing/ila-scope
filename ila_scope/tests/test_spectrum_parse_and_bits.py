"""Offline synthetic ILA fixtures only; never read field or live captures."""
from __future__ import annotations

import csv
import os
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ila_scope.profile import validate_profile
from spectrum_core import I_COL, Q_COL, analyze_csv, load_vivado_ila_csv


class SyntheticCsvCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write_csv(self, name, i, q, bits=16, metadata="unsigned", bom=False):
        path = self.root / name
        mask = (1 << bits) - 1
        with path.open("w", newline="", encoding="utf-8-sig" if bom else "utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(["Sample in Buffer", I_COL, Q_COL])
            if metadata == "unsigned":
                writer.writerow(["unsigned"] * 3)
            elif metadata == "radix":
                writer.writerow(["Radix - UNSIGNED", "HEX", "HEX"])
            elif metadata == "bare_radix":
                writer.writerow(["Radix"] * 3)
            elif metadata is not None:
                raise AssertionError(f"unknown synthetic metadata: {metadata}")
            for row, (iv, qv) in enumerate(zip(i, q)):
                writer.writerow([row, format(int(iv) & mask, "X"), format(int(qv) & mask, "X")])
        return path

    def tone(self, bits, amplitude=1.0, count=256, tone_bin=29):
        full_scale = (1 << (bits - 1)) - 1
        angle = 2 * np.pi * tone_bin * np.arange(count) / count
        return (np.rint(full_scale * amplitude * np.cos(angle)).astype(int),
                np.rint(full_scale * amplitude * np.sin(angle)).astype(int))


class SpectrumFullScaleTests(SyntheticCsvCase):
    def test_full_and_half_scale_dbfs_use_configured_bits_in_plot_arrays(self):
        for bits in (12, 16):
            for amplitude in (1.0, 0.5):
                for window in ("rect", "hann"):
                    with self.subTest(bits=bits, amplitude=amplitude, window=window):
                        i, q = self.tone(bits, amplitude)
                        path = self.write_csv(f"synthetic_{bits}_{amplitude}_{window}.csv", i, q, bits)
                        result = analyze_csv(path, bits=bits, decimation=1, window=window)
                        weights = np.ones(i.size) if window == "rect" else np.hanning(i.size)
                        fft = np.fft.fftshift(np.fft.fft((i + 1j * q) * weights))
                        expected = 20 * np.log10(np.abs(fft) / (((1 << (bits - 1)) - 1) * np.sum(weights)) + 1e-30)
                        np.testing.assert_allclose(result.spectrum_dbfs, expected, atol=1e-10)
                        peak = i.size // 2 + 29
                        self.assertAlmostEqual(result.spectrum_dbfs[peak], 20 * np.log10(amplitude), delta=0.01)
                        main = next(marker for marker in result.markers if marker.name == "Main")
                        self.assertEqual(main.power_dbc, result.spectrum_dbfs[peak])
                        self.assertEqual(main.power_db_rel, main.power_dbc)  # preserve legacy marker convention
                        power_db = 10 * np.log10(np.abs(fft) ** 2 + 1e-300)
                        np.testing.assert_allclose(result.spectrum_db_rel, power_db - power_db.max(), atol=1e-10)

    def test_default_16bit_call_preserves_legacy_absolute_plot_array(self):
        i, q = self.tone(16, 0.5)
        path = self.write_csv("synthetic_default_16bit.csv", np.repeat(i, 4), np.repeat(q, 4))
        default = analyze_csv(path)
        explicit = analyze_csv(path, bits=16)
        weights = np.hanning(i.size)
        fft = np.fft.fftshift(np.fft.fft((i + 1j * q) * weights))
        legacy_dbfs = 20 * np.log10(np.abs(fft) / (32767.0 * i.size * (np.sum(weights) / i.size)) + 1e-30)
        np.testing.assert_array_equal(default.spectrum_dbfs, legacy_dbfs)
        np.testing.assert_array_equal(default.spectrum_dbfs, explicit.spectrum_dbfs)
        np.testing.assert_array_equal(default.freq_hz, explicit.freq_hz)
        self.assertEqual(default.raw_rows, i.size * 4)
        self.assertEqual(default.sample_count, i.size)

    def test_one_bit_signed_codes_have_explicit_unit_full_scale(self):
        # A signed 1-bit code has values {-1, 0}; use its unit negative endpoint,
        # not a nonexistent positive endpoint (zero), as full-scale magnitude.
        i = np.tile([0, -1, -1, 0], 16)
        q = np.tile([0, 0, -1, -1], 16)
        path = self.write_csv("synthetic_1bit.csv", i, q, bits=1)
        result = analyze_csv(path, bits=1, decimation=1, window="rect")
        expected = 20 * np.log10(np.abs(np.fft.fftshift(np.fft.fft(i + 1j * q))) / i.size + 1e-30)
        self.assertTrue(np.all(np.isfinite(result.spectrum_dbfs)))
        np.testing.assert_allclose(result.spectrum_dbfs, expected, atol=1e-10)


class CsvParsingTests(SyntheticCsvCase):
    def test_optional_radix_preserves_first_sample_counts_and_frequency_axis(self):
        i, q = self.tone(12, count=64, tone_bin=7)
        results = []
        for metadata in (None, "radix", "unsigned", "bare_radix"):
            with self.subTest(metadata=metadata):
                path = self.write_csv(f"synthetic_optional_{metadata}.csv", i, q, bits=12, metadata=metadata)
                loaded_i, loaded_q, _ = load_vivado_ila_csv(path, bits=12)
                np.testing.assert_array_equal(loaded_i, i)
                np.testing.assert_array_equal(loaded_q, q)
                result = analyze_csv(path, bits=12, fs_hz=64e6, decimation=1, window="rect")
                self.assertEqual(result.raw_rows, 64)
                self.assertEqual(result.sample_count, 64)
                self.assertEqual(result.df_hz, 1e6)
                self.assertEqual(result.main_freq_hz, 7e6)
                np.testing.assert_array_equal(result.freq_hz, np.fft.fftshift(np.fft.fftfreq(64, d=1 / 64e6)))
                results.append(result)
        self.assertEqual(len(results), 4)
        for result in results[1:]:
            np.testing.assert_array_equal(result.i_data, results[0].i_data)
            np.testing.assert_array_equal(result.q_data, results[0].q_data)
            np.testing.assert_array_equal(result.spectrum_dbfs, results[0].spectrum_dbfs)

    def test_plain_type_metadata_matches_radix_prefixed_and_absent_metadata(self):
        i, q = self.tone(12, count=64, tone_bin=7)
        path = self.write_csv("synthetic_plain_types.csv", i, q, bits=12, metadata="radix")
        path.write_text(path.read_text(encoding="utf-8").replace("Radix - UNSIGNED", "UNSIGNED", 1), encoding="utf-8")
        result = analyze_csv(path, bits=12, fs_hz=64e6, decimation=1, window="rect")
        np.testing.assert_array_equal(result.i_data, i)
        np.testing.assert_array_equal(result.q_data, q)
        self.assertEqual(result.raw_rows, 64)
        self.assertEqual(result.df_hz, 1e6)
        self.assertEqual(result.main_freq_hz, 7e6)

    def test_header_plus_single_sample_does_not_require_metadata(self):
        path = self.write_csv("synthetic_one_sample.csv", [-1], [7], bits=12, metadata=None)
        i, q, _ = load_vivado_ila_csv(path, bits=12)
        np.testing.assert_array_equal(i, [-1])
        np.testing.assert_array_equal(q, [7])

    def test_empty_non_hex_and_out_of_width_iq_are_rejected(self):
        invalid = ("", " ", "NOT_HEX", "1_0", "+1", "-1", "1000", "10000")
        for channel in (1, 2):
            for bad in invalid:
                for bad_position in (0, 8):
                    with self.subTest(channel=channel, bad=bad, position=bad_position):
                        path = self.write_csv("synthetic_bad_iq.csv", range(64), range(64), bits=12)
                        with path.open(newline="", encoding="utf-8") as stream:
                            rows = list(csv.reader(stream))
                        rows[2 + bad_position][channel] = bad
                        with path.open("w", newline="", encoding="utf-8") as stream:
                            csv.writer(stream).writerows(rows)
                        with self.assertRaises(ValueError):
                            load_vivado_ila_csv(path, bits=12)
                        with self.assertRaises(ValueError):
                            analyze_csv(path, bits=12, decimation=1)

    def test_malformed_data_rows_are_not_silently_skipped(self):
        for bad_row in (["8"], ["8", "1"], ["8", "1", "2", "extra"], []):
            for metadata in (None, "radix"):
                for bad_position in (0, 8):
                    with self.subTest(row=bad_row, metadata=metadata, position=bad_position):
                        path = self.write_csv("synthetic_bad_row.csv", range(64), range(64), metadata=metadata)
                        with path.open(newline="", encoding="utf-8") as stream:
                            rows = list(csv.reader(stream))
                        rows[1 + (metadata is not None) + bad_position] = bad_row
                        with path.open("w", newline="", encoding="utf-8") as stream:
                            csv.writer(stream).writerows(rows)
                        with self.assertRaises(ValueError):
                            load_vivado_ila_csv(path)

    def test_utf8_bom_header_and_unicode_path(self):
        path = self.root / "离线合成_UTF8_BOM.csv"
        with path.open("w", newline="", encoding="utf-8-sig") as stream:
            csv.writer(stream).writerows([[I_COL, Q_COL, "说明"], ["Radix - HEX", "HEX", "UNSIGNED"], ["FFF", "7FF", "0"]])
        i, q, _ = load_vivado_ila_csv(path, bits=12)
        np.testing.assert_array_equal(i, [-1])
        np.testing.assert_array_equal(q, [2047])

    def test_invalid_utf8_is_not_silently_replaced(self):
        path = self.root / "synthetic_invalid_utf8.csv"
        prefix = f"{I_COL},{Q_COL},notes\nunsigned,unsigned,unsigned\n1,2,".encode("utf-8")
        path.write_bytes(prefix + b"\xff\n")
        with self.assertRaises(ValueError):
            load_vivado_ila_csv(path)

    def test_malformed_csv_quoting_is_value_error(self):
        path = self.root / "synthetic_bad_quote.csv"
        path.write_text(f'{I_COL},{Q_COL},notes\nunsigned,unsigned,unsigned\n1,2,"unterminated', encoding="utf-8")
        with self.assertRaises(ValueError):
            load_vivado_ila_csv(path)

    def test_metadata_without_samples_is_rejected(self):
        path = self.write_csv("synthetic_no_samples.csv", [], [], metadata="radix")
        with self.assertRaises(ValueError):
            load_vivado_ila_csv(path)


class ProfileWidthTests(unittest.TestCase):
    def profile(self, i_bits, q_bits):
        return {
            "name": "offline synthetic width profile", "ltx": "synthetic.ltx",
            "schema_version": 2, "ila_sample_rate_hz": 64e6,
            "probes": {"i": {"column": "I", "bits": i_bits},
                       "q": {"column": "Q", "bits": q_bits}},
            "points": 64, "decimation": 1, "trigger": {"mode": "immediate"},
        }

    def test_unequal_iq_widths_are_explicitly_unsupported(self):
        for i_bits, q_bits in ((12, 16), (16, 12), (1, 2), (32, 16)):
            with self.subTest(i_bits=i_bits, q_bits=q_bits):
                errors = validate_profile(self.profile(i_bits, q_bits))
                self.assertTrue(any("probes.i.bits" in error and "probes.q.bits" in error
                                    and "match" in error for error in errors), errors)

    def test_equal_supported_iq_widths_remain_valid(self):
        for bits in (1, 12, 16, 32):
            with self.subTest(bits=bits):
                self.assertEqual(validate_profile(self.profile(bits, bits)), [])


if __name__ == "__main__":
    unittest.main()
