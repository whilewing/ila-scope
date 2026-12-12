"""V0.4: strict RRC settings and frame-bound offline EVM jobs.

Input I/Q has already been decoded/decimated by the scope. Never de-hold again.
Decision-directed RMS EVM is not a BER/SER measurement or a hardware verdict.
"""
from __future__ import annotations
from dataclasses import asdict, dataclass
import math
import re
import threading
import time
from collections import OrderedDict
from uuid import uuid4

import numpy as np

_DECIMAL = re.compile(r'[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?')
FIELDS = ('frame_token', 'modulation', 'rate_mode', 'rate_hz', 'alpha', 'eq_taps', 'remove_dc', 'remove_image')
MAX_SAMPLES = 1048576


def one(form, name):
    values = form.get(name)
    if not isinstance(values, list) or len(values) != 1 or not values[0].strip():
        raise ValueError(name + ' 必须且只能填写一次')
    return values[0].strip()


def number(form, name):
    text = one(form, name)
    if not _DECIMAL.fullmatch(text):
        raise ValueError(name + ' 必须是有限十进制数')
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(name + ' 必须是有限十进制数')
    return value


@dataclass(frozen=True)
class Settings:
    modulation: str
    rate_mode: str
    rate_hz: float
    rs_hz: float
    bandwidth_hz: float
    alpha: float
    eq_taps: int
    remove_dc: bool
    remove_image: bool = False

    def payload(self):
        return asdict(self)


def parse_settings(form):
    if set(form) - set(FIELDS):
        raise ValueError('EVM 未知参数: ' + ', '.join(sorted(set(form) - set(FIELDS))))
    modulation = one(form, 'modulation')
    from .demod_linear import MODES
    from .demod_differential import GRIDS
    if modulation not in ('QPSK', '256QAM') + MODES + tuple(GRIDS):
        raise ValueError('不支持的调制/星座形式；请使用菜单中的明确模式')
    mode = one(form, 'rate_mode')
    if mode not in ('bandwidth', 'symbol_rate'):
        raise ValueError('rate_mode 必须是 bandwidth / symbol_rate')
    rate, alpha = number(form, 'rate_hz'), number(form, 'alpha')
    if rate <= 0:
        raise ValueError('rate_hz 必须大于 0')
    if not 0 <= alpha <= 1:
        raise ValueError('alpha 范围为 0 到 1')
    eq = one(form, 'eq_taps')
    if not eq.isascii() or not eq.isdigit() or int(eq) not in (0, 3, 5, 7, 9, 11, 13, 15, 17, 19, 21, 23, 25, 27, 29, 31):
        raise ValueError('eq_taps 必须为 0（关闭）或 3–31 的奇数')
    image = one(form, 'remove_image') if 'remove_image' in form else '0'
    if image not in ('0', '1') or (image == '1' and modulation not in GRIDS):
        raise ValueError('remove_image 必须为 0 / 1；仅差分调制支持镜像抑制')
    dc = one(form, 'remove_dc')
    if dc not in ('0', '1'):
        raise ValueError('remove_dc 必须为 0 / 1')
    rs = rate / (1 + alpha) if mode == 'bandwidth' else rate
    bw = rs * (1 + alpha)
    if not math.isfinite(bw) or not math.isfinite(rs) or rs <= 0:
        raise ValueError('rate_hz 换算超出范围')
    return Settings(modulation, mode, rate, rs, bw, alpha, int(eq), dc == '1', image == '1')


def validate_frame(iq, fs, settings):
    z = np.asarray(iq, dtype=np.complex128)
    if z.ndim != 1 or not 16 <= len(z) <= MAX_SAMPLES or not np.isfinite(z).all():
        raise ValueError('I/Q 必须是有限一维数组，长度为 16–1048576')
    if not math.isfinite(fs) or fs <= 0:
        raise ValueError('当前帧有效 Fs 无效')
    if settings.bandwidth_hz >= fs:
        raise ValueError('双边占用带宽必须小于当前帧有效 Fs；请核对采样率、抽取和信号参数')
    sps = fs / settings.rs_hz
    if not 2 <= sps <= 64:
        raise ValueError('V0.4 输入 Fs/Rs 支持 2–64；请调整实际采样配置或符号率')
    if len(z) / sps < 700:
        raise ValueError('数据不足：至少需要约 700 个符号的采样数据，请增加采集深度')
    if len(z) / sps > 262144:
        raise ValueError('单帧符号数最多 262144，请减少采集深度以限制内存和计算量')
    if float(np.std(z)) <= 1e-20:
        raise ValueError('I/Q 无交流信号，不能解调')
    return z


