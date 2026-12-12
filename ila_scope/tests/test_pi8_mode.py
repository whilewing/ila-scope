import unittest

import numpy as np

from ila_scope.evm import measure, parse_settings
from ila_scope.evm_ui import EVM_HTML
from ila_scope.multi_ui import MULTI_HTML


class Pi8Mode(unittest.TestCase):
    def test_menu_and_independent_rrc_waveform(self):
        mode = 'PI/8-D8PSK'
        for html in (EVM_HTML, MULTI_HTML):
            self.assertIn(f'value="{mode}">π/8-D8PSK（实验）', html)
        rng = np.random.default_rng(145)
        steps = rng.choice([-7, -5, -3, -1, 1, 3, 5, 7], 4096)
        symbols = np.exp(1j * np.pi/8 * (np.cumsum(steps) % 16))
        u = np.zeros(4 * len(symbols), complex)
        u[::4] = symbols
        f = np.abs(np.fft.fftfreq(len(u), d=.25))
        spectrum = np.sqrt(.5 * (1 + np.cos(np.pi * np.clip((f-.325)/.35, 0, 1))))
        t = np.arange(len(u))/4
        z = np.fft.ifft(np.fft.fft(u)*spectrum)*np.exp(1j*(.41+.039*t))
        z = z + .016*z.conj() + (.009+.013j)
        copy = z.copy()
        for compensated in (False, True):
            b = str(int(compensated))
            form = dict(frame_token='synthetic', modulation=mode, rate_mode='symbol_rate',
                        rate_hz='30720000', alpha='0.35', eq_taps='7' if compensated else '0',
                        remove_dc=b, remove_image=b)
            result = measure(z, 122880000, parse_settings({k:[v] for k,v in form.items()}))
            self.assertEqual(result['constellation_domain'], 'differential')
            self.assertEqual(result['occupancy'], 8)
            np.testing.assert_allclose(result['cfo_hz'], .039*30720000/(2*np.pi), atol=20000)
            np.testing.assert_allclose(np.sort(np.angle(np.array(result['reference_i']) +
                1j*np.array(result['reference_q']))), np.pi/8*np.array([-7,-5,-3,-1,1,3,5,7]), atol=1e-12)
            view = result['symbol_constellation']
            points = np.array(view['constellation_i'])+1j*np.array(view['constellation_q'])
            grid = np.exp(2j * np.pi * np.arange(16)/16)
            np.testing.assert_allclose(np.array(view['reference_i'])+1j*np.array(view['reference_q']), grid, atol=1e-12)
            distances = abs(points[:, None] - grid)
            self.assertEqual(len(set(distances.argmin(axis=1))), 16)
            self.assertLess(np.sqrt(np.mean(distances.min(axis=1)**2)), .10)
            self.assertGreater(result['evm_pct'], .05)
            self.assertLess(result['evm_pct'], 12)
            self.assertTrue(any('未用实抓' in w for w in result['warnings']))
        np.testing.assert_array_equal(z, copy)
