"""User V0.5 review regression; SYNTHETIC software evidence, no hardware."""
from copy import deepcopy
import unittest

from ila_scope.tests.test_scope_profile import scope_fixture


class IndependentSampling(unittest.TestCase):
    def test_same_core_accepts_distinct_sampling_configs_without_cross_channel_write(self):
        with scope_fixture(2) as (_, owner, http):
            doc = deepcopy(owner.document)
            doc['channels'] = doc['channels'][:2]
            first, second = doc['channels']
            first['mode'] = second['mode'] = 'live'
            second.update(points=2048, ila_sample_rate_hz=12288000, decimation=2,
                          trigger=dict(mode='value', probe='b_valid', value="eq1'b1"),
                          capture=dict(mode='conditional', probe='b_clk', value="eq1'bR"))
            original_first = deepcopy(first)
            code, raw, _ = http.call('POST', '/api/scope/profile/apply',
                                    dict(profile=doc, generation=owner.multi.generation))
            self.assertEqual(code, 200, 'Independent same-core configs must apply: ' + raw.decode())
            self.assertEqual(owner.document['channels'][0], original_first)
            a, b = owner.multi.project['channels']
            self.assertNotEqual(a['source_id'], b['source_id'])
            sa, sb = owner.multi.sources[a['source_id']], owner.multi.sources[b['source_id']]
            self.assertNotEqual(sa.csv_path, sb.csv_path)
            self.assertEqual(sa.profile['ila_sample_rate_hz'], 4096000)
            self.assertEqual(sb.profile['ila_sample_rate_hz'], 12288000)
            self.assertEqual(owner.multi.channels[b['id']].profile['decimation'], 2)
            self.assertEqual(sb.profile['capture']['probe'], 'b_clk')
            self.assertFalse(owner.multi.owner_status()['busy'])
            self.assertTrue(all(not s.supervisor._session_id and s.supervisor.proc is None
                                for s in owner.multi.sources.values()))

    def test_different_Fs_D_survive_one_yaml_save_and_actual_runtime_restart(self):
        from ila_scope.app import AppState
        from ila_scope.multi import MultiState
        from ila_scope.profile import load_profile
        from ila_scope.scope_profile import ProfileOwner, bootstrap_profile, derive_project
        with scope_fixture(2) as (root, owner, _):
            doc = deepcopy(owner.document)
            doc['channels'][1].update(ila_sample_rate_hz=12288000, decimation=4)
            owner.apply(doc, owner.multi.generation)
            a = owner.status('channel1')
            b = owner.status('channel2')
            self.assertEqual(a['analysis_fs_hz'], doc['channels'][0]['ila_sample_rate_hz'])
            self.assertEqual(b['analysis_fs_hz'], 12288000 / 4)
            first = deepcopy(owner.document['channels'][0])
            owner.channel('channel2', dict(decimation=2), owner.multi.generation)
            self.assertEqual(owner.document['channels'][0], first)
            self.assertEqual(owner.status('channel1')['frame_token'], a['frame_token'])
            target = str(root / 'SYNTHETIC_independent.yaml')
            owner.file('save-as', owner.multi.generation, owner.document, target)
            saved = load_profile(target)
            base = AppState(bootstrap_profile(saved), target, '', str(root / 'restart_independent'),
                            auto_ensure_hw=False, live_csv=False)
            runtime = MultiState(base, derive_project(saved))
            again = ProfileOwner(runtime, saved)
            try:
                self.assertEqual(again.document['channels'][0], first)
                self.assertEqual(again.document['channels'][1]['decimation'], 2)
                self.assertEqual(again.status('channel2')['analysis_fs_hz'], 12288000 / 2)
                self.assertNotEqual(again.status('channel1')['source_id'], again.status('channel2')['source_id'])
            finally:
                runtime.shutdown()

    def test_same_core_different_jobs_are_serial_with_separate_outputs(self):
        from ila_scope.tests.test_multi_signal import MultiOwnershipTests
        with scope_fixture(2) as (_, owner, _):
            doc = deepcopy(owner.document)
            doc['channels'] = doc['channels'][:2]
            for channel in doc['channels']:
                channel['mode'] = 'live'
            doc['channels'][1]['capture'] = dict(mode='conditional', probe='b_clk', value="eq1'bR")
            owner.apply(doc, owner.multi.generation)
            runtime = owner.multi
            ids = list(runtime.sources)
            calls, entered, release = MultiOwnershipTests().prepare(runtime, hold=True)
            try:
                runtime.start(2)
                self.assertTrue(entered.wait(3))
                self.assertEqual([c[0] for c in calls], ids[:1])
                release.set()
                runtime.capture_thread.join(5)
                self.assertFalse(runtime.capture_thread.is_alive())
                self.assertEqual([c[0] for c in calls], ids)
                self.assertEqual(len({c[1] for c in calls}), 2)
                self.assertEqual(len({c[2] for c in calls}), 2)
                self.assertEqual([c[3] for c in calls], [2, 2])
                self.assertIsNone(runtime.owner_error)
            finally:
                release.set()
                runtime.stop()
                runtime.capture_thread.join(5)

    def test_same_core_unknown_first_tree_release_never_starts_second_job(self):
        from ila_scope.tests.test_multi_signal import MultiOwnershipTests
        with scope_fixture(2) as (_, owner, _):
            doc = deepcopy(owner.document)
            doc['channels'] = doc['channels'][:2]
            for channel in doc['channels']:
                channel['mode'] = 'live'
            doc['channels'][1]['ila_sample_rate_hz'] *= 2
            owner.apply(doc, owner.multi.generation)
            runtime = owner.multi
            first = next(iter(runtime.sources.values())).supervisor
            calls, entered, release = MultiOwnershipTests().prepare(runtime, hold=True)
            confirmed = first._tree_exited
            first._tree_exited = lambda: first.proc is None
            try:
                runtime.start(1)
                self.assertTrue(entered.wait(3))
                release.set()
                runtime.capture_thread.join(5)
                self.assertFalse(runtime.capture_thread.is_alive())
                self.assertEqual(len(calls), 1)
                self.assertIn('unknown', runtime.owner_error)
                with self.assertRaises(RuntimeError):
                    runtime.start(1)
            finally:
                release.set()
                first._tree_exited = confirmed


if __name__ == '__main__':
    unittest.main()
