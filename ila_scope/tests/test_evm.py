"""V0.4 EVM tests: real HTTP/AppState; offline only."""
import unittest
import csv
import time
import threading
import numpy as np
from ila_scope.evm import parse_settings as _parse_settings, validate_frame, measure
from ila_scope.tests.test_usability_api import fixture_server, request


def parse_settings(data):
    return _parse_settings({k: [v] if isinstance(v, str) else v for k,v in data.items()})


def waveform(modulation='QPSK', alpha=0.35, nsym=2048, sps=4):
    """Independent frequency-domain RRC transmitter, deterministic synthetic IQ."""
    rng = np.random.default_rng(314159)
    levels = [-1, 1] if modulation == 'QPSK' else np.arange(-15, 16, 2)
    symbols = rng.choice(levels, nsym) + 1j * rng.choice(levels, nsym)
    up = np.zeros(nsym * sps, complex)
    up[::sps] = symbols
    f = np.abs(np.fft.fftfreq(len(up), d=1/sps))
    h = (f <= (1-alpha)/2).astype(float)
    if alpha:
        mask = (f > (1-alpha)/2) & (f < (1+alpha)/2)
        h[mask] = np.sqrt(0.5*(1 + np.cos(np.pi*(f[mask]-(1-alpha)/2)/alpha)))
    return np.fft.ifft(np.fft.fft(up) * h) * 1500


def put_waveform(state, z, fs=8e6):
    state.profile['ila_sample_rate_hz'] = fs
    state.profile['decimation'] = 1
    with open(state.csv_path, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['Sample in Buffer', 'fixture_i[15:0]', 'fixture_q[15:0]'])
        w.writerow(['UNSIGNED', 'HEX', 'HEX'])
        for k, v in enumerate(z):
            w.writerow([k, f'{int(round(v.real)) & 65535:04x}', f'{int(round(v.imag)) & 65535:04x}'])


def form(token, modulation='QPSK', alpha='0.35', rate='2000000'):
    return {'frame_token': token, 'modulation': modulation, 'rate_mode': 'symbol_rate',
            'rate_hz': rate, 'alpha': alpha, 'eq_taps': '7', 'remove_dc': '1'}


def wait_job(base, token):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        code, job = request(base, '/api/evm/status?job_id=' + token)
        assert code == 200, job
        if job['state'] != 'RUNNING':
            return job
        time.sleep(0.05)
    raise AssertionError('offline EVM job did not complete')


class EvmAPI(unittest.TestCase):
    def test_existing_profile_route_is_exercised(self):
        with fixture_server() as (state, base, root):
            code, data = request(base, '/api/profile')
            self.assertEqual(code, 200)
            self.assertIn('profile_path', data)

    def test_invalid_bandwidth_refused_before_frame_lookup(self):
        with fixture_server() as (state, base, root):
            code, data = request(base, '/api/evm/start', {
                'frame_token': 'not-a-frame', 'modulation': 'QPSK',
                'rate_mode': 'bandwidth', 'rate_hz': '0', 'alpha': '0.35',
                'eq_taps': '7', 'remove_dc': '1'})
            self.assertEqual(code, 400, data)
            self.assertIn('rate_hz', data['error'])
            self.assertEqual(state.supervisor.status()['state'], 'IDLE')

    def test_qpsk_current_frame_finishes_without_hardware_or_double_decimation(self):
        with fixture_server() as (state, base, root):
            put_waveform(state, waveform())
            code, frame = request(base, '/api/status')
            self.assertEqual(code, 200, frame)
            code, job = request(base, '/api/evm/start', form(frame['frame_token']))
            self.assertEqual(code, 202, job)
            done = wait_job(base, job['job_id'])
            self.assertEqual(done['state'], 'DONE', done)
            r = done['result']
            self.assertLess(r['evm_pct'], 2)
            self.assertEqual(r['input_fs_hz'], frame['fs_hz'])
            self.assertEqual(r['input_samples'], frame['sample_count'])
            self.assertEqual(done['metadata']['frame_token'], frame['frame_token'])
            self.assertEqual(r['reference_points'], 4)
            self.assertNotIn('ser', r)
            self.assertNotIn('ber', r)
            self.assertEqual(state.supervisor.status()['state'], 'IDLE')


