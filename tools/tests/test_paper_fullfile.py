import json
import io
import http.client
import tempfile
import unittest
import sys
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'baselines/paper-fullfile'))
from src.core import Files, run, prompt_for
from src.main import model_settings, budget_settings
from src.provider import Provider


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for name in ('input', 'work/repo/debian', 'output'):
            (self.root / name).mkdir(parents=True, exist_ok=True)
        (self.root / 'input/initial-build.log').write_text('compiler failed\n')
        (self.root / 'input/case.json').write_text(json.dumps({'case_id': 'fixed-case', 'platform': {'source_arch': 'aarch64', 'target_arch': 'x86_64'}}))
        (self.root / 'work/repo/debian/rules').write_text('old\n')

    def test_dynamic_prompt(self):
        p = prompt_for({'platform': {'source_arch': 'aarch64', 'target_arch': 'x86_64'}}, 'template {source_arch} to {target_arch}')
        self.assertIn('aarch64 to x86_64', p)

    def test_large_build_log_keeps_failure_at_end(self):
        log = 'Build Architecture: arm64\n' + ('downloaded package\n' * 10000) + 'cp: missing destination directory\nmake: *** Error 1\n'
        (self.root / 'input/initial-build.log').write_text(log)
        provider = Mock()
        provider.complete.return_value = ({'action': 'finish'}, {'prompt_tokens': 10, 'completion_tokens': 5})
        run(self.root, provider, 'model', 'template {source_arch} to {target_arch}')
        case_message = json.loads(provider.complete.call_args.args[1][0]['content'])
        excerpt = case_message['initial_failure_log']
        self.assertIn('Build Architecture: arm64', excerpt)
        self.assertIn('cp: missing destination directory', excerpt)
        self.assertIn('make: *** Error 1', excerpt)
        self.assertLess(len(excerpt.encode()), 32000)

    def test_protocol_task_fallback(self):
        (self.root / 'input/case.json').unlink()
        (self.root / 'input/task.json').write_text(json.dumps({'case_id': 'launchpad-focal-arm64-amd64-example-123'}))
        replies = iter([{'action': 'finish', 'message': 'no repair'}])
        provider = Mock()
        provider.complete.side_effect = lambda *_: (next(replies), {'prompt_tokens': 10, 'completion_tokens': 5})
        result = run(self.root, provider, 'model', 'template {source_arch} to {target_arch}')
        self.assertEqual(result['baseline_status'], 'no_repair')
        self.assertIn('aarch64 to x86_64', provider.complete.call_args.args[0])

    def test_paths_and_full_write(self):
        fs = Files(self.root / 'work/repo')
        self.assertEqual(fs.read('debian/rules')['content'], 'old\n')
        for bad in ('../input/case.json', '/etc/passwd', 'debian/../rules', '.env'):
            with self.assertRaises(ValueError):
                fs.read(bad)
        (self.root / 'work/repo/secret.pem').write_text('fake key')
        with self.assertRaises(ValueError):
            fs.read('secret.pem')
        fs.write('debian/rules', 'new\n')
        self.assertEqual((self.root / 'work/repo/debian/rules').read_text(), 'new\n')
        self.assertEqual((self.root / 'input/case.json').read_text()[:1], '{')

    def test_loop_records_evidence_and_result(self):
        replies = iter([
            {'action': 'read_file', 'path': 'debian/rules'},
            {'action': 'write_file', 'path': 'debian/rules', 'content': 'fixed\n'},
            {'action': 'finish', 'message': 'done'},
        ])
        provider = Mock()
        provider.complete.side_effect = lambda *_: (next(replies), {'prompt_tokens': 10, 'completion_tokens': 5})
        result = run(self.root, provider, 'model', 'template {source_arch} to {target_arch}', max_rounds=4)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['changed_paths'], ['debian/rules'])
        self.assertEqual(result['usage']['total_tokens'], 45)
        self.assertEqual(result['usage']['currency'], 'USD')
        self.assertTrue((self.root / 'output/events.jsonl').is_file())
        self.assertEqual(json.loads((self.root / 'output/agent-result.json').read_text())['status'], 'completed')

    def test_symlink_escape_rejected(self):
        (self.root / 'work/repo/out').symlink_to(self.root / 'input', target_is_directory=True)
        with self.assertRaises(ValueError):
            Files(self.root / 'work/repo').write('out/case.json', 'x')

    def test_write_requires_prior_read_and_rejects_test_bypass(self):
        replies = iter([{'action': 'write_file', 'path': 'debian/rules', 'content': 'exit 0\n'},
                        {'action': 'finish', 'message': 'done'}])
        provider = Mock()
        provider.complete.side_effect = lambda *_: (next(replies), {'prompt_tokens': 10, 'completion_tokens': 5})
        run(self.root, provider, 'model', 'template {source_arch} to {target_arch}')
        self.assertEqual((self.root / 'work/repo/debian/rules').read_text(), 'old\n')
        with self.assertRaises(ValueError):
            Files(self.root / 'work/repo').write('debian/rules', 'exit 0\n')

    def test_failed_provider_call_consumes_call_and_cost_reservation(self):
        provider = Mock()
        provider.complete.side_effect = RuntimeError('model_connection_error')
        result = run(self.root, provider, 'model', 'template {source_arch} to {target_arch}',
                     max_cost=1.0, input_price_per_m=1.0, output_price_per_m=1.0, currency='CNY')
        self.assertEqual(result['usage']['model_calls'], 1)
        self.assertEqual(result['usage']['currency'], 'CNY')
        self.assertGreater(result['usage']['unmetered_reserved_cost'], 0)

    def test_existing_dev_model_environment_is_reused(self):
        settings = model_settings({'BB_DEV_MODEL_BASE_URL': 'https://example.invalid/v1',
            'BB_DEV_MODEL_NAME': 'configured-model', 'BB_DEV_MODEL_API_KEY': 'injected-key'})
        self.assertEqual(settings[:2], ('https://example.invalid/v1', 'configured-model'))
        self.assertEqual(settings[2], 'injected-key')
        settings = model_settings({'BB_DEV_MODEL_BASE_URL': 'https://old.invalid/v1',
            'BB_DEV_MODEL_NAME': 'old', 'BB_DEV_MODEL_API_KEY': 'old-key',
            'BB_FULLFILE_BASE_URL': 'https://new.invalid/v1', 'BB_FULLFILE_MODEL': 'new',
            'BB_FULLFILE_API_KEY': 'new-key'})
        self.assertEqual(settings, ('https://new.invalid/v1', 'new', 'new-key'))

    def test_cny_budget_does_not_get_labeled_usd(self):
        self.assertEqual(budget_settings({'BB_FULLFILE_MAX_CNY': '20',
            'BB_FULLFILE_INPUT_CNY_PER_M': '0.6', 'BB_FULLFILE_OUTPUT_CNY_PER_M': '2.7'}),
            ('CNY', 20.0, 0.6, 2.7))
        with self.assertRaises(ValueError):
            budget_settings({'BB_FULLFILE_MAX_CNY': 'nan',
                'BB_FULLFILE_INPUT_CNY_PER_M': '0.6', 'BB_FULLFILE_OUTPUT_CNY_PER_M': '2.7'})

    def test_responses_protocol_skips_reasoning_and_reads_usage(self):
        envelope = {'status': 'completed', 'id': 'res-1', 'model': 'model',
                    'output': [{'type': 'reasoning'}, {'type': 'message', 'role': 'assistant',
                        'content': [{'type': 'output_text', 'text': '{"action":"finish"}'}]}],
                    'usage': {'input_tokens': 12, 'output_tokens': 8}}
        decision, usage = Provider._parse(envelope, 'responses')
        self.assertEqual(decision, {'action': 'finish'})
        self.assertEqual(usage['prompt_tokens'], 12)
        self.assertEqual(usage['completion_tokens'], 8)
        with self.assertRaisesRegex(ValueError, 'model_response_missing_output_text'):
            Provider._parse({**envelope, 'output': [{'type': 'reasoning'}]}, 'responses')

    def test_responses_only_returns_first_assistant_action(self):
        message = {'type': 'message', 'role': 'assistant',
                   'content': [{'type': 'output_text', 'text': '{"action":"read_file","path":"debian/control"}'}]}
        envelope = {'status': 'completed', 'output': [{'type': 'reasoning'}, message, message],
                    'usage': {'input_tokens': 25342, 'output_tokens': 155}}
        decision, usage = Provider._parse(envelope, 'responses')
        self.assertEqual(decision['path'], 'debian/control')
        self.assertEqual(usage['prompt_tokens'], 25342)
        self.assertEqual(usage['ignored_output_messages'], 1)
        different = {**message, 'content': [{'type': 'output_text', 'text': '{"action":"finish"}'}]}
        decision, usage = Provider._parse({**envelope, 'output': [message, different]}, 'responses')
        self.assertEqual(decision['action'], 'read_file')
        self.assertEqual(usage['ignored_output_messages'], 1)

    def test_responses_endpoint_and_chat_compatibility(self):
        responses = Provider('https://example.invalid/v1', 'unused', 'model', protocol='responses')
        self.assertEqual(responses.url, 'https://example.invalid/v1/responses')
        chat = Provider('https://example.invalid/v1', 'unused', 'model')
        self.assertEqual(chat.url, 'https://example.invalid/v1/chat/completions')
        decision, usage = Provider._parse({'choices': [{'finish_reason': 'stop',
            'message': {'content': '{"action":"finish"}'}}],
            'usage': {'prompt_tokens': 3, 'completion_tokens': 2}}, 'chat_completions')
        self.assertEqual(decision['action'], 'finish')
        self.assertEqual(usage['completion_tokens'], 2)

    def test_responses_json_mode_and_invalid_response_evidence(self):
        provider = Provider('https://example.invalid/v1', 'unused', 'model', protocol='responses',
                            json_mode=True, diagnostic_dir=self.root / 'output')
        raw = json.dumps({'status': 'completed', 'output': [{'type': 'message', 'role': 'assistant',
            'content': [{'type': 'output_text', 'text': 'not JSON'}]}],
            'usage': {'input_tokens': 10, 'output_tokens': 5}}).encode()
        provider.opener = Mock()
        provider.opener.open.return_value = io.BytesIO(raw)
        with self.assertRaisesRegex(ValueError, 'model_response_invalid_json'):
            provider.complete('Return JSON', [{'role': 'user', 'content': 'case'}], 100)
        request = provider.opener.open.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(payload['text']['format'], {'type': 'json_object'})
        self.assertEqual(payload['max_output_tokens'], 100)
        self.assertEqual(len(list((self.root / 'output').glob('model-response-invalid-*.json'))), 1)
        evidence = next((self.root / 'output').glob('model-response-invalid-*.json'))
        self.assertEqual(evidence.read_bytes(), raw)

    def test_remote_disconnect_is_classified_as_connection_error(self):
        provider = Provider('https://example.invalid/v1', 'unused', 'model', protocol='responses')
        provider.opener = Mock()
        provider.opener.open.side_effect = http.client.RemoteDisconnected('closed')
        with self.assertRaisesRegex(RuntimeError, 'model_connection_error'):
            provider.complete('Return JSON', [{'role': 'user', 'content': 'case'}], 100)

    def test_large_file_list_keeps_token_reservation_usable(self):
        (self.root / 'input/initial-build.log').write_text('failure ' * 4000)
        for number in range(250):
            (self.root / 'work/repo' / (f'long-file-{number:03d}-' + 'x' * 40)).write_text('x')
        replies = iter([{'action': 'list_files'}, {'action': 'finish', 'message': 'done'}])
        provider = Mock()
        provider.complete.side_effect = lambda *_: (next(replies),
            {'prompt_tokens': 12500, 'completion_tokens': 35})
        result = run(self.root, provider, 'model', 'template {source_arch} to {target_arch}',
                     max_tokens=70000)
        self.assertEqual(result['baseline_status'], 'no_repair')
        events = [json.loads(line) for line in (self.root / 'output/events.jsonl').read_text().splitlines()]
        listed = next(event['feedback']['result'] for event in events
                      if event['event'] == 'tool_result')
        self.assertEqual(len(listed['paths']), 200)
        self.assertTrue(listed['truncated'])


if __name__ == '__main__':
    unittest.main()
