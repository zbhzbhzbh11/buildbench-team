"""Offline controller/wire contracts; no claim about a model's repair choices."""
import hashlib
import json
import re
import unittest

import test_controller as fixture
from test_controller import call, response
from src.budget import Ledger
from src.controller import AutoRepairClient
from src.provider import Provider


def reminders(payload):
    return [item['content'] for item in payload['input']
            if item.get('role') == 'user' and isinstance(item.get('content'), str)
            and 'model request turns remaining' in item['content'].lower()]


def tool_names(payload):
    return [tool['name'] for tool in payload['tools']]


def read_until_finish(payload, turn):
    if tool_names(payload) == ['finish']:
        return response(call('finish', {'summary':'No supported causal edit; unverified.'}, 'end'))
    return response(call('get_file_content_tool', {'file_path':'README'}, 'read-'+str(turn)))


def truncated(*outputs):
    return {'status':'incomplete', 'incomplete_details':{'reason':'max_output_tokens'},
            'output':list(outputs), 'usage':{'input_tokens':20, 'output_tokens':16000}}


class ClosingReminder(unittest.TestCase):
    setUp = fixture.Controller.setUp

    def client(self, reply, *, max_rounds=8, stagnation=100, policy='after_delivery'):
        self._serial = getattr(self, '_serial', 0)+1
        ledger = Ledger(self.root/('ledger-'+str(self._serial)), 30)
        seen = []

        def transport(raw):
            payload = json.loads(raw)
            seen.append(payload)
            return reply(payload, len(seen))

        provider = Provider('offline-placeholder', ledger, self.root/('wire-'+str(self._serial)),
                            transport=transport, retries=0)
        client = AutoRepairClient(self.ctx, provider, max_rounds=max_rounds, stagnation=stagnation,
            delivery_policy=policy, feedback_backend=lambda _:self.fail('unexpected build request'))
        return client, seen, ledger

    def assert_reminder(self, payload, remaining, editable):
        notes = reminders(payload)
        self.assertEqual(len(notes), 1, 'one closing note must reach the model request')
        total = re.search(r'\b(\d+)\s+model request turns remaining\b', notes[0], re.IGNORECASE)
        edits = re.search(r'\b(\d+)\s+turns still able to edit\b', notes[0], re.IGNORECASE)
        self.assertIsNotNone(total, 'closing note must give the remaining request count')
        self.assertIsNotNone(edits, 'closing note must give the remaining editable request count')
        self.assertEqual(int(total.group(1)), remaining)
        self.assertEqual(int(edits.group(1)), editable)

    def assert_finish_only(self, payload):
        self.assertEqual(tool_names(payload), ['finish'])
        self.assertEqual(payload['tool_choice'], {'type':'function', 'name':'finish'})
        self.assertEqual(payload['input'][-1]['role'], 'user')
        self.assertIn('finish', payload['input'][-1]['content'].lower())
        self.assertNotIn('model request turns remaining', payload['input'][-1]['content'].lower())

    def edit(self, tool, old=b'old\n', new='new', expected_hash=None):
        args = {'file_path':'README', 'expected_hash':expected_hash or hashlib.sha256(old).hexdigest()}
        if tool == 'modify_file_tool':
            args['new_content'] = new+'\n'
        else:
            args.update(old_text=old.decode().rstrip('\n'), new_text=new)
        return call(tool, args, 'edit')

    def test_first_reminder_uses_actual_remaining_requests_including_current(self):
        cases = [
            (30, 26, 5, 4, [0]*25+[1]*5),
            (8, 4, 5, 4, [0, 0, 0, 1, 1, 1, 1, 1]),
            (5, 1, 5, 4, [1, 1, 1, 1, 1]),
            (3, 1, 3, 2, [1, 1, 1]),
        ]
        for cap, first, remaining, editable, expected_counts in cases:
            with self.subTest(cap=cap):
                client, seen, ledger = self.client(read_until_finish, max_rounds=cap)
                result = client.run()
                self.assertEqual([len(reminders(p)) for p in seen], expected_counts)
                self.assert_reminder(seen[first-1], remaining, editable)
                self.assertEqual(seen[first-1]['input'][-1]['role'], 'user')
                self.assertIn('model request turns remaining', seen[first-1]['input'][-1]['content'].lower())
                self.assertIn('modify_file_tool', tool_names(seen[first-1]))
                self.assertIn('replace_text_tool', tool_names(seen[first-1]))
                self.assertNotIn('tool_choice', seen[first-1])
                self.assertEqual(len(seen), cap)
                self.assertEqual(ledger.summary()['http_calls'], cap)
                self.assert_finish_only(seen[-1])
                self.assertEqual(result['stop_reason'], 'model_finish')
                self.assertEqual(result['candidate_status'], 'unchanged')

    def test_one_turn_run_has_only_the_original_finish_request_without_reminder(self):
        client, seen, ledger = self.client(read_until_finish, max_rounds=1)
        result = client.run()
        self.assertEqual(len(seen), 1)
        self.assertEqual(ledger.summary()['http_calls'], 1)
        self.assertEqual(reminders(seen[0]), [])
        self.assert_finish_only(seen[0])
        self.assertEqual(result['stop_reason'], 'model_finish')
        self.assertEqual((self.ctx.repo/'README').read_bytes(), b'old\n')

    def test_note_is_appended_once_per_run_and_reappears_for_a_new_run(self):
        client, seen, ledger = self.client(read_until_finish, max_rounds=3)
        first = client.run()
        second = client.run()
        self.assertEqual([len(reminders(p)) for p in seen], [1, 1, 1, 1, 1, 1])
        self.assert_reminder(seen[0], 3, 2)
        self.assert_reminder(seen[3], 3, 2)
        self.assert_finish_only(seen[2])
        self.assert_finish_only(seen[5])
        self.assertEqual(ledger.summary()['http_calls'], 6)
        self.assertEqual(first['stop_reason'], 'model_finish')
        self.assertEqual(second['stop_reason'], 'model_finish')

    def test_early_finish_before_threshold_does_not_add_a_model_request(self):
        summary = 'Missing the failing declaration; no safe edit supported; unverified.'
        client, seen, ledger = self.client(
            lambda _p, _t:response(call('finish', {'summary':summary}, 'end')))
        result = client.run()
        self.assertEqual(len(seen), 1)
        self.assertEqual(ledger.summary()['http_calls'], 1)
        self.assertEqual(reminders(seen[0]), [])
        self.assertEqual(result['stop_reason'], 'model_finish')
        self.assertEqual(result['candidate_status'], 'unchanged')
        self.assertEqual(result['candidate_hash'], result['initial_hash'])
        self.assertEqual(result['build_status'], 'unverified')
        self.assertEqual(result['build_attempts'], 0)

    def test_synchronous_feedback_keeps_its_existing_turn_count_without_reminder(self):
        client, seen, ledger = self.client(read_until_finish, max_rounds=3,
                                          policy='synchronous_feedback')
        result = client.run()
        self.assertEqual(len(seen), 4)
        self.assertEqual([len(reminders(p)) for p in seen], [0, 0, 0, 0])
        self.assertEqual(ledger.summary()['http_calls'], 4)
        self.assert_finish_only(seen[-1])
        self.assertEqual(result['stop_reason'], 'model_finish')

    def test_stagnation_force_finish_suppresses_reminder_at_the_same_threshold(self):
        # The first read is new evidence, then two repeated reads force request 4 to finish.
        client, seen, ledger = self.client(read_until_finish, stagnation=2)
        result = client.run()
        self.assertEqual(len(seen), 4)
        self.assertEqual([len(reminders(p)) for p in seen], [0, 0, 0, 0])
        self.assert_finish_only(seen[3])
        self.assertEqual(ledger.summary()['http_calls'], 4)
        self.assertEqual(result['stop_reason'], 'model_finish')

    def test_reminder_does_not_reset_the_existing_stagnation_counter(self):
        # Repeating the same read on request 4 must still force request 5 to finish.
        client, seen, ledger = self.client(read_until_finish, stagnation=3)
        result = client.run()
        self.assertEqual(len(seen), 5)
        self.assertEqual([len(reminders(p)) for p in seen], [0, 0, 0, 1, 1])
        self.assert_reminder(seen[3], 5, 4)
        self.assert_finish_only(seen[4])
        self.assertEqual(ledger.summary()['http_calls'], 5)
        self.assertEqual(result['stop_reason'], 'model_finish')

    def test_reminder_request_can_apply_guarded_full_or_partial_edit(self):
        for tool in ('modify_file_tool', 'replace_text_tool'):
            with self.subTest(tool=tool):
                (self.ctx.repo/'README').write_bytes(b'old\n')

                def reply(payload, turn):
                    if turn == 4:
                        return response(self.edit(tool))
                    if turn == 5:
                        return response(call('finish', {'summary':'Synthetic candidate; unverified.'}, 'end'))
                    return read_until_finish(payload, turn)

                client, seen, ledger = self.client(reply)
                result = client.run()
                self.assert_reminder(seen[3], 5, 4)
                self.assertIn(tool, tool_names(seen[3]))
                self.assertNotIn('tool_choice', seen[3])
                self.assertEqual((self.ctx.repo/'README').read_bytes(), b'new\n')
                self.assertEqual(result['changed_paths'], ['README'])
                self.assertEqual(result['candidate_status'], 'modified')
                self.assertEqual(result['build_status'], 'unverified')
                self.assertEqual(result['build_attempts'], 0)
                self.assertEqual(result['stop_reason'], 'model_finish')
                self.assertEqual(len(client.state.history), 1)
                self.assertEqual(ledger.summary()['http_calls'], 5)

    def test_reminder_request_can_finish_unchanged_with_specific_missing_evidence(self):
        summary = 'Missing the declaration of the failing symbol; finish unchanged and unverified.'
        client, seen, ledger = self.client(
            lambda _p, _t:response(call('finish', {'summary':summary}, 'end')), max_rounds=3)
        result = client.run()
        self.assert_reminder(seen[0], 3, 2)
        self.assertIn('modify_file_tool', tool_names(seen[0]))
        self.assertIn('replace_text_tool', tool_names(seen[0]))
        self.assertEqual(len(seen), 1)
        self.assertEqual(ledger.summary()['http_calls'], 1)
        self.assertEqual((self.ctx.repo/'README').read_bytes(), b'old\n')
        self.assertEqual(result['candidate_status'], 'unchanged')
        self.assertEqual(result['candidate_hash'], result['initial_hash'])
        self.assertEqual(result['model_status'], 'completed')
        self.assertEqual(result['build_status'], 'unverified')
        self.assertEqual(result['build_attempts'], 0)
        self.assertEqual(next(e['result']['summary'] for e in client.events if e.get('tool') == 'finish'), summary)

    def test_reminder_does_not_bypass_real_stale_hash_guards(self):
        for tool in ('modify_file_tool', 'replace_text_tool'):
            with self.subTest(tool=tool):
                values = iter([
                    response(self.edit(tool, expected_hash='0'*64)),
                    response(call('finish', {'summary':'Current source hash missing; unchanged.'}, 'end')),
                ])
                client, seen, _ = self.client(lambda _p, _t:next(values), max_rounds=3)
                result = client.run()
                self.assert_reminder(seen[0], 3, 2)
                rejected = next(e['result'] for e in client.events if e.get('tool') == tool)
                self.assertFalse(rejected['success'])
                self.assertIn('stale_hash', rejected['reason'])
                self.assertEqual((self.ctx.repo/'README').read_bytes(), b'old\n')
                self.assertEqual(result['candidate_status'], 'unchanged')
                self.assertEqual(client.state.history, [])
                self.assertEqual(result['stop_reason'], 'model_finish')

    def test_truncation_before_reminder_uses_existing_turns_without_reenabling_full_file_edit(self):
        def reply(payload, turn):
            if turn == 3:
                return truncated(self.edit('modify_file_tool', new='BROKEN'))
            if turn == 4:
                return response(self.edit('replace_text_tool'))
            if turn == 5:
                return response(self.edit('modify_file_tool', old=b'new\n', new='ILLEGAL'))
            return read_until_finish(payload, turn)

        client, seen, ledger = self.client(reply)
        result = client.run()
        self.assertEqual(len(seen), 8)
        self.assertEqual([len(reminders(p)) for p in seen], [0, 0, 0, 1, 1, 1, 1, 1])
        self.assert_reminder(seen[3], 5, 4)
        self.assertIn('replace_text_tool', tool_names(seen[3]))
        for payload in seen[3:]:
            self.assertNotIn('modify_file_tool', tool_names(payload))
        self.assertNotIn('BROKEN', json.dumps(seen[3]['input']))
        rejected = next(e['result'] for e in client.events if e.get('tool') == 'modify_file_tool')
        self.assertFalse(rejected['success'])
        self.assertEqual(rejected['error'], 'output_limit_use_replace_text_or_finish')
        self.assertEqual((self.ctx.repo/'README').read_bytes(), b'new\n')
        self.assertEqual(len(client.state.history), 1)
        self.assertEqual(ledger.summary()['http_calls'], 8)
        self.assert_finish_only(seen[-1])
        self.assertEqual(result['stop_reason'], 'model_finish')
        self.assertEqual(result['build_status'], 'unverified')
        self.assertEqual(result['build_attempts'], 0)

    def test_truncation_on_reminder_does_not_reissue_note_or_grant_second_recovery(self):
        def reply(payload, turn):
            if turn == 4:
                return truncated(self.edit('modify_file_tool', new='BROKEN'))
            if turn == 5:
                return response(self.edit('replace_text_tool'))
            if turn == 6:
                return truncated(self.edit('replace_text_tool', old=b'new\n', new='BROKEN-AGAIN'))
            return read_until_finish(payload, turn)

        client, seen, ledger = self.client(reply)
        result = client.run()
        self.assertEqual(len(seen), 6)
        self.assertEqual([len(reminders(p)) for p in seen], [0, 0, 0, 1, 1, 1])
        self.assert_reminder(seen[3], 5, 4)
        self.assert_reminder(seen[4], 5, 4)
        self.assertIn('replace_text_tool', tool_names(seen[4]))
        self.assertNotIn('modify_file_tool', tool_names(seen[4]))
        self.assertNotIn('modify_file_tool', tool_names(seen[5]))
        self.assertNotIn('BROKEN', json.dumps(seen[4]['input']))
        self.assertEqual((self.ctx.repo/'README').read_bytes(), b'new\n')
        self.assertEqual(len(client.state.history), 1)
        self.assertEqual(ledger.summary()['http_calls'], 6)
        self.assertEqual(result['stop_reason'], 'response_output_limit')
        self.assertEqual(result['model_status'], 'model_error')
        self.assertEqual(result['candidate_status'], 'modified')


if __name__ == '__main__':
    unittest.main()