class EvmLifecycle(unittest.TestCase):
    def test_missing_frame_and_get_start_are_rejected(self):
        with fixture_server() as (state, base, root):
            code, data = request(base, '/api/evm/start', form('absent'))
            self.assertEqual(code, 400, data)
            code, data = request(base, '/api/evm/start')
            self.assertEqual(code, 405, data)
            self.assertIsNone(state.evm.active)

    def test_single_worker_does_not_block_status_and_old_profile_result_rejected(self):
        with fixture_server() as (state, base, root):
            entered, release = threading.Event(), threading.Event()
            def held(iq, fs, settings):
                entered.set()
                if not release.wait(10):
                    raise RuntimeError('test gate timed out')
                return {'fixture_lifecycle_only': True}
            state.evm.worker = held
            put_waveform(state, waveform())
            _, frame = request(base, '/api/status')
            try:
                code, job = request(base, '/api/evm/start', form(frame['frame_token']))
                self.assertEqual(code, 202, job)
                self.assertTrue(entered.wait(5))
                code, duplicate = request(base, '/api/evm/start', form(frame['frame_token']))
                self.assertEqual(code, 409, duplicate)
                t = time.monotonic()
                code, data = request(base, '/api/capture/status')
                self.assertEqual(code, 200)
                self.assertLess(time.monotonic()-t, 1)
                with state.profile_lock:
                    state.adopt_profile(state.profile, state.profile_path)
                code, old = request(base, '/api/evm/status?job_id=' + job['job_id'])
                self.assertEqual(code, 400, old)
                self.assertIn('旧配置', old['error'])
            finally:
                release.set()
                deadline = time.monotonic()+5
                while state.evm.active and time.monotonic()<deadline:
                    time.sleep(0.01)
                self.assertIsNone(state.evm.active)


class EvmSettings(unittest.TestCase):
    def test_bandwidth_symbol_rate_and_alpha_endpoints(self):
        for alpha in (0., .22, .35, 1.):
            f = form('x', alpha=str(alpha))
            a = parse_settings(f)
            f.update(rate_mode='bandwidth', rate_hz=str(2e6*(1+alpha)))
            b = parse_settings(f)
            self.assertAlmostEqual(a.rs_hz, b.rs_hz)
            self.assertAlmostEqual(a.bandwidth_hz, b.bandwidth_hz)
            self.assertEqual(a.alpha, alpha)

    def test_reject_nonfinite_duplicate_unknown_and_incompatible_inputs(self):
        bad = [('rate_hz', 'NaN'), ('rate_hz', '-1'), ('alpha', '1.01'),
               ('alpha', '-0.1'), ('eq_taps', '8'), ('remove_dc', 'yes'),
               ('modulation', '512QAM'), ('fs_hz', '8000000')]
        for key, val in bad:
            f = {k:[v] for k,v in form('x').items()}
            f[key] = [val]
            with self.subTest(key=key, val=val), self.assertRaises(ValueError):
                parse_settings(f)
        f = {k:[v] for k,v in form('x').items()}
        f['alpha'] *= 2
        with self.assertRaises(ValueError):
            parse_settings(f)
        s = parse_settings(form('x'))
        for z, fs in [(np.ones(8192),8e6),(waveform(),2e6),(waveform()[:64],8e6),
                      (np.full(8192,complex(float('nan'),0)),8e6)]:
            with self.assertRaises(ValueError):
                validate_frame(z, fs, s)

    def test_bound_symbol_count_before_expensive_work(self):
        z = np.arange(1048576,dtype=float)%5 + 1j
        with self.assertRaisesRegex(ValueError, '符号数'):
            validate_frame(z, 4e6, parse_settings(form('x')))

    def test_known_grids_and_rrc_alpha_zero(self):
        from ila_scope.demod_qam256 import REF, hard_256, rrc
        from ila_scope.demod_qpsk import rrc as qrrc
        self.assertEqual(len(REF), 256)
        np.testing.assert_array_equal(hard_256(REF), REF)
        for fn in (rrc, qrrc):
            h = fn(4, 0)
            self.assertTrue(np.isfinite(h).all())
            self.assertAlmostEqual(float(np.sum(h*h)), 1)


