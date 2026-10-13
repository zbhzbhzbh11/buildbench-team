"""Bounded citation feedback through real native requests; no HTTP or builds."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from src.budget import CaseBudget, Ledger
from src.case_loader import Workspace
from src.common import AgentError, digest
from src.context_manager import ContextManager
from src.controller import run
from src.providers import Provider
from src.repair_workflow import RepairWorkflow
from src.source_tools import SourceTools
from src.tests import test_runtime as runtime_fixture
from src.tool_registry import specs


PATH = 'input/module/calibration.c'
SOURCE = b'int profile = 7;\n'
HASH = digest(SOURCE)
VISIBLE = [47, 59, 79]


def judgment(next_action='finish', *, missing=True):
    data = {'stage': 'compile', 'log_lines': VISIBLE[:],
        'hypothesis': 'The selected profile may use an incompatible interface.',
        'supporting_evidence': ['The current declaration selects profile seven.',
            'Log line 47 identifies the rejected profile.',
            'Log line 50-51 supplies a comparison. UNTRUSTED_NARRATION' if missing
            else 'Log line 59 identifies the stopping symbol.'],
        'opposing_evidence': [], 'missing_information': ['Target build remains unverified.'],
        'source_evidence': [{'path': PATH, 'sha256': HASH}],
        'next_step': 'Report only observed evidence and unverified limitations.',
        'hypothesis_status': 'supported', 'next_action': next_action, 'gaps': []}
    if next_action == 'fill_gap':
        data['gaps'] = [{'id': 'COMPARE_PROFILE', 'question': 'Does the current caller use profile seven?',
            'target': {'tool': 'read_file', 'path': PATH, 'offset': 0, 'limit': len(SOURCE)},
            'expected_discriminator': 'The current declaration supplies the selected profile.', 'status': 'open'}]
    if next_action == 'candidate':
        data['candidate_plan'] = {'changes': [{'path': PATH, 'sha256': HASH,
            'old_text': 'profile = 7', 'mechanism': 'Profile seven selects the rejected interface.'}],
            'behavior_change': 'Select profile eight.', 'expected_effect': 'Use the supported interface.',
            'risks': 'Preserve the declaration and all other source; target remains unverified.',
            'unresolved': ['Independent target build.']}
    return data


def inline(*, missing=False):
    return {'action': 'apply_edits', 'diagnosis': judgment('candidate', missing=missing),
        'edits': [{'kind': 'edit', 'path': PATH, 'expected_sha256': HASH,
            'old_text': 'profile = 7', 'new_text': 'profile = 8', 'reason': 'Select the supported profile.'}]}


class Round5DiagnosisFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.fixture = runtime_fixture.RuntimeTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.file.unlink()
        self.fixture.file = self.fixture.root / 'work/repo' / PATH
        self.fixture.file.parent.mkdir(parents=True)
        self.fixture.file.write_bytes(SOURCE)
        log = ['probe observation ' + 'q' * 310 for _ in range(96)]
        log[46] = 'module/calibration.c:1: error: profile seven interface unavailable'
        log[58] = 'undefined reference to calibration_symbol'
        log[78] = 'fatal error: compatibility headers unavailable'
        (self.fixture.root / 'input/initial-build.log').write_text('\n'.join(log) + '\n', encoding='utf-8')
        self.observations = []
        self.transactions = 0

    def run_native(self, script, *, native_chat=False, max_calls=12):
        rebuild = ContextManager.rebuild
        observe = RepairWorkflow.observe
        apply = SourceTools.apply_edits

        def limited_rebuild(context, level, budget):
            return rebuild(context, 2, {**budget, 'context_history_byte_limit': 6500})

        def watched_observe(workflow, decision, receipt, novelty, attempt, budget, context):
            observe(workflow, decision, receipt, novelty, attempt, budget, context)
            self.observations.append({'action': decision['action'], 'receipt': deepcopy(receipt),
                'pending_recovery': sorted(workflow.pending_recovery),
                'edit_failures': deepcopy(workflow.edit_failures), 'gaps': deepcopy(workflow.gaps),
                'visible_lines': sorted(context.visible_log_lines),
                'active_diagnosis': workflow.active_diagnosis})

        def watched_apply(tools, edits):
            self.transactions += 1
            return apply(tools, edits)

        protocol = 'chat_completions' if native_chat else 'responses'

        class Scripted(Provider):
            def __init__(self):
                super().__init__('http://127.0.0.1:1/v1', 'synthetic-key', 'synthetic-model',
                    provider_id='openai', parameters={}, protocol=protocol, mode='native', tool_specs=specs())
                self.steps = iter(script)
                self.bodies = []

            def complete_prepared(self, body):
                self.bodies.append(body)
                action = next(self.steps)
                envelope = runtime_fixture.RuntimeTests.native_envelope(protocol, len(self.bodies),
                    action, 'Only the declared native action is authoritative.')
                return self.parse(envelope)

        provider = Scripted()
        ledger = Ledger(self.fixture.root / 'output/ledger.json')
        workspace = Workspace.load(self.fixture.root, development=False)

        with patch.object(ContextManager, 'rebuild', limited_rebuild), \
             patch.object(RepairWorkflow, 'observe', watched_observe), \
             patch.object(SourceTools, 'apply_edits', watched_apply), \
             patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('No network in regression')):
            report = run(workspace, provider, ledger, CaseBudget(max_calls=max_calls), self.fixture.output,
                max_attempts=max_calls, stage='case1', input_price=2, output_price=10,
                pricing_basis='Synthetic offline regression')
        return report, provider, ledger

    def receipts(self):
        history = json.loads((self.fixture.output / 'history.json').read_text(encoding='utf-8'))
        calls, outputs, receipts = [], [], []
        for item in history:
            if item.get('type') == 'function_call':
                calls.append(item['call_id'])
            elif item.get('type') == 'function_call_output':
                outputs.append(item['call_id']); receipts.append(json.loads(item['output']))
            for call in item.get('tool_calls', []):
                calls.append(call['id'])
            if item.get('role') == 'tool':
                outputs.append(item['tool_call_id']); receipts.append(json.loads(item['content']))
        self.assertCountEqual(calls, outputs)
        self.assertEqual(len(outputs), len(set(outputs)))
        return receipts

    @staticmethod
    def request(provider, index):
        body = json.loads(provider.bodies[index])
        history = body.get('input', body.get('messages', [])[1:])
        facts = json.loads(next(x['content'] for x in history if x.get('role') == 'user'))
        tools = [item.get('name') or item['function']['name'] for item in body['tools']]
        return facts, tools, history

    def assert_locator(self, receipt, field='diagnosis.supporting_evidence[2]'):
        self.assertFalse(receipt['ok'])
        self.assertEqual(receipt['error_code'], 'log_reference_not_model_visible')
        self.assertEqual(receipt['field'], field)
        self.assertEqual(receipt.get('missing_log_lines'), [50])
        self.assertEqual(receipt['missing_log_line_count'], 1)
        self.assertEqual(receipt['log_reference_fields'], [field])
        self.assertNotIn('UNTRUSTED_NARRATION', json.dumps(receipt))
        self.assertNotIn('corrected_arguments', receipt)
        self.assertNotIn('schema_correction', receipt)

    def assert_unchanged(self, report):
        self.assertEqual(self.fixture.file.read_bytes(), SOURCE)
        self.assertEqual(self.transactions, 0)
        self.assertEqual(report['candidate']['modified_paths'], [])
        self.assertEqual(report['target_validation'], 'not_run')

    def test_both_native_protocols_reject_only_narrative_missing_line_and_finish(self):
        for native_chat in (False, True):
            with self.subTest(native_chat=native_chat):
                if native_chat:
                    self.setUp()
                report, provider, _ = self.run_native([{'action': 'read_file', 'path': PATH},
                    {'action': 'record_diagnosis', 'diagnosis': judgment('fill_gap')},
                    {'action': 'finish', 'message': 'Missing narrative citation; target unverified.'}], native_chat=native_chat)
                self.assert_locator(self.receipts()[1])
                rejected = self.observations[1]
                self.assertTrue(set(VISIBLE).issubset(rejected['visible_lines']))
                self.assertNotIn(50, rejected['visible_lines'])
                self.assertEqual(rejected['gaps'], [])
                self.assertIsNone(rejected['active_diagnosis'])
                self.assertEqual(rejected['pending_recovery'], [])
                self.assertEqual(len(report['diagnosis']), 1)
                self.assertEqual(report['termination']['kind'], 'model_finished')
                facts, tools, history = self.request(provider, 2)
                self.assertIn('finish', tools)
                self.assertEqual(facts['repair_workflow']['gaps'], [])
                self.assertIn('diagnosis.supporting_evidence[2]', json.dumps(history))
                self.assert_unchanged(report)

    def test_correction_using_visible_citation_is_accepted_then_finishes_independently(self):
        report, provider, ledger = self.run_native([{'action': 'read_file', 'path': PATH},
            {'action': 'record_diagnosis', 'diagnosis': judgment('fill_gap')},
            {'action': 'record_diagnosis', 'diagnosis': judgment(missing=False)},
            {'action': 'finish', 'message': 'Corrected citation; target remains unverified.'}])
        self.assert_locator(self.receipts()[1])
        self.assertTrue(self.receipts()[2]['ok'])
        self.assertTrue(self.receipts()[3]['finished'])
        self.assertEqual(len(report['diagnosis']), 2)
        self.assertEqual(report['diagnosis'][-1]['log_lines'], VISIBLE)
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(ledger.summary()['attempts'], 4)
        self.assertIn('finish', self.request(provider, 3)[1])
        self.assert_unchanged(report)

    def test_legal_read_of_missing_original_allows_same_narrative_without_inventing_gap(self):
        report, _, _ = self.run_native([{'action': 'read_file', 'path': PATH},
            {'action': 'record_diagnosis', 'diagnosis': judgment('fill_gap')},
            {'action': 'read_log_window', 'start': 50, 'count': 1},
            {'action': 'record_diagnosis', 'diagnosis': judgment()},
            {'action': 'finish', 'message': 'Original numbered line observed; target remains unverified.'}])
        self.assert_locator(self.receipts()[1])
        self.assertTrue(self.receipts()[2]['ok'])
        self.assertTrue(self.receipts()[2]['text'].startswith('50: probe observation'))
        self.assertTrue(self.receipts()[3]['ok'])
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assert_unchanged(report)

    def test_explicit_log_lines_keeps_existing_field_and_rejection_contract(self):
        data = judgment(missing=False)
        data['log_lines'] = [47, 50]
        report, _, _ = self.run_native([{'action': 'read_file', 'path': PATH},
            {'action': 'record_diagnosis', 'diagnosis': data}, {'action': 'finish'}])
        self.assert_locator(self.receipts()[1], 'diagnosis.log_lines')
        self.assertEqual(len(report['diagnosis']), 1)
        self.assert_unchanged(report)

    def test_opposing_narrative_locator_points_to_actual_list_index(self):
        data = judgment(missing=False)
        data['opposing_evidence'] = ['No independent validation.', 'LOG #50 needs comparison. UNTRUSTED_NARRATION']
        report, _, _ = self.run_native([{'action': 'read_file', 'path': PATH},
            {'action': 'record_diagnosis', 'diagnosis': data}, {'action': 'finish'}])
        self.assert_locator(self.receipts()[1], 'diagnosis.opposing_evidence[1]')
        self.assert_unchanged(report)

    def test_inline_refusal_does_not_commit_diagnosis_gap_or_source_transaction(self):
        report, _, _ = self.run_native([{'action': 'read_file', 'path': PATH},
            inline(missing=True), {'action': 'finish'}])
        self.assert_locator(self.receipts()[1])
        self.assertEqual(len(report['diagnosis']), 1)
        self.assertEqual(report['workflow']['gaps'], [])
        self.assert_unchanged(report)

    def test_real_transaction_recovery_latch_and_counts_survive_later_citation_refusal(self):
        publish = SourceTools._publish

        def interrupted(tools, directory, entry, side):
            if side == 'after':
                raise OSError('Synthetic transaction interruption')
            return publish(tools, directory, entry, side)

        with patch.object(SourceTools, '_publish', interrupted):
            report, provider, _ = self.run_native([{'action': 'read_file', 'path': PATH},
                inline(), inline(missing=True),
                {'action': 'record_diagnosis', 'diagnosis': judgment(missing=False)}, {'action': 'finish'}], max_calls=5)
        self.assertEqual(self.receipts()[1]['error_code'], 'edit_transaction_failed')
        self.assert_locator(self.receipts()[2])
        before, after = self.observations[1:3]
        self.assertEqual(before['pending_recovery'], [PATH])
        self.assertEqual(after['pending_recovery'], [PATH])
        key, old = next(iter(before['edit_failures'].items()))
        new = after['edit_failures'][key]
        self.assertEqual((old['attempts'], new['attempts']), (1, 2))
        self.assertEqual((old['submissions'], new['submissions']), (1, 2))
        self.assertEqual(new['transaction_rejection'], old['transaction_rejection'])
        self.assertFalse(new['previous_rejection_removed'])
        self.assertEqual(self.observations[3]['pending_recovery'], [PATH])
        self.assertIn('read_file', self.request(provider, 3)[1])
        closing, closing_tools, _ = self.request(provider, 4)
        self.assertEqual(closing_tools, ['finish'])
        self.assertEqual(closing['budget']['allowed_tools'], ['finish'])
        self.assertEqual(closing['repair_workflow'].get('pending_recovery'), [PATH])
        self.assertEqual(report['workflow'].get('pending_recovery'), [PATH])
        self.assertEqual(closing['repair_workflow']['edit_failures'][key]['transaction_rejection'],
                         old['transaction_rejection'])
        self.assertEqual(closing['repair_workflow']['edit_failures'][key]['attempts'], 2)
        self.assertEqual(report['requests'][-1]['model_visible_source_ranges'], {})
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(self.transactions, 1)
        self.assertEqual(self.fixture.file.read_bytes(), SOURCE)
        self.assertEqual(report['candidate']['modified_paths'], [])
        journals = list((self.fixture.output / 'source-state').rglob('journal.json'))
        self.assertEqual(len(journals), 1)
        self.assertEqual(json.loads(journals[0].read_text())['status'], 'rolled_back')

    def test_unscanned_prose_does_not_create_new_log_citation_rules(self):
        data = judgment(missing=False)
        data['hypothesis'] = 'Log line 50 is an unverified model suggestion.'
        data['missing_information'] = ['Log line 51 is an unverified model suggestion.']
        report, _, _ = self.run_native([{'action': 'read_file', 'path': PATH},
            {'action': 'record_diagnosis', 'diagnosis': data}, {'action': 'finish'}])
        self.assertTrue(self.receipts()[1]['ok'])
        self.assert_unchanged(report)

    def test_many_missing_references_bound_feedback_and_keep_exact_unique_count(self):
        context = ContextManager({'log_windows': []}, 'synthetic-log', {}, {})
        data = {'log_lines': list(range(101, 136)),
            'supporting_evidence': [f'Log line {200 + index}. UNTRUSTED_NARRATION' for index in range(10)]}
        with self.assertRaises(AgentError) as raised:
            context.require_visible_diagnosis(data)
        facts = getattr(raised.exception, 'refusal', {})
        self.assertEqual(facts.get('field'), 'diagnosis.log_lines')
        self.assertEqual(facts.get('missing_log_lines'), list(range(101, 121)))
        self.assertEqual(facts.get('missing_log_line_count'), 45)
        self.assertEqual(facts.get('log_reference_fields'), ['diagnosis.log_lines'] +
            [f'diagnosis.supporting_evidence[{index}]' for index in range(7)])
        self.assertEqual(facts.get('omitted_log_reference_fields'), 3)
        self.assertLess(len(json.dumps(facts).encode()), 2200)
        self.assertNotIn('UNTRUSTED_NARRATION', json.dumps(facts))
        self.assertEqual(context.log_ranges, [])
        self.assertEqual(context.visible_log_lines, set())

    def test_internal_log_object_uses_its_line_field_without_changing_native_schema(self):
        context = ContextManager({'log_windows': []}, 'synthetic-log', {}, {})
        data = {'log_lines': [], 'opposing_evidence': ['No source claim.', {'line': 50, 'text': 'UNTRUSTED_NARRATION'}]}
        with self.assertRaises(AgentError) as raised:
            context.require_visible_diagnosis(data)
        facts = getattr(raised.exception, 'refusal', {})
        self.assertEqual(facts.get('field'), 'diagnosis.opposing_evidence[1].line')
        self.assertEqual(facts.get('missing_log_lines'), [50])
        self.assertNotIn('UNTRUSTED_NARRATION', json.dumps(facts))

    def test_range_endpoint_and_repeated_id_do_not_expand_existing_parser(self):
        context = ContextManager({'log_windows': []}, 'synthetic-log', {}, {})
        data = {'log_lines': [], 'supporting_evidence': ['Log line 50-51, log:50 and log #50.']}
        with self.assertRaises(AgentError) as raised:
            context.require_visible_diagnosis(data)
        facts = getattr(raised.exception, 'refusal', {})
        self.assertEqual(facts.get('missing_log_lines'), [50])
        self.assertEqual(facts.get('missing_log_line_count'), 1)
        context.visible_log_lines.add(50)
        context.require_visible_diagnosis(data)


if __name__ == '__main__':
    unittest.main()
