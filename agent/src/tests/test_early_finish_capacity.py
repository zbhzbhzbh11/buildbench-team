"""Capacity-driven real finish requests; all providers are offline."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from src.budget import CaseBudget, Ledger
from src.common import digest
from src.context_manager import ContextManager
from src.controller import SYSTEM
from src.providers import Provider
from src.request_planner import RequestPlanner
from src.repair_workflow import RepairWorkflow
from src.tests import test_runtime as runtime_fixture
from src.tool_registry import specs


class EarlyFinishCapacityTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.ledger = Ledger(self.root / 'ledger.json')
        self.provider = Provider('https://example.invalid/v1', 'synthetic-key', 'synthetic-model',
            provider_id='deepseek', protocol='chat_completions', mode='native', parameters={}, tool_specs=specs())
        initial = {'case': {'case_id': 'synthetic'}, 'environment': {},
            'available_tools': [item['name'] for item in specs()],
            'failure_summary': {'candidates': [{'line': 1, 'text': 'unsupported option'}]},
            'log_windows': [{'line_start': 1, 'text': '1: unsupported option\n'}]}
        diagnosis = {'stage': 'compile', 'status': 'hypothesis', 'log_lines': [1],
            'hypothesis': 'Observed failure', 'supporting_evidence': ['log line 1'],
            'opposing_evidence': [], 'missing_information': ['source'],
            'next_step': 'Read source', 'source_versions': {}}
        candidate = {'candidate_sha256': 'a' * 64, 'modified_paths': [], 'verification_status': 'unverified'}
        self.context = ContextManager(initial, 'b' * 64, diagnosis, candidate)
        self.context.workflow = {'workflow_phase': 'fill_gap',
            'expected_next_actions': ['targeted evidence', 'record_diagnosis', 'finish'], 'gaps': []}

    def plan(self, budget, *, remaining_calls=6, **options):
        return RequestPlanner(4096).plan(self.provider, SYSTEM, self.context, budget, self.ledger,
            stage='case1', input_price=2, output_price=8, pricing_basis='synthetic conservative',
            remaining_calls=remaining_calls, **options)

    def capacity_probe(self, *, max_output=512, workflow=None):
        # Measure today's actual wire on a copy. No request, reservation or
        # visibility/state update belongs to the fixture under test.
        return RequestPlanner(max_output).plan(self.provider, SYSTEM, deepcopy(self.context),
            CaseBudget(token_limit=80000), self.ledger, stage='case1', input_price=2,
            output_price=8, pricing_basis='synthetic conservative', remaining_calls=6,
            workflow=deepcopy(workflow))

    def finish_capacity_budget(self, *, consumed_tokens=0, workflow=None):
        capacity = self.capacity_probe(workflow=workflow).metrics['finish_capacity']
        # Inside the measured interval: the minimum legal normal request fits,
        # but that request plus an independent native finish cannot both fit.
        normal = capacity['normal_request_reserved_tokens']
        combined = capacity['normal_and_finish_reserved_tokens']
        return CaseBudget(token_limit=(normal + combined) // 2 + consumed_tokens)

    def soft_diagnose_budget(self, workflow):
        minimum = self.capacity_probe(workflow=workflow).metrics['finish_capacity']
        ample = self.capacity_probe(max_output=4096, workflow=workflow)
        # Keep a real normal+finish pair affordable while the full soft
        # candidate/finalization forecast exceeds the remaining capacity.
        combined = minimum['normal_and_finish_reserved_tokens']
        followup = ample.metrics['planned_followup_reservation']['estimated_tokens']
        return CaseBudget(token_limit=(combined + followup) // 2)

    def assert_real_finish(self, plan, budget, reason):
        self.assertIsNone(plan.code)
        self.assertEqual(plan.allowed_tools, ('finish',))
        self.assertEqual([item['function']['name'] for item in json.loads(plan.body)['tools']], ['finish'])
        self.assertEqual(plan.body, self.provider.prepare(SYSTEM, plan.history, plan.max_output,
            allowed_tools=('finish',)))
        self.assertLessEqual(plan.metrics['reserved_tokens'], budget.summary()['remaining_tokens'])
        self.assertEqual(plan.metrics['reserved_tokens'], len(plan.body) + 512 + plan.max_output)
        self.assertEqual(plan.metrics['finalize_reason'], reason)
        self.assertEqual(plan.metrics['phase'], 'finalize')
        self.assertEqual(plan.metrics['workflow_phase'], 'finalize')
        facts = json.loads(plan.history[0]['content'])
        self.assertEqual(facts['budget']['remaining_calls'], 6)
        self.assertEqual(facts['final_call']['reason'], reason)
        self.assertEqual(facts['repair_workflow']['expected_next_actions'], ['finish'])
        self.assertEqual(facts['current_diagnosis']['next_action'], 'finish')
        self.assertEqual(facts['final_call']['verification_status'], 'unverified')
        self.assertEqual(plan.metrics['planned_followup_reservation']['estimated_calls'], 0)

    def test_finish_is_prepared_when_normal_schema_cannot_fit_with_six_calls_left(self):
        # The full real schema alone exceeds 18k; the real finish subset fits.
        # Keeping only last-call selection reproduces the discarded finish.
        budget = CaseBudget(token_limit=18000)
        plan = self.plan(budget)
        self.assert_real_finish(plan, budget, 'token_capacity')
        self.assertFalse(json.loads(plan.history[0]['content'])['final_call']['candidate_available'])
        self.assertEqual((budget.calls, self.ledger.summary()['attempts']), (0, 0))

    def test_normal_request_does_not_consume_the_remaining_real_finish_capacity(self):
        # Preserve the unknown 1512-token charge inside the actual current
        # normal-fits/normal-plus-finish-does-not-fit interval.
        budget = self.finish_capacity_budget(consumed_tokens=1512)
        unknown = budget.reserve(300, 700)
        budget.settle(unknown, error='timeout')
        global_unknown = self.ledger.reserve('deepseek', 'case1', 300, 700, 2, 8,
            'synthetic conservative')
        self.ledger.settle(global_unknown, error='timeout')
        before_case, before_global = budget.summary(), self.ledger.summary()
        plan = self.plan(budget)
        self.assert_real_finish(plan, budget, 'token_capacity')
        self.assertTrue(plan.metrics['finish_capacity']['normal_request_fits'])
        self.assertFalse(plan.metrics['finish_capacity']['normal_and_finish_fit_tokens'])
        self.assertEqual(budget.summary()['records'], before_case['records'])
        self.assertEqual(budget.summary()['unknown_reserved_tokens'], 1512)
        self.assertEqual(self.ledger.summary(), before_global)

    def test_compact_real_finish_room_keeps_a_legal_normal_request_available(self):
        # A finish that independently fits at level 0 can still be too large
        # beside the normal request. Its actual compact subset fits 40k.
        text = 'observed_source' * 240
        version = digest(text.encode())
        self.context.sync({'input/main.c': version})
        self.context.observe('read_file', {}, {'ok': True, 'path': 'input/main.c',
            'sha256': version, 'offset': 0, 'content': text, 'total': len(text)})
        budget = CaseBudget(token_limit=40000)
        before = deepcopy(self.context.audit)
        plan = self.plan(budget)
        self.assertIsNone(plan.code)
        self.assertIsNone(plan.allowed_tools)
        capacity = plan.metrics['finish_capacity']
        self.assertTrue(capacity['normal_and_finish_fit_tokens'])
        self.assertLessEqual(capacity['normal_and_finish_reserved_tokens'], 40000)
        probes = capacity['finish_probe_adjustments']
        self.assertEqual(probes[0]['level'], 2)
        self.assertEqual(probes[0]['max_output'], 512)
        self.assertEqual(probes[0]['reserved_tokens'], probes[0]['input_bytes'] + 512 + 512)
        self.assertLessEqual(probes[0]['reserved_tokens'] + len(plan.body) + 512 + plan.max_output, 40000)
        self.assertEqual(self.context.audit, before)
        self.assertEqual((budget.calls, self.ledger.summary()['attempts']), (0, 0))
        self.assertEqual(plan.body, self.provider.prepare(SYSTEM, plan.history, plan.max_output))

    def test_finish_probe_compacts_against_combined_cost_without_charging_a_future_attempt(self):
        text = 'observed_source' * 240
        version = digest(text.encode())
        self.context.sync({'input/main.c': version})
        self.context.observe('read_file', {}, {'ok': True, 'path': 'input/main.c',
            'sha256': version, 'offset': 0, 'content': text, 'total': len(text)})
        self.ledger = Ledger(self.root / 'compact-cost.json', max_cny=.093)
        budget = CaseBudget(token_limit=80000)
        plan = self.plan(budget)
        self.assertIsNone(plan.code)
        self.assertIsNone(plan.allowed_tools)
        capacity = plan.metrics['finish_capacity']
        self.assertTrue(capacity['normal_and_finish_fit_cost'])
        self.assertLessEqual(capacity['normal_and_finish_reserved_cny'], .093)
        probe = capacity['finish_probe_adjustments'][0]
        self.assertEqual(probe['level'], 2)
        self.assertEqual(probe['reserved_tokens'], probe['input_bytes'] + 512 + 512)
        expected_cost = ((len(plan.body) + probe['input_bytes'] + 2*512)*2
            + (plan.max_output + probe['max_output'])*8) / 1000000
        self.assertEqual(capacity['normal_and_finish_reserved_cny'], expected_cost)
        self.assertEqual((budget.calls, self.ledger.summary()['attempts']), (0, 0))

    def test_finish_keeps_an_applied_candidate_stale_and_unverified(self):
        self.context.diagnosis.update(status='stale_after_source_change',
            next_step='Read the current edited source before more reasoning')
        self.context.candidate['modified_paths'] = ['input/main.c']
        before = deepcopy(self.context.diagnosis)
        budget = self.finish_capacity_budget()
        plan = self.plan(budget)
        self.assert_real_finish(plan, budget, 'token_capacity')
        facts = json.loads(plan.history[0]['content'])
        self.assertTrue(facts['final_call']['candidate_available'])
        self.assertIn('stale_diagnosis', facts['final_call']['limitations'])
        self.assertEqual(facts['current_diagnosis']['status'], 'stale_after_source_change')
        self.assertEqual(self.context.diagnosis, before)

    def test_ample_capacity_keeps_normal_tools_and_has_a_real_finish_estimate(self):
        plan = self.plan(CaseBudget(token_limit=80000))
        self.assertIsNone(plan.code)
        self.assertIsNone(plan.allowed_tools)
        self.assertEqual(len(json.loads(plan.body)['tools']), 8)
        self.assertIn('finish_capacity', plan.metrics)
        self.assertTrue(plan.metrics['finish_capacity']['normal_and_finish_fit_tokens'])
        self.assertTrue(plan.metrics['finish_capacity']['finish_request_fits'])

    def test_no_legal_finish_fails_preflight_without_synthesizing_or_reserving(self):
        # The compact honest finish now fits the former 4500 balance (actual
        # interim wire reserved 4376). Use a genuinely insufficient balance;
        # retain zero request/body/reservation checks rather than forbidding a
        # smaller legal request merely because the prior representation grew.
        budget = CaseBudget(token_limit=2000)
        plan = self.plan(budget)
        self.assertIsNone(plan.body)
        self.assertEqual(plan.code, 'next_request_reservation_insufficient')
        self.assertEqual((budget.calls, self.ledger.summary()['attempts']), (0, 0))

    def test_short_honest_finish_fits_former_fixed_boundary_without_reserving(self):
        budget = CaseBudget(token_limit=4500)
        plan = self.plan(budget)
        self.assert_real_finish(plan, budget, 'token_capacity')
        self.assertLessEqual(len(plan.body) + 512 + plan.max_output, 4500)
        self.assertEqual((budget.calls, self.ledger.summary()['attempts']), (0, 0))
        self.assertEqual(plan.metrics['model_visible_source_ranges'], {})

    def test_real_cost_capacity_can_select_finish_without_token_pressure(self):
        self.ledger = Ledger(self.root / 'tight-cost.json', max_cny=.08)
        budget = CaseBudget(token_limit=80000)
        plan = self.plan(budget)
        # The compact native finish now leaves a normal request plus finish
        # affordable at .08. Count both actual frozen payloads and outputs.
        self.assertIsNone(plan.allowed_tools)
        self.assertIsNone(plan.code)
        self.assertTrue(plan.metrics['finish_capacity']['normal_request_fits'])
        self.assertTrue(plan.metrics['finish_capacity']['normal_and_finish_fit_tokens'])
        self.assertTrue(plan.metrics['finish_capacity']['normal_and_finish_fit_cost'])
        probe = plan.metrics['finish_capacity']['finish_probe_adjustments'][0]
        actual_cost = ((len(plan.body) + probe['input_bytes'] + 2*512)*2
            + (plan.max_output + probe['max_output'])*8) / 1000000
        self.assertEqual(plan.metrics['finish_capacity']['normal_and_finish_reserved_cny'], actual_cost)
        self.assertLessEqual(actual_cost, .08)
        # .07 can now fund a legal 512-output normal plus finish. Establish
        # the actual compact 512-output cost boundary, which cannot reduce
        # output further, and test real costs on either side independently.
        compact_budget = CaseBudget(token_limit=40000)
        options = dict(stage='case1', input_price=2, output_price=8,
            pricing_basis='synthetic conservative', remaining_calls=6)
        context = deepcopy(self.context)
        compact = RequestPlanner(512).plan(self.provider, SYSTEM, deepcopy(context), compact_budget,
            self.ledger, **options)
        finish = RequestPlanner(512)._plan(self.provider, SYSTEM, deepcopy(context), compact_budget,
            self.ledger, **options, finalize_reason='token_capacity', preceding=compact)
        minimum_cost = ((len(compact.body) + len(finish.body) + 2*512)*2 + (512+512)*8) / 1000000
        self.ledger = Ledger(self.root / 'minimum-cost-above.json', max_cny=minimum_cost + .00001)
        above = RequestPlanner(512).plan(self.provider, SYSTEM, deepcopy(context), compact_budget,
            self.ledger, **options)
        self.assertIsNone(above.allowed_tools)
        self.assertTrue(above.metrics['finish_capacity']['normal_and_finish_fit_cost'])
        self.ledger = Ledger(self.root / 'finish-cost.json', max_cny=minimum_cost - .00001)
        plan = RequestPlanner(512).plan(self.provider, SYSTEM, deepcopy(context), compact_budget,
            self.ledger, **options)
        self.assert_real_finish(plan, compact_budget, 'cost_capacity')
        self.assertTrue(plan.metrics['finish_capacity']['normal_request_fits'])
        self.assertTrue(plan.metrics['finish_capacity']['normal_and_finish_fit_tokens'])
        self.assertFalse(plan.metrics['finish_capacity']['normal_and_finish_fit_cost'])
        self.assertEqual(self.ledger.summary()['attempts'], 0)

    def test_authoritative_phase_and_actions_keep_pending_schema_correction(self):
        workflow = RepairWorkflow()
        workflow.transition('fill_gap', 'Answer a missing source question')
        pending = {'pending': True, 'field_path': 'diagnosis.gaps.0.status'}
        self.context.workflow = {**workflow.state(), 'schema_correction': pending}
        plan = self.plan(self.finish_capacity_budget(workflow=workflow), workflow=workflow)
        facts = json.loads(plan.history[0]['content'])
        self.assertEqual(workflow.phase, 'finalize')
        self.assertEqual(workflow.state()['expected_next_actions'], ['finish'])
        self.assertEqual(facts['repair_workflow']['expected_next_actions'], ['finish'])
        self.assertTrue(facts['repair_workflow']['schema_correction']['pending'])
        self.assertEqual(facts['repair_workflow']['schema_correction']['field_path'], 'diagnosis.gaps.0.status')
        self.assertTrue(facts['repair_workflow']['schema_correction']['deferred_until_resumed'])
        self.assertEqual(self.context.workflow['schema_correction'], pending)

    def test_early_finish_defers_schema_retry_and_preserves_its_original_audit_fields(self):
        correction = {'action': 'record_diagnosis', 'submit_alone': True,
            'field': 'diagnosis.gaps[2]', 'required_fields': ['expected_discriminator', 'status'],
            'rejected_gaps_registered': False}
        self.context.workflow['schema_correction'] = deepcopy(correction)
        budget = self.finish_capacity_budget()
        plan = self.plan(budget)
        facts = json.loads(plan.history[0]['content'])
        shown = facts['repair_workflow']['schema_correction']
        self.assertTrue(shown.get('deferred_until_resumed', False))
        self.assertEqual(shown['action'], 'record_diagnosis')
        self.assertEqual(shown['field'], 'diagnosis.gaps[2]')
        self.assertEqual(shown['required_fields'], ['expected_discriminator', 'status'])
        self.assertIn('unresolved_diagnosis_schema', facts['final_call']['limitations'])
        self.assertEqual(facts['current_diagnosis']['next_action'], 'finish')
        self.assertEqual(facts['repair_workflow']['expected_next_actions'], ['finish'])
        self.assertEqual(plan.allowed_tools, ('finish',))
        self.assertEqual(self.context.workflow['schema_correction'], correction)
        self.assertEqual(plan.body, self.provider.prepare(SYSTEM, plan.history, plan.max_output,
            allowed_tools=('finish',)))

    def test_soft_diagnose_transition_updates_actions_from_the_workflow_state(self):
        workflow = RepairWorkflow()
        workflow.transition('fill_gap', 'Answer a missing source question')
        self.context.workflow = workflow.state()
        plan = self.plan(self.soft_diagnose_budget(workflow), workflow=workflow)
        self.assertIsNone(plan.allowed_tools)
        self.assertEqual(plan.metrics['workflow_phase'], 'diagnose')
        facts = json.loads(plan.history[0]['content'])
        self.assertEqual(facts['repair_workflow']['expected_next_actions'],
            ['record_diagnosis', 'apply_edits with diagnosis', 'targeted evidence', 'finish'])
        self.assertEqual(facts['repair_workflow']['workflow_phase'], workflow.phase)
        self.assertEqual(facts['repair_workflow']['checkpoint_reason'], workflow.reason)
        self.assertEqual(facts['repair_workflow']['expected_next_actions'], workflow.state()['expected_next_actions'])


class EarlyFinishRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = runtime_fixture.RuntimeTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_actual_early_finish_reports_model_finished_with_no_candidate_or_build(self):
        def finish(history):
            facts = json.loads(history[0]['content'])
            self.assertEqual(facts['budget']['remaining_calls'], 6)
            self.assertEqual(facts['repair_workflow']['expected_next_actions'], ['finish'])
            self.assertEqual(facts['final_call']['reason'], 'token_capacity')
            return {'action': 'finish', 'message': 'Insufficient source evidence; no candidate; target unverified.'}
        report, provider, ledger = self.fixture.run_script([finish], protocol_profile='deepseek',
            native_chat=True, max_attempts=6, case_budget_override=CaseBudget(token_limit=21000))
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(report['workflow']['workflow_phase'], 'finalize')
        self.assertEqual(report['workflow']['expected_next_actions'], ['finish'])
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertEqual(report['target_validation'], 'not_run')
        self.assertEqual(self.fixture.file.read_bytes(), b'int value = 1;\n')
        self.assertEqual(ledger.summary()['attempts'], 1)
        self.assertEqual([x['function']['name'] for x in json.loads(provider.bodies[0])['tools']], ['finish'])

    def test_unadvertised_read_is_rejected_and_keeps_its_complete_native_pair(self):
        report, provider, ledger = self.fixture.run_script([
            {'action': 'read_file', 'path': 'input/main.c'}, {'action': 'finish', 'message': 'No candidate.'}],
            protocol_profile='deepseek', native_chat=True, max_attempts=6,
            case_budget_override=CaseBudget(token_limit=21000))
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertFalse(report['source_versions'])
        self.assertFalse(report['progress'][0]['new_evidence'])
        audit = json.loads((self.fixture.output / 'history.json').read_text())
        calls = [item['id'] for item in audit for item in item.get('tool_calls', [])]
        outputs = [item['tool_call_id'] for item in audit if item.get('role') == 'tool']
        self.assertCountEqual(calls, outputs)
        receipts = [json.loads(item['content']) for item in audit if item.get('role') == 'tool']
        self.assertEqual(receipts[0].get('error_code'), 'tool_not_available_in_request')
        sent = provider.histories[-1]
        sent_calls = [call['id'] for item in sent for call in item.get('tool_calls', [])]
        self.assertCountEqual(sent_calls, [item['tool_call_id'] for item in sent if item.get('role') == 'tool'])
        self.assertEqual(ledger.summary()['attempts'], 2)
        self.assertEqual(self.fixture.file.read_bytes(), b'int value = 1;\n')

    def test_insufficient_finish_capacity_does_not_report_a_synthetic_model_finish(self):
        report, provider, ledger = self.fixture.run_script([], protocol_profile='deepseek', native_chat=True,
            max_attempts=6, case_budget_override=CaseBudget(token_limit=2000))
        self.assertEqual(report['termination']['kind'], 'budget_exhausted')
        self.assertEqual(provider.bodies, [])
        self.assertEqual(ledger.summary()['attempts'], 0)
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertEqual(report['target_validation'], 'not_run')


if __name__ == '__main__':
    unittest.main()
