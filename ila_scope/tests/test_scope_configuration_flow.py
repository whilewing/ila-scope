"""Configuration confirmation regressions; SYNTHETIC, never hardware."""
from copy import deepcopy
import json
import unittest

from ila_scope.tests.test_scope_profile import scope_fixture


class ConfigurationConfirmation(unittest.TestCase):
    def test_explicit_apply_confirms_ready_profile_and_passes_real_start_admission(self):
        with scope_fixture(1) as (_, owner, http):
            doc = deepcopy(owner.document)
            doc['common']['setup_required'] = True
            doc['channels'][0]['mode'] = 'live'
            owner.multi._capture = lambda ids, n: None
            code, raw, _ = http.call('POST', '/api/scope/profile/apply', {
                'profile': doc, 'generation': owner.multi.generation})
            self.assertEqual(code, 200, raw)
            accepted = json.loads(raw)
            self.assertFalse(accepted['profile']['common']['setup_required'])
            self.assertTrue(doc['common']['setup_required'], 'Do not mutate the caller')
            code, raw, _ = http.call('POST', '/api/scope/capture/start', {
                'generation': owner.multi.generation, 'n': 1})
            self.assertEqual(code, 200, raw)
            owner.multi.capture_thread.join(5)
            self.assertFalse(owner.multi.capture_thread.is_alive())


    def test_save_confirms_and_reload_keeps_the_confirmed_value(self):
        import yaml
        with scope_fixture(1) as (root, owner, _):
            doc = deepcopy(owner.document)
            doc['common']['setup_required'] = True
            target = root / 'one.yaml'
            owner.file('save-as', owner.multi.generation, doc, str(target))
            self.assertFalse(yaml.safe_load(target.read_text())['common']['setup_required'])
            owner.file('reload', owner.multi.generation)
            self.assertFalse(owner.document['common']['setup_required'])

    def test_open_and_resize_never_confirm_a_pending_profile(self):
        import yaml
        with scope_fixture(1) as (root, owner, _):
            doc = deepcopy(owner.document)
            doc['common']['setup_required'] = True
            target = root / 'pending.yaml'
            target.write_text(yaml.safe_dump(doc))
            before = target.read_bytes()
            owner.file('open', owner.multi.generation, path=str(target))
            self.assertTrue(owner.document['common']['setup_required'])
            owner.resize(owner.document, 1, owner.multi.generation)
            self.assertTrue(owner.document['common']['setup_required'])
            self.assertEqual(target.read_bytes(), before)

    def test_incomplete_active_channel_stays_blocked_and_identifies_exact_field(self):
        with scope_fixture(2) as (_, owner, http):
            doc = deepcopy(owner.document)
            doc['channels'][1]['probes']['q']['column'] = ''
            owner.apply(doc, owner.multi.generation)
            self.assertTrue(owner.document['common']['setup_required'])
            issues = owner.config()['setup_issues']
            self.assertEqual(len(issues), 1)
            self.assertIn('通道 2', issues[0])
            self.assertIn('Q 列', issues[0])
            code, _, _ = http.call('POST', '/api/scope/capture/start', {
                'generation': owner.multi.generation, 'n': 1})
            self.assertEqual(code, 400)
            self.assertIsNone(owner.multi.capture_thread)

    def test_hidden_unmapped_channel_does_not_block_complete_active_channel(self):
        with scope_fixture(2) as (_, owner, _):
            doc = deepcopy(owner.document)
            doc['active_count'] = 1
            doc['channels'][1]['probes']['q']['column'] = ''
            doc['common']['setup_required'] = True
            owner.apply(doc, owner.multi.generation)
            self.assertFalse(owner.document['common']['setup_required'])
            self.assertEqual(owner.config()['setup_issues'], [])

    def test_template_LTX_is_not_confirmed_by_merely_clicking_apply(self):
        with scope_fixture(1) as (_, owner, _):
            doc = deepcopy(owner.document)
            doc['channels'][0]['mode'] = 'live'
            doc['common']['ltx'] = 'D:/path/to/matching_design.ltx'
            owner.apply(doc, owner.multi.generation)
            self.assertTrue(owner.document['common']['setup_required'])
            self.assertIn('LTX', owner.config()['setup_issues'][0])

    def test_invalid_rate_does_not_commit_or_clear_the_existing_gate(self):
        with scope_fixture(1) as (_, owner, _):
            before = owner.config()
            bad = deepcopy(owner.document)
            bad['channels'][0]['ila_sample_rate_hz'] = -1
            with self.assertRaises(ValueError):
                owner.apply(bad, owner.multi.generation)
            self.assertEqual(owner.config(), before)

    def test_failed_save_does_not_commit_confirmation(self):
        from unittest.mock import patch
        import yaml
        with scope_fixture(1) as (root, owner, _):
            doc = deepcopy(owner.document)
            doc['common']['setup_required'] = True
            target = root / 'pending.yaml'
            target.write_text(yaml.safe_dump(doc))
            owner.file('open', owner.multi.generation, path=str(target))
            before = owner.config()
            raw = target.read_bytes()
            with patch('ila_scope.profile_io.save_profile_file', side_effect=OSError('SYNTHETIC disk failure')):
                with self.assertRaises(OSError):
                    owner.file('save', owner.multi.generation, owner.document)
            self.assertEqual(owner.config(), before)
            self.assertEqual(target.read_bytes(), raw)


if __name__ == '__main__':
    unittest.main()
