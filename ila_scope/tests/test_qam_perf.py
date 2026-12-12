"""Full candidate-grid equivalence and bounded percentile work, no hardware."""
import unittest
from unittest.mock import patch
import numpy as np
from ila_scope import demod_qam256 as q

class PhaseBatch(unittest.TestCase):
    def test_pll_scalar_decisions_match_without_one_element_arrays(self):
        rng=np.random.default_rng(99)
        sym=(rng.choice(q.LEVELS,512)+1j*rng.choice(q.LEVELS,512))*np.exp(.17j)
        sc=np.sqrt(q.REF_PWR)/(np.sqrt(np.mean(np.abs(sym)**2))+1e-12)
        ph=integ=0.;expected=[]
        for s in sym:
            s2=s*np.exp(-1j*ph);d=q.hard_256(np.array([s2*sc]))[0]
            pe=float(np.angle(s2*np.conj(d)));integ+=.002*pe;ph+=.2*pe+integ;expected.append(ph)
        with patch.object(q,'hard_256',side_effect=AssertionError('One-element array decision')):
            actual=q.dd_pll_phases(sym)
        np.testing.assert_array_equal(actual,expected)

    def test_percentile999_exact_and_no_general_percentile_dispatch(self):
        self.assertTrue(hasattr(q, '_percentile999'), 'Missing fixed-percentile fast path')
        rng=np.random.default_rng(44)
        for shape in [(n,) for n in range(1,129)]+[(513,), (13,1600), (2,3000)]:
            values=np.abs(rng.normal(size=shape))
            expected=np.percentile(values,99.9,axis=-1)
            with patch.object(q.np,'percentile',side_effect=AssertionError('General percentile dispatch')):
                actual=q._percentile999(values)
            np.testing.assert_array_equal(actual,expected)

    def test_all_phase_candidates_preserved_with_scalar_equivalence(self):
        self.assertTrue(hasattr(q, '_phase_search'), 'Missing batched equivalent of existing phase search')
        rng=np.random.default_rng(1105)
        phases=np.linspace(0,np.pi/2,13)
        for n,scale in [(64,.01),(513,1.),(1600,300.)]:
            symbols=(rng.choice(q.LEVELS,n)+1j*rng.choice(q.LEVELS,n))*np.exp(.24j)
            symbols=(symbols+.07*(rng.normal(size=n)+1j*rng.normal(size=n)))*scale
            expected=np.array([q.evm_pct(q.finalize(symbols*np.exp(-1j*p))) for p in phases])
            original=q.np.percentile
            with patch.object(q.np,'percentile',wraps=original) as observed:
                score,phase=q._phase_search(symbols,phases)
            self.assertLessEqual(observed.call_count,6,'Percentile still repeated once per phase')
            winner=int(np.argmin(expected))
            self.assertEqual(phase,float(phases[winner]))
            self.assertAlmostEqual(score,float(expected[winner]),places=11)

if __name__=='__main__':unittest.main()
