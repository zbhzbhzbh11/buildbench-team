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

    def test_candidate_without_finish_is_handed_off_after_illegal_or_empty_closeout(self):
        invalid=('continue_repair',{'tool_name':'read_file_tool','arguments':'{"file_path":"code"}','reason':'read pending source'})
        for closing in ([invalid],[]):
            with self.subTest(closing=closing):
                self.host_calls.clear();self.model_calls.clear();self.clock=0.;self.budget=RoundTimeBudget(1200,clock=lambda:self.clock)
                (self.context.repo/'code').write_text('0\n')
                client=self.client({1:[lambda:[self.edit()],closing]})
                result=client.run()
                self.assertEqual(result['build_status'],'success',result)
                self.assertEqual([x[1] for x in self.host_calls],['validate'])
                self.assertEqual(len(self.model_calls),2)

    def test_two_rounds_failed_h1_and_unfinished_h2_do_not_share_build_status(self):
        def edit_two():
            text=(self.context.repo/'code').read_text()
            return [('modify_file_tool',{'file_path':'code','new_content':'2\n','expected_hash':hashlib.sha256(text.encode()).hexdigest()})]
        invalid=('continue_repair',{'tool_name':'edit_file_tool','arguments':'not json','reason':'clean header'})
        client=self.client({1:[lambda:[self.edit()], [self.finish()]],2:[edit_two,[invalid]]})
        original=client.backend.request
        def request(candidate,number,operation='validate',arguments=None):
            result=original(candidate,number,operation,arguments)
            if operation=='validate' and number==1:result.update(status='build_failed',artifacts=[])
            return result
        client.backend.request=request;result=client.run()
        self.assertEqual([x[0] for x in self.host_calls if x[1]=='validate'],[1,2])
        self.assertEqual(result['build_status'],'success',result)
        self.assertEqual(result['build_attempts'],2)

    def test_same_preflight_rejection_is_not_submitted_again_by_closeout(self):
        client=self.client({1:[lambda:[self.edit(),('check_build_result',{})],[]]})
        client.max_builds=1
        def rejected(candidate,number,operation='validate',arguments=None):
            self.host_calls.append((number,operation,arguments))
            return {'candidate_hash':candidate,'status':'candidate_rejected','target_build_started':False,'reason':'source_command_failed'}
        client.backend.request=rejected;result=client.run()
        self.assertEqual([x[1] for x in self.host_calls],['validate'])
        self.assertEqual(result['build_attempts'],0)

    def test_inflight_validation_cannot_be_resubmitted_by_closeout(self):
        from src import managed
        client=self.client({});client.attempt=1;client.attempt_build_start=0;client.round_input_hash=client.initial_hash
        client.dispatch(*('modify_file_tool',json.dumps(self.edit()[1])))
        def lost(candidate,number,operation='validate',arguments=None):
            self.host_calls.append((number,operation,arguments));raise RuntimeError('response_missing')
        client.backend.request=lost
        with self.assertRaisesRegex(RuntimeError,'response_missing'):client.verify()
        managed.handoff_candidate(client)
        self.assertEqual(len(self.host_calls),1)
        self.assertEqual(client.events[-1]['reason'],'validation_in_flight')

    def test_bound_success_with_review_pending_only_reviews(self):
        client=self.client({1:[lambda:[self.edit()],[self.finish()]],2:[[self.finish()]]})
        original=client.backend.request;built={}
        def request(candidate,number,operation='validate',arguments=None):
            if operation=='review':
                self.host_calls.append((number,operation,arguments));return {**built,'target_build_started':False,'review_pending_action':False}
            result=original(candidate,number,operation,arguments)
            if operation=='validate':result['review_pending_action']=True;built.update(result)
            return result
        client.backend.request=request;result=client.run()
        self.assertEqual([x[1] for x in self.host_calls if x[1] in ('validate','review')],['validate','review'])
        self.assertEqual(result['build_attempts'],1)

    def test_expired_modified_candidate_keeps_explicit_unverified_reason(self):
        def expired():self.clock+=1200;return []
        result=self.client({1:[lambda:[self.edit()],expired]}).run()
        self.assertEqual(result['candidate_status'],'modified')
        self.assertEqual(self.host_calls,[])
        self.assertEqual(result['handoff_skipped_reason'],'round_time_budget_exhausted')

    def test_registration_reports_tool_and_json_errors_without_writing(self):
        client=self.client({});before=(self.context.repo/'code').read_bytes()
        for tool,args,errors in (
            ('edit_file_tool','not json',['unsupported_continuation_tool','invalid_next_action_json']),
            ('edit_file_tool','{}',['unsupported_continuation_tool']),
            ('get_file_content_tool','{"wrong":1}',['invalid_next_action_schema']),
            ('get_file_content_tool','{"file_path":"code"}',[])):
            result=client.dispatch('continue_repair',json.dumps({'tool_name':tool,'arguments':args,'reason':'inspect source'}))
            self.assertEqual(result.get('errors',[]),errors,result)
            self.assertEqual((self.context.repo/'code').read_bytes(),before)

    def test_registration_without_finish_survives_failed_candidate_handoff(self):
        client=self.client({1:[lambda:[self.edit()],[self.register()]],2:[[self.finish()]]})
        original=client.backend.request
        def request(candidate,number,operation='validate',arguments=None):
            result=original(candidate,number,operation,arguments)
            if operation=='validate':result.update(status='build_failed',artifacts=[])
            return result
        client.backend.request=request;result=client.run()
        self.assertEqual([x[1] for x in self.host_calls],['validate','dependencies'])
        self.assertEqual(len(result['rounds']),2);self.assertEqual(result['build_attempts'],1)

    def test_restoring_all_edits_does_not_create_a_candidate(self):
        def restore():
            text=(self.context.repo/'code').read_text()
            return [('modify_file_tool',{'file_path':'code','new_content':'0\n','expected_hash':hashlib.sha256(text.encode()).hexdigest()})]
        result=self.client({1:[lambda:[self.edit()],restore,[]]},max_rounds=2).run()
        self.assertEqual(result['candidate_status'],'unchanged');self.assertEqual(self.host_calls,[])

    def test_h2_time_exhaustion_preserves_h1_failure_only_as_history(self):
        def changed():
            text=(self.context.repo/'code').read_text()
            return [('modify_file_tool',{'file_path':'code','new_content':'2\n','expected_hash':hashlib.sha256(text.encode()).hexdigest()})]
        def expired():self.clock+=1200;return []
        client=self.client({1:[lambda:[self.edit()],[self.finish()]],2:[changed,expired]})
        original=client.backend.request
        def failed(candidate,number,operation='validate',arguments=None):
            result=original(candidate,number,operation,arguments);result.update(status='build_failed',artifacts=[]);return result
        client.backend.request=failed;result=client.run()
        self.assertEqual(result['build_status'],'unverified')
        self.assertEqual(result['last_validation']['status'],'build_failed')
        self.assertNotEqual(result['last_validation']['candidate_hash'],result['candidate_hash'])
        self.assertEqual(result['build_attempts'],1)

    def test_environment_failure_stops_handoff_even_after_another_source_edit(self):
        def changed():
            text=(self.context.repo/'code').read_text()
            return [('modify_file_tool',{'file_path':'code','new_content':'2\n','expected_hash':hashlib.sha256(text.encode()).hexdigest()})]
        client=self.client({1:[lambda:[self.edit(),('check_build_result',{})],changed,[self.finish()]]},max_rounds=3)
        def blocked(candidate,number,operation='validate',arguments=None):
            self.host_calls.append((number,operation,arguments))
            return {'status':'environment_error','candidate_hash':candidate,'target_build_started':False,'reason':'fixture_environment_blocked'}
        client.backend.request=blocked;result=client.run()
        self.assertEqual(len(self.host_calls),1)
        self.assertEqual(result['model_status'],'environment_error')
        self.assertEqual(result['build_status'],'unverified')

    def test_validation_transport_error_stops_without_another_model_request(self):
        for error in (OSError,ValueError):
            with self.subTest(error=error):
                self.host_calls.clear();self.model_calls.clear();self.clock=0.;self.budget=RoundTimeBudget(1200,clock=lambda:self.clock)
                (self.context.repo/'code').write_text('0\n')
                client=self.client({1:[lambda:[self.edit(),('check_build_result',{})]]})
                def broken(candidate,number,operation='validate',arguments=None):
                    self.host_calls.append((number,operation,arguments));raise error('invalid_feedback_receipt')
                client.backend.request=broken;result=client.run()
                self.assertEqual(len(self.model_calls),1)
                self.assertEqual(result['model_status'],'model_error')
                self.assertEqual(result['validation_inflight']['error_type'],error.__name__)

    def test_host_stop_receipt_ends_without_another_model_or_validation_request(self):
        client=self.client({1:[lambda:[self.edit(),('check_build_result',{})]]})
        def stopped(candidate,number,operation='validate',arguments=None):
            self.host_calls.append((number,operation,arguments))
            return {'status':'unverified','candidate_hash':candidate,'target_build_started':False,'reason':'user_stop'}
        client.backend.request=stopped;result=client.run()
        self.assertEqual(len(self.model_calls),1)
        self.assertEqual(result['stop_reason'],'user_stop')
        self.assertEqual(len(self.host_calls),1)
        self.assertIsNone(result['validation_inflight'])

    def test_unconfirmed_validation_expiry_cannot_use_registered_next_round(self):
        from src.runtime import TimeBudgetExceeded
        client=self.client({1:[lambda:[self.register(),self.edit(),('check_build_result',{})]]},max_rounds=3)
        def expired(candidate,number,operation='validate',arguments=None):
            self.host_calls.append((number,operation,arguments));raise TimeBudgetExceeded('unconfirmed validation')
        client.backend.request=expired;result=client.run()
        self.assertEqual(len(self.model_calls),1)
        self.assertEqual(len(self.host_calls),1)
        self.assertEqual(len(result['rounds']),1)


if __name__ == '__main__':
    unittest.main()
