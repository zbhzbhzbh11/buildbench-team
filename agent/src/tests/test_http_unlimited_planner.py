"""Unlimited HTTP still uses real native wire and all remaining resource guards."""
from copy import deepcopy
import json
import os
from pathlib import Path
import unittest

from src.budget import CaseBudget, Ledger
from src.case_loader import Workspace
from src.common import digest
from src.controller import SYSTEM, run
from src.providers import Provider
from src.repair_workflow import RepairWorkflow
from src.request_planner import RequestPlanner
from src.tests import test_early_finish_capacity as capacity_fixture
from src.tests import test_runtime as runtime_fixture
from src.tests.test_repair_workflow import diagnosis, PATH, HASH
from src.tool_registry import specs


class UnlimitedPlannerTests(unittest.TestCase):
    def setUp(self):
        self.fixture = capacity_fixture.EarlyFinishCapacityTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def plan(self, budget, calls=None):
        return RequestPlanner(4096).plan(self.fixture.provider, SYSTEM, self.fixture.context,
            budget, self.fixture.ledger, stage='case1', input_price=2, output_price=8,
            pricing_basis='synthetic conservative', remaining_calls=calls)

    def test_none_is_native_json_null_and_keeps_bounded_actual_followup_estimates(self):
        budget = CaseBudget()
        plan = self.plan(budget)
        self.assertIsNone(plan.code)
        self.assertIsNone(plan.allowed_tools)
        facts = json.loads(plan.history[0]['content'])
        self.assertIsNone(facts['budget']['remaining_calls'])
        future = facts['budget']['planned_followup_reservation']
        self.assertEqual(future['estimated_calls'], 2)
        self.assertEqual(future['total_estimated_calls'], 3)
        self.assertIs(future['fits_remaining_calls'], True)
        self.assertIsNone(plan.metrics['finalize_reason'])
        self.assertEqual(plan.metrics['reserved_tokens'], len(plan.body) + 512 + plan.max_output)
        self.assertLessEqual(plan.metrics['finish_capacity']['normal_and_finish_reserved_tokens'], 80000)
        self.assertNotIn(b'Infinity', plan.body)
        self.assertEqual((budget.calls, self.fixture.ledger.summary()['attempts']), (0, 0))

    def test_none_does_not_override_token_finish_or_unknown_usage_reservation(self):
        budget = CaseBudget(token_limit=19512)
        unknown = budget.reserve(300, 700)
        budget.settle(unknown, error='timeout')
        plan = self.plan(budget)
        self.assertIsNone(plan.code)
        self.assertEqual(plan.allowed_tools, ('finish',))
        self.assertEqual(plan.metrics['finalize_reason'], 'token_capacity')
        facts = json.loads(plan.history[0]['content'])
        self.assertIsNone(facts['budget']['remaining_calls'])
        self.assertEqual(facts['budget']['unknown_reserved_tokens'], 1512)
        self.assertEqual(plan.metrics['reserved_tokens'], len(plan.body) + 1024)
        self.assertLessEqual(len(plan.body) + 1024, 18000)
        self.assertEqual((budget.calls, self.fixture.ledger.summary()['attempts']), (1, 0))

    def test_unlimited_output_correction_and_finite_last_call_remain_distinct(self):
        planner = RequestPlanner(4096)
        self.fixture.context.last_error = 'output_incomplete'
        planner.previous_output = 1024
        self.assertEqual(planner.output(self.fixture.context, 80000, None), ('protocol_correction', 2048))
        self.fixture.context.last_error = None
        plan = self.plan(CaseBudget(), calls=1)
        self.assertEqual(plan.allowed_tools, ('finish',))
        self.assertEqual(plan.metrics['finalize_reason'], 'last_call')
        self.assertEqual(json.loads(plan.history[0]['content'])['budget']['remaining_calls'], 1)

    def test_none_drops_only_call_pressure_and_token_convergence_still_applies(self):
        workflow = RepairWorkflow()
        budget = CaseBudget()
        workflow.before_request(self.fixture.context, budget.summary(), None)
        self.assertEqual(workflow.phase, 'locate')
        record = budget.reserve(30000, 100)
        budget.settle(record, {'prompt_tokens': 30000, 'completion_tokens': 0})
        workflow.before_request(self.fixture.context, budget.summary(), None)
        self.assertEqual(workflow.phase, 'diagnose')
        finite = RepairWorkflow()
        finite.before_request(self.fixture.context, budget.summary(), 1)
        self.assertEqual(finite.phase, 'finalize')


