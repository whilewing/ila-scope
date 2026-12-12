"""New offline modes, independent transmitter, and full-grid QPSK equivalence."""
import unittest
from unittest.mock import patch
import numpy as np
from ila_scope import demod_qpsk as q

class QpskBatchContract(unittest.TestCase):
    def test_vector_pll_preserves_every_sample_and_gain(self):
        self.assertTrue(hasattr(q,'_dd_pll_batch'),'Missing equivalent batched PLL')
        rng=np.random.default_rng(601)
        x=(rng.choice([-1.,1.],(7,513))+1j*rng.choice([-1.,1.],(7,513)))*np.exp(.31j)
        x+=.04*(rng.normal(size=x.shape)+1j*rng.normal(size=x.shape))
        expected=np.array([q.dd_pll(row) for row in x])
        np.testing.assert_array_equal(q._dd_pll_batch(x),expected)
    def test_pll_axes_signed_zero_and_clipping_match_scalar(self):
        pairs=[(0.,0.),(-0.,-0.),(1.,0.),(-1.,0.),(0.,1.),(0.,-1.),(32767.,-32768.)]
        rows=np.array([[complex(a,b) for a,b in pairs]]*5)
        for kp,ki in ((.08,.001),(0.,0.),(.2,.002)):
            expected=np.array([q.dd_pll(row,kp,ki) for row in rows])
            np.testing.assert_array_equal(q._dd_pll_batch(rows,kp,ki),expected)

    def test_score_rows_exact_equivalence_without_scalar_dispatch(self):
        self.assertTrue(hasattr(q,'_score_quick_rows'),'Missing complete timing batch')
        rng=np.random.default_rng(714)
        x=[rng.normal(size=n)+1j*rng.normal(size=n) for n in [129,513,513,129,514]]
        expected=[q.score_quick(row,.08,.001) for row in x]
        with patch.object(q,'dd_pll',side_effect=AssertionError('Scalar candidate path')):
            actual=q._score_quick_rows(x,.08,.001)
        for e,a in zip(expected,actual):
            self.assertEqual(e[0],a[0]);self.assertEqual(e[2],a[2]);np.testing.assert_array_equal(e[1],a[1])


