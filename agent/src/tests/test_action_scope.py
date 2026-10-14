"""Current evidence narrows the actual wire while preserving correction/finish."""
from copy import deepcopy
import json
import os
from pathlib import Path
import unittest

from src.budget import CaseBudget
from src.common import digest, write_json
from src.controller import SYSTEM
from src.diagnosis import Diagnosis
from src.repair_workflow import RepairWorkflow
from src.tests import test_early_finish_capacity as capacity_fixture
from src.tests import test_runtime as runtime_fixture
from src.tests.test_repair_workflow import diagnosis, gap, PATH, HASH


class ActionScopeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = capacity_fixture.EarlyFinishCapacityTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.context = self.fixture.context
        self.context.initial['failure_summary']['total_lines'] = 1
        self.context.sync({PATH: HASH})
        self.context.observe('read_file', {}, {'ok': True, 'path': PATH, 'sha256': HASH,
            'offset': 0, 'content': 'int value = 1;\n', 'total': 15})
        self.workflow = RepairWorkflow()
        self.context.rebuild(0, {'remaining_calls': 6})

    def candidate(self, data=None):
        record = Diagnosis({'total_lines': 1}, {}).record(data or diagnosis(), {PATH: HASH})
        self.workflow.record(record, self.context)
        self.context.diagnosis = record
        self.context.workflow = self.workflow.state()

    def correction(self):
        self.context.workflow['schema_correction'] = {'action': 'record_diagnosis',
            'field': 'diagnosis.candidate_plan.risks', 'expected_type': 'string',
            'submit_alone': True, 'rejected_gaps_registered': False}

    def plan(self, **options):
        return self.fixture.plan(CaseBudget(token_limit=options.pop('tokens', 80000)),
            workflow=self.workflow, **options)

    def wire_names(self, plan):
        return [tool['function']['name'] for tool in json.loads(plan.body)['tools']]

    def test_ready_candidate_wire_omits_reads_without_executing_or_finalizing(self):
        self.candidate()
        before = deepcopy(self.context.audit)
        plan = self.plan()
        self.assertIsNone(plan.code)
        self.assertEqual(self.wire_names(plan), ['record_diagnosis', 'apply_edits', 'finish'])
        self.assertEqual(set(plan.allowed_tools), {'record_diagnosis', 'apply_edits', 'finish'})
        self.assertEqual(plan.metrics['workflow_phase'], 'candidate')
        self.assertIsNone(plan.metrics['finalize_reason'])
        self.assertIn('finish_capacity', plan.metrics)
        self.assertTrue(plan.metrics['finish_capacity']['normal_and_finish_fit_tokens'])
        facts = json.loads(plan.history[0]['content'])
        self.assertNotIn('final_call', facts)
        self.assertEqual(set(facts['budget']['allowed_tools']), {'record_diagnosis', 'apply_edits', 'finish'})
        self.assertEqual(self.context.audit, before)
        self.assertEqual(self.fixture.ledger.summary()['attempts'], 0)
        self.assertEqual(plan.metrics['reserved_tokens'], len(plan.body) + 512 + plan.max_output)
        self.assertEqual(plan.body, self.fixture.provider.prepare(SYSTEM, plan.history,
            plan.max_output, allowed_tools=plan.allowed_tools))

    def test_pending_field_correction_omits_known_reads_but_keeps_legacy_edit_and_finish(self):
        self.correction()
        plan = self.plan()
        self.assertIsNone(plan.code)
        self.assertEqual(self.wire_names(plan), ['record_diagnosis', 'apply_edits', 'finish'])
        self.assertNotEqual(plan.metrics['workflow_phase'], 'finalize')
        facts = json.loads(plan.history[0]['content'])
        self.assertNotIn('final_call', facts)
        self.assertEqual(facts['repair_workflow']['schema_correction']['expected_type'], 'string')
        self.assertIn('finish_capacity', plan.metrics)

    def test_open_gap_restores_read_tools_even_with_existing_candidate(self):
        fixture = runtime_fixture.RuntimeTests(methodName='runTest')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        caller = b'call(value);\n'
        (fixture.file.parent / 'other.c').write_bytes(caller)
        question = gap()
        observed = diagnosis('candidate', [gap('answered')])
        observed['source_evidence'].append({'path': 'input/other.c', 'sha256': digest(caller)})
        read = {'action': 'read_file', 'path': 'input/other.c', 'offset': 0, 'limit': 100,
            'evidence': {'gap_id': 'G1', 'reason': 'Check the accepted current caller'}}
        report, provider, _ = fixture.run_script([
            {'action': 'read_file', 'path': PATH},
            {'action': 'record_diagnosis', 'diagnosis': diagnosis('candidate', [question])},
            {**read, 'limit': 99}, read,
            {'action': 'record_diagnosis', 'diagnosis': observed}, fixture.edit,
            {'action': 'finish', 'message': 'Current candidate remains unverified.'}], max_attempts=7)
        for index in (2, 3):
            wire = json.loads(provider.bodies[index])
            tools = [tool['name'] for tool in wire['tools']]
            facts = json.loads(wire['input'][0]['content'])
            self.assertEqual(tools, ['read_file', 'record_diagnosis', 'finish'])
            self.assertEqual(facts['budget']['allowed_tools'], tools)
            self.assertEqual(facts['repair_workflow']['expected_next_actions'], tools)
            self.assertEqual(facts['budget']['request_scope_reason'], 'gap_evidence')
        audit = json.loads((fixture.output / 'history.json').read_text(encoding='utf-8'))
        receipts = [json.loads(item['output']) for item in audit if item.get('type') == 'function_call_output']
        self.assertEqual(receipts[2]['error_code'], 'evidence_action_does_not_match_gap_target')
        self.assertEqual(report['progress'][2]['new_source_chars'], 0)
        self.assertTrue(receipts[3]['ok'])
        self.assertEqual(receipts[3]['content'], caller.decode())
        self.assertEqual(fixture.file.read_bytes(), b'int value = 2;\n')
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(report['candidate']['verification_status'], 'unverified')

    def test_changed_source_keeps_read_available_and_never_reuses_candidate_scope(self):
        self.candidate()
        self.context.sync({PATH: digest(b'changed source\n')})
        self.workflow.before_request(self.context, CaseBudget().summary(), 6)
        plan = self.plan()
        self.assertIn('read_file', self.wire_names(plan))
        self.assertIsNone(plan.allowed_tools)

    def test_pending_correction_with_omitted_source_keeps_read_tools(self):
        # Establish actual cached-body loss; source metadata alone cannot
        # supply a protected first original omitted from the real request.
        text = 'x' * 30000
        version = digest(text.encode())
        self.context.sync({PATH: version})
        self.context.observe('read_file', {}, {'ok': True, 'path': PATH, 'sha256': version,
            'offset': 0, 'content': text, 'total': len(text)})
        loss=runtime_fixture.evict_model_original(self.context,PATH,0,len(text))
        self.correction()
        plan = self.plan(tokens=47000)
        folder=os.environ.get('BUILD_BENCH_BODY_LOSS_EVIDENCE_DIR')
        if folder:
            Path(folder).mkdir(parents=True,exist_ok=True)
            write_json(Path(folder)/(self._testMethodName+'.json'),{'loss':loss,'body':json.loads(plan.body),
                'body_sha256':digest(plan.body),'metrics':plan.metrics,'real_http':0,'target_full_builds':0})
        facts=json.loads(plan.history[0]['content'])
        self.assertEqual(facts['sources'][PATH]['sha256'],version)
        self.assertEqual(facts['sources'][PATH]['observed_ranges'],[[0,len(text)]])
        self.assertEqual(facts['sources'][PATH]['model_visible_ranges'],[])
        self.assertEqual(facts['sources'][PATH]['fragments'],[])
        self.assertNotIn(text,plan.body.decode())
        self.assertIsNone(plan.code)
        self.assertIn('read_file', self.wire_names(plan))
        self.assertIsNone(plan.allowed_tools)

    def test_last_call_overrides_candidate_and_pending_correction_scope(self):
        self.candidate()
        self.correction()
        plan = self.plan(remaining_calls=1)
        self.assertEqual(self.wire_names(plan), ['finish'])
        self.assertEqual(plan.allowed_tools, ('finish',))
        facts = json.loads(plan.history[0]['content'])
        self.assertTrue(facts['repair_workflow']['schema_correction']['deferred_until_resumed'])
        self.assertEqual(facts['final_call']['reason'], 'last_call')

    def test_capacity_still_selects_real_finish_before_candidate_can_exhaust_room(self):
        self.candidate()
        plan = self.plan(tokens=17000)
        self.assertEqual(self.wire_names(plan), ['finish'])
        self.assertEqual(plan.metrics['finalize_reason'], 'token_capacity')
        self.assertIn('finish_capacity', plan.metrics)
        self.assertEqual(self.fixture.ledger.summary()['attempts'], 0)


