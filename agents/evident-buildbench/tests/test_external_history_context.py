"""External history is complete in evidence, without a second model copy."""
import copy
import json
import unittest
import test_controller as fixture
import test_platform_round as platform_fixture
from test_controller import Sequence, call, response
from src.controller import AutoRepairClient


class ExternalHistoryContext(unittest.TestCase):
    setUp = fixture.Controller.setUp
    external = platform_fixture.PlatformRound.external

    def test_history_once_metadata_preserved_and_original_input_unchanged_with_both_knowledge_modes(self):
        for enabled in (False, True):
            for source in ('local_development', 'official_development_validation'):
                with self.subTest(knowledge_enabled=enabled, source=source):
                    self.external(source, 'build_failed')
                    self.ctx.raw['external_round']['history'][0]['audit_note'] = 'UNIQUE_HISTORY_MARKER'
                    original = copy.deepcopy(self.ctx.raw)
                    provider = Sequence([response(call('get_file_content_tool', {'file_path': 'README'}, 'read')),
                                         response(call('finish', {'summary': 'unverified'}, 'end'))])
                    client = AutoRepairClient(self.ctx, provider, delivery_policy='after_delivery', knowledge_enabled=enabled)
                    result = client.run()
                    for request in provider.requests:
                        initial = json.loads(request[1]['content'])
                        self.assertEqual(initial['evidence']['history'], original['external_round']['history'])
                        self.assertEqual(initial['external_round'], {k: v for k, v in original['external_round'].items() if k != 'history'})
                        self.assertEqual(request[1]['content'].count('UNIQUE_HISTORY_MARKER'), 1)
                    self.assertEqual(self.ctx.raw, original)
                    self.assertEqual(client.state.history, original['external_round']['history'])
                    self.assertEqual(result['build_attempts'], 0)
                    saved = json.loads((self.ctx.output/'evidence-state.json').read_text(encoding='utf-8'))
                    self.assertEqual(saved['history'], original['external_round']['history'])

    def test_absent_and_empty_history_keep_metadata_and_do_not_invent_history(self):
        for enabled in (False, True):
            for external in (False, True):
                self.ctx.raw.pop('external_round', None)
                if external:
                    self.external()
                    self.ctx.raw['external_round']['history'] = []
                original = copy.deepcopy(self.ctx.raw)
                provider = Sequence([response(call('finish', {'summary': 'unverified'}))])
                client = AutoRepairClient(self.ctx, provider, delivery_policy='after_delivery', knowledge_enabled=enabled)
                client.run()
                initial = json.loads(provider.requests[0][1]['content'])
                self.assertEqual(initial['evidence']['history'], [])
                self.assertEqual('external_round' in initial, external)
                if external:
                    self.assertEqual(initial['external_round']['number'], 2)
                    self.assertNotIn('history', initial['external_round'])
                self.assertEqual(self.ctx.raw, original)

    def test_context_dedup_does_not_weaken_identity_validation(self):
        for enabled in (False, True):
            self.external()
            self.ctx.raw['external_round']['round_start_hash'] = 'wrong'
            provider = Sequence([])
            with self.assertRaisesRegex(ValueError, 'external_round_evidence_identity_mismatch'):
                AutoRepairClient(self.ctx, provider, delivery_policy='after_delivery', knowledge_enabled=enabled)
            self.assertEqual(provider.requests, [])


if __name__ == '__main__':
    unittest.main()
