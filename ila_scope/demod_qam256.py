"""Offline reference DSP adapted from the verified independent demod delivery.
No file loading, guessing columns, hardware controls, or CLI side effects.
"""
from __future__ import annotations
import numpy as np
from .demod_common import symbol_margins

FS_DEFAULT = 61.44e6
RS_DEFAULT = 15.36e6
ALPHA_DEFAULT = 0.35
LEVELS = np.arange(-15, 16, 2, dtype=np.float64)
REF = np.array([i + 1j*q for i in LEVELS for q in LEVELS])
REF_PWR = float(np.mean(np.abs(REF)**2))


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


def hard_256(x: np.ndarray) -> np.ndarray:
    # nearest odd integer in [-15, 15]
    x = np.asarray(x)
    re = np.minimum(15.0, np.maximum(-15.0, np.rint((x.real + 1.0) / 2.0) * 2.0 - 1.0))
    im = np.minimum(15.0, np.maximum(-15.0, np.rint((x.imag + 1.0) / 2.0) * 2.0 - 1.0))
    return re + 1j * im


def evm_pct(x: np.ndarray, ref: np.ndarray | None = None) -> float:
    if ref is None:
        ref = hard_256(x)
    return float(np.sqrt(np.mean(np.abs(x - ref) ** 2) / REF_PWR) * 100.0)


def mer_db(x: np.ndarray) -> float:
    d = hard_256(x)
    return float(10 * np.log10(np.mean(np.abs(d) ** 2) / (np.mean(np.abs(x - d) ** 2) + 1e-30)))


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


def _percentile999(values: np.ndarray):
    """NumPy's linear 99.9th percentile on the last axis, without dispatch.

    Only two order statistics are needed. Keep NumPy's q conversion and
    two-sided interpolation arithmetic; nonfinite inputs use its public path.
    """
    if not np.isfinite(values).all():
        return np.percentile(values, 99.9, axis=-1)
    index = (values.shape[-1] - 1) * (99.9 / 100.0)
    lower = int(index)
    upper = min(lower + 1, values.shape[-1] - 1)
    fraction = index - lower
    partitioned = np.partition(values, (lower, upper), axis=-1)
    a, b = partitioned[..., lower], partitioned[..., upper]
    diff = b - a
    return a + diff * fraction if fraction < 0.5 else b - diff * (1.0 - fraction)


def scale_to_grid(sym: np.ndarray) -> np.ndarray:
    """Scale symbols onto 256QAM odd-integer grid (outer ≈ ±15).

    Prefer RMS→√REF_PWR (matches equiprobable 16×16), with a high-percentile
    outer-peak fallback when the burst is short or heavily clipped.
    """
    rms = float(np.sqrt(np.mean(np.abs(sym) ** 2)) + 1e-12)
    sc_rms = np.sqrt(REF_PWR) / rms
    pk = max(_percentile999(np.abs(sym.real)), _percentile999(np.abs(sym.imag)))
    sc_pk = 15.0 / (pk + 1e-12)
    # blend: if outer peak scale is within 25% of RMS scale, use RMS; else peak
    if 0.75 * sc_pk < sc_rms < 1.25 * sc_pk:
        sc = sc_rms
    else:
        sc = sc_pk
    return sym * sc


def finalize(sym: np.ndarray) -> np.ndarray:
    sym = scale_to_grid(sym)
    d = hard_256(sym)
    g = np.vdot(d, sym) / (np.vdot(d, d) + 1e-30)
    return sym / (g + 1e-30)


def _phase_search(sym: np.ndarray, phases: np.ndarray) -> tuple[float, float]:
    """Score the complete original phase grid in a bounded row batch.

    Keep the same normalization/decision metric, including rotated peak scale.
    Re-score near-minima with scalar arithmetic to preserve strict tie ordering.
    """
    rows = sym[None, :] * np.exp(-1j * phases[:, None])
    rms = np.sqrt(np.mean(np.abs(rows) ** 2, axis=1)) + 1e-12
    sc_rms = np.sqrt(REF_PWR) / rms
    peak = np.maximum(_percentile999(np.abs(rows.real)),
                      _percentile999(np.abs(rows.imag)))
    sc_pk = 15.0 / (peak + 1e-12)
    scale = np.where((0.75 * sc_pk < sc_rms) & (sc_rms < 1.25 * sc_pk), sc_rms, sc_pk)
    rows = rows * scale[:, None]
    decisions = hard_256(rows)
    # Per-row vdot retains the original reduction semantics (no BLAS matrix op).
    gain = np.array([np.vdot(d, s) / (np.vdot(d, d) + 1e-30)
                     for d, s in zip(decisions, rows)])
    rows = rows / (gain[:, None] + 1e-30)
    scores = np.sqrt(np.mean(np.abs(rows - hard_256(rows)) ** 2, axis=1) / REF_PWR) * 100.0
    close = np.flatnonzero(scores <= np.min(scores) + 1e-10)
    best_e, best_phase = float('inf'), 0.0
    for idx in close:
        phase = float(phases[idx])
        score = evm_pct(finalize(sym * np.exp(-1j * phase)))
        if score < best_e:
            best_e, best_phase = score, phase
    return best_e, best_phase


