"""Offline wire/flow compatibility checks, not tests of model repair choices."""
import hashlib
import json
import unittest
from unittest.mock import patch

import test_controller as fixture
from test_controller import call, response
from test_hosted_chat import chat_response
from src.budget import Ledger
from src.controller import AutoRepairClient
from src.hosted_chat import HostedChatProvider
from src.provider import Provider


class PromptModes(unittest.TestCase):
    setUp = fixture.Controller.setUp

    def responses(self, outputs, trace='wire'):
        seen = []
        outputs = iter(outputs)

        def transport(raw):
            seen.append(json.loads(raw))
            return next(outputs)

        provider = Provider('offline-placeholder', Ledger(self.root/(trace+'-ledger'), 30),
                            self.root/trace, transport=transport, retries=0)
        return provider, seen

    def test_mode_specific_system_prompt_reaches_both_wire_formats(self):
        for protocol in ('responses', 'hosted_chat'):
            for policy in ('after_delivery', 'synchronous_feedback'):
                with self.subTest(protocol=protocol, policy=policy):
                    self.ctx.mode = 'development' if protocol == 'responses' else 'competition'
                    if protocol == 'responses':
                        provider, seen = self.responses([
                            response(call('finish', {'summary':'unverified'}))], protocol+policy)
                        transport_patch = patch.object(provider, 'http', side_effect=AssertionError('network forbidden'))
                    else:
                        token = self.root/'synthetic-token'
                        token.write_text('offline-placeholder')
                        provider = HostedChatProvider({'BB_MODEL_BASE_URL':'http://127.0.0.1:9999/v1',
                            'BB_MODEL_NAME':'offline-fixture', 'BB_MODEL_TOKEN_FILE':str(token)},
                            self.root/(protocol+policy))
                        seen = []

                        def transport(raw):
                            seen.append(json.loads(raw))
                            return chat_response(arguments='{"summary":"unverified"}')

                        transport_patch = patch.object(provider, 'http', side_effect=transport)
                    with transport_patch:
                        result = AutoRepairClient(self.ctx, provider, delivery_policy=policy, max_builds=1).run()
                    messages = seen[0]['input' if protocol == 'responses' else 'messages']
                    systems = [m['content'] for m in messages if m.get('role') == 'system']
                    self.assertEqual(len(systems), 1)
                    system = systems[0]
                    if policy == 'after_delivery':
                        self.assertIn('after delivery', system)
                        self.assertNotIn('before the next attempt', system)
                        self.assertNotIn('check_build_result invokes', system)
                        self.assertNotIn('Failed candidates and new full log references', system)
                    else:
                        self.assertIn('with this exact candidate hash', system)
                        self.assertIn('In competition mode no complete local build is available', system)
                    self.assertEqual(result['model_status'], 'completed')
                    self.assertEqual(result['build_status'], 'unverified')
                    self.assertEqual(result['candidate_status'], 'unchanged')

    def test_after_delivery_full_and_partial_edits_stay_unverified(self):
        for tool in ('modify_file_tool', 'replace_text_tool'):
            with self.subTest(tool=tool):
                (self.ctx.repo/'README').write_bytes(b'old\n')
                self.ctx.mode = 'development'
                args = {'file_path':'README', 'expected_hash':hashlib.sha256(b'old\n').hexdigest()}
                args.update({'new_content':'new\n'} if tool == 'modify_file_tool'
                            else {'old_text':'old', 'new_text':'new'})
                provider, seen = self.responses([
                    response(call('get_file_content_tool', {'file_path':'README'}, 'read')),
                    response(call('check_build_result', {}, 'check')),
                    response(call(tool, args, 'edit')),
                    response(call('finish', {'summary':'synthetic candidate; unverified'}, 'end'))], tool)
                client = AutoRepairClient(self.ctx, provider, delivery_policy='after_delivery',
                    feedback_backend=lambda _: self.fail('build during Agent forbidden'))
                result = client.run()
                self.assertEqual((self.ctx.repo/'README').read_bytes(), b'new\n')
                self.assertEqual(result['changed_paths'], ['README'])
                self.assertEqual(result['stop_reason'], 'model_finish')
                self.assertEqual(result['build_status'], 'unverified')
                self.assertEqual(result['build_attempts'], 0)
                check = next(e['result'] for e in client.events if e.get('tool') == 'check_build_result')
                self.assertEqual(check['status'], 'unverified')
                self.assertEqual(len(seen), 4)

    def test_missing_evidence_can_finish_without_an_edit(self):
        summary = 'Missing the declaration of the failing symbol; no causal edit supported; unverified.'
        self.ctx.mode = 'development'
        provider, _ = self.responses([
            response(call('get_file_content_tool', {'file_path':'README'}, 'read')),
            response(call('finish', {'summary':summary}, 'end'))])
        client = AutoRepairClient(self.ctx, provider, delivery_policy='after_delivery',
            feedback_backend=lambda _: self.fail('build during Agent forbidden'))
        result = client.run()
        self.assertEqual((self.ctx.repo/'README').read_bytes(), b'old\n')
        self.assertEqual(result['candidate_status'], 'unchanged')
        self.assertEqual(result['candidate_hash'], result['initial_hash'])
        self.assertEqual(result['model_status'], 'completed')
        self.assertEqual(result['build_status'], 'unverified')
        self.assertEqual(result['build_attempts'], 0)
        self.assertEqual(next(e['result']['summary'] for e in client.events if e.get('tool') == 'finish'), summary)
