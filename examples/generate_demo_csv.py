#!/usr/bin/env python3
"""Generate synthetic Vivado ILA CSV files for offline ILA Scope demos.

Outputs standard two-header-row Vivado ILA CSV files (HEX signed 16-bit I/Q):
  - tone_spectrum.csv : Single-tone + image + 3rd harmonic + noise floor
  - qpsk_demo.csv     : RRC-shaped QPSK waveform
  - qam256_demo.csv   : RRC-shaped 256QAM waveform
  - pi8_d8psk_demo.csv: RRC-shaped pi/8-D8PSK differential waveform
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np


def _rrc_taps(alpha: float, sps: int, span: int = 12) -> np.ndarray:
    n = np.arange(-span * sps, span * sps + 1, dtype=np.float64)
    t = n / float(sps)
    h = np.zeros_like(t)
    for idx, ti in enumerate(t):
        if abs(ti) < 1e-12:
            h[idx] = 1.0 + alpha * (4.0 / np.pi - 1.0)
        elif alpha > 0 and abs(abs(4.0 * alpha * ti) - 1.0) < 1e-12:
            h[idx] = (alpha / np.sqrt(2.0)) * (
                (1.0 + 2.0 / np.pi) * np.sin(np.pi / (4.0 * alpha))
                + (1.0 - 2.0 / np.pi) * np.cos(np.pi / (4.0 * alpha))
            )
        else:
            num = np.sin(np.pi * ti * (1.0 - alpha)) + 4.0 * alpha * ti * np.cos(np.pi * ti * (1.0 + alpha))
            den = np.pi * ti * (1.0 - (4.0 * alpha * ti) ** 2)
            h[idx] = num / den
    h /= np.sqrt(np.sum(h ** 2))
    return h


def _write_ila_csv(path: Path, iq: np.ndarray, i_col: str = 'iq_data_i[15:0]', q_col: str = 'iq_data_q[15:0]') -> None:
    i_int = np.clip(np.round(np.real(iq)), -32768, 32767).astype(np.int32)
    q_int = np.clip(np.round(np.imag(iq)), -32768, 32767).astype(np.int32)
    lines = [
        f'Sample in Buffer,Sample in Window,{i_col},{q_col}',
        'Radix - UNSIGNED,UNSIGNED,HEX,HEX',
    ]
    for idx, (iv, qv) in enumerate(zip(i_int, q_int)):
        lines.append(f'{idx},{idx},{int(iv) & 0xFFFF:04x},{int(qv) & 0xFFFF:04x}')
    path.write_text(chr(10).join(lines) + chr(10), encoding='utf-8')


def make_tone(n: int = 16384, fs: float = 61.44e6, seed: int = 42) -> np.ndarray:
    rng = np.random.default_rng(seed)
    t = np.arange(n, dtype=np.float64) / fs
    f0 = 7.5e6
    sig = 18000.0 * np.exp(1j * 2.0 * np.pi * f0 * t)
    sig += 180.0 * np.exp(-1j * 2.0 * np.pi * f0 * t)
    sig += 35.0 * np.exp(1j * 2.0 * np.pi * (3.0 * f0) * t)
    sig += 18.0 * (rng.standard_normal(n) + 1j * rng.standard_normal(n)) / np.sqrt(2.0)
    return sig


def make_shaped_qam(n_sym: int, sps: int, alpha: float, order: int, snr_db: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    if order == 4:
        levels = np.array([-1.0, 1.0])
    elif order == 256:
        levels = np.arange(-15, 16, 2, dtype=np.float64)
    else:
        raise ValueError(f'Unsupported QAM order: {order}')
    syms = rng.choice(levels, size=n_sym) + 1j * rng.choice(levels, size=n_sym)
    syms /= np.sqrt(np.mean(np.abs(syms) ** 2))
    up = np.zeros(n_sym * sps, dtype=np.complex128)
    up[::sps] = syms
    h = _rrc_taps(alpha, sps, span=12)
    wf = np.convolve(up, h, mode='same')
    wf = wf / np.max(np.abs(wf)) * 18000.0
    sig_rms = np.sqrt(np.mean(np.abs(wf) ** 2))
    noise_rms = sig_rms * 10.0 ** (-snr_db / 20.0)
    wf += noise_rms * (rng.standard_normal(len(wf)) + 1j * rng.standard_normal(len(wf))) / np.sqrt(2.0)
    return wf


def make_pi8_d8psk(n_sym: int = 4096, sps: int = 4, alpha: float = 0.35, snr_db: float = 32.0, seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    steps = np.array([1, 3, 5, 7, -7, -5, -3, -1], dtype=np.float64) * (np.pi / 8.0)
    dphi = rng.choice(steps, size=n_sym)
    phases = np.cumsum(dphi)
    syms = np.exp(1j * phases)
    up = np.zeros(n_sym * sps, dtype=np.complex128)
    up[::sps] = syms
    h = _rrc_taps(alpha, sps, span=12)
    wf = np.convolve(up, h, mode='same')
    wf = wf / np.max(np.abs(wf)) * 18000.0
    sig_rms = np.sqrt(np.mean(np.abs(wf) ** 2))
    noise_rms = sig_rms * 10.0 ** (-snr_db / 20.0)
    wf += noise_rms * (rng.standard_normal(len(wf)) + 1j * rng.standard_normal(len(wf))) / np.sqrt(2.0)
    return wf


def main() -> None:
    ap = argparse.ArgumentParser(description='Generate synthetic Vivado ILA demo CSVs')
    ap.add_argument('--out-dir', type=Path, default=Path('demo_data'))
    args = ap.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    _write_ila_csv(args.out_dir / 'tone_spectrum.csv', make_tone())
    _write_ila_csv(args.out_dir / 'qpsk_demo.csv', make_shaped_qam(4096, 4, 0.35, 4, 30.0, seed=101))
    _write_ila_csv(args.out_dir / 'qam256_demo.csv', make_shaped_qam(4096, 4, 0.35, 256, 38.0, seed=202))
    _write_ila_csv(args.out_dir / 'pi8_d8psk_demo.csv', make_pi8_d8psk())
    print(f'Generated 4 synthetic demo CSVs in {args.out_dir.resolve()}')


if __name__ == '__main__':
    main()
