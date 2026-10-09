"""Offline wire contracts: real Provider/controller/files, fake HTTP boundary only."""
import copy
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'baselines/paper-fullfile'))
from src.provider import Provider
from src.core import run
from src.main import model_settings


def call(name, arguments=None, cid='a'):
    return {'type': 'function_call', 'call_id': cid, 'name': name,
            'arguments': arguments if isinstance(arguments, str) else json.dumps(arguments or {})}


def envelope(calls=None, text=None, protocol='responses', tokens=(20, 10), status='completed', reasoning=None):
    usage = ({'input_tokens': tokens[0], 'output_tokens': tokens[1],
              'input_tokens_details': {'cached_tokens': 4},
              'output_tokens_details': {'reasoning_tokens': 2}} if protocol == 'responses' else
             {'prompt_tokens': tokens[0], 'completion_tokens': tokens[1],
              'prompt_cache_hit_tokens': 4, 'completion_tokens_details': {'reasoning_tokens': 2}})
    if protocol == 'responses':
        output = copy.deepcopy(calls or [])
        if text is not None:
            output.append({'type': 'message', 'role': 'assistant', 'content': [{'type': 'output_text', 'text': text}]})
        if reasoning:
            output.insert(0, {'type': 'reasoning', 'id': 'rs_1', 'summary': [], 'encrypted_content': reasoning})
        return {'id': 'resp_fixture', 'model': 'fixture-model', 'status': status, 'output': output, 'usage': usage}
    message = {'role': 'assistant', 'content': text}
    if calls:
        message['tool_calls'] = [{'id': c['call_id'], 'type': 'function',
                                  'function': {'name': c['name'], 'arguments': c['arguments']}} for c in calls]
    if reasoning:
        message['reasoning_content'] = reasoning
    return {'id': 'chat_fixture', 'model': 'fixture-model', 'choices': [{'message': message,
            'finish_reason': 'length' if status != 'completed' else ('tool_calls' if calls else 'stop')}], 'usage': usage}


