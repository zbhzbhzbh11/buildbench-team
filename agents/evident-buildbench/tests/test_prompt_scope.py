"""Offline prompt scope and enforcement wiring; not evidence of LLM repair quality."""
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


class PromptScope(unittest.TestCase):
    setUp = fixture.Controller.setUp

    def test_case_facts_reach_both_protocols_without_unrelated_system_scenarios(self):
        for protocol in ('responses', 'hosted_chat'):
            for package_type, recipe, unrelated in (
                    ('deb', 'debian/rules', ('RPM', 'Starter Kit', 'RISC-V')),
                    ('rpm', 'input/fixture.spec', ('Debian', 'Starter Kit', 'RISC-V'))):
                with self.subTest(protocol=protocol, package_type=package_type):
                    self.ctx.raw.update(package_type=package_type, build={'recipe':recipe},
                        patch_policy={'allowed_paths':['debian/**','input/**'],
                                      'forbidden_paths':['manifest.json','config/**']})
                    seen = []

                    def transport(raw):
                        seen.append(json.loads(raw))
                        if protocol == 'responses':
                            return response(call('finish', {'summary':'synthetic, unverified'}, 'end'))
                        return chat_response(arguments='{"summary":"synthetic, unverified"}')

                    label = protocol+'-'+package_type
                    if protocol == 'responses':
                        provider = Provider('offline-placeholder', Ledger(self.root/(label+'-ledger'), 30),
                            self.root/label, transport=transport, retries=0)
                    else:
                        token = self.root/'synthetic-token'
                        token.write_text('offline-placeholder')
                        provider = HostedChatProvider({'BB_MODEL_BASE_URL':'http://127.0.0.1:9999/v1',
                            'BB_MODEL_NAME':'offline-fixture', 'BB_MODEL_TOKEN_FILE':str(token)}, self.root/label)
                        provider.http = transport
                    with patch('socket.create_connection', side_effect=AssertionError('network forbidden')):
                        result = AutoRepairClient(self.ctx, provider, delivery_policy='after_delivery').run()
                    messages = seen[0]['input' if protocol == 'responses' else 'messages']
                    system = next(m['content'] for m in messages if m.get('role') == 'system')
                    facts = json.loads(next(m['content'] for m in messages if m.get('role') == 'user'))
                    self.assertEqual(facts['package_type'], package_type)
                    self.assertEqual(facts['build_recipe'], recipe)
                    self.assertEqual(facts['source_arch'], self.ctx.source_arch)
                    self.assertEqual(facts['target_arch'], self.ctx.target_arch)
                    self.assertEqual(facts['patch_policy'], self.ctx.raw['patch_policy'])
                    for scenario in unrelated:
                        self.assertNotIn(scenario, system)
                    self.assertEqual(result['candidate_status'], 'unchanged')
                    self.assertEqual(result['build_status'], 'unverified')
                    self.assertEqual(result['build_attempts'], 0)

    def test_allowed_package_build_edit_keeps_validator_files_frozen(self):
        (self.ctx.repo/'debian').mkdir()
        recipe = self.ctx.repo/'debian/rules'
        recipe.write_bytes(b'before\n')
        (self.ctx.repo/'config').mkdir()
        validator = self.ctx.repo/'config/validator.json'
        validator.write_bytes(b'{"locked":true}\n')
        self.ctx.raw.update(package_type='deb', build={'recipe':'debian/rules'},
            patch_policy={'allowed_paths':['debian/**'], 'forbidden_paths':['config/**']})
        provider = fixture.Sequence([
            response(call('modify_file_tool', {'file_path':'config/validator.json',
                'expected_hash':hashlib.sha256(validator.read_bytes()).hexdigest(),
                'new_content':'{"locked":false}\n'}, 'forbidden')),
            response(call('modify_file_tool', {'file_path':'debian/rules',
                'expected_hash':hashlib.sha256(b'before\n').hexdigest(),
                'new_content':'after\n'}, 'allowed')),
            response(call('finish', {'summary':'synthetic package edit; unverified'}, 'end'))])
        result = AutoRepairClient(self.ctx, provider, delivery_policy='after_delivery',
            feedback_backend=lambda _:self.fail('unexpected build')).run()
        self.assertEqual(validator.read_bytes(), b'{"locked":true}\n')
        self.assertEqual(recipe.read_bytes(), b'after\n')
        rejected = json.loads(next(x['output'] for x in provider.requests[1]
            if x.get('type') == 'function_call_output' and x['call_id'] == 'forbidden'))
        self.assertFalse(rejected['success'])
        self.assertIn('patch_policy_write_forbidden', rejected['reason'])
        self.assertEqual(result['changed_paths'], ['debian/rules'])
        self.assertEqual(result['build_status'], 'unverified')
        self.assertEqual(result['build_attempts'], 0)
