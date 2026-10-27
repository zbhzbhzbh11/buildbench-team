"""Offline combination of the current Agent and actual controlled Runner."""
import hashlib
import json
import pathlib
import socket
import sys
import tempfile
import unittest

def fixture_log_provider(key, ledger, trace, config, workspace):
    from src.provider import Provider

    def deny(*args, **kwargs):
        raise AssertionError('release integration must not use network')

    socket.socket = socket.create_connection = deny
    count = 0

    def transport(raw):
        nonlocal count
        count += 1
        request = json.loads(raw)
        outputs = [json.loads(item['output']) for item in request['input']
                   if item.get('type') == 'function_call_output']
        if count == 1:
            name, args = 'search_log', {'query': '--- FAIL:', 'start': 1}
        elif count == 2:
            assert outputs[-1]['matched_lines'] == [401]
            name, args = 'read_log', {'start': 399, 'end': 403}
        elif count == 3:
            assert '401: --- FAIL: TestCreatePing' in outputs[-1]['excerpt']
            name, args = 'replace_text_tool', {'file_path': 'probe',
                'expected_hash': hashlib.sha256(b'before\n').hexdigest(),
                'old_text': 'before', 'new_text': 'after'}
        else:
            name, args = 'finish', {'summary': 'offline synthetic integration only'}
        return {'status': 'completed', 'output': [{'type': 'function_call',
                'call_id': 'integration-' + str(count), 'name': name,
                'arguments': json.dumps(args)}], 'usage': {'input_tokens': 10, 'output_tokens': 5}}

    return Provider(key, ledger, trace, transport=transport, retries=0,
                    max_output=16000, timeout=1)


@unittest.skipUnless(sys.platform == 'linux', 'actual controlled runtime requires Linux')
class IntegratedRelease(unittest.TestCase):
    def test_log_search_edit_and_delivery_use_current_agent_through_runner(self):
        from tools.evident_eval import controlled_runtime
        from tools.evident_eval.tests.test_controlled_runtime import ControlledRuntime
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temporary:
            workspace, run, case, config = ControlledRuntime().make(temporary, total=20)
            config['controlled_runtime']['provider_factory'] = __name__ + ':fixture_log_provider'
            raw = (b'ordinary\n' * 400 + b'--- FAIL: TestCreatePing\n' + b'passing\n' * 400)
            (workspace / 'input/initial-build.log').write_bytes(raw)
            agent = pathlib.Path(__file__).resolve().parents[3] / 'agents/evident-buildbench'
            result = controlled_runtime.run_episode(workspace, agent, case, run, config,
                secret='offline-placeholder', cleanup=lambda: [])
            self.assertEqual(result['model_status'], 'completed', result)
            self.assertEqual(result['model_rounds'], 4)
            self.assertEqual((workspace / 'work/repo/probe').read_bytes(), b'after\n')
            self.assertEqual(result['agent_delivery']['status'], 'verified')
            self.assertEqual((workspace / 'input/initial-build.log').read_bytes(), raw)
            with patch('tools.evident_eval.source.export_worktree',
                       side_effect=AssertionError('saved delivery must be reused')):
                reused = controlled_runtime.verified_delivery(workspace, result['agent_delivery'])
            self.assertEqual(reused['status'], 'verified')


if __name__ == '__main__':
    unittest.main()
