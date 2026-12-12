#!/usr/bin/env python3
"""Tests for ila_scope.profile — YAML load + validate + header check. Offline."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ila_scope.profile import load_profile, validate_profile, check_header

GOOD = {
    "name": "DEMO-IQ",
    "bitstream": "D:/x/test.bit",
    "ltx": "D:/x/test.ltx",
    "jtag_serial": "SYNTHETIC_SERIAL",
    "device": "xc7z045_0",
    "expect_vio": 6,
    "expect_ila": 4,
    "probes": {"i": {"column": "iq_data_i[15:0]", "bits": 16},
               "q": {"column": "iq_data_q[15:0]", "bits": 16}},
    "points": 65536,
    "fs_hz": 61440000.0,
    "decimation": 1,
    "trigger": {"mode": "immediate"},
}


def test_good_profile_passes():
    errs = validate_profile(dict(GOOD))
    assert errs == [], errs


def test_missing_ltx_fails():
    p = dict(GOOD); p["ltx"] = ""
    assert validate_profile(p), "expected errors for empty ltx"


def test_same_iq_column_fails():
    p = dict(GOOD)
    p["probes"] = {"i": {"column": "x[15:0]", "bits": 16},
                   "q": {"column": "x[15:0]", "bits": 16}}
    assert validate_profile(p), "expected errors for identical i/q columns"


def test_bad_bits_fails():
    p = dict(GOOD)
    p["probes"] = {"i": {"column": "a[15:0]", "bits": 99},
                   "q": {"column": "b[15:0]", "bits": 16}}
    assert validate_profile(p), "expected errors for bits=99"


def test_empty_ila_name_fails():
    p = dict(GOOD)
    p["ila_name"] = ""
    assert any("ila_name" in err for err in validate_profile(p))


def test_value_trigger_needs_probe():
    p = dict(GOOD); p["trigger"] = {"mode": "value"}
    assert validate_profile(p), "expected errors for value trigger w/o probe"


def test_check_header():
    header = ["Sample in Buffer", "iq_data_i[15:0]", "iq_data_q[15:0]", "rdy"]
    assert check_header(dict(GOOD), header) == []
    missing = check_header(dict(GOOD), ["Sample in Buffer", "rdy"])
    assert len(missing) == 2, missing


def test_load_legacy_profile_defaults_ila_name():
    with tempfile.TemporaryDirectory() as tmp:
        legacy = Path(tmp) / "legacy.yaml"
        legacy.write_text("name: legacy\n", encoding="utf-8")
        loaded = load_profile(legacy)
    assert loaded["ila_name"] == "hw_ila_1", loaded


def test_load_profile_migrates_rate_and_preserves_minimal_legacy_load():
    with tempfile.TemporaryDirectory() as tmp:
        legacy = Path(tmp) / "legacy.yml"
        legacy.write_text("name: legacy\nfs_hz: 61440000.0\ndecimation: 4\n", encoding="utf-8")
        loaded = load_profile(legacy)
        assert loaded["schema_version"] == 2
        assert loaded["ila_sample_rate_hz"] == 61440000.0 * 4
        assert "fs_hz" not in loaded
        assert loaded["_rate_migration_warning"]
        legacy.write_text("name: incomplete\n", encoding="utf-8")
        minimal = load_profile(legacy)
        assert minimal["ila_name"] == "hw_ila_1"
        assert "ila_sample_rate_hz" not in minimal
        assert any("ila_sample_rate_hz" in error for error in validate_profile(minimal))


def test_load_profile_rejects_future_schema_without_changing_file():
    with tempfile.TemporaryDirectory() as tmp:
        future = Path(tmp) / "future.yaml"
        original = b"schema_version: 3\nname: future\n"
        future.write_bytes(original)
        try:
            load_profile(future)
        except ValueError as exc:
            assert "schema_version" in str(exc)
        else:
            raise AssertionError("future schema was accepted")
        assert future.read_bytes() == original


def test_load_profile_has_one_mib_byte_limit():
    with tempfile.TemporaryDirectory() as tmp:
        large = Path(tmp) / "large.yaml"
        large.write_bytes(b"name: large\n#" + b"x" * (1024 * 1024))
        try:
            load_profile(large)
        except ValueError as exc:
            assert "size" in str(exc).lower() or "too large" in str(exc).lower()
        else:
            raise AssertionError("oversized profile was accepted")


def test_load_example():
    ex = Path(__file__).resolve().parents[2] / "profiles" / "example_iq.yaml"
    p = load_profile(ex)
    assert validate_profile(p) == [], validate_profile(p)
    assert p["probes"]["i"]["bits"] == 16
    assert p["ila_name"] == "hw_ila_1"


if __name__ == "__main__":
    test_good_profile_passes()
    test_missing_ltx_fails()
    test_same_iq_column_fails()
    test_bad_bits_fails()
    test_empty_ila_name_fails()
    test_value_trigger_needs_probe()
    test_check_header()
    test_load_legacy_profile_defaults_ila_name()
    test_load_profile_migrates_rate_and_preserves_minimal_legacy_load()
    test_load_profile_rejects_future_schema_without_changing_file()
    test_load_profile_has_one_mib_byte_limit()
    test_load_example()
    print("PROFILE_TESTS_OK")
