"""Shared synthetic fixtures + independent oracles for the live-average / live-EVM tests.

Not collected as a test module. Numpy only; never touches hardware, Vivado or a user profile.
The oracles below re-derive the spectrum contract from first principles (np.hanning, np.fft)
and deliberately do not call production analysis code.
"""
from __future__ import annotations

import csv
import hashlib
import os
import time
from pathlib import Path

import numpy as np

FS_HZ = 8e6
BITS = 16
FULL_SCALE = float((1 << (BITS - 1)) - 1)


def quantize(z) -> np.ndarray:
    """Round to the signed 16-bit codes that the CSV can carry (complex of integers)."""
    z = np.asarray(z, dtype=complex)
    return np.clip(np.rint(z.real), -32768, 32767) + 1j * np.clip(np.rint(z.imag), -32768, 32767)


def tone_frame(n: int, tones, noise_std: float = 0.0, seed: int = 0) -> np.ndarray:
    """Exact-bin complex tones ``(bin, amplitude)`` plus deterministic noise, quantized."""
    t = np.arange(n)
    z = np.zeros(n, dtype=complex)
    for bin_index, amplitude in tones:
        z += amplitude * np.exp(2j * np.pi * bin_index * t / n)
    if noise_std:
        rng = np.random.default_rng(seed)
        z += noise_std * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
    return quantize(z)


def qam_waveform(modulation: str = "QPSK", alpha: float = 0.35, nsym: int = 2048,
                 sps: int = 4, seed: int = 314159) -> np.ndarray:
    """Independent frequency-domain RRC transmitter (same recipe as test_evm.waveform)."""
    rng = np.random.default_rng(seed)
    levels = [-1, 1] if modulation == "QPSK" else np.arange(-15, 16, 2)
    symbols = rng.choice(levels, nsym) + 1j * rng.choice(levels, nsym)
    up = np.zeros(nsym * sps, complex)
    up[::sps] = symbols
    f = np.abs(np.fft.fftfreq(len(up), d=1 / sps))
    h = (f <= (1 - alpha) / 2).astype(float)
    if alpha:
        mask = (f > (1 - alpha) / 2) & (f < (1 + alpha) / 2)
        h[mask] = np.sqrt(0.5 * (1 + np.cos(np.pi * (f[mask] - (1 - alpha) / 2) / alpha)))
    return np.fft.ifft(np.fft.fft(up) * h) * 1500


_LAST_MTIME_NS = [0]


def write_frame_csv(path, z, columns=("fixture_i[15:0]", "fixture_q[15:0]")) -> int:
    """Atomically publish one frame (temp file + os.replace) with a strictly increasing mtime.

    Returns the mtime_ns that was set, so a consumer can tell frames apart even when the
    filesystem clock is coarse.
    """
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Sample in Buffer", *columns])
        w.writerow(["UNSIGNED", "HEX", "HEX"])
        for k, v in enumerate(z):
            w.writerow([k, f"{int(round(v.real)) & 65535:04x}", f"{int(round(v.imag)) & 65535:04x}"])
    stamp = max(time.time_ns(), _LAST_MTIME_NS[0] + 1_000_000)
    _LAST_MTIME_NS[0] = stamp
    os.utime(tmp, ns=(stamp, stamp))
    os.replace(tmp, path)
    return stamp


def configure_state(state, fs=FS_HZ, decimation=1) -> None:
    """Point the AppState at a raw rate and fixed D without touching any file or hardware."""
    state.profile["ila_sample_rate_hz"] = fs
    state.profile["decimation"] = decimation


# --- independent oracles ---------------------------------------------------------------

def hann(n: int) -> np.ndarray:
    return np.hanning(n)


def power_spectrum(z) -> np.ndarray:
    """|FFT(hann * z)|^2, fftshift order, unnormalised."""
    z = np.asarray(z, dtype=complex)
    return np.abs(np.fft.fftshift(np.fft.fft(z * hann(len(z))))) ** 2


def dbfs_from_power(power, n: int, bits: int = BITS) -> np.ndarray:
    """10*log10(P / (FS*N*G1)^2): the repo's dBFS contract in the linear-power domain."""
    w = hann(n)
    g1 = float(np.sum(w)) / n
    fs_adc = float(max(1, (1 << (bits - 1)) - 1))
    return 10.0 * np.log10(np.asarray(power) / (fs_adc * n * g1) ** 2)


def mean_power_dbfs(frames, window: int) -> np.ndarray:
    """Oracle: arithmetic mean of the latest ``window`` frames' linear powers, then dBFS."""
    latest = list(frames)[-window:]
    mean = np.mean([power_spectrum(z) for z in latest], axis=0)
    return dbfs_from_power(mean, len(latest[0]))


def db_mean_dbfs(frames, window: int) -> np.ndarray:
    """The WRONG answer (mean of dB values); used only to prove the oracle discriminates."""
    latest = list(frames)[-window:]
    return np.mean([dbfs_from_power(power_spectrum(z), len(z)) for z in latest], axis=0)


def freq_axis(n: int, fs: float = FS_HZ) -> np.ndarray:
    return np.fft.fftshift(np.fft.fftfreq(n, d=1.0 / fs))


def main_bin(power, exclude_dc_bins: int = 5) -> int:
    n = len(power)
    center = n // 2
    mask = np.ones(n, dtype=bool)
    mask[max(0, center - exclude_dc_bins):min(n, center + exclude_dc_bins + 1)] = False
    return int(np.where(mask)[0][np.argmax(np.asarray(power)[mask])])


def mean_power(frames, window: int) -> np.ndarray:
    latest = list(frames)[-window:]
    return np.mean([power_spectrum(z) for z in latest], axis=0)


def file_digest(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
