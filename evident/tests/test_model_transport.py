"""Check provider request contracts through the real OpenAI SDK, without network."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from openai import OpenAI

from client import AutoRepairClient


class ModelTransportTests(unittest.TestCase):
    def make_client(self, field=None):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        config = root / 'config.json'
        config.write_text(json.dumps({'paths': {
            'result_dir': str(root / 'results'), 'temp_work_dir': str(root / 'work'),
            'log_dir': str(root / 'logs'),
        }}), encoding='utf-8')
        env = {'OPENAI_API_KEY': 'test-key', 'OPENAI_API_BASE_URL': 'https://provider.invalid/openai/v1',
               'LLM_MODEL': 'LongCat-2.0', 'LLM_MAX_OUTPUT': '16000',
               'EVIDENT_LOCAL_CONFIG_PATH': str(config)}
        if field is not None:
            env['LLM_TOKEN_FIELD'] = field
        with patch.dict(os.environ, env):
            if field is None:
                os.environ.pop('LLM_TOKEN_FIELD', None)
            agent = AutoRepairClient()
        agent.client.close()
        return agent

    def check_request(self, agent, expected_field):
        def endpoint(request):
            payload = json.loads(request.content)
            if request.url.path != '/openai/v1/chat/completions':
                return httpx.Response(404, json={'error': {'message': 'wrong endpoint'}})
            other = 'max_tokens' if expected_field == 'max_completion_tokens' else 'max_completion_tokens'
            if payload.get(expected_field) != 16000 or other in payload:
                return httpx.Response(400, json={'error': {'message': 'wrong token field'}})
            self.assertEqual(payload['model'], 'LongCat-2.0')
            self.assertEqual(payload['tools'][0]['function']['name'], 'read_file_snapshot_tool')
            return httpx.Response(200, json={'id': 'test', 'object': 'chat.completion', 'created': 0,
                'model': 'LongCat-2.0', 'choices': [{'index': 0, 'finish_reason': 'stop',
                    'message': {'role': 'assistant', 'content': 'accepted'}}]})
        agent.client = OpenAI(api_key='test-key', base_url='https://provider.invalid/openai/v1',
            max_retries=0, http_client=httpx.Client(transport=httpx.MockTransport(endpoint)))
        self.addCleanup(agent.client.close)
        tools = [{'type': 'function', 'function': {'name': 'read_file_snapshot_tool',
            'description': 'Read a file', 'parameters': {'type': 'object', 'properties': {}}}}]
        result = agent._request_completion([{'role': 'user', 'content': 'test'}], tools)
        self.assertEqual(result.choices[0].message.content, 'accepted')
        self.assertEqual(agent.model_call_count, 1)

    def test_longcat_uses_max_tokens_without_the_novacode_field(self):
        self.check_request(self.make_client('max_tokens'), 'max_tokens')

    def test_default_keeps_existing_novacode_request_contract(self):
        self.check_request(self.make_client(), 'max_completion_tokens')

    def test_unknown_token_field_is_rejected_before_any_request(self):
        with self.assertRaisesRegex(ValueError, 'LLM_TOKEN_FIELD'):
            self.make_client('maximum_tokens')
