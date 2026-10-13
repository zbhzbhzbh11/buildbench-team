"""Actual native payload capacity regressions; transport alone is scripted."""
from copy import deepcopy
import json
import os
from pathlib import Path
import unittest

from src.budget import CaseBudget
from src.common import digest
from src.controller import SYSTEM
from src.request_planner import RequestPlanner
from src.tests import test_early_finish_capacity as capacity_fixture
from src.tests import test_runtime as runtime_fixture
from src.tests.test_repair_workflow import diagnosis, gap, PATH


def record_wire(name, bodies, metrics):
    destination = os.environ.get('BUILD_BENCH_ROUND4_PLANNER_EVIDENCE_DIR')
    if destination:
        target = Path(destination) / name
        target.mkdir(parents=True, exist_ok=True)
        for index, body in enumerate(bodies, 1):
            (target / f'{index:02d}.request.json').write_bytes(body)
        (target / 'metrics.json').write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


class RoundFourPlannerCapacityTests(unittest.TestCase):
    def setUp(self):
        self.fixture = capacity_fixture.EarlyFinishCapacityTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_selected_finish_keeps_the_actual_probe_residual_ceiling(self):
        context = self.fixture.context
        text = 'observed source\n' * 220
        version = digest(text.encode())
        context.sync({PATH: version})
        context.observe('read_file', {}, {'ok': True, 'path': PATH, 'sha256': version,
            'offset': 0, 'content': text, 'total': len(text)})
        context.observe('list_files', {}, {'ok': True, 'files': [
            {'path': f'input/include/header_{index:02d}.h', 'sha256': version} for index in range(60)]})
        for index in range(3):
            context.observe('search_knowledge', {'query': f'observed topic {index}'},
                {'ok': True, 'knowledge_sha256': 'd' * 64,
                 'items': [{'id': str(index), 'text': 'Untrusted supplementary data. ' * 70}]})
        # Today's independently serialized minimum normal/finish reserve is
        # 20548+3455: normal fits 23000, but the pair does not. 26000 permits
        # a real pair. Keep this fixture inside that measured pressure window.
        budget = CaseBudget(token_limit=23000)
        audit = deepcopy(context.audit)
        plan = self.fixture.plan(budget)
        self.assertEqual(plan.allowed_tools, ('finish',))
        capacity = plan.metrics['finish_capacity']
        probe = capacity['finish_probe_adjustments'][-1]
        self.assertLessEqual(len(plan.body), probe['input_bytes'])
        self.assertEqual(capacity['finish_request_reserved_tokens'], len(plan.body) + 1024)
        self.assertEqual(capacity['normal_and_finish_reserved_tokens'],
                         capacity['normal_request_reserved_tokens'] + len(plan.body) + 1024)
        self.assertEqual(plan.body, self.fixture.provider.prepare(SYSTEM, plan.history, 512,
                         allowed_tools=('finish',)))
        facts = json.loads(plan.history[0]['content'])
        self.assertFalse(facts['final_call']['candidate_available'])
        self.assertIn('no_applied_candidate', facts['final_call']['limitations'])
        self.assertEqual(context.audit, audit)
        self.assertEqual((budget.calls, self.fixture.ledger.summary()['attempts']), (0, 0))
        record_wire('selected-finish', [plan.body], plan.metrics)

    def test_normal_history_residual_accounts_for_actual_native_finish(self):
        text = 'current source\n' * 410
        context = self.fixture.context
        version = digest(text.encode())
        context.sync({PATH: version})
        context.observe('read_file', {}, {'ok': True, 'path': PATH, 'sha256': version,
            'offset': 0, 'content': text, 'total': len(text)})
        budget = CaseBudget(token_limit=40129)
        planner = RequestPlanner(4096)
        options = dict(stage='case1', input_price=2, output_price=8,
                       pricing_basis='synthetic conservative', remaining_calls=8)
        plan = planner.plan(self.fixture.provider, SYSTEM, context, budget,
                            self.fixture.ledger, **options)
        self.assertIsNone(plan.allowed_tools)
        finish = RequestPlanner(4096)._plan(self.fixture.provider, SYSTEM, deepcopy(context),
            budget, self.fixture.ledger, **options, finalize_reason='token_capacity', preceding=plan)
        # Both sides are independently serialized wire, including two framing
        # allowances and their actual output caps, rather than a captured metric.
        actual_pair = len(plan.body) + len(finish.body) + 1024 + plan.max_output + finish.max_output
        self.assertLessEqual(actual_pair, 40129)
        self.assertEqual(plan.metrics['finish_capacity']['normal_and_finish_reserved_tokens'], actual_pair)
        facts = json.loads(plan.history[0]['content'])
        self.assertEqual(facts['sources'][PATH]['model_visible_ranges'], [[0, len(text)]])
        self.assertEqual(''.join(piece['content'] for piece in facts['sources'][PATH]['fragments']), text)
        self.assertEqual((budget.calls, self.fixture.ledger.summary()['attempts']), (0, 0))
        record_wire('balance-40129', [plan.body, finish.body], plan.metrics)

    def test_minimal_output_actual_pair_has_both_sides_of_seventy_four_token_boundary(self):
        # The historical 34172+12531 exceeded 46629 by 74. Freeze today's
        # minimal legal output on both requests so no further output reduction
        # can legitimately move this test's measured body boundary.
        context = deepcopy(self.fixture.context)
        context.workflow['workflow_phase'] = 'diagnose'
        context.initial['environment']['observed_metadata'] = 'x' * 8000
        options = dict(stage='case1', input_price=2, output_price=8,
                       pricing_basis='synthetic conservative', remaining_calls=6)
        # Start from a lower actual balance so optional context is already
        # compact. An ample-room payload is not a minimum body boundary.
        ample = CaseBudget(token_limit=40129)
        closing = RequestPlanner(512).plan(self.fixture.provider, SYSTEM, deepcopy(context),
            ample, self.fixture.ledger, **options)
        normal = RequestPlanner(512)._plan(self.fixture.provider, SYSTEM, deepcopy(context),
            ample, self.fixture.ledger, **options, following=closing)
        finish = RequestPlanner(512)._plan(self.fixture.provider, SYSTEM, deepcopy(context),
            ample, self.fixture.ledger, **options, finalize_reason='token_capacity', preceding=normal)
        self.assertIsNone(normal.allowed_tools)
        boundary = len(normal.body) + len(finish.body) + 2 * 512 + normal.max_output + finish.max_output
        self.assertEqual((normal.max_output, finish.max_output), (512, 512))
        for delta in (-74, 74):
            room = boundary + delta
            budget = CaseBudget(token_limit=room)
            plan = RequestPlanner(512).plan(self.fixture.provider, SYSTEM, deepcopy(context),
                budget, self.fixture.ledger, **options)
            with self.subTest(delta=delta):
                self.assertIsNone(plan.code)
                self.assertEqual(plan.max_output, 512)
                self.assertEqual(plan.metrics['reserved_tokens'], len(plan.body) + 1024)
                self.assertLessEqual(len(plan.body) + 1024, room)
                if delta < 0:
                    self.assertEqual(plan.allowed_tools, ('finish',))
                    self.assertFalse(plan.metrics['finish_capacity']['normal_and_finish_fit_tokens'])
                else:
                    self.assertIsNone(plan.allowed_tools)
                    counterpart = RequestPlanner(512)._plan(self.fixture.provider, SYSTEM, deepcopy(context),
                        budget, self.fixture.ledger, **options, finalize_reason='token_capacity', preceding=plan)
                    actual_pair = len(plan.body) + len(counterpart.body) + 2048
                    self.assertLessEqual(actual_pair, room)
                    self.assertEqual(plan.metrics['finish_capacity']['normal_and_finish_reserved_tokens'], actual_pair)
                record_wire(f'boundary-{delta}', [plan.body], {'room': room, 'boundary': boundary,
                            'selected': plan.metrics})
        self.assertEqual(self.fixture.ledger.summary()['attempts'], 0)

        # A larger balance must also serialize a legal pair; otherwise an
        # intermediate finish size was used as a stale normal history ceiling.
        room = boundary + 412
        plan = RequestPlanner(512).plan(self.fixture.provider, SYSTEM, deepcopy(context),
            CaseBudget(token_limit=room), self.fixture.ledger, **options)
        self.assertIsNone(plan.allowed_tools)
        counterpart = RequestPlanner(512)._plan(self.fixture.provider, SYSTEM, deepcopy(context),
            CaseBudget(token_limit=room), self.fixture.ledger, **options,
            finalize_reason='token_capacity', preceding=plan)
        self.assertLessEqual(len(plan.body) + len(counterpart.body) + 2048, room)