def dd_pll_phases(sym: np.ndarray, kp: float = 0.2, ki: float = 0.002) -> np.ndarray:
    """Return per-sample phase trajectory of a causal DD PLL (to subtract)."""
    ph = 0.0
    integ = 0.0
    sc = np.sqrt(REF_PWR) / (np.sqrt(np.mean(np.abs(sym) ** 2)) + 1e-12)
    phs = np.zeros(len(sym), dtype=np.float64)
    for i, s in enumerate(sym):
        s2 = s * np.exp(-1j * ph)
        scaled = s2 * sc
        # Python round has the same ties-to-even rule as NumPy's float64 round.
        # Avoid allocating/dispatching a one-element ndarray for every symbol.
        re = min(15.0, max(-15.0, round((scaled.real + 1.0) / 2.0) * 2.0 - 1.0))
        im = min(15.0, max(-15.0, round((scaled.imag + 1.0) / 2.0) * 2.0 - 1.0))
        d = complex(re, im)
        pe = float(np.angle(s2 * np.conj(d)))
        integ += ki * pe
        ph += kp * pe + integ
        phs[i] = ph
    return phs


def fb_dd_pll(sym: np.ndarray, kp: float = 0.2, ki: float = 0.002) -> np.ndarray:
    """
    Forward–backward DD PLL (non-causal / offline).

    Causal loops lag true phase; averaging forward and reverse trajectories
    removes lag and kills residual mid-rate rotation feel on captured packs.
    """
    sn = scale_to_grid(sym)
    pf = dd_pll_phases(sn, kp=kp, ki=ki)
    pr = dd_pll_phases(sn[::-1], kp=kp, ki=ki)[::-1]
    # average the two applied phasors e^{-j p}
    c = np.exp(-1j * pf) + np.exp(-1j * pr)
    return finalize(sn * (c / (np.abs(c) + 1e-30)))


def track_phase_win(sym: np.ndarray, win: int = 48, kp: float = 0.15) -> np.ndarray:
    """Sliding-window DD phase tracker — acquisition / mid-rate PN follow."""
    out = np.empty(len(sym), dtype=np.complex128)
    ph = 0.0
    sc = np.sqrt(REF_PWR) / (np.sqrt(np.mean(np.abs(sym) ** 2)) + 1e-12)
    for i, s in enumerate(sym):
        s2 = s * np.exp(-1j * ph)
        out[i] = s2
        i0 = max(0, i - win + 1)
        blk = out[i0 : i + 1]
        d = hard_256(blk * sc)
        pe = float(np.angle(np.mean(blk * np.conj(d))))
        ph += kp * pe
    return finalize(out)


def block_phase_track(sym: np.ndarray, blk: int = 32) -> np.ndarray:
    """Phase-only block recovery; amplitude is normalized once per frame."""
    sn = scale_to_grid(sym)
    out = np.empty_like(sn)
    phases = np.linspace(0.0, np.pi / 2, 37)
    for i in range(0, len(sn), blk):
        sl = sn[i : i + blk]
        best_e, best = 1e9, sl
        for p0 in phases:
            s2 = sl * np.exp(-1j * p0)
            residual = np.angle(np.vdot(hard_256(s2), s2))
            s2 = s2 * np.exp(-1j * residual)
            e = evm_pct(s2)
            if e < best_e:
                best_e, best = e, s2
        out[i : i + len(sl)] = best
    return finalize(out)


def ls_eq(sym: np.ndarray, ntaps: int = 7, n_iter: int = 1) -> np.ndarray:
    x = sym.astype(np.complex128)
    n = len(x)
    half = ntaps // 2
    for _ in range(n_iter):
        d = hard_256(x)
        xp = np.pad(x, (half, half), mode="edge")
        A = np.column_stack([xp[k : k + n] for k in range(ntaps - 1, -1, -1)])
        w, *_ = np.linalg.lstsq(A, d, rcond=None)
        x = finalize(A @ w)
    return x


def hold_factor(z: np.ndarray) -> float:
    if len(z) < 8:
        return 1.0
    runs, c = [], 1
    for a, b in zip(z[:-1], z[1:]):
        if a == b:
            c += 1
        else:
            runs.append(c)
            c = 1
    runs.append(c)
    return float(np.median(runs))


