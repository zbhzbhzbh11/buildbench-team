import json
import unittest

from .helpers import Fixture, write


class IdentitySnapshotTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.close)

    def test_duplicate_case_id_is_rejected(self):
        from tools.buildbench_results.identity import validate_config
        self.f.config['cases'] *= 2
        with self.assertRaisesRegex(ValueError, 'duplicate_case'):
            validate_config(self.f.config)

    def test_case_set_hash_cannot_be_ignored(self):
        from tools.buildbench_results.identity import validate_config
        self.f.config['case_set_sha256'] = '0'*64
        with self.assertRaisesRegex(ValueError, 'case_set_sha256'):
            validate_config(self.f.config)

    def test_model_environment_and_agent_bytes_are_in_identity(self):
        from tools.buildbench_results.identity import identity_digest
        before = identity_digest(self.f.config)
        for key, value in [('model', {'provider': 'different'}), ('environment', {'version': 'v2'}), ('agent_zip_sha256', 'f'*64)]:
            changed = self.f.clone(self.f.config)
            changed['identity'][key] = value
            self.assertNotEqual(before, identity_digest(changed))
        changed = self.f.clone(self.f.config)
        changed['statistics_cutoff'] = '2026-10-27T00:00:00Z'
        changed['inputs'] = [{'path': 'new.json', 'format': 'buildbench.events.v1'}]
        self.assertEqual(before, identity_digest(changed))

    def test_missing_frozen_identity_is_not_accepted(self):
        from tools.buildbench_results.identity import validate_config
        self.f.config['identity']['agent_git_sha'] = '0.1.12'
        with self.assertRaisesRegex(ValueError, 'agent_git_sha'):
            validate_config(self.f.config)

    def test_partial_and_duplicate_key_json_are_pending_with_raw_bytes(self):
        from tools.buildbench_results.snapshot import Snapshot
        for i, raw in enumerate([b'{"cases": [', b'{"status":"failed","status":"passed"}']):
            ref = write(self.f.root, f'bad{i}.json', raw)
            s = Snapshot(self.f.root / f'store{i}')
            self.assertIsNone(s.json(ref))
            self.assertTrue(s.issues)
            self.assertEqual(raw, (s.root/'objects'/ref['sha256']).read_bytes())

    def test_changed_file_is_marked_pending_at_batch_end(self):
        from tools.buildbench_results.snapshot import Snapshot
        ref = write(self.f.root, 'changing.json', {'n': 1})
        s = Snapshot(self.f.root/'store')
        self.assertEqual(1, s.json(ref)['n'])
        write(self.f.root, 'changing.json', {'n': 2})
        self.assertFalse(s.finish())
        self.assertIn('changed_during_snapshot', [i['code'] for i in s.issues])

    def test_wrong_evidence_hash_is_rejected(self):
        from tools.buildbench_results.snapshot import Snapshot
        s = Snapshot(self.f.root/'store')
        self.assertIsNone(s.json({**self.f.proof, 'sha256': '0'*64}))
        self.assertIn('hash_mismatch', [i['code'] for i in s.issues])