def resample_four_sps(z, fs, rs):
    """Windowed-sinc bandlimited resampling, no extra SciPy dependency.

    Exact requested 4*Rs time grid; zero extension at boundaries. Matching-filter
    transients are excluded later, never selected by EVM or best-window score.
    """
    target = 4.0 * rs
    if abs(fs / target - 1) <= 1e-12:
        return z, fs
    cutoff = min(1., target / fs)
    radius = int(math.ceil(24 / cutoff))
    offsets = np.arange(-radius + 1, radius + 1)
    n = int(math.floor((len(z) - 1) * target / fs)) + 1
    output = np.empty(n, dtype=np.complex128)
    beta = 8.6
    denom = np.i0(beta)
    for start in range(0, n, 1024):
        t = np.arange(start, min(n, start + 1024)) * fs / target
        idx = np.floor(t).astype(np.int64)[:, None] + offsets
        d = t[:, None] - idx
        window = np.i0(beta * np.sqrt(np.maximum(0., 1 - (d / radius) ** 2))) / denom
        weights = cutoff * np.sinc(cutoff * d) * window
        weights *= np.abs(d) <= radius
        good = (idx >= 0) & (idx < len(z))
        weights *= good
        weights /= np.sum(weights, axis=1)[:, None]
        output[start:start + len(t)] = np.sum(z[np.clip(idx, 0, len(z) - 1)] * weights, axis=1)
    return output, target


def symbol_error_metrics(symbols, decisions, ref_power):
    """All-symbol post-recovery residuals, not I/Q imbalance estimates.

    Magnitude RMS uses the same ideal average reference power as EVM, not a
    per-symbol percentage. Phase is the wrapped measured-minus-decided angle.
    Any zero-magnitude symbol makes the all-symbol phase RMS undefined; report
    null plus a valid count, never silently omit those symbols from its RMS.
    """
    symbols = np.asarray(symbols, dtype=np.complex128)
    decisions = np.asarray(decisions, dtype=np.complex128)
    if (symbols.ndim != 1 or symbols.shape != decisions.shape or not len(symbols)
            or not np.isfinite(symbols).all() or not np.isfinite(decisions).all()
            or not math.isfinite(ref_power) or ref_power <= 0):
        raise ValueError('幅相误差输入或参考功率无效')
    magnitude = (np.abs(symbols) - np.abs(decisions)) / math.sqrt(ref_power)
    mag_rms = float(np.sqrt(np.mean(magnitude ** 2)) * 100)
    valid = (symbols != 0) & (decisions != 0)
    phase_rms = None
    if valid.all():
        # Separate angles avoid overflow of symbols * decisions.conj().
        difference = np.angle(symbols) - np.angle(decisions)
        wrapped = np.arctan2(np.sin(difference), np.cos(difference))
        phase_rms = float(np.sqrt(np.mean(wrapped ** 2)) * 180 / np.pi)
    if not math.isfinite(mag_rms) or (phase_rms is not None and not math.isfinite(phase_rms)):
        raise ValueError('幅相误差非有限值，不能发布结果')
    return {'mag_error_rms_pct': mag_rms, 'phase_error_rms_deg': phase_rms,
            'phase_error_valid_symbols': int(np.count_nonzero(valid)),
            'error_measurement_stage': 'POST_CARRIER_RECOVERY_AND_SELECTED_EQ'}


