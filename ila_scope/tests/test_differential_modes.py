import unittest
import numpy as np
from scipy.signal import upfirdn
from ila_scope.evm import parse_settings, measure

class DifferentialModes(unittest.TestCase):
    def test_two_public_modes_with_dc_and_image(self):
        for mode, order, offset in [('PI/4-DQPSK', 4, np.pi/4), ('D8PSK', 8, 0)]:
            with self.subTest(mode=mode):
                form = dict(frame_token='x', modulation=mode, rate_mode='symbol_rate',
                            rate_hz='30720000', alpha='0.35', eq_taps='0', remove_dc='0')
                settings = parse_settings({k:[v] for k,v in form.items()})
                # Independent frequency-domain root raised cosine transmitter.
                rng = np.random.default_rng(17)
                symbols = np.exp(1j*np.cumsum(offset + 2*np.pi/order*rng.integers(order,size=4096)))
                f = abs(np.fft.fftfreq(16384)*4)
                h = np.sqrt(.5*(1+np.cos(np.pi*np.clip((f-.325)/.35,0,1))))
                z = np.fft.ifft(np.fft.fft(upfirdn([1],symbols,up=4),n=16384)*h)
                z = z + .015*z.conj() + .012+.008j
                original = z.copy()
                result = measure(z,122880000,settings)
                np.testing.assert_array_equal(z,original)
                self.assertFalse(result['settings']['remove_dc'])
                self.assertEqual(result['occupancy'],order)
                self.assertEqual(result['constellation_domain'],'differential')
                self.assertGreater(result['evm_pct'],1)
                self.assertLess(result['evm_pct'],12)
                if mode == 'PI/4-DQPSK':
                    self.assertIn('symbol_constellation',result)
                    view = result['symbol_constellation']
                    points = np.array(view['constellation_i']) + 1j*np.array(view['constellation_q'])
                    ref = np.array(view['reference_i']) + 1j*np.array(view['reference_q'])
                    self.assertEqual(len(ref),8)
                    nearest = np.argmin(abs(points[:, None]-ref),axis=1)
                    self.assertEqual(len(set(nearest)),8)
                    self.assertLess(np.sqrt(np.mean(abs(points-ref[nearest])**2)),.12)
                    self.assertEqual(result['reference_points'],4)
                else:
                    self.assertNotIn('symbol_constellation',result)
