"""Differential-domain EVM with optional held-out calibration."""
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from scipy.interpolate import CubicSpline
from scipy.signal import fftconvolve
from .demod_qpsk import rrc

GRIDS = {'PI/4-DQPSK': (4, np.pi/4), 'D8PSK': (8, 0.), 'PI/8-D8PSK': (8, np.pi/8)}


def reference_grid(mode):
    order, offset = GRIDS[mode]
    return np.exp(1j*(offset + 2*np.pi*np.arange(order)/order))


def decide_differential(z, mode):
    order, offset = GRIDS[mode]
    step = 2*np.pi/order
    return reference_grid(mode)[np.rint((np.angle(z)-offset)/step).astype(int) % order]


def _reference(symbols, order, offset):
    """Decision-directed absolute symbols, including the alternating grid rotation."""
    k = np.arange(len(symbols))
    derotated = symbols * np.exp(-1j*offset*k)
    phase = np.unwrap(np.angle(derotated**order))/order
    slope, initial = np.polyfit(k, phase, 1)
    rotation = np.exp(1j*((offset+slope)*k + initial))
    step = 2*np.pi/order
    return rotation * np.exp(1j*step*np.rint(np.angle(symbols/rotation)/step))


def _symbol_view(symbols, acquired, first, start, bias, states):
    """Align measured I/Q with one carrier line and one gain, for display only."""
    k = np.arange(len(acquired)) + start
    moment = np.exp(1j*states*(np.angle(acquired)-bias*k))
    # Average short blocks before unwrapping residual phase; this harmonic
    # removes both alternating grids without snapping the I/Q.
    blocks = len(k)//32
    if blocks >= 2:
        centers = k[:32*blocks].reshape(-1,32).mean(axis=1)
        angles = np.unwrap(np.angle(moment[:32*blocks].reshape(-1,32).mean(axis=1)))/states
        slope, phase = np.polyfit(centers, angles, 1)
    else:
        slope, phase = 0., np.angle(moment.mean())/states
    n = np.arange(len(symbols)) + first
    return symbols*np.exp(-1j*((bias+slope)*n+phase))/np.sqrt(np.mean(abs(symbols)**2))


def _ls(x, y):
    coef, _, rank, _ = np.linalg.lstsq(x, y, rcond=1e-8)
    if rank != x.shape[1] or not np.isfinite(coef).all():
        raise ValueError('差分补偿拟合不稳定；请核对调制及训练段信号')
    return coef


def demod_differential(z, mode, fs, rs, alpha, span, remove_dc, input_edge_samples,
                       remove_image=False, eq_taps=0):
    order, offset = GRIDS[mode]
    sps = round(fs/rs)
    if sps < 2 or abs(fs/rs-sps) > 1e-9:
        raise ValueError('差分解调需要整数工作采样率 Fs/Rs ≥ 2')
    h = rrc(sps,alpha,span)
    held_out = bool(remove_dc or remove_image or eq_taps)
    y = fftconvolve(z-np.mean(z[:len(z)//2]) if remove_dc else z,h,mode='same')
    guard = ((len(h)-1)//2 + input_edge_samples + 3 + sps-1)//sps
    indices = np.arange(guard,max(guard,len(y)//sps-guard))*sps
    if len(indices) < 129:
        raise ValueError('固定滤波边缘剔除后，差分符号数不足')
    spline = CubicSpline(np.arange(len(y)),y)
    # Pick timing by angular coherence, not by trimming poor symbols. The
    # grid moment removes the data transitions and estimates constant CFO
    # modulo one decision sector (no reference sequence to resolve aliases).
    train = len(indices)//2 if held_out else len(indices)
    cal = min(4097, train)
    best = None
    for delay in np.arange(64)*sps/64:
        a = spline(indices[:cal]+delay)
        d = a[1:]*a[:-1].conj()
        moment = np.mean(np.exp(1j*order*(np.angle(d)-offset)))
        if best is None or abs(moment)>best[0]:
            best = (abs(moment),delay,np.angle(moment)/order)
    coherence,delay,bias = best
    if coherence < .2:
        raise ValueError('差分相位簇不明显；请核对调制、符号率和输入信号')
    a = spline(indices+delay)
    image = None
    # Normalize before taking symbol powers; this is a single scalar for the
    # entire frame, not an adaptive gain or a per-symbol normalization.
    a = a / max(float(np.max(abs(a))), 1e-30)
    if remove_image:
        ref = _reference(a[:train], order, offset)
        direct, mirror = _ls(np.column_stack((ref, ref.conj())), a[:train])
        if abs(direct) <= 1e-12 or abs(mirror) >= .25*abs(direct):
            raise ValueError('镜像拟合超出可靠范围；请核对调制及输入信号')
        image = mirror/direct.conj()
        a = a - image*a.conj()
    edge = eq_taps//2
    first = train + edge if held_out else 0
    stop = len(a)-edge
    if stop-first < 65:
        raise ValueError('差分补偿留出段符号不足')
    if held_out:
        # Estimate angular bias from the compensated training segment only.
        acq = a[:cal]
        d = acq[1:]*acq[:-1].conj()
        bias = np.angle(np.mean(np.exp(1j*order*(np.angle(d)-offset))))/order

    def score(symbols):
        power = float(np.mean(abs(symbols)**2))
        if not np.isfinite(power) or power <= 0:
            raise ValueError('差分解调符号功率无效')
        diff = (symbols[1:]*symbols[:-1].conj())/power*np.exp(-1j*bias)
        mse = float(np.mean(abs(diff-decide_differential(diff,mode))**2))
        return diff, mse

    scored = a[first:stop]
    diff, pre = score(scored)
    mse = pre
    if eq_taps:
        # Every training FIR window ends before the scoring half starts.
        windows = sliding_window_view(a,eq_taps)
        ref = _reference(a[:train], order, offset)
        weights = _ls(windows[:train-2*edge], ref[edge:train-edge])
        scored = windows[first-edge:stop-edge] @ weights
        diff, mse = score(scored)
    result = dict(sym=diff,evm_pre_eq=100*np.sqrt(pre),mer=-10*np.log10(max(mse,1e-30)),
                foff=bias*rs/(2*np.pi),fine_df=0.,trim_head_symbols=guard+edge,
                trim_tail_symbols=guard+edge, training_symbols=train if held_out else 0,
                image_coefficient_abs=None if image is None else float(abs(image)),
                note=f'差分域；定时偏移 {delay:.3f} 样点；相邻对少一个符号')
    if offset:
        acquired = windows[:train-2*edge] @ weights if eq_taps else a[:train]
        result['symbol_view'] = _symbol_view(scored, acquired, first, edge, bias, 2*order)
    return result
