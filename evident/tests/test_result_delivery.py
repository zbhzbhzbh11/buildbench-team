import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from client import AutoRepairClient
from tools.validation.batch import run_repair_batch


class ResultDeliveryTests(unittest.TestCase):
    def client(self):
        client = AutoRepairClient.__new__(AutoRepairClient)
        client.validator_backend = 'docker'
        client.latest_build_result = None
        client.latest_model_error = None
        client.max_tool_rounds = 3
        client._log = lambda *args: None
        return client

    def test_control_feedback_preserves_last_actual_build(self):
        client = self.client()
        actual = {'status': 'failed', 'build_executed': True, 'candidate_sha256': 'one', 'log_path': 'attempt-1/build.log'}
        client._record_build_feedback(json.dumps(actual))
        client._record_build_feedback(json.dumps({'status': 'failed', 'build_executed': False, 'reason': 'Recompress extracted source before build'}))
        self.assertEqual(client.latest_build_result, actual)
        self.assertEqual(client.last_tool_feedback['reason'], 'Recompress extracted source before build')

    def test_control_feedback_cannot_reuse_an_old_success(self):
        client = self.client()
        client._record_build_feedback(json.dumps({'status': 'succeeded', 'artifacts_checked': True, 'build_executed': True}))
        feedback = client._record_build_feedback(json.dumps({'status': 'failed', 'build_executed': False}))
        self.assertEqual(feedback['status'], 'failed')

    def test_api_connection_error_does_not_trigger_fallback_build(self):
        client = self.client()
        tc = SimpleNamespace(id='read-1', function=SimpleNamespace(name='get_file_content_tool', arguments='{"file_path":"/copy/spec"}'), model_dump=lambda: {})
        first = SimpleNamespace(choices=[SimpleNamespace(finish_reason='tool_calls', message=SimpleNamespace(content=None, tool_calls=[tc]))])
        APIConnectionError = type('APIConnectionError', (Exception,), {})
        client._request_completion = Mock(side_effect=[first, APIConnectionError('not echoed')])
        calls = []
        async def call_tool(name, args):
            calls.append(name)
            body = {'allowed': True} if name == 'check_repeat_tool_call' else {'cached': False} if name == 'check_tool_cache' else 'content'
            return SimpleNamespace(content=[SimpleNamespace(text=json.dumps(body))])
        client.session = SimpleNamespace(call_tool=call_tool)
        asyncio.run(client._llm_tools_loop('failed_demo', '/copy', [], []))
        self.assertEqual(client.latest_model_error, 'APIConnectionError')
        self.assertNotIn('check_build_result', calls)

    def test_model_api_error_survives_a_non_build_fallback_result_in_batch(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report = {'profile': 'strict-docker', 'dataset_root': str(root),
                      'eligible_packages': ['failed_demo'], 'summary': {'repair_attempted': 0, 'local_verified': 0},
                      'packages': {'failed_demo': {'eligible_for_repair': True}}}
            class FakeClient:
                async def connect(self): return True
                async def list_tools(self): return []
                def model_tools(self, tools): return tools
                async def process_one_package(self, *args, **kwargs):
                    self.latest_model_error = 'APIConnectionError'
                    self.latest_build_result = {'status': 'failed', 'build_executed': False, 'reason': 'No candidate edit to rebuild'}
                async def cleanup(self): pass
            asyncio.run(run_repair_batch(report, root / 'out', config={'docker': {}}, client_factory=FakeClient))
            entry = report['packages']['failed_demo']
            self.assertEqual(entry['repair']['status'], 'environment_error')
            self.assertEqual(entry['model_error'], 'APIConnectionError')
            self.assertFalse(entry['local_verified'])

    def test_budget_exhaustion_is_not_an_api_outage(self):
        from tools.validation.batch import is_model_api_error
        self.assertFalse(is_model_api_error('ModelCallBudgetExceeded'))
        self.assertFalse(is_model_api_error('ToolCallBudgetExceeded'))
        self.assertTrue(is_model_api_error('APIConnectionError'))


if __name__ == '__main__':
    unittest.main()
