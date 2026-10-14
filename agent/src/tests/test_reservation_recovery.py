"""Real serialization and reservation regressions; no HTTP or build calls."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from src.budget import CaseBudget, Ledger
from src.common import AgentError, digest, write_json
from src.context_manager import ContextManager
from src.diagnosis import Diagnosis
from src.providers import Provider
from src.request_planner import RequestPlanner
from src.repair_workflow import RepairWorkflow
from src.tool_registry import specs


class ReservationRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ledger = Ledger(Path(self.temp.name) / 'ledger.json')
        self.provider = Provider('https://api.example.invalid/v1', 'synthetic-key', 'synthetic-model',
            provider_id='deepseek', protocol='chat_completions', mode='native', parameters={}, tool_specs=specs())
        self.initial = {'case': {'case_id': 'synthetic'}, 'environment': {'target_arch': 'aarch64'},
            'allowed_prefix': 'input/', 'failure_summary': {'total_lines': 10, 'head': [], 'tail': [],
                'candidates': [{'line': 1, 'text': 'compiler rejects old option', 'stage': 'compile'}]},
            'log_windows': [{'ok': True, 'kind': 'log', 'line_start': 1, 'text': '1: compiler rejects old option\n'}]}
        self.diagnosis = {'stage': 'compile', 'log_lines': [1], 'hypothesis': 'Inspect current source',
            'supporting_evidence': ['log line 1 compiler rejects old option'], 'opposing_evidence': [],
            'missing_information': ['current source'], 'next_step': 'Read source', 'source_versions': {},
            'status': 'hypothesis', 'root_cause_confirmed': False}
        self.candidate = {'candidate_sha256': 'a' * 64, 'modified_paths': [], 'verification_status': 'unverified'}

    def context(self):
        manager = ContextManager(self.initial, 'b' * 64, self.diagnosis, self.candidate)
        manager.workflow = {'workflow_phase': 'locate', 'gaps': [], 'candidate_plan': None}
        return manager

    def plan(self, context, budget, prompt='system'):
        return RequestPlanner(4096).plan(self.provider, prompt, context, budget, self.ledger,
            stage='case1', input_price=2, output_price=8, pricing_basis='synthetic conservative', remaining_calls=8)

    def test_early_compaction_leaves_room_for_edit_and_finish_before_current_request_hard_fails(self):
        # A mechanical half-page prefix is no longer the compaction contract.
        # Preserve all observed current text once, while removing the duplicate
        # full native receipt representation before it exhausts actual finish.
        context = self.context()
        content = 'x' * 16000
        version = digest(content.encode())
        context.sync({'input/main.c': version})
        receipt = {'ok': True, 'path': 'input/main.c', 'sha256': version,
            'offset': 0, 'content': content, 'total': len(content), 'complete': True}
        context.observe('read_file', {}, receipt)
        batch = self.provider.parse({'choices': [{'finish_reason': 'tool_calls', 'message': {
            'role': 'assistant', 'content': None, 'tool_calls': [{'id': 'original-source', 'type': 'function',
                'function': {'name': 'read_file', 'arguments': '{"path":"input/main.c","limit":65536}'}}]}}]})
        context.append(self.provider, batch, [receipt], [receipt])
        raw_history, _ = context.rebuild(0, {'remaining_calls': 8, 'remaining_tokens': 45000})
        # Construct the complete original representation before deduplication:
        # the observed full facts page and its original complete native pair.
        raw_facts = json.loads(raw_history[0]['content'])
        raw_facts['sources']['input/main.c']['fragments'] = [
            {'offset': 0, 'end_offset': 16000, 'content': content}]
        raw_facts['sources']['input/main.c']['model_visible_ranges'] = [[0, 16000]]
        raw_history[0]['content'] = json.dumps(raw_facts, ensure_ascii=False, separators=(',', ':'))
        raw_body = self.provider.prepare('system', raw_history, 2048)
        budget = CaseBudget(token_limit=45000)
        plan = self.plan(context, budget)
        self.assertIsNone(plan.code)
        self.assertIsNone(plan.allowed_tools)
        self.assertLess(len(plan.body), len(raw_body))
        self.assertEqual(context.last_rebuild['model_visible_source_ranges']['input/main.c'], [[0, 16000]])
        self.assertEqual(context.current_versions['input/main.c'], version)
        exact = [piece for piece in context.visible['input/main.c'] if piece['offset'] == 0 and piece['end_offset'] == 16000]
        self.assertTrue(any(piece['content'] == content for piece in exact))
        finish = RequestPlanner(4096)._plan(self.provider, 'system', deepcopy(context), budget, self.ledger,
            stage='case1', input_price=2, output_price=8, pricing_basis='synthetic conservative',
            remaining_calls=8, finalize_reason='token_capacity', preceding=plan)
        pair = len(plan.body) + len(finish.body) + 2*512 + plan.max_output + finish.max_output
        self.assertLessEqual(pair, 45000)
        self.assertEqual(plan.metrics['finish_capacity']['normal_and_finish_reserved_tokens'], pair)
        self.assertEqual(plan.metrics['body_sha256'], digest(plan.body))
        self.assertEqual(plan.metrics['input_bytes'], len(plan.body))
        cost = ((len(plan.body) + len(finish.body) + 2*512)*2 + (plan.max_output + finish.max_output)*8)/1000000
        self.assertEqual(plan.metrics['finish_capacity']['normal_and_finish_reserved_cny'], cost)
        self.assertLessEqual(cost, 10)
        self.assertTrue(plan.metrics['planned_followup_reservation']['soft_only'])
        self.assertEqual((budget.calls, self.ledger.summary()['attempts']), (0, 0))

    def test_residual_byte_limit_preserves_candidate_original_and_cited_log_line(self):
        # A fixed 2k prefix cannot authorize the candidate at character 3000;
        # duplicated workflow state must give way to its exact current evidence.
        context = self.context()
        content = 'x' * 3000 + '\nint target = 1;\n' + 'y' * 3000
        version = digest(content.encode())
        context.sync({'input/main.c': version})
        context.observe('read_file', {}, {'ok': True, 'path': 'input/main.c', 'sha256': version,
            'offset': 0, 'content': content, 'total': len(content)})
        context.observe('read_log_window', {}, {'ok': True, 'kind': 'log', 'line_start': 2,
            'text': '2: irrelevant\n' * 200 + '9: ORIGINAL_CAUSAL_LOG\n'})
        change = {'path': 'input/main.c', 'sha256': version, 'old_text': 'int target = 1;',
            'mechanism': 'The observed unsupported value selects the old interface.'}
        model_fields={'stage','log_lines','hypothesis','supporting_evidence','opposing_evidence',
            'missing_information','next_step','source_evidence','hypothesis_status','next_action','gaps','candidate_plan'}
        data={key:deepcopy(value) for key,value in context.diagnosis.items() if key in model_fields}
        data.update(log_lines=[9],
            source_evidence=[{'path': 'input/main.c', 'sha256': version, 'offset': 3001, 'end_offset': 3016}],
            supporting_evidence=['log line 9 ORIGINAL_CAUSAL_LOG'],
            candidate_plan={'changes': [change], 'behavior_change': 'Select value two',
                'expected_effect': 'Use the supported interface', 'risks': 'Preserve assertions',
                'unresolved': ['target build']}, next_action='candidate', hypothesis_status='supported')
        # A typed candidate is accepted only after the real model parameter,
        # current original visibility and diagnosis validation boundaries.
        before_history,_=context.rebuild(0,{'remaining_tokens':25000})
        before_body=self.provider.prepare('system',before_history,512)
        batch=self.provider.parse({'choices':[{'finish_reason':'tool_calls','message':{
            'role':'assistant','content':None,'tool_calls':[{'id':'accepted-candidate','type':'function',
                'function':{'name':'record_diagnosis','arguments':json.dumps({'diagnosis':data})}}]}}]})
        self.assertIsNone(batch.error)
        self.assertIsNone(batch.calls[0].error)
        accepted=batch.calls[0].decision['diagnosis']
        context.require_visible_diagnosis(accepted)
        observed={path:source['sha256'] for path,source in context.sources.items()
                  if context.current_versions.get(path)==source['sha256']}
        record=Diagnosis(context.initial['failure_summary'],context.initial['environment']).record(accepted,observed)
        workflow=RepairWorkflow()
        workflow.record(record,context)
        receipt={'ok':True,**record}
        shown,_=context.observe('record_diagnosis',batch.calls[0].decision,receipt)
        context.append(self.provider,batch,[receipt],[shown])
        context.workflow=workflow.state()
        self.assertTrue(context.initial_diagnosis_accepted)
        self.assertFalse(context.initial_source_receipts)
        self.assertEqual(context.accepted_candidate_unresolved,['target build'])
        context.workflow.update(workflow_phase='candidate', candidate_plan=deepcopy(context.diagnosis['candidate_plan']),
            transitions=[{'attempt': n, 'reason': 'repeated status ' * 50} for n in range(30)],
            gap_observations={str(n): {'reason': 'old exploration ' * 50} for n in range(30)})
        # This is a history budget, not a token-estimation shortcut.
        history, detail = context.rebuild(2, {'remaining_tokens': 25000, 'context_history_byte_limit': 6500})
        wire = json.dumps(history, ensure_ascii=False, separators=(',', ':')).encode()
        folder=os.environ.get('BUILD_BENCH_BODY_LOSS_EVIDENCE_DIR')
        if folder:
            Path(folder).mkdir(parents=True,exist_ok=True)
            body=self.provider.prepare('system',history,512,allowed_tools=workflow.request_action_scope(context))
            write_json(Path(folder)/(self._testMethodName+'.json'),{'before_acceptance_body':json.loads(before_body),
                'before_body_sha256':digest(before_body),'validated_record':record,'accepted_native_history':context.audit,
                'body':json.loads(body),'body_sha256':digest(body),'history_bytes':len(wire),'history_byte_limit':6500,
                'model_visible_ranges':detail['model_visible_source_ranges'],'real_http':0,'target_full_builds':0})
        self.assertLessEqual(len(wire), 6500)
        context.require_visible_diagnosis(context.diagnosis)
        context.require_visible_edit([{'kind': 'edit', 'path': 'input/main.c', 'expected_sha256': version,
            'old_text': 'int target = 1;', 'new_text': 'int target = 2;'}])
        self.assertIn('9: ORIGINAL_CAUSAL_LOG', history[0]['content'])
        self.assertIn(version, history[0]['content'])
        self.assertIn('input/main.c', detail['model_visible_source_ranges'])
        with self.assertRaises(AgentError):
            context.require_visible_edit([{'kind': 'replace', 'path': 'input/main.c',
                'expected_sha256': version, 'content': 'replacement'}])

    def test_budget_recovery_uses_actual_fixed_wire_size_without_releasing_unknown_usage(self):
        # A large immutable tool schema must still be charged in full; only
        # repeated evidence-state metadata is eligible for recovery.
        definitions = specs()
        definitions[0]['description'] = 'extra schema framing ' * 180
        self.provider = Provider('https://api.example.invalid/v1', 'synthetic-key', 'synthetic-model',
            provider_id='deepseek', protocol='chat_completions', mode='native', parameters={}, tool_specs=definitions)
        context = self.context()
        context.workflow.update(transitions=[{'attempt': n, 'reason': 'repeated checkpoint ' * 35} for n in range(25)],
            gap_observations={str(n): {'reason': 'obsolete gap ' * 50} for n in range(25)})
        # One sent timeout stays charged. The remaining room is independently
        # bounded by the serialized schema plus 6500 bytes of actual history.
        fixed = len(self.provider.prepare('system', [], 512))
        budget = CaseBudget(token_limit=fixed + 8500)
        unknown = budget.reserve(300, 700)
        budget.settle(unknown, error='timeout')
        before = budget.summary()
        plan = self.plan(context, budget)
        self.assertIsNone(plan.code)
        self.assertEqual(plan.body, self.provider.prepare('system', plan.history, plan.max_output,
            allowed_tools=plan.allowed_tools))
        self.assertEqual(plan.metrics['reserved_tokens'], len(plan.body) + 512 + plan.max_output)
        self.assertLessEqual(plan.metrics['reserved_tokens'], before['remaining_tokens'])
        self.assertEqual(budget.summary()['unknown_reserved_tokens'], 1512)
        self.assertEqual((budget.calls, self.ledger.summary()['attempts']), (1, 0))

    def test_soft_pressure_preserves_small_native_failure_group_with_every_call_pair(self):
        # Dropping the latest bounded native failure loses the concrete retry
        # feedback despite sufficient room for this legal current request.
        context = self.context()
        batch = self.provider.parse({'choices':[{'finish_reason':'tool_calls','message':{'role':'assistant',
            'content':None,'tool_calls':[
                {'id':'call_a','type':'function','function':{'name':'finish','arguments':'{}'}},
                {'id':'call_b','type':'function','function':{'name':'read_file','arguments':'{"path":"input/main.c"}'}}
            ]}}]})
        receipts = [{'ok':False,'error':'conflicting_tool_batch'} for _ in batch.calls]
        context.append(self.provider,batch,receipts,receipts)
        budget = CaseBudget(token_limit=len(self.provider.prepare('system',[],512))+10000)
        plan = self.plan(context,budget)
        self.assertIsNone(plan.code)
        calls = [x['id'] for item in plan.history for x in item.get('tool_calls',[])]
        outputs = [x['tool_call_id'] for x in plan.history if x.get('role')=='tool']
        self.assertCountEqual(calls,['call_a','call_b'])
        self.assertCountEqual(calls,outputs)
        self.assertEqual(len(context.audit),4)

    def test_tight_residual_discards_optional_log_context_before_cited_original_lines(self):
        context = self.context()
        context.observe('read_log_window',{}, {'ok':True,'kind':'log','line_start':2,
            'text':''.join(f'{n}: unrelated build context\n' for n in range(2,101))})
        before = context.state()
        history,_ = context.rebuild(2,{'remaining_tokens':24000,'context_history_byte_limit':2400})
        self.assertLessEqual(len(json.dumps(history,ensure_ascii=False,separators=(',',':')).encode()),2400)
        self.assertIn('1: compiler rejects old option',history[0]['content'])
        context.require_visible_diagnosis(self.diagnosis)
        self.assertEqual(context.state(),before)

    def test_residual_compaction_preserves_small_current_failure_source_for_legacy_edit(self):
        context = self.context()
        context.initial['failure_summary']['candidates'][0]['text'] = 'main.c: compiler rejects old option'
        content = 'int value = 1;\n'
        version = digest(content.encode())
        other = 'x' * 8000
        other_hash = digest(other.encode())
        context.sync({'input/main.c':version,'input/other.c':other_hash})
        for path,text,sha in [('input/main.c',content,version),('input/other.c',other,other_hash)]:
            context.observe('read_file',{}, {'ok':True,'path':path,'sha256':sha,
                'offset':0,'content':text,'total':len(text)})
        context.rebuild(2,{'remaining_tokens':25000,'context_history_byte_limit':2400})
        context.require_visible_edit([{'kind':'edit','path':'input/main.c','expected_sha256':version,
            'old_text':'int value = 1;','new_text':'int value = 2;'}])


if __name__ == '__main__':
    unittest.main()
