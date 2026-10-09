"""Offline provider configuration contracts; no credentials or network are read.

Failures detect wrong URLs, vendor credential crossover, ignored parameters,
lost reasoning history, or an unbounded thinking reservation. Fixtures are
synthetic and do not prove that a hosted model accepts the requests.
"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'baselines/paper-fullfile'))
from src.capabilities import BASES, Capabilities, endpoint
from src.main import model_settings
from src.provider import Provider


FIXTURE_MODEL = 'explicit-fixture-model'
PREFIXES = {'openai': 'OPENAI', 'deepseek': 'DEEPSEEK', 'qwen': 'QWEN', 'longcat': 'LONGCAT'}


def profile(vendor='openai', protocol='responses', mode='native', model=FIXTURE_MODEL, **kwargs):
    if vendor == 'qwen' and model == FIXTURE_MODEL:
        params = kwargs.get('parameters', {})
        if 'enable_thinking' not in params and 'enable_thinking' not in params.get('extra_body', {}):
            kwargs['parameters'] = {'enable_thinking': False, **params}
    return Capabilities(vendor, protocol, mode, model, BASES.get(vendor, BASES['longcat']), **kwargs)


def provider(vendor='openai', protocol='responses', mode='native', parameters=None, model=FIXTURE_MODEL):
    if vendor == 'qwen' and model == FIXTURE_MODEL:
        params = parameters or {}
        if 'enable_thinking' not in params and 'enable_thinking' not in params.get('extra_body', {}):
            parameters = {'enable_thinking': False, **params}
    return Provider(BASES[vendor], 'synthetic-offline-key', model, provider_id=vendor,
                    protocol=protocol, mode=mode, parameters=parameters or {})


class ProviderURLContracts(unittest.TestCase):
    def test_each_provider_serializes_the_exact_rest_operation_url(self):
        cases = [('openai', 'responses', 'https://api.openai.com/v1/responses'),
                 ('openai', 'chat_completions', 'https://api.openai.com/v1/chat/completions'),
                 ('deepseek', 'responses', 'https://api.deepseek.com/responses'),
                 ('deepseek', 'chat_completions', 'https://api.deepseek.com/chat/completions'),
                 ('qwen', 'chat_completions', 'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions'),
                 ('longcat', 'chat_completions', 'https://api.longcat.chat/openai/v1/chat/completions')]
        for vendor, protocol, expected in cases:
            for base in (BASES[vendor], BASES[vendor] + '/'):
                with self.subTest(vendor=vendor, protocol=protocol, base=base):
                    self.assertEqual(endpoint(base, vendor, protocol), expected)
                    self.assertEqual(profile(vendor, protocol).url, expected)

    def test_openai_root_adds_one_v1(self):
        self.assertEqual(endpoint('https://api.openai.com/', 'openai', 'responses'),
                         'https://api.openai.com/v1/responses')

    def test_qwen_region_and_workspace_are_preserved(self):
        for region in ('cn-beijing', 'ap-southeast-1', 'us-east-1', 'eu-central-1',
                       'ap-northeast-1', 'cn-hongkong'):
            base = f'https://fixture-workspace.{region}.maas.aliyuncs.com/compatible-mode/v1'
            with self.subTest(region=region):
                self.assertEqual(endpoint(base, 'qwen', 'chat_completions'), base + '/chat/completions')

    def test_operation_in_base_and_repeated_v1_are_rejected(self):
        for vendor, protocol in (('openai', 'responses'), ('deepseek', 'responses'),
                                 ('qwen', 'chat_completions'), ('longcat', 'chat_completions')):
            for suffix in ('/responses', '/chat/completions', '/v1/v1'):
                with self.subTest(vendor=vendor, suffix=suffix):
                    with self.assertRaises(ValueError):
                        endpoint(BASES[vendor] + suffix, vendor, protocol)

    def test_wrong_qwen_and_longcat_base_paths_are_rejected(self):
        for vendor, base in (('qwen', 'https://dashscope.aliyuncs.com/v1'),
                             ('qwen', 'https://dashscope.aliyuncs.com'),
                             ('longcat', 'https://api.longcat.chat/v1'),
                             ('longcat', 'https://api.longcat.chat')):
            with self.subTest(vendor=vendor, base=base):
                with self.assertRaises(ValueError):
                    endpoint(base, vendor, 'chat_completions')

    def test_credential_query_fragment_and_remote_http_in_base_are_rejected(self):
        for base in ('https://name:secret@fixture.invalid/v1', 'https://fixture.invalid/v1?key=secret',
                     'https://fixture.invalid/v1#secret', 'http://fixture.invalid/v1', '/v1'):
            with self.subTest(base=base):
                with self.assertRaises(ValueError):
                    endpoint(base, 'openai', 'responses')

    def test_endpoint_never_guesses_an_unknown_protocol(self):
        with self.assertRaises(ValueError):
            endpoint(BASES['openai'], 'openai', 'unknown_protocol')


class CredentialBindingContracts(unittest.TestCase):
    @staticmethod
    def environment(vendor):
        prefix = PREFIXES[vendor]
        return {'BB_FULLFILE_PROVIDER': vendor, prefix + '_MODEL': FIXTURE_MODEL,
                prefix + '_API_KEY': 'synthetic-' + vendor + '-key'}

    def test_provider_must_be_explicit_even_with_complete_generic_overrides(self):
        env = {'BB_FULLFILE_BASE_URL': BASES['openai'], 'BB_FULLFILE_MODEL': FIXTURE_MODEL,
               'BB_FULLFILE_API_KEY': 'synthetic-explicit-key'}
        with self.assertRaises(ValueError):
            model_settings(env)

    def test_four_vendors_use_their_own_model_key_and_default_base(self):
        for vendor in PREFIXES:
            with self.subTest(vendor=vendor):
                self.assertEqual(model_settings(self.environment(vendor)),
                                 (BASES[vendor], FIXTURE_MODEL, 'synthetic-' + vendor + '-key'))

    def test_provider_specific_base_is_honored(self):
        for vendor in PREFIXES:
            env = self.environment(vendor)
            env[PREFIXES[vendor] + '_BASE_URL'] = BASES[vendor] + '/'
            with self.subTest(vendor=vendor):
                self.assertEqual(model_settings(env)[0], BASES[vendor] + '/')

    def test_fullfile_overrides_take_precedence_for_the_selected_vendor(self):
        for vendor in PREFIXES:
            env = self.environment(vendor)
            env.update(BB_FULLFILE_BASE_URL=BASES[vendor], BB_FULLFILE_MODEL='explicit-override-model',
                       BB_FULLFILE_API_KEY='synthetic-override-key')
            with self.subTest(vendor=vendor):
                self.assertEqual(model_settings(env),
                                 (BASES[vendor], 'explicit-override-model', 'synthetic-override-key'))

    def test_partial_fullfile_overrides_still_bind_remaining_fields_to_selected_vendor(self):
        env = self.environment('qwen')
        env['BB_FULLFILE_MODEL'] = 'explicit-override-model'
        self.assertEqual(model_settings(env), (BASES['qwen'], 'explicit-override-model', 'synthetic-qwen-key'))

    def test_meituan_alias_uses_longcat_credentials(self):
        env = self.environment('longcat')
        env['BB_FULLFILE_PROVIDER'] = 'meituan'
        self.assertEqual(model_settings(env), (BASES['longcat'], FIXTURE_MODEL, 'synthetic-longcat-key'))
        self.assertEqual(profile('meituan', 'chat_completions').provider, 'longcat')

    def test_other_vendor_and_shared_api_keys_never_fill_a_missing_key(self):
        for vendor in PREFIXES:
            env = self.environment(vendor)
            del env[PREFIXES[vendor] + '_API_KEY']
            env.update(API_KEY='synthetic-shared-key', OPENAI_API_KEY='synthetic-other-key',
                       BB_DEV_MODEL_API_KEY='synthetic-legacy-key')
            if vendor == 'openai':
                del env['OPENAI_API_KEY']
                del env['BB_DEV_MODEL_API_KEY']
            with self.subTest(vendor=vendor):
                with self.assertRaises(ValueError):
                    model_settings(env)

    def test_generic_api_key_never_fills_even_openai_credentials(self):
        with self.assertRaises(ValueError):
            model_settings({'BB_FULLFILE_PROVIDER': 'openai', 'OPENAI_MODEL': FIXTURE_MODEL,
                            'API_KEY': 'synthetic-shared-key'})

    def test_legacy_dev_fallback_is_only_allowed_for_explicit_openai(self):
        legacy = {'BB_DEV_MODEL_BASE_URL': BASES['openai'], 'BB_DEV_MODEL_NAME': FIXTURE_MODEL,
                  'BB_DEV_MODEL_API_KEY': 'synthetic-legacy-key'}
        self.assertEqual(model_settings({'BB_FULLFILE_PROVIDER': 'openai', **legacy}),
                         (BASES['openai'], FIXTURE_MODEL, 'synthetic-legacy-key'))
        for vendor in ('deepseek', 'qwen', 'longcat', 'meituan'):
            with self.subTest(vendor=vendor):
                with self.assertRaises(ValueError):
                    model_settings({'BB_FULLFILE_PROVIDER': vendor, **legacy})

    def test_model_and_key_cannot_be_blank_or_implicitly_selected(self):
        for missing in ('MODEL', 'API_KEY'):
            for value in (None, '', '   '):
                env = self.environment('deepseek')
                if value is None:
                    del env['DEEPSEEK_' + missing]
                else:
                    env['DEEPSEEK_' + missing] = value
                with self.subTest(missing=missing, value=value):
                    with self.assertRaises(ValueError):
                        model_settings(env)

    def test_unknown_vendor_is_rejected_even_with_full_overrides(self):
        env = {'BB_FULLFILE_PROVIDER': 'unknown', 'BB_FULLFILE_BASE_URL': BASES['openai'],
               'BB_FULLFILE_MODEL': FIXTURE_MODEL, 'BB_FULLFILE_API_KEY': 'synthetic-key'}
        with self.assertRaises(ValueError):
            model_settings(env)


class CapabilityParameterContracts(unittest.TestCase):
    def test_mode_specific_flags_cannot_be_silently_ignored(self):
        for mode, parameters in [('native', {'json_format': True}), ('json', {'strict': True})]:
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                profile(mode=mode, parameters=parameters)
    def test_qwen_missing_thinking_configuration_never_means_zero_reasoning(self):
        with self.assertRaisesRegex(ValueError, 'qwen_thinking_mode_must_be_explicit'):
            Capabilities('qwen', 'chat_completions', 'native', 'unknown-model', BASES['qwen'])
    def test_explicit_model_and_positive_integer_resource_limits_are_required(self):
        for kwargs in ({'model': ''}, {'model': '   '}, {'timeout': True}, {'timeout': 1.5},
                       {'timeout': 0}, {'timeout': 181}, {'output_limit': 0}, {'output_limit': -1},
                       {'output_limit': True}, {'context_tokens': 0}, {'context_tokens': -1}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    profile(**kwargs)

    def test_unimplemented_routes_and_modes_are_not_guessed(self):
        for vendor in ('qwen', 'longcat'):
            with self.subTest(vendor=vendor):
                with self.assertRaises(ValueError):
                    profile(vendor, 'responses')
        for protocol, mode in (('messages', 'native'), ('responses', 'automatic')):
            with self.subTest(protocol=protocol, mode=mode):
                with self.assertRaises(ValueError):
                    profile(protocol=protocol, mode=mode)

    def test_openai_models_documented_as_responses_only_reject_native_chat(self):
        for model in ('gpt-6-astra', 'gpt-6.1-sol'):
            with self.subTest(model=model):
                with self.assertRaises(ValueError):
                    profile('openai', 'chat_completions', model=model)

    def test_defaults_do_not_send_sampling_json_or_required_to_every_model(self):
        for vendor, protocol in (('openai', 'responses'), ('openai', 'chat_completions'),
                                 ('deepseek', 'responses'), ('deepseek', 'chat_completions'),
                                 ('qwen', 'chat_completions'), ('longcat', 'chat_completions')):
            with self.subTest(vendor=vendor, protocol=protocol):
                body = json.loads(json.dumps(provider(vendor, protocol).payload('prompt', [], 100)))
                self.assertEqual(body['model'], FIXTURE_MODEL)
                self.assertEqual(body['tool_choice'], 'auto')
                self.assertNotIn('temperature', body)
                self.assertNotIn('response_format', body)
                self.assertNotIn('text', body)
                self.assertNotIn('extra_body', body)
                self.assertFalse(body['stream'])

    def test_wrong_output_names_and_undeclared_parameters_fail_before_request(self):
        cases = [('deepseek', 'chat_completions', {'output_parameter': 'max_completion_tokens'}),
                 ('longcat', 'chat_completions', {'output_parameter': 'max_completion_tokens'}),
                 ('openai', 'responses', {'output_parameter': 'max_tokens'}),
                 ('deepseek', 'responses', {'thinking': {'type': 'enabled'}}),
                 ('deepseek', 'responses', {'reasoning_effort': 'high'}),
                 ('deepseek', 'responses', {'parallel_tool_calls': False}),
                 ('deepseek', 'chat_completions', {'parallel_tool_calls': False}),
                 ('qwen', 'chat_completions', {'thinking': {'type': 'enabled'}}),
                 ('longcat', 'chat_completions', {'enable_thinking': True})]
        cases += [(v, p, {'temperature': 0}) for v, p in
                  [('openai', 'responses'), ('deepseek', 'responses'), ('qwen', 'chat_completions'),
                   ('longcat', 'chat_completions')]]
        for vendor, protocol, parameters in cases:
            with self.subTest(vendor=vendor, protocol=protocol, parameters=parameters):
                with self.assertRaises(ValueError):
                    profile(vendor, protocol, parameters=parameters)

    def test_profile_tool_choice_is_conservative_and_explicit(self):
        for vendor, protocol in (('openai', 'responses'), ('deepseek', 'responses'),
                                 ('deepseek', 'chat_completions'), ('qwen', 'chat_completions'),
                                 ('longcat', 'chat_completions')):
            for choice in ('required', 'none', {'type': 'function', 'function': {'name': 'read_file'}}):
                with self.subTest(vendor=vendor, protocol=protocol, choice=choice):
                    with self.assertRaises(ValueError):
                        profile(vendor, protocol, parameters={'tool_choice': choice})

    def test_unverified_strict_and_json_format_do_not_claim_support(self):
        for vendor, protocol in (('deepseek', 'responses'), ('deepseek', 'chat_completions'),
                                 ('qwen', 'chat_completions'), ('longcat', 'chat_completions')):
            for flag in ('strict', 'json_format'):
                with self.subTest(vendor=vendor, protocol=protocol, flag=flag):
                    with self.assertRaises(ValueError):
                        profile(vendor, protocol, parameters={flag: True})
        for flag in ('strict', 'json_format'):
            with self.subTest(flag=flag):
                with self.assertRaises(ValueError):
                    profile(parameters={flag: 'true'})

    def test_openai_strict_tools_have_closed_required_schema(self):
        for protocol in ('responses', 'chat_completions'):
            p = provider('openai', protocol, parameters={'strict': True})
            body = json.loads(json.dumps(p.payload('prompt', [], 100)))
            for tool in body['tools']:
                function = tool if protocol == 'responses' else tool['function']
                self.assertTrue(function['strict'])
                schema = function['parameters']
                self.assertFalse(schema['additionalProperties'])
                self.assertEqual(set(schema['required']), set(schema['properties']))

    def test_strict_nullable_optional_fields_do_not_hide_unknown_keys(self):
        p = provider('openai', 'responses', parameters={'strict': True})
        raw = {'status': 'completed', 'output': [{'type': 'function_call', 'call_id': 'r',
               'name': 'read_file', 'arguments': '{"path":"debian/rules","extra":null}'}]}
        self.assertEqual(p.parse(raw).calls[0].error, 'invalid_tool_parameters')
        raw['output'][0]['arguments'] = '{"path":"debian/rules","offset":null,"limit":null}'
        self.assertEqual(p.parse(raw).calls[0].decision, {'action': 'read_file', 'path': 'debian/rules'})

    def test_extra_body_is_flattened_only_after_validation(self):
        p = provider('qwen', 'chat_completions', parameters={'extra_body': {
            'enable_thinking': True, 'thinking_budget': 128, 'parallel_tool_calls': False}})
        body = json.loads(json.dumps(p.payload('prompt', [], 100)))
        self.assertTrue(body['enable_thinking'])
        self.assertEqual(body['thinking_budget'], 128)
        self.assertNotIn('extra_body', body)
        for parameters in ({'extra_body': {'unknown': True}}, {'extra_body': []},
                           {'enable_thinking': False, 'extra_body': {'enable_thinking': True}}):
            with self.subTest(parameters=parameters):
                with self.assertRaises(ValueError):
                    profile('qwen', 'chat_completions', parameters=parameters)

    def test_deepseek_responses_effort_is_the_thinking_switch(self):
        for effort in ('none', 'low', 'high', 'max'):
            with self.subTest(effort=effort):
                body = provider('deepseek', 'responses', parameters={'reasoning': {'effort': effort}}).payload('p', [], 100)
                self.assertEqual(body['reasoning'], {'effort': effort})
                self.assertNotIn('thinking', body)
                self.assertNotIn('reasoning_effort', body)
                self.assertNotIn('parallel_tool_calls', body)
                self.assertNotIn('include', body)
                self.assertNotIn('store', body)
        for reasoning in ({}, {'effort': 'unbounded'}, {'effort': 'high', 'unknown': 1}):
            with self.subTest(reasoning=reasoning):
                with self.assertRaises(ValueError):
                    profile('deepseek', 'responses', parameters={'reasoning': reasoning})

    def test_longcat_thinking_is_an_explicit_object_and_capabilities_stay_pending(self):
        for thinking in ('enabled', 'disabled'):
            p = provider('longcat', 'chat_completions', parameters={'thinking': {'type': thinking}})
            body = json.loads(json.dumps(p.payload('p', [], 100)))
            self.assertEqual(body['thinking'], {'type': thinking})
            self.assertEqual(body['max_tokens'], 100)
            public = p.capabilities.public()
            self.assertEqual(public['native_protocol_evidence'], 'hosted_schema_pending')
            self.assertEqual(public['real_interface_validation'], 'not_run')
            self.assertEqual(public['real_repair_validation'], 'not_run')
        for thinking in (True, 'enabled', {'type': 'adaptive'}, {'type': 'enabled', 'budget': 100}):
            with self.subTest(thinking=thinking):
                with self.assertRaises(ValueError):
                    profile('longcat', 'chat_completions', parameters={'thinking': thinking})

    def test_qwen_answer_only_limit_requires_a_separate_reasoning_reservation(self):
        with self.assertRaises(ValueError):
            profile('qwen', 'chat_completions', model='qwen3-max', parameters={'enable_thinking': True})
        cap = profile('qwen', 'chat_completions', model='qwen3-max', output_limit=1000,
                      parameters={'enable_thinking': True, 'thinking_budget': 500})
        self.assertEqual(cap.output_parameter, 'max_tokens')
        self.assertEqual(cap.reasoning_reservation, 500)
        for budget in (0, -1, True, 1001, 1.5):
            with self.subTest(budget=budget):
                with self.assertRaises(ValueError):
                    profile('qwen', 'chat_completions', output_limit=1000,
                            parameters={'enable_thinking': True, 'thinking_budget': budget})

    def test_qwen_complete_output_limit_is_model_specific_and_reserves_rounding(self):
        with self.assertRaises(ValueError):
            profile('qwen', 'chat_completions', model='qwen3-max',
                    parameters={'output_parameter': 'max_completion_tokens'})
        cap = profile('qwen', 'chat_completions', model='qwen3.7-max',
                      parameters={'output_parameter': 'max_completion_tokens', 'enable_thinking': True})
        self.assertEqual(cap.reasoning_reservation, 10)
        with self.assertRaises(ValueError):
            profile('qwen', 'chat_completions', model='qwen3.8-max')
        self.assertFalse(profile('qwen', 'chat_completions', model='qwen3.8-max',
                                 parameters={'enable_thinking': False}).parameters['enable_thinking'])

    def test_requested_output_cannot_silently_raise_the_profile_limit(self):
        p = provider('openai', 'responses')
        for output in (0, -1, 16001, True, 1.5):
            with self.subTest(output=output):
                with self.assertRaises(ValueError):
                    p.payload('p', [], output)

    def test_reasoning_history_fields_survive_the_serialized_next_request(self):
        for vendor in ('deepseek', 'qwen'):
            p = provider(vendor, 'chat_completions')
            raw = {'choices': [{'finish_reason': 'tool_calls', 'message': {
                'role': 'assistant', 'content': None, 'reasoning_content': 'synthetic-thought',
                'private_sdk_extra': 'do-not-forward', 'tool_calls': [{'id': 'call-r', 'type': 'function',
                'function': {'name': 'read_file', 'arguments': '{"path":"debian/rules"}'}}]}}]}
            batch = p.parse(raw)
            history = []
            p.feedback(history, batch, [{'ok': True, 'result': {'content': 'old\n'}}])
            body = json.loads(json.dumps(p.payload('p', history, 100)))
            with self.subTest(vendor=vendor):
                assistant = body['messages'][1]
                self.assertEqual(assistant['reasoning_content'], 'synthetic-thought')
                self.assertNotIn('private_sdk_extra', assistant)
                self.assertEqual(body['messages'][2]['tool_call_id'], assistant['tool_calls'][0]['id'])

    def test_deepseek_native_no_action_correction_keeps_required_reasoning_history(self):
        p = provider('deepseek', 'chat_completions')
        batch = p.parse({'choices': [{'finish_reason': 'stop', 'message': {'role': 'assistant',
                        'content': '', 'reasoning_content': 'synthetic-no-action-thought'}}]})
        history = []
        p.feedback(history, batch, [], correction='no_action')
        body = json.loads(json.dumps(p.payload('p', history, 100)))
        assistants = [m for m in body['messages'] if m.get('role') == 'assistant']
        self.assertEqual(len(assistants), 1)
        self.assertEqual(assistants[0]['reasoning_content'], 'synthetic-no-action-thought')
        self.assertFalse(any(m.get('role') == 'tool' for m in body['messages']))

    def test_responses_preserves_only_supplier_supported_reasoning_fields(self):
        for vendor in ('openai', 'deepseek'):
            p = provider(vendor, 'responses')
            batch = p.parse({'status': 'completed', 'output': [
                {'type': 'reasoning', 'id': 'reasoning-r', 'summary': [],
                 'content': [{'type': 'reasoning_text', 'text': 'synthetic-thought'}],
                 'encrypted_content': 'synthetic-opaque', 'private_sdk_extra': 'do-not-forward'},
                {'type': 'function_call', 'call_id': 'call-r', 'name': 'read_file',
                 'arguments': '{"path":"debian/rules"}'}]})
            history = []
            p.feedback(history, batch, [{'ok': True}])
            item = json.loads(json.dumps(p.payload('p', history, 100)))['input'][0]
            with self.subTest(vendor=vendor):
                self.assertEqual(item['content'][0]['text'], 'synthetic-thought')
                self.assertNotIn('private_sdk_extra', item)
                if vendor == 'openai':
                    self.assertEqual(item['encrypted_content'], 'synthetic-opaque')
                else:
                    self.assertNotIn('encrypted_content', item)
                    self.assertNotIn('summary', item)


if __name__ == '__main__':
    unittest.main()