class EvmNumerics(unittest.TestCase):
    def test_configurable_rates_and_rolloff_on_independent_synthetic_transmitter(self):
        cases = [('QPSK',0.,4,1.25e6),('QPSK',1.,4,3e6),
                 ('256QAM',.22,4,2e6),('256QAM',.5,4,1e6),
                 ('256QAM',.35,16,2e6)]
        for mod,alpha,sps,rs in cases:
            with self.subTest(mod=mod,alpha=alpha,sps=sps,rs=rs):
                z = waveform(mod,alpha,sps=sps)
                fs = sps*rs
                if sps==16:
                    z = z[::5]
                    fs /= 5
                f = form('x',mod,str(alpha),str(rs))
                f['remove_dc'] = '0'
                r = measure(z,fs,parse_settings(f))
                self.assertLess(r['evm_pct'],2.,r['evm_pct'])
                self.assertEqual(r['reference_points'],4 if mod=='QPSK' else 256)
                self.assertEqual(r['demod_fs_hz'],4*rs)
                self.assertEqual(r['input_samples'],len(z))


class EvmReviewRegressions(unittest.TestCase):
    def test_block_carrier_recovery_preserves_relative_amplitude(self):
        from ila_scope.demod_qam256 import REF, block_phase_track
        symbols = np.tile(REF, 4) * np.repeat([.94, 1.06, .94, 1.06], len(REF))
        for block in (64, 256):
            with self.subTest(block=block):
                recovered = block_phase_track(symbols, blk=block)
                ratio = np.abs(recovered) / np.abs(symbols)
                self.assertLess(float(np.ptp(ratio)), 1e-10,
                                'phase recovery must not flatten block amplitude errors')

    def test_long_rrc_excludes_missing_history_before_acquisition_and_measurement(self):
        from unittest.mock import patch
        from ila_scope import demod_qpsk as dsp
        z = waveform(alpha=0.)
        h = dsp.rrc(4, 0., 256)
        gd = (len(h)-1)//2
        filtered = np.convolve(z, h, 'full')[:len(z)][gd:]
        head, tail = int(np.ceil((gd+1)/4)), 50
        acquired = []
        def quick(symbols, *args):
            acquired.append(symbols.copy())
            return 0., symbols, 0.
        with patch.object(dsp, 'cfo4', return_value=0.), \
                patch.object(dsp, 'frac_delay', side_effect=lambda x, d: x), \
                patch.object(dsp, 'score_quick', side_effect=quick), \
                patch.object(dsp, '_score_quick_rows',
                             side_effect=lambda rows,*a: [quick(row,*a) for row in rows]), \
                patch.object(dsp, 'score_full', side_effect=lambda sym,*a: (0.,0.,sym,0.)):
            r = dsp.demod_qpsk(z, fs=8e6, rs=2e6, alpha=0., span=256,
                               eq_taps=0, drop_hold=False, remove_dc=False)
        self.assertAlmostEqual(acquired[0][0], filtered[head*4])
        np.testing.assert_array_equal(r['sym'], filtered[::4][head:-tail])

    def test_terminal_job_snapshot_always_includes_finished_time(self):
        from ila_scope.evm import Jobs
        jobs = Jobs();jobs.jobs['test'] = {'state': 'RUNNING'};jobs.active = 'test'
        snapshots = [];lock = threading.RLock()
        class ObservedLock:
            def __enter__(self):
                lock.acquire()
            def __exit__(self, *args):
                lock.release()
                snapshots.append(dict(jobs.jobs['test']))
        jobs.lock = ObservedLock();jobs.worker = lambda *a: {'fixture': True}
        jobs._run('test', None, None, None)
        terminal = [x for x in snapshots if x['state'] in ('DONE', 'ERROR')]
        self.assertTrue(terminal)
        self.assertTrue(all(isinstance(x.get('finished_at'), float) for x in terminal), snapshots)
        self.assertIsNone(jobs.active)

    def test_worker_start_failure_does_not_leave_permanent_busy(self):
        from unittest.mock import patch
        from ila_scope.evm import Jobs
        jobs = Jobs()
        with patch('threading.Thread.start', side_effect=RuntimeError('owned test resource failure')):
            with self.assertRaisesRegex(RuntimeError, 'resource failure'):
                jobs.start(waveform(), 8e6, parse_settings(form('x')), {})
        self.assertIsNone(jobs.active)
        self.assertTrue(all(x['state']=='ERROR' and 'finished_at' in x for x in jobs.jobs.values()))


if __name__ == '__main__':
    unittest.main()
