"""Offline Profile v2 sample-rate semantics; run with stdlib unittest."""
from __future__ import annotations

import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ila_scope import profile


LEGACY = {
    "name": "legacy setup",
    "ltx": "setup.ltx",
    "probes": {
        "i": {"column": "i[15:0]", "bits": 16},
        "q": {"column": "q[15:0]", "bits": 16},
    },
    "points": 1024,
    "fs_hz": 61.44e6,
    "decimation": 4,
    "trigger": {"mode": "immediate"},
}


class RateMigrationTests(unittest.TestCase):
    def test_legacy_analysis_rate_migrates_without_changing_analysis_fs(self):
        original = copy.deepcopy(LEGACY)
        original["vendor_notes"] = {"labels": ["keep me"]}
        before = copy.deepcopy(original)
        migrated = profile.normalize_profile(original)
        self.assertEqual(migrated["schema_version"], 2)
        self.assertEqual(migrated["ila_sample_rate_hz"], LEGACY["fs_hz"] * 4)
        self.assertEqual(profile.effective_fs_hz(migrated), LEGACY["fs_hz"])
        self.assertNotIn("fs_hz", migrated)
        self.assertTrue(migrated["_rate_migration_warning"])
        self.assertEqual(profile.normalize_profile(migrated), migrated)
        migrated["vendor_notes"]["labels"].append("new")
        self.assertEqual(original, before)
        self.assertEqual(profile.validate_profile(migrated), [])

    def test_canonical_rate_is_raw_csv_row_rate_and_override_is_pure(self):
        canonical = copy.deepcopy(LEGACY)
        canonical.pop("fs_hz")
        canonical.update(schema_version=2, ila_sample_rate_hz=384e6)
        before = copy.deepcopy(canonical)
        self.assertEqual(profile.effective_fs_hz(canonical), 384e6 / 4)
        self.assertEqual(profile.effective_fs_hz(canonical, decimation=8), 384e6 / 8)
        self.assertEqual(canonical, before)
        self.assertEqual(profile.validate_profile(canonical), [])
        self.assertNotIn("_rate_migration_warning", profile.normalize_profile(canonical))


class NumericAndSchemaTests(unittest.TestCase):
    def canonical(self):
        value = copy.deepcopy(LEGACY)
        value.pop("fs_hz")
        value.update(schema_version=2, ila_sample_rate_hz=384e6)
        return value

    def test_invalid_rates_are_rejected_by_validation_and_effective_rate(self):
        for field in ("ila_sample_rate_hz", "fs_hz"):
            for invalid in (True, False, 0, -1, float("inf"), -float("inf"), float("nan"), "384000000"):
                with self.subTest(field=field, value=invalid):
                    candidate = self.canonical() if field == "ila_sample_rate_hz" else copy.deepcopy(LEGACY)
                    candidate[field] = invalid
                    self.assertTrue(profile.validate_profile(candidate), candidate)
                    with self.assertRaises(ValueError):
                        profile.effective_fs_hz(candidate)

    def test_known_integer_fields_reject_boolean_and_non_integer_values(self):
        for field in ("points", "decimation", "expect_vio", "expect_ila"):
            for invalid in (True, False, 1.5, float("inf"), "4"):
                with self.subTest(field=field, value=invalid):
                    candidate = self.canonical()
                    candidate[field] = invalid
                    self.assertTrue(any(field in error for error in profile.validate_profile(candidate)))
        for channel in ("i", "q"):
            candidate = self.canonical()
            candidate["probes"][channel]["bits"] = True
            self.assertTrue(any("bits" in error for error in profile.validate_profile(candidate)))
        for field in ("points", "decimation"):
            for invalid in (0, -1):
                candidate = self.canonical()
                candidate[field] = invalid
                self.assertTrue(profile.validate_profile(candidate))
        candidate = self.canonical()
        candidate.update(expect_vio=0, expect_ila=0)
        self.assertEqual(profile.validate_profile(candidate), [])

    def test_decimation_override_requires_a_positive_integer(self):
        for invalid in (True, False, 0, -1, 2.5, float("inf"), "4"):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                profile.effective_fs_hz(self.canonical(), decimation=invalid)

    def test_future_or_malformed_schema_is_never_silently_rewritten(self):
        for invalid in (3, 999, 0, -1, True, False, 2.0, "2", None):
            candidate = self.canonical()
            candidate["schema_version"] = invalid
            with self.subTest(value=invalid):
                self.assertTrue(any("schema_version" in error for error in profile.validate_profile(candidate)))
                with self.assertRaises(ValueError):
                    profile.normalize_profile(candidate)
        version_one = copy.deepcopy(LEGACY)
        version_one["schema_version"] = 1
        self.assertEqual(profile.normalize_profile(version_one)["schema_version"], 2)

    def test_v2_does_not_interpret_deprecated_fs_as_a_raw_rate(self):
        candidate = copy.deepcopy(LEGACY)
        candidate["schema_version"] = 2
        self.assertTrue(any("ila_sample_rate_hz" in error for error in profile.validate_profile(candidate)))
        with self.assertRaises(ValueError):
            profile.effective_fs_hz(candidate)

    def test_non_mapping_profiles_are_rejected_as_data_errors(self):
        for candidate in (None, [], "profile", 1):
            with self.subTest(value=candidate):
                self.assertEqual(profile.validate_profile(candidate), ["profile must be a mapping"])
                with self.assertRaises(ValueError):
                    profile.normalize_profile(candidate)
                with self.assertRaises(ValueError):
                    profile.effective_fs_hz(candidate)

    def test_effective_rate_must_not_underflow_or_overflow_float_conversion(self):
        for raw, decimation in ((float.fromhex("0x0.0000000000001p-1022"), 4), (384e6, 10 ** 1000)):
            with self.subTest(decimation=str(decimation)[:20]):
                candidate = self.canonical()
                candidate.update(ila_sample_rate_hz=raw, decimation=decimation)
                self.assertTrue(profile.validate_profile(candidate))
                with self.assertRaises(ValueError):
                    profile.effective_fs_hz(candidate)

    def test_rate_conversion_overflow_is_rejected_as_invalid_data(self):
        candidate = copy.deepcopy(LEGACY)
        candidate["fs_hz"] = 1e308
        self.assertTrue(profile.validate_profile(candidate))
        with self.assertRaises(ValueError):
            profile.normalize_profile(candidate)


if __name__ == "__main__":
    unittest.main()