def measure(iq, fs, settings):
    z = validate_frame(iq, fs, settings)
    work, work_fs = resample_four_sps(z, fs, settings.rs_hz)
    resample_guard = 0 if work is z else int(math.ceil(math.ceil(24 / min(1., work_fs / fs)) * work_fs / fs))
    # Near-zero rolloff has a long sinc tail; span=20 alone adds avoidable ISI.
    span = 256 if settings.alpha <= 1/128 else max(20, 2 * math.ceil(1 / settings.alpha))
    from .demod_differential import GRIDS, reference_grid, decide_differential, demod_differential
    differential = settings.modulation in GRIDS
    if settings.remove_image and not differential:
        raise ValueError('仅差分调制支持镜像抑制')
    if differential:
        reference, ref_power = reference_grid(settings.modulation), 1.
        decide = lambda x: decide_differential(x, settings.modulation)
        result = demod_differential(work, settings.modulation, work_fs, settings.rs_hz,
                                    settings.alpha, span, settings.remove_dc, resample_guard,
                                    settings.remove_image, settings.eq_taps)
    elif settings.modulation == 'QPSK':
        from .demod_qpsk import demod_qpsk, hard_pm1
        result = demod_qpsk(work, fs=work_fs, rs=settings.rs_hz, alpha=settings.alpha,
                            span=span, eq_taps=settings.eq_taps, drop_hold=False, remove_dc=settings.remove_dc,
                            input_edge_samples=resample_guard)
        decide, ref_power = hard_pm1, 2.
        reference = np.array([-1-1j, -1+1j, 1-1j, 1+1j])
    elif settings.modulation == '256QAM':
        from .demod_qam256 import demod_256qam, hard_256, REF
        result = demod_256qam(work, fs=work_fs, rs=settings.rs_hz, alpha=settings.alpha,
                             span=span, eq_taps=settings.eq_taps, drop_hold=False, remove_dc=settings.remove_dc,
                             input_edge_samples=resample_guard)
        decide, ref_power, reference = hard_256, 170., REF
    else:
        from .demod_linear import demod_linear, hard_decide, constellation
        reference = constellation(settings.modulation)
        ref_power = float(np.mean(np.abs(reference)**2))
        decide = lambda x: hard_decide(x, settings.modulation)
        result = demod_linear(work, settings.modulation, fs=work_fs, rs=settings.rs_hz,
                              alpha=settings.alpha, span=span, eq_taps=settings.eq_taps,
                              remove_dc=settings.remove_dc, input_edge_samples=resample_guard)
    symbols = np.asarray(result['sym'])
    if not len(symbols) or not np.isfinite(symbols).all():
        raise ValueError('未得到有效解调符号，不能报告 EVM')
    error_pct = np.abs(symbols - decide(symbols)) / np.sqrt(ref_power) * 100
    n = len(symbols)
    indexes = np.linspace(0, n - 1, min(8192, n), dtype=int)
    shown = symbols[indexes]
    warnings = [
        '判决导向离线 EVM，不是已知发送序列的 BER/SER，也不是通信标准或芯片签核。',
        '整帧解调；仅剔除固定滤波/同步边缘，不筛选最佳窗、不按 EVM 丢坏段。',
        '幅相误差为同步/载波恢复及所选均衡后的判决导向残差，不是 I/Q 增益/正交失配。',
        'RMS 幅度误差按理想星座平均功率归一化；RMS 相位误差为主值角误差（°）。两项 RMS 的平方和不等同于总 EVM 的平方。',
    ]
    if settings.modulation in ('32QAM','128QAM','32QAM-RECT','128QAM-RECT'):
        warnings.append('当前参考几何为'+result['geometry']+'；须与发送端核对。低判决 EVM 不是发送端星座形式的独立证明。')
    if settings.modulation == 'OQPSK':
        warnings.append('OQPSK 的 Rs 按每路 I/Q 符号率定义，Q 相对 I 错开半个符号；不是串行比特率。已先做半符号对齐，再计算 EVM。')
    if not settings.remove_dc:
        warnings.append('保留原始 DC；较大的 DC 可能影响同步/载波恢复。')
    occupancy = len(np.unique(decide(symbols)))
    if occupancy < len(reference):
        warnings.append(f'星座占用 {occupancy}/{len(reference)}，当前数据未覆盖全部理想点。')
    evm = float(np.sqrt(np.mean(error_pct ** 2)))
    if evm > (15 if settings.modulation in ('BPSK','QPSK','OQPSK','8PSK') else 10):
        warnings.append('EVM 较大，同步或调制参数可能不匹配；不据此判定产品通过。')
    payload = {
        'settings': settings.payload(), 'input_fs_hz': fs, 'demod_fs_hz': work_fs,
        'input_samples': len(z), 'nsym': n, 'evm_pct': evm, 'rrc_span_symbols': span,
        'resample_guard_samples': resample_guard,
        'trim_head_symbols': result['trim_head_symbols'], 'trim_tail_symbols': result['trim_tail_symbols'],
        'evm_pre_eq_pct': float(result['evm_pre_eq']), 'mer_db': float(result['mer']),
        'cfo_hz': float(result['foff'] + result['fine_df']), 'occupancy': occupancy,
        'reference_points': len(reference), 'constellation_plot_count': len(shown),
        'constellation_i': shown.real.tolist(), 'constellation_q': shown.imag.tolist(),
        'reference_i': reference.real.tolist(), 'reference_q': reference.imag.tolist(),
        'error_pct_first': error_pct[:4096].tolist(),
        'timing_note': str(result['note']), 'warnings': warnings,
        'normalization': 'ideal_constellation_average_power',
        'scope': 'CURRENT_FRAME_DECISION_DIRECTED_RMS',
    }
    if not all(math.isfinite(payload[k]) for k in ('evm_pct', 'evm_pre_eq_pct', 'mer_db', 'cfo_hz')):
        raise ValueError('解调指标非有限值，不能发布结果')
    residuals = symbol_error_metrics(symbols, decide(symbols), ref_power)
    if residuals['phase_error_rms_deg'] is None:
        warnings.append('存在零幅度符号，相位未定义；整帧 RMS 相位误差不可报告，未筛掉这些符号重算。')
    if differential:
        payload['constellation_domain'] = 'differential'
        payload['image_coefficient_abs'] = result['image_coefficient_abs']
        payload['training_symbols'] = result['training_symbols']
        if result['training_symbols']:
            payload['scope'] = 'HELD_OUT_SECOND_HALF_DECISION_DIRECTED_RMS'
            warnings[1] = '开启差分补偿：参数由前半帧估计；只在后半帧评分，剔除固定滤波/均衡边缘，不筛选最佳窗。'
        warnings.append('EVM、幅相误差、MER 和占用按相邻符号差分计算；频偏估计按判决扇区折叠。')
        if settings.modulation == 'PI/8-D8PSK':
            warnings.append('π/8-D8PSK 实验模式：未用实抓波形验证。请按发送端配置选制式，低 EVM 不能区分 π/8-D8PSK 与普通 D8PSK（相位步进可被频偏吸收）。')
        if 'symbol_view' in result:
            view = result['symbol_view']
            display = view[np.linspace(0, len(view)-1, min(8192,len(view)), dtype=int)]
            grid = np.exp(1j*np.arange(2*len(reference))*np.pi/len(reference))
            payload['symbol_constellation'] = dict(
                constellation_i=display.real.tolist(), constellation_q=display.imag.tolist(),
                reference_i=grid.real.tolist(), reference_q=grid.imag.tolist())
    payload.update(residuals)
    return payload


