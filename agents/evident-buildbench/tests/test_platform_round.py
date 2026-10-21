import hashlib
import json
import unittest
import test_controller as fixture
from test_controller import Sequence, call, response
from src.controller import AutoRepairClient


class PlatformRound(unittest.TestCase):
    setUp = fixture.Controller.setUp
    def client(self, outputs, **kwargs):
        self.ctx.mode = 'development'
        provider = Sequence(outputs)
        client = AutoRepairClient(self.ctx, provider, delivery_policy='after_delivery',
            feedback_backend=lambda _: self.fail('synchronous build forbidden'), **kwargs)
        return client, provider

    def test_check_then_more_edits_then_normal_finish(self):
        client, provider = self.client([
            response(call('get_file_content_tool', {'file_path':'README'})),
            response(call('modify_file_tool', {'file_path':'README', 'new_content':'new\n',
                'expected_hash':hashlib.sha256(b'old\n').hexdigest()})),
            response(call('check_build_result', {})),
            response(call('modify_file_tool', {'file_path':'README', 'new_content':'final\n',
                'expected_hash':hashlib.sha256(b'new\n').hexdigest()})),
            response(call('finish', {'summary':'delivered, unverified'}))])
        result = client.run()
        self.assertEqual(result['stop_reason'], 'model_finish')
        self.assertEqual(result['build_attempts'], 0)
        self.assertEqual(result['build_status'], 'unverified')
        self.assertEqual((self.root/'work/repo/README').read_text(), 'final\n')
        self.assertIn('after delivery', provider.requests[0][0]['content'])
        feedback = [e['result'] for e in client.events if e.get('tool')=='check_build_result'][0]
        self.assertEqual(feedback['reason'], '本轮不可请求构建，验收在交付后进行')

    def test_exact_tool_round_cap_includes_finish(self):
        client, provider = self.client([
            response(call('get_structure_of_files', {'path':'.'})),
            response(call('finish', {'summary':'limit'}))], max_rounds=2)
        self.assertEqual(client.run()['model_status'], 'completed')
        self.assertEqual(len(provider.requests), 2)

    def test_no_finish_at_limit_is_not_delivery(self):
        client, provider = self.client([
            response(call('get_structure_of_files', {'path':'.'})),
            response(call('get_structure_of_files', {'path':'.'}))], max_rounds=2)
        self.assertNotEqual(client.run()['model_status'], 'completed')
        self.assertEqual(len(provider.requests), 2)

    def test_unchanged_finish_does_not_start_three_internal_attempts(self):
        client, provider = self.client([response(call('finish', {'summary':'unresolved'}))])
        self.assertEqual(client.run()['model_status'], 'completed')
        self.assertEqual(len(provider.requests), 1)
