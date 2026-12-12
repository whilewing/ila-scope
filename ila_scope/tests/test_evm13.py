"""Scale and amplitude/phase residual contracts; offline, no capture calls."""
import json
import math
import subprocess
import unittest
from unittest.mock import patch
import numpy as np
from ila_scope import evm
from ila_scope.demod_linear import constellation, MODES
from ila_scope.demod_qam256 import REF
from ila_scope.scope_js import SCOPE_JS
from ila_scope.evm_ui import EVM_JS


class ConstellationScale(unittest.TestCase):
    def draw(self, script, reference, measured=None):
        measured = reference if measured is None else measured
        r = dict(reference_points=len(reference), reference_i=reference.real.tolist(),
                 reference_q=reference.imag.tolist(), constellation_i=measured.real.tolist(),
                 constellation_q=measured.imag.tolist(), error_pct_first=[0., 1.])
        code = script[script.index('function evmFormat'):script.index('// Validates the whole result')]
        harness = r"""
const input=JSON.parse(require('fs').readFileSync(0,'utf8'));
const texts=[],rects=[],points=[];
const context=new Proxy({}, {get(o,k){if(k==='fillText')return v=>texts.push(String(v));if(k==='rect')return (...a)=>rects.push(a);if(k==='fillRect')return (...a)=>{if(a[2]===2&&a[3]===2)points.push(a)};return ()=>{};},set(){return true;}});
const canvas={width:620,height:460,getContext:()=>context};
const el=()=>canvas;
""" + code + "\ndrawEvm(input);console.log(JSON.stringify({texts,rects,points}));"
        result = subprocess.run(['node', '-e', harness], input=json.dumps(r),
                                text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_all_reference_geometries_use_readable_equal_axes_both_entries(self):
        refs = {mode: constellation(mode) for mode in MODES}
        refs['QPSK'] = constellation('OQPSK')
        refs['256QAM'] = REF
        self.assertEqual(len(refs), 11)
        for entry, script in [('multi', SCOPE_JS), ('legacy', EVM_JS)]:
            for mode, ref in refs.items():
                with self.subTest(entry=entry, mode=mode):
                    result = self.draw(script, ref)
                    limit = max(abs(float(t)) for t in result['texts'][:10])
                    extent = max(np.max(abs(ref.real)), np.max(abs(ref.imag)))
                    self.assertGreater(limit, extent)
                    self.assertLessEqual(limit, extent * 1.65)
                    self.assertEqual(result['rects'][0][2], result['rects'][0][3])
                    self.assertEqual(len(result['points']), len(ref))

    def test_measured_outlier_is_inside_axes_not_silently_clipped(self):
        for script in (SCOPE_JS, EVM_JS):
            result = self.draw(script, constellation('BPSK'), np.array([-1., 1., 25.+3j]))
            limit = max(abs(float(t)) for t in result['texts'][:10])
            self.assertGreater(limit, 25.)
            x, y, w, h = result['rects'][0]
            self.assertTrue(all(x <= p[0]+1 <= x+w and y <= p[1]+1 <= y+h
                                for p in result['points']))


class SymbolResiduals(unittest.TestCase):
    def metrics(self, measured, reference, power):
        fn = getattr(evm, 'symbol_error_metrics', None)
        self.assertTrue(callable(fn), 'missing all-symbol amplitude/phase residual estimator')
        return fn(np.asarray(measured, complex), np.asarray(reference, complex), power)

    def test_known_amplitude_and_phase_errors(self):
        reference = np.array([-1-1j, -1+1j, 1-1j, 1+1j])
        for amp, phase in [(1.1, 0.), (1., 5.), (1.1, -5.)]:
            with self.subTest(amp=amp, phase=phase):
                r = self.metrics(reference * amp * np.exp(1j*np.deg2rad(phase)), reference, 2.)
                self.assertAlmostEqual(r['mag_error_rms_pct'], abs(amp-1)*100, places=10)
                self.assertAlmostEqual(r['phase_error_rms_deg'], abs(phase), places=10)
                self.assertEqual(r['phase_error_valid_symbols'], 4)

    def test_qam_magnitude_uses_average_reference_power_not_per_symbol_percent(self):
        ref = np.array([1+1j, 3+3j])
        r = self.metrics(ref * np.array([1.1, .9]), ref, 10.)
        self.assertAlmostEqual(r['mag_error_rms_pct'], 10.)
        self.assertAlmostEqual(r['phase_error_rms_deg'], 0.)

    def test_phase_wrap_and_undefined_zero_are_explicit(self):
        ref = np.exp(1j*np.deg2rad([179., -179.]))
        r = self.metrics(np.exp(1j*np.deg2rad([-179., 179.])), ref, 1.)
        self.assertAlmostEqual(r['phase_error_rms_deg'], 2.)
        r = self.metrics([0., 1.], [1., 1.], 1.)
        self.assertIsNone(r['phase_error_rms_deg'])
        self.assertEqual(r['phase_error_valid_symbols'], 1)
        self.assertAlmostEqual(r['mag_error_rms_pct'], 100/math.sqrt(2))

    def test_invalid_inputs_are_rejected_and_half_turn_is_defined(self):
        for symbols, reference, power in [([], [], 1.), ([1.], [1., 2.], 1.),
                ([float('nan')], [1.], 1.), ([1.], [float('inf')], 1.),
                ([1.], [1.], 0.), ([[1.]], [[1.]], 1.)]:
            with self.subTest(symbols=symbols), self.assertRaises(ValueError):
                evm.symbol_error_metrics(symbols, reference, power)
        r = self.metrics([-1.], [1.], 1.)
        self.assertAlmostEqual(r['phase_error_rms_deg'], 180.)

    def test_metrics_include_symbols_beyond_plot_budget(self):
        reference = np.ones(10000, complex)
        measured = reference.copy()
        measured[8192:] *= 1.1 * np.exp(1j*np.deg2rad(10.))
        r = self.metrics(measured, reference, 1.)
        self.assertAlmostEqual(r['mag_error_rms_pct'], 10*math.sqrt(1808/10000))
        self.assertAlmostEqual(r['phase_error_rms_deg'], 10*math.sqrt(1808/10000))
        self.assertEqual(r['phase_error_valid_symbols'], 10000)

    def test_public_measure_includes_all_symbol_metrics_without_changing_evm(self):
        ref = np.tile(np.array([-1-1j, -1+1j, 1-1j, 1+1j]), 200)
        symbols = ref * np.tile([1.1, .9, 1., 1.], 200) * np.exp(1j*np.deg2rad(3.))
        fake = dict(sym=symbols, trim_head_symbols=1, trim_tail_symbols=1,
                    evm_pre_eq=12., mer=20., foff=0., fine_df=0., note='controlled DSP boundary')
        settings = evm.parse_settings({k:[v] for k,v in dict(frame_token='x', modulation='QPSK',
                  rate_mode='symbol_rate',rate_hz='2000000',alpha='.35',eq_taps='0',remove_dc='0').items()})
        with patch('ila_scope.demod_qpsk.demod_qpsk', return_value=fake):
            r = evm.measure(np.tile(np.array([-1-1j, -1+1j, 1-1j, 1+1j]), 1024), 8e6, settings)
        self.assertIn('mag_error_rms_pct', r)
        self.assertAlmostEqual(r['mag_error_rms_pct'], math.sqrt(.005)*100)
        self.assertAlmostEqual(r['phase_error_rms_deg'], 3.)
        expected = np.sqrt(np.mean(abs(symbols-ref)**2)/2)*100
        self.assertAlmostEqual(r['evm_pct'], expected)
        self.assertEqual(r['phase_error_valid_symbols'], r['nsym'])
        self.assertEqual(r['error_measurement_stage'], 'POST_CARRIER_RECOVERY_AND_SELECTED_EQ')


if __name__ == '__main__':
    unittest.main()
