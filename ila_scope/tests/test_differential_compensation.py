import unittest

import numpy as np
from scipy.signal import upfirdn

from ila_scope.evm import measure, parse_settings


def settings(mode, dc='0', image='0', eq='0'):
    form = dict(frame_token='fixture', modulation=mode, rate_mode='symbol_rate',
                rate_hz='30720000', alpha='0.35', eq_taps=eq, remove_dc=dc,
                remove_image=image)
    return parse_settings({k: [v] for k, v in form.items()})


class TestDifferentialCompensation(unittest.TestCase):
    def test_image_option_is_strict_and_differential_only(self):
        for mode, image in [('D8PSK', '2'), ('QPSK', '1')]:
            with self.assertRaises(ValueError):
                settings(mode, image=image)

    def test_compensation_on_independent_impaired_signals(self):
        for mode, order, off in [('PI/4-DQPSK', 4, np.pi/4), ('D8PSK', 8, 0.)]:
            with self.subTest(mode=mode):
                rng = np.random.default_rng(808)
                symbols = np.exp(1j*np.cumsum(off + 2*np.pi/order*rng.integers(order, size=4096)))
                f = abs(np.fft.fftfreq(16384)*4)
                h = np.sqrt(.5*(1+np.cos(np.pi*np.clip((f-.325)/.35,0,1))))
                z = np.fft.ifft(np.fft.fft(upfirdn([1], symbols, up=4), n=16384)*h)
                z = z + .07*np.roll(z,4)
                z = z + (.07+.04j)*z.conj() + .025+.02j
                before = z.copy()
                dc = measure(z, 122880000, settings(mode, '1'))
                image = measure(z, 122880000, settings(mode, '1', '1'))
                both = measure(z, 122880000, settings(mode, '1', '1', '7'))
                np.testing.assert_array_equal(before,z)
                self.assertEqual(both['occupancy'], order)
                self.assertEqual(both['constellation_domain'], 'differential')
                self.assertEqual(both['scope'], 'HELD_OUT_SECOND_HALF_DECISION_DIRECTED_RMS')
                self.assertLess(image['evm_pct'], dc['evm_pct'])
                self.assertLess(both['evm_pct'], both['evm_pre_eq_pct']*.8)