class RoundFourNaturalSchemaCorrectionTests(unittest.TestCase):
    def test_unpaid_normal_pair_cannot_block_or_charge_an_affordable_native_finish(self):
        fixture = runtime_fixture.RuntimeTests(methodName='runTest')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        # Preserve the asserted 28000 balance and unknown1512 charge. Inert
        # observed input metadata adds real wire bytes, never repair guidance.
        # Actual current normal reserve26311 fits; normal+finish30028 does not.
        task = fixture.root / 'input/task.json'
        metadata = json.loads(task.read_text(encoding='utf-8'))
        metadata['platform']['offline_observed_metadata'] = 'x' * 5000
        task.write_text(json.dumps(metadata), encoding='utf-8')
        budget = CaseBudget(token_limit=29512)
        unknown = budget.reserve(300, 700)
        budget.settle(unknown, error='timeout')

        def finish(history):
            facts = json.loads(history[0]['content'])
            self.assertEqual(facts['budget']['allowed_tools'], ['finish'])
            self.assertEqual(facts['budget']['unknown_reserved_tokens'], 1512)
            self.assertEqual(facts['budget']['remaining_tokens'], 28000)
            return {'action': 'finish', 'message': 'No candidate applied. Missing source evidence; target build unverified.'}

        report, provider, ledger = fixture.run_script([finish], protocol_profile='deepseek', max_attempts=6,
                                                     case_budget_override=budget)
        request = report['requests'][0]
        capacity = request['finish_capacity']
        self.assertTrue(capacity['normal_request_fits'])
        self.assertFalse(capacity['normal_and_finish_fit_tokens'])
        self.assertGreater(capacity['normal_request_reserved_tokens'] + len(provider.bodies[0]) + 1024, 28000)
        self.assertLessEqual(len(provider.bodies[0]) + 1024, 28000)
        self.assertEqual(request['reserved_tokens'], len(provider.bodies[0]) + 1024)
        self.assertNotIn('preceding_and_request_fit_tokens', request['adjustments'][0])
        self.assertEqual(report['http_attempts'], 1)
        self.assertEqual(ledger.summary()['attempts'], 1)
        self.assertEqual((budget.summary()['known_actual_tokens'], budget.summary()['unknown_reserved_tokens']), (50, 1512))
        self.assertEqual(budget.calls, 2)
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertEqual(fixture.file.read_bytes(), b'int value = 1;\n')
        record_wire('affordable-finish-alone', provider.bodies, report)

    def test_natural_compression_keeps_three_tool_correction_despite_omitted_surrounding_logs(self):
        fixture = runtime_fixture.RuntimeTests(methodName='runTest')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        source = 'int value = 1;\n' + '/* observed context */\n' * 59
        fixture.file.write_bytes(source.encode())
        logs = ['ordinary observed compiler output ' + 'x' * 390 + '\n'] * 60
        logs[29] = 'main.c:1: error: unsupported flag\n'
        (fixture.root / 'input/initial-build.log').write_bytes(''.join(logs).encode())
        malformed = diagnosis('fill_gap', [gap(), {**gap(), 'id': 'G2'}])
        malformed['gaps'][1].pop('status')
        malformed['source_evidence'] = [{'path': PATH, 'sha256': digest(source.encode()),
            'offset': 0, 'end_offset': len(source)}]
        malformed['log_lines'] = [30]
        malformed['supporting_evidence'] = ['Observed compiler failure at log line 30.']
        first = {'status': 'completed', 'usage': {'input_tokens': 10000, 'output_tokens': 20},
            'output': [{'type': 'function_call', 'call_id': 'read-log', 'name': 'read_log_window',
                        'arguments': json.dumps({'start': 1, 'count': 60})},
                       {'type': 'function_call', 'call_id': 'read-source', 'name': 'read_file',
                        'arguments': json.dumps({'path': PATH})}]}
        refused = fixture.native_envelope('responses', 2,
            {'action': 'record_diagnosis', 'diagnosis': malformed}, 'Observed gap needs a discriminator.')
        refused['usage'] = {'input_tokens': 30000, 'output_tokens': 622}

        def retry(history):
            facts = json.loads(history[0]['content'])
            self.assertEqual(facts['budget']['remaining_tokens'], 39358)
            self.assertEqual(facts['budget'].get('allowed_tools'), ['record_diagnosis', 'apply_edits', 'finish'])
            self.assertEqual(facts['budget']['request_scope_reason'], 'diagnosis_schema_correction')
            self.assertEqual(facts['repair_workflow']['expected_next_actions'], facts['budget']['allowed_tools'])
            self.assertEqual(facts['repair_workflow']['schema_correction']['field'], 'diagnosis.gaps[1]')
            self.assertEqual(facts['repair_workflow']['schema_correction']['required_fields'], ['status'])
            self.assertEqual(facts['repair_workflow']['gaps'], [])
            visible = ''.join(window['text'] for window in facts['initial']['log_windows'])
            self.assertIn('30: main.c:1: error:', visible)
            self.assertNotIn('20: ordinary observed compiler output', visible)
            self.assertEqual(facts['sources'][PATH]['model_visible_ranges'], [[0, len(source)]])
            corrected = deepcopy(malformed)
            corrected['gaps'][1]['status'] = 'open'
            return {'action': 'record_diagnosis', 'diagnosis': corrected}

        report, provider, ledger = fixture.run_script([{'raw_envelope': first}, {'raw_envelope': refused}, retry,
            {'action': 'finish', 'message': 'No candidate. Registered gaps unresolved; target build unverified.'}],
            protocol_profile='deepseek', max_attempts=8)
        request = report['requests'][2]
        self.assertEqual(request['level'], 2)
        self.assertTrue(request['finish_capacity']['normal_and_finish_fit_tokens'])
        self.assertLessEqual(request['finish_capacity']['normal_and_finish_reserved_tokens'], 39358)
        self.assertEqual([tool['name'] for tool in json.loads(provider.bodies[2])['tools']],
                         ['record_diagnosis', 'apply_edits', 'finish'])
        self.assertEqual(request['reserved_tokens'], len(provider.bodies[2]) + 512 + request['max_output'])
        self.assertEqual(ledger.summary()['attempts'], 4)
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertFalse(report['candidate']['modified_paths'])
        audit = json.loads((fixture.output / 'history.json').read_text())
        outputs = [json.loads(item['output']) for item in audit if item.get('type') == 'function_call_output']
        self.assertFalse(outputs[2]['ok'])
        self.assertFalse(outputs[2]['schema_correction']['rejected_gaps_registered'])
        self.assertTrue(outputs[3]['ok'])
        self.assertEqual(fixture.file.read_text(), source)
        record_wire('natural-schema-correction', provider.bodies, report)

    def test_last_native_call_keeps_pending_schema_and_honest_source_visibility(self):
        for protocol in ('responses', 'chat_completions'):
            with self.subTest(protocol=protocol):
                fixture = runtime_fixture.RuntimeTests(methodName='runTest')
                fixture.setUp()
                self.addCleanup(fixture.doCleanups)
                source = 'int value = 1;\n' + '/* observed context */\n' * 300
                fixture.file.write_bytes(source.encode())
                malformed = diagnosis('fill_gap', [gap()])
                malformed['gaps'][0].pop('status')
                malformed['source_evidence'] = [{'path': PATH, 'sha256': digest(source.encode()),
                    'offset': 0, 'end_offset': len(source)}]
                envelope = fixture.native_envelope(protocol, 1,
                    {'action': 'record_diagnosis', 'diagnosis': malformed}, 'Observed question remains unresolved.')
                envelope['usage'] = ({'input_tokens': 39821, 'output_tokens': 0} if protocol == 'responses'
                                     else {'prompt_tokens': 39821, 'completion_tokens': 0})

                def finish(history):
                    facts = json.loads(history[0]['content'])
                    self.assertEqual(facts['budget']['remaining_calls'], 1)
                    self.assertEqual(facts['budget']['remaining_tokens'], 40129)
                    self.assertEqual(facts['budget']['allowed_tools'], ['finish'])
                    self.assertEqual(facts['repair_workflow']['expected_next_actions'], ['finish'])
                    self.assertTrue(facts['repair_workflow']['schema_correction']['deferred_until_resumed'])
                    self.assertFalse(facts['repair_workflow']['schema_correction']['rejected_gaps_registered'])
                    self.assertIn('unresolved_diagnosis_schema', facts['final_call']['limitations'])
                    self.assertIn('no_applied_candidate', facts['final_call']['limitations'])
                    self.assertEqual(facts['sources'][PATH]['sha256'], digest(source.encode()))
                    self.assertEqual(facts['sources'][PATH]['observed_ranges'], [[0, len(source)]])
                    self.assertEqual(facts['sources'][PATH]['fragments'], [])
                    self.assertEqual(facts['sources'][PATH]['model_visible_ranges'], [])
                    return {'action': 'finish', 'message': 'No candidate. Diagnosis schema unresolved. Target build unverified.'}

                report, provider, ledger = fixture.run_script([
                    {'action': 'read_file', 'path': PATH}, {'raw_envelope': envelope}, finish],
                    protocol_profile='deepseek', native_chat=protocol == 'chat_completions', max_attempts=3)
                request = report['requests'][-1]
                self.assertEqual(request['finalize_reason'], 'last_call')
                self.assertEqual(request['reserved_tokens'], len(provider.bodies[-1]) + 1024)
                self.assertEqual(request['model_visible_source_ranges'], {})
                self.assertEqual(report['termination']['kind'], 'model_finished')
                self.assertEqual(ledger.summary()['attempts'], 3)
                self.assertFalse(report['candidate']['modified_paths'])
                self.assertEqual(fixture.file.read_text(), source)
                record_wire(f'last-call-{protocol}', provider.bodies, report)


if __name__ == '__main__':
    unittest.main()
