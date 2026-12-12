#!/usr/bin/env python3
"""Approved single-page controls, independent of hardware availability."""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ila_scope.app import INDEX_HTML


def test_analysis_rate_is_read_only_and_trigger_choices_are_selects():
    assert re.search(r'<input[^>]*id="fsMhz"[^>]*readonly', INDEX_HTML)
    assert 'id="f_ila_sample_rate_mhz"' in INDEX_HTML
    assert re.search(r'<select[^>]*id="f_trigger_mode"', INDEX_HTML)
    assert re.search(r'<select[^>]*id="f_trigger_value"', INDEX_HTML)
    for value in ["immediate", "value", "eq1'bR", "eq1'bF", "eq1'b1", "eq1'b0", "custom"]:
        assert value in INDEX_HTML, value
    assert 'id="profilePath"' in INDEX_HTML
    assert 'id="profileTarget"' in INDEX_HTML
    assert 'id="openProfileBtn"' in INDEX_HTML and 'id="saveAsBtn"' in INDEX_HTML
    assert 'id="importProfileFile"' not in INDEX_HTML
    assert 'id="showSkipped"' in INDEX_HTML and 'id="healthSummary"' in INDEX_HTML
    assert 'id="resumeAutoBtn"' in INDEX_HTML
    assert 'id="yScale"' in INDEX_HTML
    assert "不是平均" in INDEX_HTML


if __name__ == "__main__":
    test_analysis_rate_is_read_only_and_trigger_choices_are_selects()
    print("UI_CONTRACT_TESTS_OK")
