"""Offline reference DSP adapted from the verified independent demod delivery.
No file loading, guessing columns, hardware controls, or CLI side effects.
"""
from __future__ import annotations
import numpy as np
from .demod_common import symbol_margins

FS_DEFAULT = 61.44e6
RS_DEFAULT = 15.36e6
ALPHA_DEFAULT = 0.35


def rrc(sps: int, alpha: float, span: int = 20) -> np.ndarray:
    if alpha == 0:
        t = np.arange(-(span*sps//2), span*sps//2+1, dtype=float) / sps
        h = np.sinc(t)
        return h / np.sqrt(np.sum(h**2))
    nt = span * sps + 1
    t = np.arange(-(nt // 2), nt // 2 + 1, dtype=float) / sps
    h = np.zeros_like(t)
    for n, ti in enumerate(t):
        if abs(ti) < 1e-12:
            h[n] = 1 - alpha + 4 * alpha / np.pi
        elif abs(abs(ti) - 1 / (4 * alpha)) < 1e-10:
            h[n] = (alpha / np.sqrt(2)) * (
                (1 + 2 / np.pi) * np.sin(np.pi / (4 * alpha))
                + (1 - 2 / np.pi) * np.cos(np.pi / (4 * alpha))
            )
        else:
            num = np.sin(np.pi * ti * (1 - alpha)) + 4 * alpha * ti * np.cos(
                np.pi * ti * (1 + alpha)
            )
            den = np.pi * ti * (1 - (4 * alpha * ti) ** 2)
            h[n] = num / den
    return h / np.sqrt(np.sum(h**2))


def hard_pm1(x: np.ndarray) -> np.ndarray:
    return np.where(np.real(x) >= 0, 1.0, -1.0) + 1j * np.where(
        np.imag(x) >= 0, 1.0, -1.0
    )


def evm_pm1(x: np.ndarray) -> float:
    d = hard_pm1(x)
    return float(np.sqrt(np.mean(np.abs(x - d) ** 2) / 2.0) * 100.0)


def mer_pm1(x: np.ndarray) -> float:
    d = hard_pm1(x)
    return float(10 * np.log10(2.0 / (np.mean(np.abs(x - d) ** 2) + 1e-30)))


def frac_delay(x: np.ndarray, delay: float) -> np.ndarray:
    n = len(x)
    idx = np.arange(n) + delay
    i0 = np.floor(idx).astype(int)
    i1 = i0 + 1
    valid = (i0 >= 0) & (i1 < n)
    out = np.zeros(n, dtype=np.complex128)
    frac = (idx[valid] - i0[valid]).astype(float)
    out[valid] = x[i0[valid]] * (1 - frac) + x[i1[valid]] * frac
    return out


def cfo4(x: np.ndarray, fs: float) -> float:
    n = min(len(x), 65536)
    X = np.fft.fftshift(np.fft.fft(x[:n] ** 4 * np.hanning(n)))
    f = np.fft.fftshift(np.fft.fftfreq(n, d=1 / fs))
    return float(f[np.argmax(np.abs(X))] / 4)


def dd_pll(sym: np.ndarray, kp: float = 0.08, ki: float = 0.001) -> np.ndarray:
    out = np.empty(len(sym), dtype=np.complex128)
    ph = 0.0
    integ = 0.0
    for i, s in enumerate(sym):
        s2 = s * np.exp(-1j * ph)
        d = (1.0 if s2.real >= 0 else -1.0) + 1j * (1.0 if s2.imag >= 0 else -1.0)
        pe = np.angle(s2 * np.conj(d))
        integ += ki * pe
        ph += kp * pe + integ
        out[i] = s2
    return out


def scale_pm1(sym: np.ndarray) -> np.ndarray:
    sc = 1.0 / (0.5 * (np.mean(np.abs(sym.real)) + np.mean(np.abs(sym.imag))) + 1e-12)
    return sym * sc


def finalize(sym: np.ndarray) -> np.ndarray:
    sym = scale_pm1(sym)
    dec = hard_pm1(sym)
    g = np.vdot(dec, sym) / (np.vdot(dec, dec) + 1e-30)
    return sym / g


def ls_eq(sym: np.ndarray, ntaps: int = 7, n_iter: int = 1) -> np.ndarray:
    """Optional short decision-directed LS equalizer (VSA-like mild EQ)."""
    x = sym.astype(np.complex128)
    n = len(x)
    half = ntaps // 2
    for _ in range(n_iter):
        d = hard_pm1(x) / np.sqrt(2)
        xp = np.pad(x, (half, half), mode="edge")
        A = np.column_stack([xp[k : k + n] for k in range(ntaps - 1, -1, -1)])
        w, *_ = np.linalg.lstsq(A, d, rcond=None)
        x = finalize((A @ w) * np.sqrt(2))
    return x


def hold_factor(z: np.ndarray) -> float:
    if len(z) < 8:
        return 1.0
    # median run length of exact equal consecutive samples
    runs = []
    c = 1
    for a, b in zip(z[:-1], z[1:]):
        if a == b:
            c += 1
        else:
            runs.append(c)
            c = 1
    runs.append(c)
    return float(np.median(runs))


def score_quick(sym: np.ndarray, kp: float, ki: float):
    sn = scale_pm1(sym)
    # QPSK reference points are ±1±j: their fourth power is NEGATIVE.
    # Remove that constellation phase before estimating the carrier rotation.
    ph0 = float(np.angle(-np.mean(sn**4)) / 4)
    out = finalize(dd_pll(sn * np.exp(-1j * ph0), kp=kp, ki=ki))
    return evm_pm1(out), out, ph0


def _dd_pll_batch(rows: np.ndarray, kp: float = 0.08, ki: float = 0.001) -> np.ndarray:
    """Independent original causal loops, vectorized across candidates, not time.

    Keep every candidate and the original per-symbol recurrence/ufuncs. This
    does not share state between frames, alter bandwidth, or decimate symbols.
    """
    out = np.empty_like(rows, dtype=np.complex128)
    ph = np.zeros(len(rows), dtype=np.float64)
    integ = np.zeros_like(ph)
    for i in range(rows.shape[1]):
        carrier = np.exp(-1j * ph)
        # NumPy's SIMD complex multiply can fuse operations unlike its scalar
        # complex128 loop. Separate real ufuncs retain the scalar rounding.
        real = rows[:, i].real * carrier.real - rows[:, i].imag * carrier.imag
        imag = rows[:, i].real * carrier.imag + rows[:, i].imag * carrier.real
        s2 = np.empty(len(rows), dtype=np.complex128)
        s2.real, s2.imag = real, imag
        dr = np.where(real >= 0, 1., -1.)
        di = np.where(imag >= 0, 1., -1.)
        pe = np.angle((real * dr + imag * di) + 1j * (imag * dr - real * di))
        integ += ki * pe
        ph += kp * pe + integ
        out[:, i] = s2
    return out


def _score_quick_rows(rows, kp, ki):
    """Batch same-length timing candidates; preserve scalar reductions/ties."""
    groups = {}
    for i, row in enumerate(rows):
        groups.setdefault(len(row), []).append(i)
    result = [None] * len(rows)
    for indexes in groups.values():
        normalized = [scale_pm1(rows[i]) for i in indexes]
        phases = [float(np.angle(-np.mean(row**4)) / 4) for row in normalized]
        inputs = np.array([row * np.exp(-1j * ph) for row, ph in zip(normalized, phases)])
        outputs = _dd_pll_batch(inputs, kp, ki)
        for i, row, ph in zip(indexes, outputs, phases):
            ss = finalize(row)
            result[i] = (evm_pm1(ss), ss, ph)
    return result


def score_full(sym: np.ndarray, rs: float, kp: float, ki: float):
    e0, out, ph0 = score_quick(sym, kp, ki)
    best_e, best_df, best_ss = e0, 0.0, out
    frequencies = np.linspace(-2000, 2000, 41)
    tt = np.arange(len(out)) / rs
    # Bound both matrices to about 32 MiB combined at the public maximum
    # frame size, without dropping any frequency or output symbol.
    rows_per_batch = max(1, min(len(frequencies), 1048576 // max(1, len(out))))
    for start in range(0, len(frequencies), rows_per_batch):
        batch = frequencies[start:start + rows_per_batch]
        inputs = np.array([out * np.exp(-1j * 2 * np.pi * df * tt) for df in batch])
        outputs = _dd_pll_batch(inputs, kp, ki)
        for df, row in zip(batch, outputs):
            ss = finalize(row)
            e = evm_pm1(ss)
            if e < best_e:
                best_e, best_df, best_ss = e, float(df), ss
    return best_e, best_df, best_ss, ph0


def demod_qpsk(
    z: np.ndarray,
    fs: float = FS_DEFAULT,
    rs: float = RS_DEFAULT,
    alpha: float = ALPHA_DEFAULT,
    span: int = 20,
    kp: float = 0.08,
    ki: float = 0.001,
    eq_taps: int = 0,
    drop_hold: bool = True,
    remove_dc: bool = True,
    input_edge_samples: int = 0,
) -> dict:
    z = np.asarray(z, dtype=np.complex128)
    hf = hold_factor(z)
    if drop_hold and hf >= 1.5:
        # keep first of each hold group (ZOH de-repeat)
        stride = int(round(hf))
        z_u = z[::stride]
        # IMPORTANT: unique rate drops; do not keep labeling fs unless stride==1
        fs_eff = fs / stride
        note = f"dehold stride={stride} fs_eff={fs_eff/1e6:.4f}M (raw hold~{hf:.2f})"
    else:
        z_u = z
        fs_eff = fs
        note = f"no dehold (hold~{hf:.2f})"

    z0 = z_u - np.mean(z_u) if remove_dc else z_u.copy()
    sps = int(round(fs_eff / rs))
    if abs(fs_eff / rs - sps) > 0.05:
        # resample to 4 sps
        target = rs * 4
        t_old = np.arange(len(z0)) / fs_eff
        t_new = np.arange(0, t_old[-1], 1 / target)
        z0 = np.interp(t_new, t_old, z0.real) + 1j * np.interp(t_new, t_old, z0.imag)
        fs_eff = target
        sps = 4
        note += f"; resampled to {fs_eff/1e6:.4f}M"

    h = rrc(sps, alpha, span)
    zf = np.convolve(z0, h, mode="full")[:len(z0)]
    gd = (len(h) - 1) // 2
    zf = zf[gd:]
    acq_head, trim_head, trim_tail = symbol_margins(gd, sps, input_edge_samples)
    foff = cfo4(zf, fs_eff)
    t = np.arange(len(zf)) / fs_eff
    zc = zf * np.exp(-1j * 2 * np.pi * foff * t)

    # coarse timing
    n_c = min(len(zc), int(4000 * sps + 1000))
    zc_c = zc[:n_c]
    available = n_c // sps - acq_head - trim_tail
    min_acq = min(500, max(128, available - 1))
    best = None
    coordinates, candidates = [], []
    for ph in range(sps):
        for off in np.linspace(-0.5, 0.5, 17):
            sampled = frac_delay(zc_c, off)[ph::sps]
            sym = sampled[acq_head : min(acq_head + 3000, len(sampled) - trim_tail)]
            if len(sym) >= min_acq:
                coordinates.append((ph, float(off)))
                candidates.append(sym)
    for (ph, off), (e, _, ph0) in zip(coordinates, _score_quick_rows(candidates, kp, ki)):
        if best is None or e < best['e']:
            best = dict(e=e, ph=ph, off=off, ph0=ph0)
    if best is None:
        raise ValueError('固定滤波边缘剔除后，QPSK 同步所需有效符号不足')
    offsets = np.linspace(best['off'] - 0.08, best['off'] + 0.08, 17)
    candidates = []
    for off in offsets:
        sampled = frac_delay(zc_c, off)[best['ph']::sps]
        candidates.append(sampled[acq_head : min(acq_head + 3000, len(sampled) - trim_tail)])
    for off, (e, _, ph0) in zip(offsets, _score_quick_rows(candidates, kp, ki)):
        if e < best['e']:
            best.update(e=e, off=float(off), ph0=ph0)

    zd = frac_delay(zc, best["off"])
    sym = zd[best["ph"] :: sps][trim_head:-trim_tail]
    if len(sym) < 128:
        raise ValueError('固定滤波边缘剔除后，有效 QPSK 符号不足 128')
    e, df, ss, ph0 = score_full(sym, rs, kp, ki)
    pre_eq = e
    if eq_taps and eq_taps > 1:
        ss = ls_eq(ss, ntaps=eq_taps, n_iter=1)
        e = evm_pm1(ss)

    return dict(
        evm=e,
        evm_pre_eq=pre_eq,
        mer=mer_pm1(ss),
        fs_eff=fs_eff,
        sps=sps,
        hold=hf,
        ph=best["ph"],
        off=best["off"],
        foff=foff,
        fine_df=df,
        ph0=ph0,
        nsym=len(ss),
        trim_head_symbols=trim_head,
        trim_tail_symbols=trim_tail,
        sym=ss,
        note=note,
        peak=float(np.max(np.abs(z_u))),
        dc_db=float(
            20 * np.log10((np.abs(np.mean(z_u)) + 1e-12) / (np.std(z_u) + 1e-12))
        ),
    )