def carrier_recover(
    sym: np.ndarray,
    rs: float,
    win: int = 48,
    kp_win: float = 0.15,
    kp_pll: float = 0.2,
    ki_pll: float = 0.002,
    ma_win: int = 16,
) -> tuple:
    """
    Strong offline carrier recovery (instrument-like, not longer EQ):
      residual FO search → forward–backward DD PLL
    Optional win/ma args kept for API compat; FB-PLL is the workhorse.
    Returns (symbols, fine_df_hz, note).
    """
    sn = scale_to_grid(sym)
    head_n = min(3000, len(sn))
    head = sn[:head_n]
    best_e, best_df = 1e9, 0.0
    # coarse FO on head (4th-power + global phase)
    for df in np.linspace(-500.0, 500.0, 51):
        tt = np.arange(head_n) / rs
        y = head * np.exp(-1j * 2 * np.pi * df * tt)
        ph0 = float(np.angle(np.mean(y**4)) / 4.0)
        e = evm_pct(finalize(y * np.exp(-1j * ph0)))
        if e < best_e:
            best_e, best_df = e, float(df)
    # refine FO with short causal window tracker (cheap metric)
    for df in np.linspace(best_df - 40.0, best_df + 40.0, 17):
        tt = np.arange(head_n) / rs
        y = track_phase_win(
            head * np.exp(-1j * 2 * np.pi * df * tt), win=win, kp=kp_win
        )
        e = evm_pct(y)
        if e < best_e:
            best_e, best_df = e, float(df)

    tt = np.arange(len(sn)) / rs
    y = sn * np.exp(-1j * 2 * np.pi * best_df * tt)
    # pick best among a few FB-PLL bandwidths (offline, still cheap vs EQ search)
    cands = []
    for kp, ki in ((kp_pll, ki_pll), (0.15, 0.001), (0.25, 0.003), (0.12, 0.001)):
        yy = fb_dd_pll(y, kp=kp, ki=ki)
        cands.append((evm_pct(yy), yy, kp, ki))
    cands.sort(key=lambda t: t[0])
    _, yb, kp_u, ki_u = cands[0]
    note = f"CR:df={best_df:.1f}Hz FB-PLL kp={kp_u}/{ki_u}"
    return yb, best_df, note