def tx(mode,nsym=2048,sps=4,cfo=0.,phase=.27,am=0.):
    # Independent coordinate construction; do not use receiver reference/decisions.
    rng=np.random.default_rng(733)
    if mode=='BPSK':ref=np.array([-1.,1.],complex)
    elif mode in ('QPSK','OQPSK'):ref=np.array([-1-1j,-1+1j,1-1j,1+1j])
    elif mode=='8PSK':ref=np.exp(2j*np.pi*np.arange(8)/8)
    else:
        sizes={'16QAM':(4,4),'32QAM':(6,6),'32QAM-RECT':(8,4),'64QAM':(8,8),'128QAM':(12,12),'128QAM-RECT':(16,8)}
        nx,ny=sizes[mode];ref=np.array([i+1j*j for i in range(1-nx,nx,2) for j in range(1-ny,ny,2)])
        if mode in ('32QAM','128QAM'):
            inner=3 if mode=='32QAM' else 7
            ref=ref[~((abs(ref.real)>inner)&(abs(ref.imag)>inner))]
    symbols=rng.choice(ref,nsym)
    up=np.zeros(nsym*sps,complex);up[::sps]=symbols
    if mode=='OQPSK':up=up.real+1j*np.roll(up.imag,sps//2)
    f=abs(np.fft.fftfreq(len(up),d=1/sps));alpha=.35
    h=(f<=(1-alpha)/2).astype(float);mask=(f>(1-alpha)/2)&(f<(1+alpha)/2)
    h[mask]=np.sqrt(.5*(1+np.cos(np.pi*(f[mask]-(1-alpha)/2)/alpha)))
    signal=np.fft.ifft(np.fft.fft(up)*h)
    t=np.arange(len(signal));signal*=np.exp(1j*(phase+2*np.pi*cfo*t/(2e6*sps)))
    if am:signal*=1+am*np.sin(2*np.pi*t/(sps*113))
    return signal*1500,symbols,ref

class NewModes(unittest.TestCase):
    def test_independent_reference_and_nearest_decisions(self):
        from ila_scope.demod_linear import constellation,hard_decide
        rng=np.random.default_rng(712)
        for mode in ['BPSK','OQPSK','8PSK','16QAM','32QAM','32QAM-RECT','64QAM','128QAM','128QAM-RECT']:
            _,_,expected=tx(mode)
            ref=constellation(mode)
            np.testing.assert_allclose(np.sort_complex(ref),np.sort_complex(expected),rtol=0,atol=1e-15)
            z=30*(rng.normal(size=337)+1j*rng.normal(size=337))
            d=hard_decide(z,mode);best=abs(z[:,None]-ref[None,:])**2
            np.testing.assert_allclose(abs(z-d)**2,best.min(axis=1),rtol=1e-12,atol=1e-12)
    def test_clean_and_offset_full_frame_not_fake_supported(self):
        from ila_scope.demod_linear import demod_linear,hard_decide
        for mode in ['BPSK','OQPSK','8PSK','16QAM','32QAM','32QAM-RECT','64QAM','128QAM','128QAM-RECT']:
            for cfo in (0.,-750.):
                with self.subTest(mode=mode,cfo=cfo):
                    z,symbols,ref=tx(mode,cfo=cfo)
                    # Random finite packets have a nonzero data mean. Keep
                    # it here: there is no injected receiver DC to subtract.
                    r=demod_linear(z,mode,fs=8e6,rs=2e6,alpha=.35,eq_taps=0,remove_dc=False)
                    self.assertLess(r['evm'],3.,r)
                    self.assertGreater(r['nsym'],1900)
                    self.assertEqual(r['nsym'],len(r['sym']))
                    self.assertEqual(len(np.unique(hard_decide(r['sym'],mode))),len(ref))
                    # Verify the transmitted random sequence, not just an EVM value.
                    d=hard_decide(r['sym'],mode)
                    rotations=[1,-1] if mode=='BPSK' or '-RECT' in mode else np.exp(2j*np.pi*np.arange(8 if mode=='8PSK' else 4)/(8 if mode=='8PSK' else 4))
                    best=0.
                    for delay in range(45,57):
                        truth=symbols[delay:delay+len(d)]
                        if len(truth)!=len(d):continue
                        for rot in rotations:
                            best=max(best,float(np.mean(abs(d*rot-truth)<1e-8)))
                    if mode=='OQPSK':
                        # Blind pi/2 carrier ambiguity may exchange the leading
                        # branch. Permit a declared one-symbol branch pairing,
                        # but still require the actual independent TX bits.
                        for delay in range(45,57):
                            for qshift in (-1,0,1):
                                ni=symbols[delay:delay+len(d)].real
                                nq=symbols[delay+qshift:delay+qshift+len(d)].imag
                                if len(ni)!=len(d) or len(nq)!=len(d):continue
                                truth=ni+1j*nq
                                for rot in rotations:
                                    best=max(best,float(np.mean(abs(d*rot-truth)<1e-8)))
                    self.assertGreater(best,.999,'Reference sequence mismatch')
    def test_phase_only_recovery_must_not_erase_amplitude_impairment(self):
        from ila_scope.demod_linear import demod_linear
        for mode in ('BPSK','8PSK','16QAM','64QAM','OQPSK'):
            z,_,_=tx(mode,am=.06)
            r=demod_linear(z,mode,fs=8e6,rs=2e6,alpha=.35,eq_taps=0)
            self.assertGreater(r['evm'],3.,mode)
            self.assertLess(r['evm'],8.,mode)

class PublicModes(unittest.TestCase):
    def test_explicit_modes_parse_and_render_in_both_existing_interfaces(self):
        from ila_scope.evm import parse_settings
        from ila_scope.evm_ui import EVM_HTML
        from ila_scope.multi_ui import MULTI_HTML
        from ila_scope.tests.test_evm import form
        for mode in ['QPSK','256QAM','BPSK','OQPSK','8PSK','16QAM','32QAM','32QAM-RECT','64QAM','128QAM','128QAM-RECT']:
            s=parse_settings({k:[v] for k,v in form('t',modulation=mode).items()})
            self.assertEqual(s.modulation,mode)
            self.assertIn('value="'+mode+'"',EVM_HTML)
            self.assertIn(mode,MULTI_HTML)
    def test_public_two_sps_oqpsk_realigns_actual_branch_data(self):
        from ila_scope.evm import parse_settings,measure
        from ila_scope.tests.test_evm import form
        z,_,_=tx('OQPSK',sps=2,cfo=750.,phase=1.13)
        f=form('t',modulation='OQPSK');f['remove_dc']='0'
        r=measure(z,4e6,parse_settings({k:[v] for k,v in f.items()}))
        self.assertLess(r['evm_pct'],3.)
        self.assertGreater(r['nsym'],1900)
        self.assertIn('realignment before decisions',r['timing_note'])
        self.assertTrue(any('每路' in x for x in r['warnings']))

    def test_new_public_mode_uses_real_dsp_and_correct_power(self):
        from ila_scope.evm import parse_settings,measure
        from ila_scope.tests.test_evm import form
        z,_,_=tx('BPSK')
        f=form('t',modulation='BPSK');f['remove_dc']='0'
        r=measure(z,8e6,parse_settings({k:[v] for k,v in f.items()}))
        self.assertLess(r['evm_pct'],2.)
        self.assertEqual(r['reference_points'],2)
        self.assertEqual(r['input_samples'],8192)
        self.assertEqual(r['normalization'],'ideal_constellation_average_power')

class HardKernel(unittest.TestCase):
    def test_qam_ufunc_is_exact_without_round_dispatch(self):
        from ila_scope import demod_qam256 as m
        rng=np.random.default_rng(801)
        for shape in ((513,),(13,1600),(1,)):
            x=30*(rng.normal(size=shape)+1j*rng.normal(size=shape))
            expected=np.clip(np.round((x.real+1)/2)*2-1,-15,15)+1j*np.clip(np.round((x.imag+1)/2)*2-1,-15,15)
            with patch.object(m.np,'round',side_effect=AssertionError('General round dispatch')):
                np.testing.assert_array_equal(m.hard_256(x),expected)

if __name__=='__main__':unittest.main()
