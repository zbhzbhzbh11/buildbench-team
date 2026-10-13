"""Native-wire first-source correction through the real bounded controller."""
from copy import deepcopy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from src.common import digest, write_json
from src.context_manager import ContextManager
from src.repair_workflow import RepairWorkflow
from src.source_tools import SourceTools
from src.tests import test_runtime as runtime_fixture
from src.tests.test_repair_workflow import diagnosis, gap, PATH, HASH


class DevelopmentFirstSourceWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.fixture = runtime_fixture.RuntimeTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.observations = []
        self.transactions = 0

    def run_native(self, script, *, native_chat=False, transaction_failure=False, **options):
        rebuild = ContextManager.rebuild
        observe = RepairWorkflow.observe
        apply = SourceTools.apply_edits

        def captured(workflow, decision, receipt, novelty, attempt, budget, context):
            observe(workflow, decision, receipt, novelty, attempt, budget, context)
            self.observations.append({'attempt': attempt, 'action': decision['action'],
                'receipt': deepcopy(receipt), 'pending_recovery': sorted(workflow.pending_recovery),
                'ignored_checkpoints': workflow.ignored_checkpoints,
                'gaps': deepcopy(workflow.gaps), 'edit_failures': deepcopy(workflow.edit_failures)})

        def transaction(tools, edits):
            self.transactions += 1
            if transaction_failure:
                raise OSError('synthetic failed transaction')
            return apply(tools, edits)

        with patch.object(ContextManager, 'rebuild', lambda manager, level, budget: rebuild(manager, 2, budget)), \
             patch.object(RepairWorkflow, 'observe', captured), \
             patch.object(SourceTools, 'apply_edits', transaction):
            result = self.fixture.run_script(script, native_chat=native_chat,
                protocol_profile='deepseek' if native_chat else 'openai',
                checkpoint_rounds=1, **options)
        report, provider, _ = result
        # Optional offline evidence output retains bytes that the real planner froze.
        destination = os.environ.get('BUILD_BENCH_WORKFLOW_EVIDENCE_DIR')
        if destination:
            target = Path(destination) / self._testMethodName / ('chat' if native_chat else 'responses')
            target.mkdir(parents=True, exist_ok=True)
            for index, body in enumerate(provider.bodies, 1):
                (target / f'{index:02d}.request.json').write_bytes(body)
            write_json(target / 'report.json', report)
            write_json(target / 'observations.json', self.observations)
            (target / 'history.json').write_bytes((self.fixture.output / 'history.json').read_bytes())
        return result

    @staticmethod
    def facts(history):
        return json.loads(history[0]['content'])

    def request(self, provider, index):
        wire = json.loads(provider.bodies[index])
        if provider.protocol == 'responses':
            names = [tool['name'] for tool in wire['tools']]
            facts = self.facts(wire['input'])
        else:
            names = [tool['function']['name'] for tool in wire['tools']]
            facts = self.facts(wire['messages'][1:])
        return names, facts

    def receipts(self):
        return [json.loads(item.get('output', item.get('content'))) for item in
            json.loads((self.fixture.output / 'history.json').read_text(encoding='utf-8'))
            if item.get('type') == 'function_call_output' or item.get('role') == 'tool']

    @staticmethod
    def finish():
        return {'action': 'finish', 'message': 'Applied candidate, target build unverified.'}

    def test_unregistered_gap_refusal_exposes_legal_first_read_then_candidate_and_finish(self):
        for native_chat in (False, True):
            if native_chat:
                self.setUp()
            with self.subTest(native_chat=native_chat):
                def first_read(history):
                    facts = self.facts(history)
                    refused = facts['latest_tool_receipts'][0]
                    self.assertEqual(refused['error_code'], 'active_gap_required')
                    execution = facts['repair_workflow'].get('first_source_execution')
                    self.assertIsNotNone(execution, 'A real discovered path needs a legal first-source entry after a gap refusal.')
                    self.assertEqual(execution['targets'], [{'tool': 'read_file', 'path': PATH, 'offset': 0, 'limit': 8192}])
                    self.assertEqual(execution['source_versions'], {PATH: HASH})
                    self.assertFalse(execution['evidence_required'])
                    self.assertEqual(refused['evidence_recovery']['first_source_execution'], execution)
                    self.assertEqual(refused['evidence_recovery']['registered_open_gaps'], [])
                    self.assertNotIn(PATH, facts['sources'])
                    self.assertEqual(self.fixture.file.read_bytes(), b'int value = 1;\n')
                    return {'action': 'read_file', **{k: v for k, v in execution['targets'][0].items() if k != 'tool'}}

                report, provider, ledger = self.run_native([
                    {'action': 'list_files'},
                    {'action': 'read_file', 'path': PATH,
                     'evidence': {'gap_id': 'invented-first-source', 'reason': 'Unregistered discriminator'}},
                    first_read, {'action': 'record_diagnosis', 'diagnosis': diagnosis()},
                    self.fixture.edit, self.finish()], native_chat=native_chat, max_attempts=6)
                for index in (1, 2):
                    names, facts = self.request(provider, index)
                    self.assertEqual(names, ['read_file', 'record_diagnosis', 'finish'])
                    self.assertEqual(facts['budget']['allowed_tools'], names)
                    self.assertEqual(facts['budget']['request_scope_reason'], 'first_source_execution')
                    self.assertEqual(facts['repair_workflow']['workflow_phase'], 'diagnose')
                self.assertFalse(self.receipts()[1]['ok'])
                self.assertTrue(self.receipts()[2]['ok'])
                self.assertEqual(self.observations[2]['ignored_checkpoints'], 0)
                self.assertEqual(self.observations[2]['gaps'], [])
                self.assertEqual(report['workflow']['gap_observations'], {})
                self.assertEqual(report['workflow']['first_effective_diagnosis']['attempt'], 4)
                self.assertEqual(report['workflow']['first_applied']['attempt'], 5)
                self.assertEqual(self.fixture.file.read_bytes(), b'int value = 2;\n')
                self.assertEqual(self.transactions, 1)
                self.assertEqual(ledger.summary()['attempts'], 6)
                self.assertEqual(report['termination']['kind'], 'model_finished')
                self.assertEqual(report['target_validation'], 'not_run')
                self.assertEqual(report['candidate']['verification_status'], 'unverified')
                self.assertEqual(self.request(provider, 5)[0], ['finish'])

    def test_first_entry_binds_exact_current_discovered_target(self):
        report, provider, _ = self.run_native([
            {'action': 'list_files'},
            {'action': 'read_file', 'path': PATH, 'offset': 1, 'limit': 8192},
            {'action': 'read_file', 'path': PATH}, self.finish()], max_attempts=5)
        refused = self.receipts()[1]
        self.assertFalse(refused['ok'], 'The bounded first-source entry must not grant arbitrary ranges.')
        self.assertEqual(refused['error_code'], 'first_source_evidence_required')
        self.assertEqual(refused['evidence_recovery']['first_source_execution']['source_versions'], {PATH: HASH})
        self.assertEqual(report['progress'][1]['new_source_chars'], 0)
        self.assertEqual(report['progress'][2]['new_source_chars'], 15)
        self.assertEqual(self.observations[2]['ignored_checkpoints'], 0)
        self.assertNotIn('first_source_execution', self.request(provider, 3)[1]['repair_workflow'])
        self.assertEqual(self.transactions, 0)

    def test_first_source_multi_read_batch_is_refused_before_any_source_observation(self):
        for native_chat in (False, True):
            if native_chat:
                self.setUp()
            with self.subTest(native_chat=native_chat):
                other = self.fixture.root / 'work/repo/input/other.c'
                other.write_bytes(b'int other = 1;\n')
                refused = [
                    {'action': 'read_file', 'path': PATH},
                    {'action': 'read_file', 'path': 'input/other.c', 'offset': 1, 'limit': 1}]
                report, provider, ledger = self.fixture.run_script([
                    {'action': 'list_files'}, refused, {'action': 'read_file', 'path': PATH}, self.finish()],
                    protocol_profile='deepseek' if native_chat else 'openai', native_chat=native_chat,
                    checkpoint_rounds=1, max_attempts=5)
                receipts = self.receipts()
                self.assertEqual(report['requests'][1]['request_scope_reason'], 'first_source_execution')
                self.assertEqual([item['ok'] for item in receipts[1:3]], [False, False])
                self.assertEqual([item['error_code'] for item in receipts[1:3]], ['conflicting_tool_batch']*2)
                self.assertEqual(report['progress'][1]['new_source_chars'], 0)
                self.assertTrue(receipts[3]['ok'])
                self.assertEqual(receipts[3]['path'], PATH)
                self.assertEqual(report['source_versions'], {PATH: HASH})
                self.assertEqual(other.read_bytes(), b'int other = 1;\n')
                self.assertEqual(report['termination']['kind'], 'model_finished')
                self.assertEqual(ledger.summary()['attempts'], 4)
                audit = json.loads((self.fixture.output / 'history.json').read_text(encoding='utf-8'))
                if native_chat:
                    calls = [call['id'] for item in audit for call in item.get('tool_calls', [])]
                    outputs = [item['tool_call_id'] for item in audit if item.get('role') == 'tool']
                else:
                    calls = [item['call_id'] for item in audit if item.get('type') == 'function_call']
                    outputs = [item['call_id'] for item in audit if item.get('type') == 'function_call_output']
                self.assertCountEqual(calls, outputs)

    def test_independent_readonly_batch_remains_legal_before_first_source_scope(self):
        report, provider, ledger = self.fixture.run_script([
            [{'action': 'read_log_window', 'start': 1, 'count': 2}, {'action': 'list_files'}], self.finish()],
            protocol_profile='deepseek', native_chat=True, max_attempts=6)
        self.assertIsNone(report['requests'][0]['request_scope_reason'])
        self.assertEqual([item['ok'] for item in self.receipts()[:2]], [True, True])
        self.assertEqual(report['progress'][0]['new_files'], 1)
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(ledger.summary()['attempts'], 2)

    def test_current_source_and_pure_schema_refusal_do_not_reopen_first_entry(self):
        invalid = diagnosis()
        invalid['candidate_plan']['risks'] = []
        report, provider, _ = self.run_native([
            {'action': 'list_files'}, {'action': 'read_file', 'path': PATH},
            {'action': 'record_diagnosis', 'diagnosis': invalid},
            {'action': 'read_file', 'path': PATH},
            {'action': 'record_diagnosis', 'diagnosis': diagnosis()},
            self.fixture.edit, self.finish()], max_attempts=8)
        self.assertFalse(self.receipts()[2]['ok'])
        self.assertFalse(self.receipts()[3]['ok'])
        self.assertIn(self.receipts()[3]['error_code'], ('schema_retry_requires_diagnosis', 'tool_not_available_in_request'))
        self.assertTrue(all(not item['pending_recovery'] for item in self.observations[:5]))
        for index in (2, 3, 4):
            self.assertNotIn('first_source_execution', self.request(provider, index)[1]['repair_workflow'])
        self.assertEqual(report['progress'][3]['new_source_chars'], 0)
        self.assertEqual(self.fixture.file.read_bytes(), b'int value = 2;\n')
        self.assertEqual(self.transactions, 1)

    def test_registered_discovery_gap_keeps_existing_two_read_round_limit(self):
        data = diagnosis('fill_gap', [gap(path=PATH)])
        data.update(source_evidence=[], hypothesis_status='suspected')
        read = {'action': 'read_file', 'path': PATH, 'offset': 0, 'limit': 100,
            'evidence': {'gap_id': 'G1', 'reason': 'Observe accepted discriminator'}}
        report, provider, _ = self.run_native([
            {'action': 'list_files'}, {'action': 'record_diagnosis', 'diagnosis': data},
            read, read, read, self.finish()], max_attempts=7)
        self.assertEqual([item['ok'] for item in self.receipts()[2:5]], [True, True, False])
        self.assertEqual(self.receipts()[4]['error_code'], 'gap_evidence_requires_judgment_update')
        self.assertEqual(report['workflow']['open_gap_ids'], ['G1'])
        self.assertIsNone(report['workflow']['first_effective_diagnosis'])
        self.assertNotIn('first_source_execution', self.request(provider, 2)[1]['repair_workflow'])
        self.assertEqual(self.transactions, 0)

    def test_last_request_overrides_discovered_first_entry_and_never_reads(self):
        report, provider, ledger = self.run_native([
            {'action': 'list_files'},
            {'action': 'read_file', 'path': PATH,
             'evidence': {'gap_id': 'invented', 'reason': 'Unregistered'}},
            self.finish()], max_attempts=3)
        names, facts = self.request(provider, 2)
        self.assertEqual(names, ['finish'])
        self.assertEqual(facts['budget']['allowed_tools'], names)
        self.assertEqual(facts['repair_workflow']['expected_next_actions'], names)
        self.assertNotIn('first_source_execution', facts['repair_workflow'])
        self.assertEqual(facts['final_call']['reason'], 'last_call')
        self.assertEqual(report['source_versions'], {})
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(ledger.summary()['attempts'], 3)
        self.assertEqual(self.transactions, 0)

    def test_actual_token_pressure_overrides_discovered_first_entry_with_calls_remaining(self):
        envelope = runtime_fixture.RuntimeTests.native_envelope('responses', 0,
            {'action': 'list_files'}, '')
        envelope['usage'] = {'input_tokens': 72000, 'output_tokens': 20}
        report, provider, ledger = self.run_native([
            {'raw_envelope': envelope}, self.finish()], max_attempts=8)
        names, facts = self.request(provider, 1)
        self.assertEqual(names, ['finish'])
        self.assertEqual(facts['budget']['allowed_tools'], names)
        self.assertGreater(facts['budget']['remaining_calls'], 1)
        self.assertEqual(facts['final_call']['reason'], 'token_capacity')
        self.assertNotIn('first_source_execution', facts['repair_workflow'])
        self.assertEqual(report['source_versions'], {})
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(ledger.summary()['attempts'], 2)
        self.assertEqual(self.transactions, 0)

    def test_two_transaction_failures_keep_latch_after_recovery_reads_and_diagnosis(self):
        edit = {'action': 'apply_edits', 'edits': [{'kind': 'edit', 'path': PATH,
            'expected_sha256': HASH, 'old_text': 'value = 1', 'new_text': 'value = 2',
            'reason': 'Observed interface value'}]}
        report, provider, _ = self.run_native([
            {'action': 'list_files'}, {'action': 'read_file', 'path': PATH},
            {'action': 'record_diagnosis', 'diagnosis': diagnosis()}, edit, edit,
            {'action': 'read_file', 'path': PATH},
            {'action': 'record_diagnosis', 'diagnosis': diagnosis()}, edit, self.finish()],
            transaction_failure=True, max_attempts=10)
        receipts = self.receipts()
        self.assertEqual([item['error_code'] for item in receipts[3:5]], ['edit_transaction_failed'] * 2)
        self.assertTrue(receipts[5]['ok'])
        self.assertEqual(receipts[7]['error_code'], 'edit_correction_limit')
        self.assertEqual(self.transactions, 2)
        self.assertEqual(self.observations[7]['pending_recovery'], [PATH])
        state = next(iter(report['workflow']['edit_failures'].values()))
        self.assertTrue(state['transaction_rejection'])
        self.assertFalse(report['candidate']['modified_paths'])
        for index in (5, 6, 7):
            self.assertNotIn('first_source_execution', self.request(provider, index)[1]['repair_workflow'])
        self.assertEqual(self.fixture.file.read_bytes(), b'int value = 1;\n')

    def test_changed_source_requires_current_receipt_before_revised_edit(self):
        changed = b'int value = 3;\n'
        old_edit = {'action': 'apply_edits', 'diagnosis': diagnosis(), 'edits': [
            {'kind': 'edit', 'path': PATH, 'expected_sha256': HASH, 'old_text': 'value = 1',
             'new_text': 'value = 2', 'reason': 'Observed interface value'}]}

        def external_change(history):
            self.fixture.file.write_bytes(changed)
            return old_edit

        revised = diagnosis()
        revised['source_evidence'][0]['sha256'] = digest(changed)
        revised['candidate_plan']['changes'][0].update(sha256=digest(changed), old_text='int value = 3;')
        new_edit = deepcopy(old_edit)
        new_edit['diagnosis'] = revised
        new_edit['edits'][0].update(expected_sha256=digest(changed), old_text='value = 3')
        report, provider, _ = self.run_native([
            {'action': 'list_files'}, {'action': 'read_file', 'path': PATH},
            {'action': 'record_diagnosis', 'diagnosis': diagnosis()}, external_change,
            {'action': 'read_file', 'path': PATH}, new_edit, self.finish()], max_attempts=8)
        self.assertFalse(self.receipts()[3]['ok'])
        self.assertEqual(self.observations[3]['pending_recovery'], [PATH])
        self.assertIn('read_file', self.request(provider, 4)[0])
        self.assertNotIn('first_source_execution', self.request(provider, 4)[1]['repair_workflow'])
        self.assertEqual(self.receipts()[4]['sha256'], digest(changed))
        self.assertEqual(self.observations[4]['pending_recovery'], [PATH])
        self.assertTrue(self.receipts()[5]['ok'])
        self.assertEqual(self.transactions, 1)
        self.assertEqual(self.fixture.file.read_bytes(), b'int value = 2;\n')
        self.assertEqual(report['candidate']['verification_status'], 'unverified')

    def test_unseen_original_requires_exact_recovery_range_without_reopening_first_entry(self):
        source = b'x' * 10000 + b'int value = 1;\n'
        self.fixture.file.write_bytes(source)
        version = digest(source)
        data = diagnosis()
        data['source_evidence'][0].update(sha256=version, offset=10000, end_offset=10015)
        data['candidate_plan']['changes'][0]['sha256'] = version
        edit = {'action': 'apply_edits', 'diagnosis': data, 'edits': [
            {'kind': 'edit', 'path': PATH, 'expected_sha256': version, 'old_text': 'value = 1',
             'new_text': 'value = 2', 'reason': 'Observed local interface value'}]}
        report, provider, _ = self.run_native([
            {'action': 'list_files'}, {'action': 'read_file', 'path': PATH}, edit,
            {'action': 'read_file', 'path': PATH, 'offset': 10000, 'limit': 15}, edit,
            self.finish()], max_attempts=8)
        self.assertFalse(self.receipts()[2]['ok'])
        self.assertEqual(self.observations[2]['pending_recovery'], [PATH])
        self.assertIn('read_file', self.request(provider, 3)[0])
        self.assertNotIn('first_source_execution', self.request(provider, 3)[1]['repair_workflow'])
        self.assertTrue(self.receipts()[3]['ok'])
        self.assertEqual(self.receipts()[3]['offset'], 10000)
        self.assertEqual(self.receipts()[3]['content'], 'int value = 1;\n')
        self.assertTrue(self.receipts()[4]['ok'])
        self.assertEqual(self.transactions, 1)
        self.assertEqual(self.fixture.file.read_bytes(), source.replace(b'value = 1', b'value = 2'))
        self.assertEqual(report['workflow']['first_applied']['attempt'], 5)


if __name__ == '__main__':
    unittest.main()