def demod_256qam(
    z: np.ndarray,
    fs: float = FS_DEFAULT,
    rs: float = RS_DEFAULT,
    alpha: float = ALPHA_DEFAULT,
    span: int = 20,
    kp: float = 0.2,
    ki: float = 0.002,
    eq_taps: int = 7,
    drop_hold: bool = True,
    remove_dc: bool = True,
    phase_win: int = 48,
    input_edge_samples: int = 0,
) -> dict:
    z = np.asarray(z, dtype=np.complex128)
    hf = hold_factor(z)
    if drop_hold and hf >= 1.5:
        stride = int(round(hf))
        z_u = z[::stride]
        fs_eff = fs / stride
        note = f"dehold stride={stride} fs_eff={fs_eff/1e6:.4f}M"
    else:
        z_u = z
        fs_eff = fs
        note = f"no dehold (hold~{hf:.2f})"

    dc = np.mean(z_u)
    z0 = z_u - dc if remove_dc else z_u.copy()
    sps = int(round(fs_eff / rs))
    if abs(fs_eff / rs - sps) > 0.05:
        target = rs * 4
        t_old = np.arange(len(z0)) / fs_eff
        t_new = np.arange(0, t_old[-1], 1 / target)
        z0 = np.interp(t_new, t_old, z0.real) + 1j * np.interp(t_new, t_old, z0.imag)
        fs_eff = target
        sps = 4
        note += f"; resampled {fs_eff/1e6:.4f}M"

    h = rrc(sps, alpha, span)
    zf = np.convolve(z0, h, mode="full")[:len(z0)]
    gd = (len(h) - 1) // 2
    zf = zf[gd:]
    acq_head, trim_head, trim_tail = symbol_margins(gd, sps, input_edge_samples)

    # FO + timing acquisition (global phase metric; carrier loop refines later).
    # Include NEGATIVE FO candidates — old 0..+900 Hz grid failed clean/negative-FO packs.
    f0 = cfo4(zf, fs_eff)
    f_cands = list(np.linspace(-2000.0, 2000.0, 41))
    f_cands += [f0, -f0, abs(f0), -abs(f0), 0.0]
    n_c = min(len(zf), int(3500 * sps + 1000))
    zc_raw = zf[:n_c]
    # Adaptive acquisition length: short IQ segments (chip continuous windows)
    # must still acquire. Old hard floor of 400 symbols skipped all candidates
    # when N_iq ≲ 2k after RRC group delay.
    n_sym_avail = max(0, n_c // max(sps, 1) - acq_head - trim_tail)
    min_acq_sym = 400 if n_sym_avail >= 400 else max(64, n_sym_avail)
    acq_take = min(1600, max(min_acq_sym, n_sym_avail))
    best = None
    acquisition_phases = np.linspace(0, np.pi / 2, 13)
    for foff in f_cands:
        t = np.arange(n_c) / fs_eff
        zc_c = zc_raw * np.exp(-1j * 2 * np.pi * float(foff) * t)
        for ph in range(sps):
            for off in np.linspace(-0.5, 0.5, 11):
                zd = frac_delay(zc_c, off)
                sym = zd[ph::sps][acq_head : acq_head + acq_take]
                if len(sym) < min_acq_sym:
                    continue
                sn = scale_to_grid(sym)
                be, bp0 = _phase_search(sn, acquisition_phases)
                if best is None or be < best["e"]:
                    best = dict(e=be, ph=ph, off=float(off), foff=float(foff), p0=bp0)
    if best is None:
        raise RuntimeError(
            f"acquisition failed: n_iq={len(z)} n_zf={len(zf)} "
            f"n_sym_avail={n_sym_avail} min_acq_sym={min_acq_sym}"
        )
    for foff in np.linspace(best["foff"] - 120, best["foff"] + 120, 9):
        t = np.arange(n_c) / fs_eff
        zc_c = zc_raw * np.exp(-1j * 2 * np.pi * float(foff) * t)
        for off in np.linspace(best["off"] - 0.1, best["off"] + 0.1, 9):
            zd = frac_delay(zc_c, off)
            sym = zd[best["ph"] :: sps][acq_head : acq_head + acq_take]
            if len(sym) < min_acq_sym:
                continue
            sn = scale_to_grid(sym)
            be, bp0 = _phase_search(sn, acquisition_phases)
            if be < best["e"]:
                best.update(e=be, off=float(off), foff=float(foff), p0=bp0)

    t = np.arange(len(zf)) / fs_eff
    zc = zf * np.exp(-1j * 2 * np.pi * best["foff"] * t)
    zd = frac_delay(zc, best["off"])
    # Apply acquisition phase; keep raw symbols before optional CR.
    # Fixed filter-support guards, never selected by EVM or signal quality.
    sym_all = scale_to_grid(zd[best["ph"] :: sps] * np.exp(-1j * best.get("p0", 0.0)))
    sym_raw = sym_all[trim_head : len(sym_all) - trim_tail]
    if len(sym_raw) < 128:
        raise RuntimeError(f"too few symbols after timing: {len(sym_raw)}")

    # Carrier recovery can HELP residual-FO RF packs, but FB-PLL/4th-power can
    # DESTROY already-clean digital packs (COE: ~0.6% -> ~6.3%). Pick best.
    cands = []
    e0 = evm_pct(finalize(sym_raw))
    cands.append((e0, finalize(sym_raw), 0.0, "CR:skip(acq-only)"))

    try:
        yb = block_phase_track(sym_raw, blk=64)
        cands.append((evm_pct(yb), yb, 0.0, "CR:blockph64"))
    except Exception:
        pass

    ss_cr, df_cr, cr_note = carrier_recover(
        sym_raw,
        rs=rs,
        win=phase_win,
        kp_win=0.15,
        kp_pll=kp,
        ki_pll=ki,
        ma_win=16,
    )
    cands.append((evm_pct(ss_cr), ss_cr, float(df_cr), cr_note))

    cands.sort(key=lambda t: t[0])
    pre_eq, ss, df, cr_note = cands[0][0], cands[0][1], cands[0][2], cands[0][3]
    win_used, kp_used = phase_win, kp
    e = pre_eq
    if eq_taps and eq_taps > 1:
        n_iter = 3 if eq_taps >= 11 else 2
        ss = ls_eq(ss, ntaps=eq_taps, n_iter=n_iter)
        e = evm_pct(ss)

    d = hard_256(ss)
    err = ss - d
    ser = float(np.mean(np.abs(err) > 1.0))

    return dict(
        evm=e,
        evm_pre_eq=pre_eq,
        mer=mer_db(ss),
        ser=ser,
        fs_eff=fs_eff,
        sps=sps,
        hold=hf,
        ph=best["ph"],
        off=best["off"],
        foff=best["foff"],
        fine_df=df,
        ph0=float(best.get("p0", 0.0)),
        nsym=len(ss),
        trim_head_symbols=trim_head,
        trim_tail_symbols=trim_tail,
        sym=ss,
        note=note + "; " + cr_note,
        peak=float(np.max(np.abs(z_u))),
        dc=complex(dc),
        dc_db=float(20 * np.log10((abs(dc) + 1e-12) / (np.std(z_u) + 1e-12))),
        clip=float(np.mean((np.abs(z_u.real) > 15000) | (np.abs(z_u.imag) > 15000))),
        remove_dc=remove_dc,
        eq_taps=eq_taps,
        alpha=alpha,
        phase_win=win_used,
        kp_used=kp_used,
    )
