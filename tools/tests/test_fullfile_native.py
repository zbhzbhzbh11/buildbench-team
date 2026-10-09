
"""New native contracts replace the obsolete first-call and JSON-fallback tests."""
import hashlib
import json
import unittest
from pathlib import Path
from tools.tests import test_fullfile_reliability as contracts
envelope, call = contracts.envelope, contracts.call


class NativeProviderTests(unittest.TestCase):
    setUp = contracts.ReliabilityTests.setUp
    provider = contracts.ReliabilityTests.provider
    execute = contracts.ReliabilityTests.execute
    results = staticmethod(contracts.ReliabilityTests.results)

    def test_old_first_call_policy_is_an_explicit_configuration_error(self):
        from src.provider import Provider
        with self.assertRaisesRegex(ValueError, 'obsolete_native_call_policy'):
            Provider('https://example.invalid/v1', 'synthetic-key', 'fixture-model',
                     protocol='responses', mode='native', native_call_policy='first')

    def test_unknown_missing_extra_and_nonstring_parameters_get_paired_errors(self):
        for name, arguments in [('shell', {}), ('read_file', {}), ('read_file', {'path': 1}),
            ('write_file', {'path': 'debian/rules', 'content': None}),
            ('read_file', {'path': 'debian/rules', 'command': 'anything'}), ('list_files', {'prefix': False})]:
            with self.subTest(name=name, arguments=arguments):
                r, requests = self.execute([envelope([call(name, arguments, 'bad')]),
                                           envelope([call('finish', {}, 'end')])])
                receipt = json.loads(self.results(requests[1])[0]['output'])
                self.assertFalse(receipt['ok'])
                self.assertEqual(self.file.read_bytes(), b'old\n')
                self.assertEqual(r['usage']['total_tokens'], 60)
                self.assertTrue((self.root / 'output/model-response-0001.json').exists())

    def test_real_archived_invalid_responses_are_rejected_without_fabricated_continuation(self):
        fixtures = Path(__file__).parent / 'fixtures/fullfile'
        sources = json.loads((fixtures / 'sources.json').read_text(encoding='utf-8'))
        for source in sources['fixtures']:
            path = fixtures / source['fixture_path']
            raw = path.read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), source['fixture_sha256'])
            archived = json.loads(raw)
            for mode in ('native', 'json'):
                with self.subTest(fixture=path.name, mode=mode):
                    # The second serialized request can be inspected, but there is NO invented model reply.
                    p = self.provider([archived], mode=mode, provider_id='deepseek')
                    from src.core import run
                    r = run(self.root, p, p.model, 'template', max_tokens=500000, max_rounds=2)
                    self.assertFalse(r['model_completed'])
                    self.assertEqual(self.file.read_bytes(), b'old\n')
                    self.assertEqual(r['written_paths'], [])
                    self.assertEqual(r['usage']['input_tokens'], archived['usage']['input_tokens'])
                    self.assertEqual(r['usage']['output_tokens'], archived['usage']['output_tokens'])
                    self.assertEqual(r['usage']['unmetered_calls'], 1)
                    self.assertEqual(self.results(p.opener.requests[1]), [])
                    correction = p.opener.requests[1]['payload']['input'][-1]
                    self.assertIn('correction', json.loads(correction['content']))
                    self.assertNotIn('synthetic-key', (self.root / 'output/provider-usage.jsonl').read_text())


if __name__ == '__main__':
    unittest.main()