class Jobs:
    """One owned offline worker; never holds AppState/profile locks during DSP."""
    def __init__(self):
        self.lock = threading.RLock()
        self.jobs = OrderedDict()
        self.active = None
        self.worker = measure

    def start(self, iq, fs, settings, metadata):
        z = validate_frame(iq, fs, settings).copy()
        with self.lock:
            if self.active:
                raise RuntimeError('已有 EVM 分析正在运行，请等待完成后再测量')
            token = uuid4().hex
            job = {'ok': True, 'job_id': token, 'state': 'RUNNING',
                   'metadata': dict(metadata), 'settings': settings.payload(),
                   'started_at': time.time(), 'input_fs_hz': fs}
            self.jobs[token] = job
            self.active = token
            while len(self.jobs) > 8:
                self.jobs.popitem(last=False)
            try:
                threading.Thread(target=self._run, args=(token, z, fs, settings),
                                 name='ila-evm-' + token[:8], daemon=True).start()
            except BaseException as exc:
                job.update(state='ERROR', error=f'{type(exc).__name__}: {exc}', finished_at=time.time())
                self.active = None
                raise
            return dict(job)

    def _run(self, token, z, fs, settings):
        began = time.perf_counter()
        try:
            result = self.worker(z, fs, settings)
            terminal = dict(state='DONE', result=result)
        except BaseException as exc:
            terminal = dict(state='ERROR', error=f'{type(exc).__name__}: {exc}')
        # Measured around the worker only: queueing, HTTP and polling are not part of it.
        terminal['compute_ms'] = (time.perf_counter() - began) * 1000.0
        with self.lock:
            self.jobs[token].update(terminal, finished_at=time.time())
            self.active = None

    def status(self, token):
        with self.lock:
            if token not in self.jobs:
                raise ValueError('EVM 任务已过期或不存在，请重新分析当前帧')
            return dict(self.jobs[token])
