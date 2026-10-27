import hashlib
import json
import pathlib
import tempfile
import unittest

from src.case_adapter import CaseContext
from src.controller import AutoRepairClient
from src.runtime import RoundTimeBudget
from src.budget import BudgetExceeded


class CloseoutV2(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        for name in ('input', 'work/repo', 'output'):
            (self.root / name).mkdir(parents=True)
        (self.root / 'input/case.json').write_text(json.dumps({
            'case_id': 'closeout', 'platform': {'source_arch': 'arm64', 'target_arch': 'amd64'}}))
        (self.root / 'input/initial-build.log').write_text('specific baseline failure\n')
        (self.root / 'work/repo/code').write_text('0\n')
        self.context = CaseContext.load(self.root, mode='development')
        self.clock = 0.
        self.budget = RoundTimeBudget(1200, clock=lambda: self.clock)
        self.model_calls = []
        self.host_calls = []

    def finish(self):
        return ('finish', {'summary': 'No unsupported success claim.'})

    def register(self, query='missing.h', arguments=None):
        return ('continue_repair', {'tool_name': 'query_dependencies',
                'arguments': arguments or json.dumps({'query': query}),
                'reason': 'The exact header inventory decides the next candidate.'})

    def edit(self):
        text = (self.context.repo / 'code').read_text()
        return ('modify_file_tool', {'file_path': 'code', 'new_content': '1\n',
                'expected_hash': hashlib.sha256(text.encode()).hexdigest()})

    def model(self, plans):
        outer = self
        positions = {}

        class Model:
            def request(self, items, tools, stage, force=None):
                outer.clock += 1
                context = json.loads(items[1]['content'])
                number = context['build_attempt']
                turn = positions.get(number, 0)
                positions[number] = turn + 1
                outer.model_calls.append({'round': number, 'turn': turn,
                                          'tools': [tool['name'] for tool in tools],
                                          'force': force, 'context': context})
                steps = plans.get(number, [])
                batch = steps[turn] if turn < len(steps) else [outer.finish()]
                if callable(batch):
                    batch = batch()
                return {'status': 'completed', 'output': [
                    {'type': 'function_call', 'call_id': f'{number}-{turn}-{i}',
                     'name': name, 'arguments': json.dumps(args)}
                    for i, (name, args) in enumerate(batch)]}

        return Model()

    def backend(self):
        outer = self

        class Backend:
            protocol = 'agent-feedback-v2'
            round_managed = True

            def request(self, candidate, round_number, operation='validate', arguments=None):
                outer.host_calls.append((round_number, operation, arguments))
                if operation != 'validate':
                    return {'status': 'known', 'matches': [{'path': 'usr/include/missing.h'}],
                            'candidate_hash': candidate}
                outer.clock += 5000
                outer.budget.account_build_wait(5000)
                log = outer.root / 'output/new-build.log'
                log.write_text('verified fixture build\n')
                return {'status': 'success', 'candidate_hash': candidate,
                        'target_build_started': True, 'log_path': str(log),
                        'artifacts': [{'name': 'fixture.deb'}],
                        'patch_review': {'status': 'pass'}}

        return Backend()

    def client(self, plans, max_rounds=1, stagnation=7):
        return AutoRepairClient(self.context, self.model(plans), max_rounds=max_rounds,
                                stagnation=stagnation, feedback_backend=self.backend(),
                                time_budget=self.budget)

    def test_last_interaction_can_register_then_next_round_executes_before_model(self):
        client = self.client({1: [[('read_log', {'start': 1, 'end': 1})],
                                  [self.register(), self.finish()]],
                              2: [lambda: [self.edit(), self.finish()]]})
        result = client.run()
        self.assertEqual(len(result['rounds']), 2, result)
        self.assertEqual(result['build_status'], 'success')
        self.assertEqual(self.host_calls[0], (2, 'dependencies', {'query': 'missing.h'}))
        self.assertEqual([call[1] for call in self.host_calls], ['dependencies', 'validate'])
        closing = self.model_calls[1]
        self.assertIn('continue_repair', closing['tools'])
        self.assertNotEqual(closing['force'], 'finish')
        next_context = next(call['context'] for call in self.model_calls if call['round'] == 2)
        self.assertEqual(next_context['next_action_result']['status'], 'known')

    def test_closeout_refuses_investigation_edits_and_build_but_accepts_registration(self):
        client = self.client({1: [[('read_log', {'start': 1, 'end': 1})], lambda: [
            ('search_files', {'path': '.', 'query': 'unrelated'}), self.edit(),
            ('check_build_result', {}), self.register(), self.finish()]]})
        result = client.run()
        self.assertEqual(len(result['rounds']), 2, result)
        self.assertEqual((self.context.repo / 'code').read_text(), '0\n')
        self.assertEqual(result['build_attempts'], 0)
        self.assertEqual([call[1] for call in self.host_calls], ['dependencies'])
        refused = [event for event in client.events if event.get('tool') in
                   ('search_files', 'modify_file_tool', 'check_build_result')]
        self.assertEqual(len(refused), 3)
        self.assertTrue(all(event['result'].get('success') is False for event in refused))

    def test_finish_and_registration_in_same_response_work_in_either_order(self):
        client = self.client({1: [[('read_log', {'start': 1, 'end': 1})],
                                  [self.finish(), self.register()]]})
        result = client.run()
        self.assertEqual(len(result['rounds']), 2, result)
        self.assertEqual(self.host_calls, [(2, 'dependencies', {'query': 'missing.h'})])

    def test_closeout_without_action_still_stops_without_an_extra_model_request(self):
        result = self.client({1: [[('read_log', {'start': 1, 'end': 1})],
                                  [self.finish()]]}).run()
        self.assertEqual(len(result['rounds']), 1)
        self.assertEqual(len(self.model_calls), 2)
        self.assertEqual(self.host_calls, [])
        self.assertEqual(result['stop_reason'], 'no_new_candidate')

    def test_repeated_normalized_action_stops_without_third_round(self):
        client = self.client({1: [[self.register(), self.finish()]],
                              2: [[self.register(arguments='{ "query" : "missing.h" }'),
                                   self.finish()]]}, max_rounds=3)
        result = client.run()
        self.assertEqual(len(result['rounds']), 2, result)
        self.assertEqual(self.host_calls, [(2, 'dependencies', {'query': 'missing.h'})])
        self.assertTrue(any(event.get('result', {}).get('error') ==
                            'repeated_next_action_without_progress' for event in client.events))

    def test_invalid_nested_tool_arguments_are_not_a_continuation(self):
        invalid = ('continue_repair', {'tool_name': 'read_diagnostics',
                   'arguments': '{"unexpected":1}', 'reason': 'need exact crash evidence'})
        client = self.client({1: [[invalid, self.finish()]]}, max_rounds=3)
        result = client.run()
        self.assertEqual(len(result['rounds']), 1, result)
        self.assertIsNone(client.next_action)
        self.assertEqual(self.host_calls, [])

    def test_third_round_can_record_but_never_executes_a_fourth_round(self):
        client = self.client({n: [[self.register(query=f'header-{n}.h'), self.finish()]]
                              for n in (1, 2, 3)}, max_rounds=0)
        result = client.run()
        self.assertEqual(len(result['rounds']), 3, result)
        self.assertEqual([call[0] for call in self.host_calls], [2, 3])
        self.assertFalse(any(call['round'] == 4 for call in self.model_calls))

    def test_time_exhaustion_does_not_dispatch_or_request_more_closeout(self):
        def expired_response():
            self.clock += 1200
            return [self.register(), self.finish()]
        client = self.client({1: [[('read_log', {'start': 1, 'end': 1})], expired_response]})
        result = client.run()
        self.assertEqual(len(result['rounds']), 1)
        self.assertEqual(result['model_status'], 'time_budget_exhausted')
        self.assertEqual(len(self.model_calls), 2)
        self.assertEqual(self.host_calls, [])

    def test_model_budget_exhaustion_does_not_start_another_round(self):
        def exhausted():
            raise BudgetExceeded('fixture exhausted')
        result = self.client({1: [exhausted]}).run()
        self.assertEqual(result['model_status'], 'budget_exhausted')
        self.assertEqual(len(self.model_calls), 1)
        self.assertEqual(self.host_calls, [])

    def test_stagnation_closeout_can_register_without_more_investigation(self):
        read = [('read_log', {'start': 1, 'end': 1})]
        result = self.client({1: [read, read, [self.register(), self.finish()]]},
                             max_rounds=5, stagnation=1).run()
        self.assertEqual(len(result['rounds']), 2, result)
        self.assertEqual(self.host_calls, [(2, 'dependencies', {'query': 'missing.h'})])

    def test_ordinary_unavailable_query_cannot_register_the_same_action(self):
        client = self.client({1: [[('query_dependencies', {'query': 'missing.h'})],
                                  [self.register(arguments='{ "query" : "missing.h" }'), self.finish()]]})
        def unavailable(candidate, number, operation='validate', arguments=None):
            self.host_calls.append((number, operation, arguments))
            return {'status': 'unavailable', 'reason': 'matching_frozen_dependency_inventory_unavailable'}
        client.backend.request = unavailable
        result = client.run()
        self.assertEqual(len(result['rounds']), 1, result)
        self.assertEqual(self.host_calls, [(1, 'dependencies', {'query': 'missing.h'})])
        self.assertTrue(any(event.get('result', {}).get('error') ==
                            'repeated_next_action_without_progress' for event in client.events))

    def test_ordinary_unknown_diagnostics_cannot_register_again_without_new_input(self):
        action = ('continue_repair', {'tool_name': 'read_diagnostics', 'arguments': '{}',
                                     'reason': 'Need the exact missing crash evidence.'})
        client = self.client({1: [[('read_diagnostics', {})], [action, self.finish()]]})
        def unknown(candidate, number, operation='validate', arguments=None):
            self.host_calls.append((number, operation, arguments))
            return {'status': 'unknown', 'reason': 'candidate_material_unavailable'}
        client.backend.request = unknown
        result = client.run()
        self.assertEqual(len(result['rounds']), 1, result)
        self.assertEqual(self.host_calls, [(1, 'diagnostics', {})])

    def test_existing_candidate_handoff_occurs_after_closeout_not_inside_tool_dispatch(self):
        client = self.client({1: [lambda: [self.edit()], [self.finish()]]})
        backend_request = client.backend.request
        def observe(candidate, number, operation='validate', arguments=None):
            if operation == 'validate':
                self.assertEqual(client.events[-1].get('event'), 'candidate_handoff')
                self.assertTrue(any(event.get('event') == 'closeout_complete' for event in client.events))
            return backend_request(candidate, number, operation, arguments)
        client.backend.request = observe
        result = client.run()
        self.assertEqual(result['build_status'], 'success', result)
        self.assertEqual(result['build_attempts'], 1)
        self.assertEqual(len(result['rounds']), 1)
        self.assertEqual(len(self.model_calls), 2)

    def test_competition_keeps_its_original_finish_only_boundary(self):
        context = CaseContext.load(self.root, mode='competition')
        model = self.model({1: [[('read_log', {'start': 1, 'end': 1})],
                                [self.register(), self.finish()]]})
        client = AutoRepairClient(context, model, max_rounds=1, time_budget=self.budget)
        client.run()
        self.assertEqual(self.model_calls[-1]['tools'], ['finish'])
        self.assertEqual(self.model_calls[-1]['force'], 'finish')
        self.assertIsNone(client.next_action)
        self.assertEqual(self.host_calls, [])


if __name__ == '__main__':
    unittest.main()
