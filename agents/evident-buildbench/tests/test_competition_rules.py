"""Mandatory rule asset delivery and fail-closed assembly, not semantic compliance."""
import json
import pathlib
import unittest
from unittest.mock import patch

import test_controller as fixture
from test_controller import call, response
from test_hosted_chat import chat_response
from src.budget import Ledger
from src.controller import AutoRepairClient
from src.hosted_chat import HostedChatProvider
from src.provider import Provider
import src.controller as controller


class CompetitionRules(unittest.TestCase):
    setUp = fixture.Controller.setUp

    def test_complete_rules_reach_all_protocol_policy_and_knowledge_combinations(self):
        for protocol in ('responses', 'hosted_chat'):
            for policy in ('after_delivery', 'synchronous_feedback'):
                for enabled in (False, True):
                    with self.subTest(protocol=protocol, policy=policy, knowledge=enabled):
                        label = protocol + policy + str(enabled)
                        seen = []

                        def transport(raw):
                            seen.append(json.loads(raw))
                            if protocol == 'responses':
                                return response(call('finish', {'summary':'unverified'}, 'end'))
                            return chat_response(arguments='{"summary":"unverified"}')

                        self.ctx.mode = 'development' if protocol == 'responses' else 'competition'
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
                            result = AutoRepairClient(self.ctx, provider, delivery_policy=policy,
                                knowledge_enabled=enabled, max_builds=1).run()
                        messages = seen[0]['input' if protocol == 'responses' else 'messages']
                        systems = [x['content'] for x in messages if x.get('role') == 'system']
                        self.assertEqual(len(systems), 1)
                        system = systems[0]
                        self.assertIn('Competition rules (mandatory):', system)
                        rules = pathlib.Path(controller.__file__).with_name('competition_rules.txt').read_text(encoding='utf8').strip()
                        self.assertTrue(rules)
                        self.assertEqual(system.count(rules), 1)
                        self.assertNotIn('{{competition_rules}}', system)
                        self.assertEqual('On-demand knowledge' in system, enabled)
                        self.assertEqual(result['build_attempts'], 0)
                        self.assertEqual(result['build_status'], 'unverified')

    def test_missing_or_empty_rules_fail_before_a_model_request(self):
        original = pathlib.Path.read_text
        for missing in (True, False):
            with self.subTest(missing=missing):
                provider = fixture.Sequence([response(call('finish', {'summary':'unverified'}))])
                client = AutoRepairClient(self.ctx, provider, delivery_policy='after_delivery')

                def read(path, *args, **kwargs):
                    if path.name == 'competition_rules.txt':
                        if missing:
                            raise FileNotFoundError('synthetic missing rules')
                        return ' \n\t'
                    return original(path, *args, **kwargs)

                with patch.object(pathlib.Path, 'read_text', new=read):
                    with self.assertRaisesRegex(ValueError, 'mandatory_competition_rules'):
                        client.run()
                self.assertEqual(provider.requests, [])

    def test_missing_or_duplicate_rule_slot_fails_before_a_model_request(self):
        original = pathlib.Path.read_text
        for replacement in ('', '{{competition_rules}}\n{{competition_rules}}'):
            with self.subTest(replacement=replacement):
                provider = fixture.Sequence([response(call('finish', {'summary':'unverified'}))])
                client = AutoRepairClient(self.ctx, provider, delivery_policy='after_delivery')

                def read(path, *args, **kwargs):
                    text = original(path, *args, **kwargs)
                    return text.replace('{{competition_rules}}', replacement) if path.name == 'prompt.txt' else text

                with patch.object(pathlib.Path, 'read_text', new=read):
                    with self.assertRaisesRegex(ValueError, 'mandatory_competition_rules'):
                        client.run()
                self.assertEqual(provider.requests, [])

    def test_missing_or_duplicate_prohibition_fails_before_a_model_request(self):
        original = pathlib.Path.read_text
        for duplicate in (False, True):
            with self.subTest(duplicate=duplicate):
                provider = fixture.Sequence([response(call('finish', {'summary':'unverified'}))])
                client = AutoRepairClient(self.ctx, provider, delivery_policy='after_delivery')

                def read(path, *args, **kwargs):
                    text = original(path, *args, **kwargs)
                    if path.name == 'competition_rules.txt':
                        lines = text.splitlines()
                        changed = []
                        for line in lines:
                            if line.startswith('3. '):
                                line = line.replace('3. ', '2. ', 1) if duplicate else ''
                            changed.append(line)
                        return '\n'.join(changed)
                    return text

                with patch.object(pathlib.Path, 'read_text', new=read):
                    with self.assertRaisesRegex(ValueError, 'mandatory_competition_rules'):
                        client.run()
                self.assertEqual(provider.requests, [])
