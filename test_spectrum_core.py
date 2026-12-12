#!/usr/bin/env python3
"""Smoke test for Vivado ILA CSV spectrum analyzer using synthetic I/Q data."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import numpy as np

from spectrum_core import analyze_csv


def _write_synthetic_tone_csv(path: Path, n_samples: int = 16384, decimation: int = 4,
                              fs_hz: float = 61.44e6, tone_hz: float = 7.99875e6) -> None:
    t = np.arange(n_samples, dtype=np.float64) / fs_hz
    amp = 12000.0
    i_vals = np.repeat(np.round(amp * np.cos(2.0 * np.pi * tone_hz * t)).astype(np.int32), decimation)
    q_vals = np.repeat(np.round(amp * np.sin(2.0 * np.pi * tone_hz * t)).astype(np.int32), decimation)
    lines = [
        'Sample in Buffer,Sample in Window,iq_data_i[15:0],iq_data_q[15:0]',
        'Radix - UNSIGNED,UNSIGNED,HEX,HEX',
    ]
    for idx, (iv, qv) in enumerate(zip(i_vals, q_vals)):
        lines.append(f'{idx},{idx},{int(iv) & 0xFFFF:04x},{int(qv) & 0xFFFF:04x}')
    path.write_text(chr(10).join(lines) + chr(10), encoding='utf-8')


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        csv_path = Path(tmp) / 'synthetic_tone.csv'
        _write_synthetic_tone_csv(csv_path)
        res = analyze_csv(csv_path, fs_hz=61.44e6, decimation=4, phase=0)
        summary = res.summary()
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        main_mhz = summary['main_freq_mhz']
        assert abs(abs(main_mhz) - 7.99875) < 0.01, f'main tone not near 8 MHz: {main_mhz} MHz'
        assert summary['decimation'] == 4
        assert summary['sample_count'] == 16384
        print('SMOKE_TEST_OK')


if __name__ == '__main__':
    main()