class ActionScopeRuntimeTests(unittest.TestCase):
    def test_candidate_can_revise_judgment_register_gap_and_then_read_without_extra_budget(self):
        fixture = runtime_fixture.RuntimeTests(methodName='runTest')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        observed_gap = gap(path=PATH)

        def revise(history):
            facts = json.loads(history[0]['content'])
            self.assertEqual(set(facts['budget'].get('allowed_tools', [])),
                {'record_diagnosis', 'apply_edits', 'finish'})
            return {'action': 'record_diagnosis', 'diagnosis': diagnosis('fill_gap', [observed_gap])}

        report, provider, ledger = fixture.run_script([
            {'action': 'read_file', 'path': PATH},
            {'action': 'record_diagnosis', 'diagnosis': diagnosis()}, revise,
            {'action': 'read_file', 'path': PATH, 'offset': 0, 'limit': 100,
             'evidence': {'gap_id': 'G1', 'reason': 'Check the newly registered discriminator'}},
            {'action': 'finish', 'message': 'No applied candidate; target unverified.'}], max_attempts=6)
        wire = json.loads(provider.bodies[3])
        self.assertIn('read_file', [tool['name'] for tool in wire['tools']])
        audit = json.loads((fixture.output / 'history.json').read_text())
        receipts = [json.loads(item['output']) for item in audit if item.get('type') == 'function_call_output']
        self.assertTrue(receipts[3]['ok'])
        self.assertEqual(ledger.summary()['attempts'], 5)
        self.assertEqual(fixture.file.read_bytes(), b'int value = 1;\n')
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertFalse(report['candidate']['modified_paths'])


if __name__ == '__main__':
    unittest.main()
