"""Additional explicit constellations; offline, fixed guards, no frame history.

32/128QAM without suffix explicitly mean CROSS; -RECT is a separately selected
8x4/16x8 geometry. A low decision-directed EVM is not source-geometry proof.
OQPSK Rs is the per-branch symbol rate; Q is displaced by +/- half that period.
"""
from __future__ import annotations
import numpy as np
from .demod_qpsk import rrc, frac_delay
from .demod_common import symbol_margins

MODES = ('BPSK','OQPSK','8PSK','16QAM','32QAM','32QAM-RECT','64QAM','128QAM','128QAM-RECT')
SIZES = {'16QAM':(4,4),'32QAM':(6,6),'32QAM-RECT':(8,4),
         '64QAM':(8,8),'128QAM':(12,12),'128QAM-RECT':(16,8)}


def constellation(mode):
    if mode == 'BPSK': return np.array([-1.,1.],complex)
    if mode == 'OQPSK': return np.array([-1-1j,-1+1j,1-1j,1+1j])
    if mode == '8PSK': return np.exp(2j*np.pi*np.arange(8)/8)
    if mode not in SIZES: raise ValueError('Unsupported explicit constellation: '+str(mode))
    nx, ny = SIZES[mode]
    ref = np.array([i+1j*q for i in range(1-nx,nx,2) for q in range(1-ny,ny,2)])
    if mode in ('32QAM','128QAM'):
        inner = 3 if mode == '32QAM' else 7
        ref = ref[~((abs(ref.real)>inner)&(abs(ref.imag)>inner))]
    return ref


def hard_decide(x, mode):
    x = np.asarray(x)
    if mode == 'BPSK': return np.where(x.real>=0,1.,-1.).astype(complex)
    if mode == 'OQPSK': return np.where(x.real>=0,1.,-1.)+1j*np.where(x.imag>=0,1.,-1.)
    if mode == '8PSK':
        index = np.rint(np.angle(x)/(np.pi/4)).astype(np.int64) % 8
        return constellation(mode)[index]
    if mode not in SIZES: raise ValueError('Unsupported explicit constellation: '+str(mode))
    nx, ny = SIZES[mode]
    i = np.clip(np.rint((x.real+1)/2)*2-1,1-nx,nx-1)
    q = np.clip(np.rint((x.imag+1)/2)*2-1,1-ny,ny-1)
    if mode in ('32QAM','128QAM'):
        inner = 3 if mode == '32QAM' else 7
        bad = (abs(i)>inner)&(abs(q)>inner)
        # Project an illegal corner to the nearest of the two cross arms.
        pi, pq = np.copysign(inner,i), np.copysign(inner,q)
        to_i = (x.real-pi)**2 + (x.imag-q)**2
        to_q = (x.real-i)**2 + (x.imag-pq)**2
        i = np.where(bad&(to_i<=to_q),pi,i)
        q = np.where(bad&(to_i>to_q),pq,q)
    return i+1j*q


def _normalize(x,power):
    rms = np.sqrt(np.mean(abs(x)**2,axis=-1,keepdims=True))
    return x * (np.sqrt(power)/(rms+1e-30))


def _fit(x,mode,power,iterations=2):
    # A single gain per complete input row/frame, never per block/symbol.
    y = _normalize(x,power)
    for _ in range(iterations):
        d = hard_decide(y,mode)
        gain = np.sum(d.conj()*y,axis=-1,keepdims=True)/(np.sum(abs(d)**2,axis=-1,keepdims=True)+1e-30)
        y = y/(gain+1e-30)
    return y


def _evm(x,mode,power):
    return float(np.sqrt(np.mean(abs(x-hard_decide(x,mode))**2)/power)*100)


def _power_cfo(x,fs,order):
    n = min(65536,len(x))
    y = x[:n]/(np.sqrt(np.mean(abs(x[:n])**2))+1e-30)
    spectrum = abs(np.fft.fftshift(np.fft.fft(y**order*np.hanning(n))))
    index = int(np.argmax(spectrum));fraction = 0.
    if 0<index<n-1:
        a,b,c = np.log(spectrum[index-1:index+2]+1e-30)
        den = a-2*b+c
        if den: fraction = float(np.clip(.5*(a-c)/den,-.5,.5))
    freq = np.fft.fftshift(np.fft.fftfreq(n,1/fs))[index]
    return float((freq+fraction*fs/n)/order),fs/n/order


def _phase_score(a,b,phases,mode,power):
    rot = np.exp(-1j*phases[:,None])
    if b is None: rows = a[None,:]*rot
    else: rows = (a[None,:]*rot).real+1j*(b[None,:]*rot).imag
    rows = _fit(rows,mode,power)
    errors = np.mean(abs(rows-hard_decide(rows,mode))**2,axis=1)/power
    k = int(np.argmin(errors))
    return float(errors[k]),float(phases[k])


def _track(sym,mode,power,kp,ki):
    sn = _normalize(sym,power);out = np.empty_like(sn);phase = integ = 0.
    for i,s in enumerate(sn):
        y = s*np.exp(-1j*phase)
        d = hard_decide(y,mode)
        pe = float(np.angle(y*np.conj(d)))
        integ += ki*pe;phase += kp*pe+integ;out[i] = y
    return _fit(out,mode,power)


