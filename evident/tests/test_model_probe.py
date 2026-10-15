"""Exercise the synthetic tool conversation and sanitized provider failures."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from openai import OpenAI

from scripts import probe_model_api


class ModelProbeTests(unittest.TestCase):
    def run_probe(self, endpoint):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        sdk = OpenAI(api_key='synthetic-test-key', base_url='https://provider.invalid/openai/v1',
            max_retries=0, http_client=httpx.Client(transport=httpx.MockTransport(endpoint)))
        env = {'OPENAI_API_KEY': 'synthetic-test-key', 'OPENAI_API_BASE_URL': 'https://provider.invalid/openai/v1',
               'LLM_MODEL': 'LongCat-2.0', 'LLM_TOKEN_FIELD': 'max_tokens'}
        with patch.dict(os.environ, env), patch.object(probe_model_api, 'PROJECT_ROOT', root), \
                patch.object(probe_model_api, 'OpenAI', return_value=sdk), contextlib.redirect_stdout(io.StringIO()):
            code = probe_model_api.main()
        result_path = next((root / 'runs/model-probes').glob('*/result.json'))
        return code, result_path.read_text(encoding='utf-8')

    def test_roundtrip_requires_the_real_tool_result_to_reach_the_model(self):
        def endpoint(request):
            data = json.loads(request.content)
            self.assertEqual(request.url.path, '/openai/v1/chat/completions')
            self.assertEqual(data.get('max_tokens'), 1024)
            self.assertNotIn('max_completion_tokens', data)
            messages = data['messages']
            if 'tools' not in data:
                message, finish = {'role': 'assistant', 'content': 'OK'}, 'stop'
            elif len(messages) == 1:
                message, finish = {'role': 'assistant', 'content': None, 'tool_calls': [
                    {'id': 'probe-1', 'type': 'function', 'function': {'name': 'echo_probe',
                    'arguments': '{"value":"evident-probe-ok"}'}}]}, 'tool_calls'
            else:
                tool = messages[-1]
                if tool.get('role') != 'tool' or tool.get('tool_call_id') != 'probe-1' or \
                        json.loads(tool.get('content', '{}')) != {'value': 'evident-probe-ok'}:
                    return httpx.Response(400, json={'error': {'message': 'tool result missing'}})
                message, finish = {'role': 'assistant', 'content': 'evident-probe-ok'}, 'stop'
            return httpx.Response(200, json={'id': 'probe', 'object': 'chat.completion', 'created': 0,
                'model': 'LongCat-2.0', 'choices': [{'index': 0, 'message': message, 'finish_reason': finish}]})
        code, text = self.run_probe(endpoint)
        result = json.loads(text)
        self.assertEqual(code, 0)
        self.assertEqual(result['status'], 'passed')
        self.assertEqual(result['requests'], 3)
        self.assertTrue(result['tool_roundtrip_passed'])

    def test_provider_error_body_is_not_saved_in_the_probe_report(self):
        def endpoint(request):
            return httpx.Response(403, json={'error': {'message': 'echoed-private-marker'}})
        code, text = self.run_probe(endpoint)
        result = json.loads(text)
        self.assertEqual(code, 1)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['http_status'], 403)
        self.assertNotIn('echoed-private-marker', text)