class Wire:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.requests = []
        self.timeouts = []

    def open(self, request, timeout):
        self.requests.append({'url': request.full_url, 'payload': json.loads(request.data)})
        self.timeouts.append(timeout)
        reply = next(self.replies)
        if isinstance(reply, Exception):
            raise reply
        return io.BytesIO(json.dumps(reply, ensure_ascii=False).encode())


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in ('input', 'work/repo/debian', 'output'):
            (self.root / name).mkdir(parents=True, exist_ok=True)
        (self.root / 'input/case.json').write_text(json.dumps({'case_id': 'offline', 'platform': {
            'source_arch': 'x86_64', 'target_arch': 'aarch64'}}), encoding='utf-8')
        (self.root / 'input/initial-build.log').write_text('build failed\n', encoding='utf-8')
        self.file = self.root / 'work/repo/debian/rules'
        self.file.write_bytes(b'old\n')
        (self.root / 'work/repo/debian/control').write_text('control\n', encoding='utf-8')

    def provider(self, replies, protocol='responses', mode='native', provider_id='openai', **kwargs):
        # Before implementation use the old API, so RED reproduces its actual behavior.
        import inspect
        if 'provider_id' in inspect.signature(Provider).parameters:
            if provider_id == 'qwen':
                kwargs['parameters'] = {'enable_thinking': False, **kwargs.get('parameters', {})}
            bases = {'openai': 'https://api.openai.com/v1', 'deepseek': 'https://api.deepseek.com',
                     'qwen': 'https://dashscope.aliyuncs.com/compatible-mode/v1',
                     'longcat': 'https://api.longcat.chat/openai/v1'}
            p = Provider(bases[provider_id], 'offline-key', 'explicit-fixture-model', protocol=protocol,
                         provider_id=provider_id, mode=mode, diagnostic_dir=self.root / 'output', **kwargs)
        else:
            p = Provider('https://example.invalid/v1', 'offline-key', 'explicit-fixture-model',
                         protocol=protocol, native_tools=mode == 'native', diagnostic_dir=self.root / 'output')
        p.opener = Wire(replies)
        return p

    def execute(self, replies, **kwargs):
        p = self.provider(replies, **{k: kwargs.pop(k) for k in list(kwargs)
                         if k in ('protocol', 'mode', 'provider_id', 'parameters')})
        result = run(self.root, p, p.model, 'Repair {source_arch} to {target_arch}.',
                     max_rounds=kwargs.pop('max_rounds', 12), max_tokens=kwargs.pop('max_tokens', 80000),
                     **kwargs)
        return result, p.opener.requests

    @staticmethod
    def results(request, protocol='responses'):
        history = request['payload']['input' if protocol == 'responses' else 'messages']
        return [x for x in history if x.get('type') == 'function_call_output' or x.get('role') == 'tool']

    def test_native_read_write_finish_preserves_ids_and_candidate_only(self):
        r, req = self.execute([envelope([call('read_file', {'path': 'debian/rules'}, 'r')], reasoning='opaque'),
                              envelope([call('write_file', {'path': 'debian/rules', 'content': 'new\n'}, 'w')]),
                              envelope([call('finish', {'message': 'candidate'}, 'f')])])
        self.assertEqual(self.file.read_text(), 'new\n')
        self.assertEqual(r['baseline_status'], 'unverified_patch')
        self.assertEqual(r['build_result'], 'not_run')
        self.assertEqual(self.results(req[1])[0]['call_id'], 'r')
        self.assertEqual(req[1]['payload']['input'][1]['type'], 'reasoning')
        self.assertEqual(req[1]['payload']['input'][1]['encrypted_content'], 'opaque')
        self.assertEqual(r['usage']['total_tokens'], 90)

    def test_two_read_calls_both_return_and_invalid_later_keeps_first(self):
        for invalid in (False, True):
            with self.subTest(invalid=invalid):
                self.file.write_bytes(b'old\n')
                r, req = self.execute([envelope([call('read_file', {'path': 'debian/rules'}, 'one'),
                                   call('read_file', {'path': 3} if invalid else {'path': 'debian/control'}, 'two')]),
                                   envelope([call('finish', {}, 'end')])])
                outputs = self.results(req[1])
                self.assertEqual([x['call_id'] for x in outputs], ['one', 'two'])
                self.assertEqual(json.loads(outputs[0]['output'])['result']['content'], 'old\n')
                self.assertEqual(json.loads(outputs[1]['output'])['ok'], not invalid)
                self.assertEqual(r['usage']['total_tokens'], 60)

    def test_unpairable_ids_correct_twice_without_side_effects(self):
        for ids in ((None, 'x'), ('dup', 'dup')):
            with self.subTest(ids=ids):
                bad = envelope([call('write_file', {'path': 'debian/rules', 'content': 'bad'}, ids[0]),
                                call('read_file', {'path': 'debian/rules'}, ids[1])])
                r, req = self.execute([bad, bad, bad])
                self.assertEqual(self.file.read_text(), 'old\n')
                self.assertEqual(r['error'], 'format_corrections_exhausted')
                self.assertEqual(r['usage']['model_calls'], 3)
                self.assertEqual(self.results(req[1]), [])
                self.assertTrue(any(x.get('role') == 'user' and 'correction' in x.get('content', '')
                                    for x in req[1]['payload']['input']))

    def test_batch_read_does_not_authorize_blind_write(self):
        r, req = self.execute([envelope([call('read_file', {'path': 'debian/rules'}, 'r'),
                           call('write_file', {'path': 'debian/rules', 'content': 'bad'}, 'w')]),
                           envelope([call('finish', {}, 'f')])])
        self.assertEqual(self.file.read_text(), 'old\n')
        feedback = json.loads(self.results(req[1])[1]['output'])
        self.assertFalse(feedback['ok'])
        self.assertEqual(feedback['error'], 'read_before_write_required')

    def test_conflict_and_finish_mix_reject_writes_with_paired_receipts(self):
        for calls in ([call('write_file', {'path': 'debian/rules', 'content': 'a'}, 'a'),
                       call('write_file', {'path': 'debian/rules', 'content': 'b'}, 'b')],
                      [call('write_file', {'path': 'debian/rules', 'content': 'a'}, 'a'), call('finish', {}, 'b')]):
            with self.subTest(calls=calls):
                r, req = self.execute([envelope([call('read_file', {'path': 'debian/rules'}, 'r')]),
                                       envelope(calls), envelope([call('finish', {}, 'end')])])
                self.assertEqual(self.file.read_text(), 'old\n')
                self.assertEqual(len(self.results(req[2])), 3)
                for output in self.results(req[2])[1:]:
                    self.assertFalse(json.loads(output['output'])['ok'])

    def test_over_eight_calls_rejects_entire_batch(self):
        r, req = self.execute([envelope([call('read_file', {'path': 'debian/rules'}, str(i)) for i in range(9)]),
                               envelope([call('finish', {}, 'f')])])
        outputs = self.results(req[1])
        self.assertEqual(len(outputs), 9)
        self.assertTrue(all(json.loads(x['output'])['error'] == 'too_many_tool_calls' for x in outputs))

    def test_dsml_prose_bad_json_duplicate_keys_and_native_json_never_guess(self):
        cases = [envelope(text='{"action":"write_file","path":"debian/rules","content":"bad"} DSML'),
                 envelope(text='Done. {"action":"finish"}'), envelope(text='{"action":"finish"}'),
                 envelope([call('read_file', '{"path":"debian/rules","path":"debian/control"}')]),
                 envelope([call('write_file', '{"path":"debian/rules","content":')])]
        for bad in cases:
            with self.subTest(bad=bad):
                r, req = self.execute([bad, bad, bad])
                self.assertEqual(r['error'], 'format_corrections_exhausted')
                self.assertEqual(self.file.read_text(), 'old\n')
                self.assertEqual(r['usage']['total_tokens'], 90)

    def test_write_then_reread_allowed_and_three_unchanged_reads_stop(self):
        r, req = self.execute([envelope([call('read_file', {'path': 'debian/rules'}, '1')]),
                               envelope([call('write_file', {'path': 'debian/rules', 'content': 'new\n'}, '2')]),
                               envelope([call('read_file', {'path': 'debian/rules'}, '3')]),
                               envelope([call('finish', {}, '4')])])
        self.assertTrue(r['model_completed'])
        self.assertEqual(json.loads(self.results(req[3])[-1]['output'])['result']['content'], 'new\n')
        r, req = self.execute([envelope([call('read_file', {'path': 'debian/rules'}, str(i))]) for i in range(3)])
        self.assertEqual(r['error'], 'repeated_tool_call')
        self.assertEqual(r['usage']['model_calls'], 3)

    def test_partial_file_cannot_be_overwritten_and_all_pages_enable_write(self):
        content = '中文' * 3500 + 'last\n'
        self.file.write_text(content, encoding='utf-8')
        r, req = self.execute([envelope([call('read_file', {'path': 'debian/rules', 'limit': 4096}, 'r')]),
                               envelope([call('write_file', {'path': 'debian/rules', 'content': 'short'}, 'w')]),
                               envelope([call('finish', {}, 'f')])])
        self.assertEqual(self.file.read_text(encoding='utf-8'), content)
        self.assertEqual(json.loads(self.results(req[2])[-1]['output'])['error'], 'full_read_required')
        r, req = self.execute([envelope([call('read_file', {'path': 'debian/rules', 'offset': 0, 'limit': 4096}, 'r1')]),
                               envelope([call('read_file', {'path': 'debian/rules', 'offset': 4096, 'limit': 4096}, 'r2')]),
                               envelope([call('write_file', {'path': 'debian/rules', 'content': 'short'}, 'w')]),
                               envelope([call('finish', {}, 'f')])])
        self.assertEqual(self.file.read_text(), 'short')
        self.assertTrue(r['model_completed'])

    def test_usage_on_invalid_response_and_missing_usage_reserved_once(self):
        bad = envelope([call('read_file', '{')], tokens=(30, 40))
        r, req = self.execute([bad, envelope([call('finish', {}, 'f')])],
                              input_price_per_m=2, output_price_per_m=3, max_cost=10)
        self.assertEqual(r['usage']['total_tokens'], 100)
        self.assertEqual(r['usage']['cost'], 0.00025)
        self.assertEqual(r['usage']['unmetered_reserved_cost'], 0)
        unknown = envelope([call('finish', {}, 'f')]); unknown.pop('usage')
        r, req = self.execute([unknown], input_price_per_m=1, output_price_per_m=1, max_cost=10)
        self.assertEqual(r['usage']['unmetered_calls'], 1)
        self.assertGreater(r['usage']['unmetered_reserved_tokens'], 16000)

    def test_actual_usage_over_cap_never_executes_write(self):
        r, req = self.execute([envelope([call('read_file', {'path': 'debian/rules'}, 'r')]),
                               envelope([call('write_file', {'path': 'debian/rules', 'content': 'bad'}, 'w')],
                                        tokens=(80000, 1))])
        self.assertEqual(r['termination_kind'], 'budget_termination')
        self.assertEqual(self.file.read_text(), 'old\n')
        self.assertEqual(r['usage']['total_tokens'], 80031)

    def test_server_ignoring_per_request_output_limit_cannot_execute_actions(self):
        r, requests = self.execute([envelope([call('read_file', {'path': 'debian/rules'}, 'r')], tokens=(20, 16001))])
        self.assertEqual(r['error'], 'output_token_limit_exhausted')
        self.assertEqual(r['termination_kind'], 'budget_termination')
        self.assertEqual(r['usage']['total_tokens'], 16021)
        self.assertFalse(any(x.get('type') == 'function_call_output' for x in requests[0]['payload']['input']))

    def test_timeout_retries_share_call_budget_and_auth_does_not_retry(self):
        r, req = self.execute([TimeoutError(), TimeoutError(), envelope([call('finish', {}, 'f')])])
        self.assertTrue(r['model_completed'])
        self.assertEqual(r['usage']['model_calls'], 3)
        self.assertEqual(r['usage']['unmetered_calls'], 2)
        r, req = self.execute([TimeoutError()] * 3, max_rounds=2)
        self.assertEqual(len(req), 2)
        self.assertEqual(r['termination_kind'], 'budget_termination')
        error = urllib.error.HTTPError('https://example.invalid', 401, 'unauthorized', {}, None)
        r, req = self.execute([error])
        self.assertEqual(len(req), 1)
        self.assertEqual(r['error_details']['stage'], 'authentication')

    def test_incomplete_is_separate_and_bounded(self):
        bad = envelope([call('write_file', {'path': 'debian/rules', 'content': 'bad'}, 'w')], status='incomplete')
        replies = [copy.deepcopy(bad) for _ in range(3)]
        for i, reply in enumerate(replies):
            reply['output'][0]['call_id'] = str(i)
        r, req = self.execute(replies)
        self.assertEqual(r['error_details']['cause'], 'output_incomplete')
        self.assertEqual(self.file.read_text(), 'old\n')

    def test_net_difference_does_not_count_reverted_write(self):
        r, req = self.execute([envelope([call('read_file', {'path': 'debian/rules'}, '1')]),
                               envelope([call('write_file', {'path': 'debian/rules', 'content': 'new\n'}, '2')]),
                               envelope([call('read_file', {'path': 'debian/rules'}, '3')]),
                               envelope([call('write_file', {'path': 'debian/rules', 'content': 'old\n'}, '4')]),
                               envelope([call('finish', {}, '5')])])
        self.assertEqual(r['changed_paths'], [])
        self.assertEqual(r['written_paths'], ['debian/rules'])
        self.assertEqual(r['baseline_status'], 'no_repair')

    def test_four_providers_individual_native_and_json_wire_roundtrip(self):
        for vendor, protocols in [('openai', ['responses', 'chat_completions']),
                                  ('deepseek', ['responses', 'chat_completions']),
                                  ('qwen', ['chat_completions']), ('longcat', ['chat_completions'])]:
            for protocol in protocols:
                for mode in ('native', 'json'):
                    with self.subTest(vendor=vendor, protocol=protocol, mode=mode):
                        self.file.write_bytes(b'old\n')
                        steps = [('read_file', {'path': 'debian/rules'}),
                                 ('write_file', {'path': 'debian/rules', 'content': 'fixed\n'}), ('finish', {})]
                        replies = [envelope([call(n, a, str(i))] if mode == 'native' else None,
                                   text=json.dumps({'action': n, **a}) if mode == 'json' else None,
                                   protocol=protocol, reasoning='think' if vendor in ('deepseek', 'qwen') else None)
                                   for i, (n, a) in enumerate(steps)]
                        r, req = self.execute(replies, provider_id=vendor, protocol=protocol, mode=mode)
                        self.assertTrue(r['model_completed'])
                        self.assertEqual(self.file.read_text(), 'fixed\n')
                        self.assertEqual(r['usage']['total_tokens'], 90)
                        payload = req[1]['payload']
                        if mode == 'native':
                            self.assertIn('tools', payload)
                            outputs = self.results(req[1], protocol)
                            self.assertEqual(len(outputs), 1)
                            self.assertEqual(outputs[0].get('call_id', outputs[0].get('tool_call_id')), '0')
                            if protocol == 'chat_completions':
                                assistants = [m for m in payload['messages'] if m.get('role') == 'assistant']
                                self.assertEqual(len(assistants), 1)
                                if vendor in ('deepseek', 'qwen'):
                                    self.assertEqual(assistants[0]['reasoning_content'], 'think')
                        else:
                            self.assertNotIn('tools', payload)
                        if vendor == 'longcat':
                            self.assertEqual(req[0]['url'], 'https://api.longcat.chat/openai/v1/chat/completions')
                            self.assertIn('max_tokens', payload)
                        elif protocol == 'responses':
                            self.assertIn('max_output_tokens', payload)

    def test_chat_multicall_single_assistant_all_tool_results(self):
        r, req = self.execute([envelope([call('read_file', {'path': 'debian/rules'}, 'a'),
                               call('read_file', {'path': 'debian/control'}, 'b')], protocol='chat_completions'),
                               envelope([call('finish', {}, 'f')], protocol='chat_completions')],
                               protocol='chat_completions', provider_id='deepseek')
        messages = req[1]['payload']['messages']
        self.assertEqual(len([x for x in messages if x.get('role') == 'assistant']), 1)
        self.assertEqual([x['tool_call_id'] for x in messages if x.get('role') == 'tool'], ['a', 'b'])

    def test_json_modes_reject_multiple_messages_prose_and_native_calls(self):
        for protocol in ('responses', 'chat_completions'):
            for text in ('{"action":"finish","action":"read_file"}', 'Done {"action":"finish"}', '```json\n{}\n```'):
                r, req = self.execute([envelope(text=text, protocol=protocol)] * 3, mode='json', protocol=protocol)
                self.assertEqual(r['error'], 'format_corrections_exhausted')
        bad = envelope(text='{"action":"finish"}')
        bad['output'].append(copy.deepcopy(bad['output'][0]))
        r, req = self.execute([bad] * 3, mode='json')
        self.assertEqual(r['error_details']['cause'], 'multiple_text_actions')

    def test_changed_file_between_response_and_write_is_rejected(self):
        p = self.provider([envelope([call('read_file', {'path': 'debian/rules'}, 'r')]),
                           envelope([call('write_file', {'path': 'debian/rules', 'content': 'stale'}, 'w')]),
                           envelope([call('finish', {}, 'f')])])
        open_request = p.opener.open
        def mutate(request, timeout):
            if len(p.opener.requests) == 1:
                self.file.write_bytes(b'external change\n')
            return open_request(request, timeout)
        p.opener.open = mutate
        r = run(self.root, p, p.model, 'template', max_tokens=80000)
        self.assertEqual(self.file.read_bytes(), b'external change\n')
        receipt = json.loads(self.results(p.opener.requests[2])[-1]['output'])
        self.assertEqual(receipt['error'], 'file_version_changed')
        self.assertEqual(r['written_paths'], [])

    def test_changed_pagination_hash_cannot_be_spliced_to_authorize_write(self):
        self.file.write_bytes(('a' * 7000).encode())
        p = self.provider([envelope([call('read_file', {'path': 'debian/rules', 'offset': 0}, 'r1')]),
                           envelope([call('read_file', {'path': 'debian/rules', 'offset': 4096}, 'r2')]),
                           envelope([call('write_file', {'path': 'debian/rules', 'content': 'bad'}, 'w')]),
                           envelope([call('finish', {}, 'f')])])
        open_request = p.opener.open
        def mutate(request, timeout):
            if len(p.opener.requests) == 1:
                self.file.write_bytes(('b' * 7000).encode())
            return open_request(request, timeout)
        p.opener.open = mutate
        r = run(self.root, p, p.model, 'template')
        self.assertEqual(self.file.read_bytes(), ('b' * 7000).encode())
        self.assertEqual(json.loads(self.results(p.opener.requests[3])[-1]['output'])['error'], 'full_read_required')

    def test_invalid_paths_repeat_bounded_and_capability_limit_is_recorded(self):
        r, req = self.execute([envelope([call('read_file', {'path': '../secret'}, str(i))]) for i in range(3)])
        self.assertEqual(r['error'], 'repeated_tool_call')
        self.assertEqual(r['usage']['model_calls'], 3)
        r, req = self.execute([envelope([call('read_file', {'path': 'missing'}, 'r')]),
                               envelope([call('finish', {}, 'f')])])
        self.assertEqual(r['tool_errors'][0]['code'], 'missing_file')

    def test_semantic_review_is_not_effective_repair(self):
        self.file.write_bytes(b'dh $@\ncp docs/test.py destination\n')
        r, req = self.execute([envelope([call('read_file', {'path': 'debian/rules'}, 'r')]),
                               envelope([call('write_file', {'path': 'debian/rules', 'content': 'dh $@\n'}, 'w')]),
                               envelope([call('finish', {}, 'f')])])
        self.assertEqual(r['baseline_status'], 'semantic_review')
        self.assertFalse(r['net_tree_change'])
        self.assertEqual(r['semantic_review'][0]['path'], 'debian/rules')

    def test_budget_time_after_response_records_usage_but_stops_writing(self):
        from unittest.mock import patch
        p = self.provider([envelope([call('write_file', {'path': 'debian/rules', 'content': 'bad'}, 'w')])])
        now = [0]
        original_open = p.opener.open
        def delayed(request, timeout):
            response = original_open(request, timeout)
            now[0] = 2
            return response
        p.opener.open = delayed
        with patch('src.core.time.monotonic', side_effect=lambda: now[0]):
            r = run(self.root, p, p.model, 'template', max_seconds=1)
        self.assertEqual(r['error'], 'time_budget_exhausted')
        self.assertEqual(r['usage']['total_tokens'], 30)
        self.assertEqual(self.file.read_bytes(), b'old\n')

    def test_time_expiring_inside_batch_never_allows_later_write(self):
        from unittest.mock import patch
        from src.files import Files
        now = [0]
        original_list = Files.list
        def slow_list(fs, *args):
            result = original_list(fs, *args)
            now[0] = 2
            return result
        with patch('src.core.time.monotonic', side_effect=lambda: now[0]), patch.object(Files, 'list', slow_list):
            r, requests = self.execute([envelope([call('read_file', {'path': 'debian/rules'}, 'r')]),
                                       envelope([call('list_files', {}, 'l'),
                                       call('write_file', {'path': 'debian/rules', 'content': 'late\n'}, 'w')])],
                                       max_seconds=1)
        self.assertEqual(r['error'], 'time_budget_exhausted')
        self.assertEqual(r['usage']['model_calls'], 2)
        self.assertEqual(r['written_paths'], [])
        self.assertEqual(self.file.read_bytes(), b'old\n')
        events = [json.loads(line) for line in (self.root / 'output/events.jsonl').read_text(encoding='utf-8').splitlines()]
        rejected = [event for event in events if event.get('tool_call_id') == 'w']
        self.assertEqual(rejected[-1]['feedback']['error'], 'time_budget_exhausted')

    def test_unpaired_surrogate_rejected_preserves_partial_tree_and_meter(self):
        r, requests = self.execute([envelope([call('read_file', {'path': 'debian/rules'}, 'r')]),
                                   envelope([call('write_file', {'path': 'debian/rules', 'content': 'new\n'}, 'w')]),
                                   envelope([call('finish', {'message': chr(0xd800)}, 'bad')]),
                                   envelope([call('finish', {'message': 'candidate'}, 'f')])])
        self.assertTrue(r['model_completed'])
        self.assertEqual(r['usage']['total_tokens'], 120)
        self.assertEqual(self.file.read_bytes(), b'new\n')
        self.assertEqual(json.loads(self.results(requests[3])[-1]['output'])['error'], 'invalid_utf8_text')
        self.assertTrue((self.root / 'output/agent-result.json').exists())

    def test_unexpected_tool_failure_still_saves_local_tree_and_complete_ledger(self):
        from unittest.mock import patch
        from src.files import Files
        with patch.object(Files, 'state', side_effect=RuntimeError('unexpected_failure')):
            r, requests = self.execute([envelope([call('read_file', {'path': 'debian/rules'}, 'r')])])
        self.assertEqual(r['error_details']['stage'], 'controller_internal')
        self.assertEqual(r['usage']['total_tokens'], 30)
        self.assertEqual(r['usage']['model_calls'], 1)
        self.assertEqual(r['changed_paths'], [])
        self.assertTrue((self.root / 'output/agent-result.json').exists())

    def test_surrogate_in_native_history_is_a_metered_protocol_error(self):
        bad = envelope([call('write_file', {'path': 'debian/rules', 'content': 'bad'}, 'w')], reasoning=chr(0xd800))
        p = self.provider([])
        batch = p.parse(bad)
        self.assertEqual(batch.error, 'invalid_utf8_text')
        self.assertEqual(batch.usage['completion_tokens'], 10)
        self.assertFalse(batch.pairable)
        self.assertEqual(batch.history, [])


if __name__ == '__main__':
    unittest.main()