class ScriptedNative(Provider):
    """The only replaced boundary is transport; parser and feedback are real."""
    def __init__(self, protocol, script):
        super().__init__('https://example.invalid/v1', 'synthetic-key', 'synthetic-model',
            provider_id='deepseek', protocol=protocol, mode='native', parameters={}, tool_specs=specs())
        self.script = iter(script)
        self.bodies = []
        self.timeouts = []

    def complete_prepared(self, body):
        self.bodies.append(body)
        self.timeouts.append(self.timeout)
        wire = json.loads(body)
        history = wire['input'] if self.protocol == 'responses' else wire['messages'][1:]
        decision = next(self.script)
        if callable(decision):
            decision = decision(history)
        return self.parse(runtime_fixture.RuntimeTests.native_envelope(self.protocol, len(self.bodies),
            decision, 'Only the declared native action executes.'))


class UnlimitedNativeChainTests(unittest.TestCase):
    def setUp(self):
        self.fixture = runtime_fixture.RuntimeTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def runner(self, protocol, script, *, budget=None, fee=1, finite_calls=None, seed_unknown=False):
        provider = ScriptedNative(protocol, script)
        ledger = Ledger(self.fixture.root / f'{protocol}-ledger.json', max_cny=fee,
            max_attempts=None, provider_limits=None, stage_limits=None)
        budget = budget or CaseBudget()
        unknown = None
        if seed_unknown:
            record = budget.reserve(300, 700)
            budget.settle(record, error='timeout')
            unknown = ledger.reserve('deepseek', 'case1', 300, 700, 2, 10, 'synthetic conservative')
            ledger.settle(unknown, error='timeout')
        report = run(Workspace.load(self.fixture.root, development=False), provider, ledger, budget,
            self.fixture.output / protocol, stage='case1', input_price=2, output_price=10,
            pricing_basis='synthetic conservative', max_attempts=finite_calls)
        self.record(f'{self._testMethodName}/{protocol}', provider, report)
        return report, provider, ledger, budget, unknown

    @staticmethod
    def record(name, provider, report):
        destination = os.environ.get('BUILD_BENCH_HTTP_AMENDMENT_EVIDENCE_DIR')
        if destination:
            root = Path(destination) / name
            root.mkdir(parents=True, exist_ok=True)
            for index, body in enumerate(provider.bodies, 1):
                (root / f'{index:02d}.request.json').write_bytes(body)
            (root / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    def test_fourteen_progressing_native_requests_finish_without_http_cap_on_both_protocols(self):
        for protocol in ('responses', 'chat_completions'):
            with self.subTest(protocol=protocol):
                observed = {PATH: HASH}
                script = [{'action': 'read_file', 'path': PATH}]
                last_gap = None
                for number in range(1, 7):
                    path = f'input/discriminator_{number}.c'
                    content = f'int discriminator_{number} = {number};\n'.encode()
                    (self.fixture.file.parent / f'discriminator_{number}.c').write_bytes(content)
                    current_gap = {'id': f'G{number}', 'question': f'Which current value does discriminator {number} supply?',
                        'target': {'tool': 'read_file', 'path': path, 'offset': 0, 'limit': 100},
                        'expected_discriminator': 'The current original text supplies the exact value.', 'status': 'open'}
                    gaps = ([{**last_gap, 'status': 'answered', 'resolution': 'Declared current original was observed.'}]
                            if last_gap else []) + [current_gap]
                    data = diagnosis('fill_gap', gaps)
                    data['source_evidence'] = [{'path': name, 'sha256': version} for name, version in observed.items()]
                    data['hypothesis_status'] = 'suspected'
                    script.extend([{'action': 'record_diagnosis', 'diagnosis': data},
                        {'action': 'read_file', 'path': path, 'offset': 0, 'limit': 100,
                         'evidence': {'gap_id': f'G{number}', 'reason': 'Read the accepted exact current discriminator.'}}])
                    observed[path] = digest(content)
                    last_gap = current_gap
                script.append({'action': 'finish', 'message': 'No candidate applied. Essential question remains; target build unverified.'})
                report, provider, ledger, budget, unknown = self.runner(protocol, script, seed_unknown=True)
                self.assertEqual(report['http_attempts'], 14)
                self.assertEqual(len(provider.bodies), 14)
                self.assertEqual(ledger.summary()['attempts'], 15)
                self.assertEqual(budget.calls, 15)
                self.assertEqual(budget.summary()['unknown_reserved_tokens'], 1512)
                self.assertEqual(report['termination']['kind'], 'model_finished')
                self.assertFalse(report['candidate']['modified_paths'])
                self.assertEqual(report['target_validation'], 'not_run')
                for request, body, timeout in zip(report['requests'], provider.bodies, provider.timeouts):
                    wire = json.loads(body)
                    history = wire['input'] if protocol == 'responses' else wire['messages'][1:]
                    facts = json.loads(history[0]['content'])
                    self.assertIsNone(facts['budget']['remaining_calls'])
                    self.assertIs(facts['budget']['planned_followup_reservation']['fits_remaining_calls'], True)
                    self.assertNotEqual(request['finalize_reason'], 'last_call')
                    self.assertEqual(request['input_bytes'], len(body))
                    self.assertEqual(request['body_sha256'], digest(body))
                    self.assertEqual(request['reserved_tokens'], len(body) + 512 + request['max_output'])
                    self.assertLessEqual(request['reserved_tokens'], request['remaining_tokens_before'])
                    self.assertTrue(request['finish_capacity']['normal_and_finish_fit_cost'])
                    self.assertTrue(request['finish_capacity']['normal_and_finish_fit_tokens'])
                    self.assertGreater(timeout, 0)
                    self.assertLessEqual(timeout, 60)
                    self.assertLessEqual(request['max_output'], 4096)
                    self.assertNotIn(b'Infinity', body)
                audit = json.loads((self.fixture.output / protocol / 'history.json').read_text())
                outputs = [json.loads(item['output'] if item.get('type') == 'function_call_output' else item['content'])
                    for item in audit if item.get('type') == 'function_call_output' or item.get('role') == 'tool']
                self.assertTrue(all(receipt['ok'] for receipt in outputs))
                self.assertEqual(len(outputs), 14)
                rows = ledger.summary()['records']
                original_unknown = next(row for row in rows if row['id'] == unknown)
                self.assertEqual(original_unknown['accounting'], 'unknown')
                self.assertEqual(self.fixture.file.read_bytes(), b'int value = 1;\n')

    def test_unlimited_http_does_not_send_an_unaffordable_finish(self):
        report, provider, ledger, budget, _ = self.runner('responses',
            [{'action': 'finish', 'message': 'Unverified.'}], fee=.000001)
        self.assertEqual(provider.bodies, [])
        self.assertEqual(report['http_attempts'], 0)
        self.assertEqual(ledger.summary()['attempts'], 0)
        self.assertEqual(budget.calls, 0)
        self.assertEqual(report['termination']['kind'], 'budget_exhausted')
        self.assertEqual(report['termination']['code'], 'next_request_cost_reservation_insufficient')

    def test_unlimited_http_still_selects_affordable_finish_before_cost_capacity_is_consumed(self):
        # The actual current minimum normal+finish costs .059212, so .06
        # permits it. .02 funds a genuine finish but not the measured pair.
        report, provider, ledger, budget, _ = self.runner('responses',
            [{'action': 'finish', 'message': 'No candidate; missing evidence and target build unverified.'}], fee=.02)
        self.assertEqual(report['requests'][0]['finalize_reason'], 'cost_capacity')
        self.assertEqual(report['requests'][0]['allowed_tools'], ['finish'])
        self.assertFalse(report['requests'][0]['finish_capacity']['normal_and_finish_fit_cost'])
        self.assertTrue(report['requests'][0]['finish_capacity']['normal_and_finish_fit_tokens'])
        self.assertEqual(report['http_attempts'], 1)
        self.assertEqual(ledger.summary()['attempts'], 1)
        self.assertEqual(budget.calls, 1)
        self.assertEqual(report['termination']['kind'], 'model_finished')

    def test_unlimited_http_preserves_time_reserve_without_sending(self):
        report, provider, ledger, budget, _ = self.runner('responses',
            [{'action': 'finish', 'message': 'Unverified.'}], budget=CaseBudget(seconds=.000001))
        self.assertEqual(provider.bodies, [])
        self.assertEqual(report['http_attempts'], 0)
        self.assertEqual(ledger.summary()['attempts'], 0)
        self.assertEqual(budget.calls, 0)
        self.assertEqual(report['termination']['kind'], 'budget_exhausted')

    def test_finite_last_call_still_executes_one_native_finish(self):
        report, provider, ledger, budget, _ = self.runner('responses',
            [{'action': 'finish', 'message': 'No candidate; target unverified.'}], finite_calls=1)
        self.assertEqual(report['requests'][0]['allowed_tools'], ['finish'])
        self.assertEqual(report['requests'][0]['finalize_reason'], 'last_call')
        self.assertEqual(report['http_attempts'], 1)
        self.assertEqual(ledger.summary()['attempts'], 1)
        self.assertEqual(budget.calls, 1)
        self.assertEqual(report['termination']['kind'], 'model_finished')


if __name__ == '__main__':
    unittest.main()