def demod_linear(z,mode,fs,rs,alpha=.35,span=20,eq_taps=7,remove_dc=True,input_edge_samples=0):
    ref = constellation(mode);power = float(np.mean(abs(ref)**2))
    z = np.asarray(z,dtype=np.complex128)
    sps = int(round(fs/rs))
    if z.ndim!=1 or not np.isfinite(z).all() or abs(fs/rs-sps)>1e-9 or sps<2:
        raise ValueError('Additional-mode DSP requires finite IQ on an integer >=2 SPS grid')
    z0 = z-np.mean(z) if remove_dc else z.copy()
    h = rrc(sps,alpha,span);gd = (len(h)-1)//2
    zf = np.convolve(z0,h,'full')[:len(z0)][gd:]
    acq,head,tail = symbol_margins(gd,sps,input_edge_samples)
    if mode=='OQPSK': acq+=1;head+=1;tail+=1
    if len(zf)//sps-head-tail<128:
        raise ValueError('固定滤波/半符号错位边缘剔除后，有效符号不足')
    order = 2 if mode=='BPSK' else 8 if mode=='8PSK' else 4
    f0,df_bin = _power_cfo(zf,fs,order)
    # Independent whole-frame acquisition; no cross-frame/local-only shortcut.
    frequencies = [0.,f0,f0-.5*df_bin,f0+.5*df_bin]
    if 'QAM' in mode:
        # The fourth-power line of high-order/cross QAM is not guaranteed to
        # dominate data terms. Retain a signed coarse CFO grid as well.
        frequencies += list(np.linspace(-2000.,2000.,41))
    period = np.pi if mode=='BPSK' or '-RECT' in mode else np.pi/4 if mode=='8PSK' else np.pi/2
    phases = np.linspace(0,period,25)
    n_c = min(len(zf),int((2000+acq+tail)*sps))
    raw = zf[:n_c];times = np.arange(n_c)/fs
    best = None
    for foff in frequencies:
        corrected = raw*np.exp(-2j*np.pi*foff*times)
        for ph in range(sps):
            for off in np.linspace(-.5,.5,13):
                a = frac_delay(corrected,float(off))[ph::sps][acq:-tail]
                for lead in ((1,-1) if mode=='OQPSK' else (0,)):
                    b = frac_delay(corrected,float(off)+lead*sps/2)[ph::sps][acq:-tail] if lead else None
                    error,p0 = _phase_score(a,b,phases,mode,power)
                    if best is None or error<best['error']:
                        best=dict(error=error,foff=float(foff),ph=ph,off=float(off),p0=p0,lead=lead)
    # Fine timing/phase over the same fixed acquisition region.
    corrected = raw*np.exp(-2j*np.pi*best['foff']*times)
    offsets = np.linspace(best['off']-.09,best['off']+.09,19)
    fine_phases = np.linspace(best['p0']-period/24,best['p0']+period/24,25)
    for off in offsets:
        a = frac_delay(corrected,float(off))[best['ph']::sps][acq:-tail]
        b = frac_delay(corrected,float(off)+best['lead']*sps/2)[best['ph']::sps][acq:-tail] if best['lead'] else None
        error,p0 = _phase_score(a,b,fine_phases,mode,power)
        if error<best['error']:best.update(error=error,off=float(off),p0=p0)
    corrected = zf*np.exp(-2j*np.pi*best['foff']*np.arange(len(zf))/fs)*np.exp(-1j*best['p0'])
    a = frac_delay(corrected,best['off'])[best['ph']::sps]
    if best['lead']:
        b = frac_delay(corrected,best['off']+best['lead']*sps/2)[best['ph']::sps]
        a = a.real+1j*b.imag
    sym = a[head:-tail]
    raw_sym = _fit(sym,mode,power)
    # Whole-frame phase-only linear correction plus causal DD alternatives.
    decisions = hard_decide(raw_sym,mode)
    residual = np.unwrap(np.angle(raw_sym*decisions.conj()))
    slope,intercept = np.polyfit(np.arange(len(sym)),residual,1)
    linear = _fit(raw_sym*np.exp(-1j*(slope*np.arange(len(sym))+intercept)),mode,power)
    candidates = [(_evm(raw_sym,mode,power),raw_sym,0.,'acquisition'),
                  (_evm(linear,mode,power),linear,float(slope*rs/(2*np.pi)),'linear phase')]
    for kp,ki in ((.08,.001),(.04,.0002)):
        tracked = _track(linear,mode,power,kp,ki)
        candidates.append((_evm(tracked,mode,power),tracked,float(slope*rs/(2*np.pi)),f'causal PLL {kp}/{ki}'))
    pre,ss,fine_df,method = min(candidates,key=lambda t:t[0])
    if eq_taps:
        half = eq_taps//2
        for _ in range(2 if 'QAM' in mode else 1):
            xp = np.pad(ss,(half,half),mode='edge')
            A = np.column_stack([xp[k:k+len(ss)] for k in range(eq_taps-1,-1,-1)])
            w,*_ = np.linalg.lstsq(A,hard_decide(ss,mode),rcond=None)
            ss = _fit(A@w,mode,power)
    error = np.mean(abs(ss-hard_decide(ss,mode))**2)
    geometry = ('cross' if mode in ('32QAM','128QAM') else 'rectangular' if '-RECT' in mode else mode)
    note = f'explicit {geometry}; no dehold; phase-only {method}'
    if mode=='OQPSK':note+=f'; Rs=per-branch symbol rate; Q offset={best["lead"]}*T/2; realignment before decisions'
    return dict(evm=_evm(ss,mode,power),evm_pre_eq=pre,mer=float(10*np.log10(power/(error+1e-30))),
                foff=best['foff'],fine_df=fine_df,nsym=len(ss),sym=ss,trim_head_symbols=head,
                trim_tail_symbols=tail,ph=best['ph'],off=best['off'],ph0=best['p0'],
                note=note,geometry=geometry)
