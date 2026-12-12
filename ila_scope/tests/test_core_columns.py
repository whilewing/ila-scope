#!/usr/bin/env python3
"""Tests for Profile-driven columns in spectrum_core (back-compat + explicit).

Offline: uses temporary synthetic Vivado ILA CSV fixtures.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from spectrum_core import analyze_csv


def _make_csv(path: Path, i_col: str, q_col: str, n_samples: int, decimation: int,
              fs_hz: float = 61.44e6, tone_hz: float = 7.99875e6) -> None:
    t = np.arange(n_samples, dtype=np.float64) / fs_hz
    amp = 12000.0
    i_vals = np.repeat(np.round(amp * np.cos(2.0 * np.pi * tone_hz * t)).astype(np.int32), decimation)
    q_vals = np.repeat(np.round(amp * np.sin(2.0 * np.pi * tone_hz * t)).astype(np.int32), decimation)
    lines = [
        f'Sample in Buffer,Sample in Window,{i_col},{q_col}',
        'Radix - UNSIGNED,UNSIGNED,HEX,HEX',
    ]
    for idx, (iv, qv) in enumerate(zip(i_vals, q_vals)):
        lines.append(f'{idx},{idx},{int(iv) & 0xFFFF:04x},{int(qv) & 0xFFFF:04x}')
    path.write_text(chr(10).join(lines) + chr(10), encoding='utf-8')


def test_default_path_baseline():
    with tempfile.TemporaryDirectory() as tmp:
        csv_path = Path(tmp) / 'tone_d4.csv'
        _make_csv(csv_path, 'iq_data_i[15:0]', 'iq_data_q[15:0]', n_samples=4096, decimation=4)
        res = analyze_csv(csv_path, fs_hz=61.44e6, decimation=4, phase=0)
        s = res.summary()
        assert abs(abs(s['main_freq_mhz']) - 7.99875) < 0.02, s['main_freq_mhz']
        assert s['decimation'] == 4
        assert s['sample_count'] == 4096


def test_explicit_columns_match_default():
    with tempfile.TemporaryDirectory() as tmp:
        csv_path = Path(tmp) / 'tone_explicit.csv'
        _make_csv(csv_path, 'iq_data_i[15:0]', 'iq_data_q[15:0]', n_samples=4096, decimation=4)
        default = analyze_csv(csv_path, fs_hz=61.44e6, decimation=4, phase=0)
        explicit = analyze_csv(
            csv_path, fs_hz=61.44e6, decimation=4, phase=0,
            i_col='iq_data_i[15:0]', q_col='iq_data_q[15:0]', bits=16,
        )
        assert abs(explicit.summary()['main_freq_mhz'] - default.summary()['main_freq_mhz']) < 1e-9


def test_explicit_missing_column_raises_named():
    with tempfile.TemporaryDirectory() as tmp:
        csv_path = Path(tmp) / 'tone_missing.csv'
        _make_csv(csv_path, 'iq_data_i[15:0]', 'iq_data_q[15:0]', n_samples=1024, decimation=1)
        try:
            analyze_csv(csv_path, i_col='nope_i[15:0]', q_col='nope_q[15:0]')
        except ValueError as e:
            assert 'nope_i[15:0]' in str(e), str(e)
            return
        raise AssertionError('expected ValueError naming the missing column')


def test_profile_columns_on_live_csv():
    with tempfile.TemporaryDirectory() as tmp:
        csv_path = Path(tmp) / 'live.csv'
        _make_csv(csv_path, 'iq_ila_i[15:0]', 'iq_ila_q[15:0]', n_samples=4096, decimation=1)
        res = analyze_csv(
            csv_path, fs_hz=61.44e6, decimation=1, phase=0,
            i_col='iq_ila_i[15:0]', q_col='iq_ila_q[15:0]', bits=16,
        )
        s = res.summary()
        assert s['sample_count'] == 4096, s['sample_count']
        assert s['main_freq_mhz'] != 0.0


if __name__ == '__main__':
    test_default_path_baseline()
    test_explicit_columns_match_default()
    test_explicit_missing_column_raises_named()
    test_profile_columns_on_live_csv()
    print('CORE_COLUMNS_TESTS_OK')
