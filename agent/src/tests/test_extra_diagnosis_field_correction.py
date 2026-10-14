"""Strict native unknown-field correction; disposable workspaces, no HTTP/build."""
from copy import deepcopy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from src.common import digest
from src.source_tools import SourceTools
from src.tests import test_inline_schema_recovery as native_fixture
from src.tests import test_runtime as runtime_fixture
from src.tests.test_providers import provider
from src.tests.test_repair_workflow import diagnosis, gap
from src.tool_registry import specs, diagnosis_schema


EXTRAS = ['id', 'source_versions', 'status', 'root_cause_confirmed', 'environment_ref']
VALUE = 'UNTRUSTED_VALUE_MUST_NOT_APPEAR_IN_REFUSAL'


class ExtraDiagnosisFieldCorrectionTests(unittest.TestCase):
    def pipeline(self):
        fixture = native_fixture.InlineSchemaRecoveryTests(methodName='runTest')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        return fixture

    def parse(self, action, protocol='responses', tool_specs=None):
        p = provider(protocol=protocol, provider_id='deepseek', tool_specs=tool_specs or specs())
        return p.parse(runtime_fixture.RuntimeTests.native_envelope(protocol, 1, action, ''))

    def save(self, name, fixture, provider_object, report):
        destination = os.environ.get('BUILD_BENCH_EXTRA_FIELD_EVIDENCE_DIR')
        if not destination:
            return
        root = Path(destination)
        root.mkdir(parents=True, exist_ok=True)
        root.joinpath(name + '.json').write_text(json.dumps({
            'bodies': [json.loads(body) for body in provider_object.bodies],
            'body_sha256': [digest(body) for body in provider_object.bodies],
            'receipts': self.receipts(fixture), 'observations': fixture.observations,
            'report': report, 'source_sha256': digest(fixture.fixture.file.read_bytes()),
            'http': 0, 'target_builds': 0}, ensure_ascii=False, indent=2), encoding='utf-8')

    @staticmethod
    def receipts(fixture):
        # The workflow sees the actual controller receipt in either native
        # protocol; chat history uses a different tool-output envelope.
        return [item['receipt'] for item in fixture.observations]

    def assert_unknown(self, receipt, location, names, allowed):
        self.assertEqual(receipt['error_code'], 'invalid_tool_parameters')
        correction = receipt['schema_correction']
        self.assertEqual(correction['field'], location)
        self.assertEqual(correction['unknown_fields'], names)
        self.assertEqual(correction['allowed_fields'], allowed)
        self.assertEqual(correction['unknown_field_count'], len(names))
        self.assertEqual(correction['omitted_unknown_fields'], 0)
        self.assertNotIn('expected_type', correction)
        self.assertEqual(correction['action'], 'record_diagnosis')
        self.assertTrue(correction['submit_alone'])
        self.assertFalse(correction['rejected_gaps_registered'])
        self.assertIn('Remove', receipt['suggested_next_action'])
        self.assertNotIn(VALUE, json.dumps(receipt))
        self.assertNotIn('corrected_arguments', receipt)

    def assert_wire(self, fixture, p, index):
        tools, facts = fixture.request(p, index)
        self.assertEqual(tools, native_fixture.SCOPE)
        self.assertEqual(facts['budget']['allowed_tools'], tools)
        self.assertEqual(facts['initial']['available_tools'], tools)
        self.assertEqual(facts['repair_workflow']['expected_next_actions'], tools)
        self.assertEqual(facts['budget']['request_scope_reason'], 'diagnosis_schema_correction')
        self.assertEqual(facts['sources'][native_fixture.PATH]['model_visible_ranges'], [[0, 7]])
        self.assertIn('before', json.dumps(facts['sources'][native_fixture.PATH]))
        self.assertEqual(facts['repair_workflow']['pending_recovery'], [])
        self.assertEqual(facts['repair_workflow']['gaps'], [])
        self.assertEqual(facts['repair_workflow']['schema_correction'],
                         self.receipts(fixture)[2]['schema_correction'])
        return facts

    def test_both_native_protocols_correct_extras_then_require_real_plan_edit_and_finish(self):
        for protocol in ('responses', 'chat_completions'):
            with self.subTest(protocol=protocol):
                f = self.pipeline()
                legal = f.legal_inline()
                no_plan = deepcopy(legal['diagnosis'])
                no_plan.pop('candidate_plan')
                bad = deepcopy(no_plan)
                bad.update({name: VALUE for name in EXTRAS})
                checkpoints = []
                def without_extras(history):
                    checkpoints.append((f.fixture.file.read_bytes(), f.transaction_calls,
                                        deepcopy(f.observations[-1])))
                    return {'action': 'record_diagnosis', 'diagnosis': no_plan}
                def with_real_plan(history):
                    checkpoints.append((f.fixture.file.read_bytes(), f.transaction_calls,
                                        deepcopy(f.observations[-1])))
                    return {'action': 'record_diagnosis', 'diagnosis': legal['diagnosis']}
                report, p, ledger = f.run_native([f.actions[0],
                    {'action': 'record_diagnosis', 'diagnosis': bad}, without_extras,
                    with_real_plan, {'action': 'apply_edits', 'edits': legal['edits']},
                    f.finish()], max_attempts=8, native_chat=protocol == 'chat_completions')
                self.save(self._testMethodName + '-' + protocol, f, p, report)
                self.assert_unknown(self.receipts(f)[2], 'diagnosis.id', EXTRAS,
                                    list(diagnosis_schema()['properties']))
                self.assert_wire(f, p, 2)
                self.assertEqual(self.receipts(f)[3]['error_code'], 'candidate_plan_required')
                self.assertTrue(all(not item['receipt']['ok'] for _, _, item in checkpoints))
                self.assertTrue(all(body == native_fixture.SOURCE and calls == 0 for body, calls, _ in checkpoints))
                self.assertTrue(all(item['active_diagnosis'] is None and item['plan'] is None
                                    and item['pending_recovery'] == [] for _, _, item in checkpoints))
                self.assertEqual(f.fixture.file.read_bytes(), b'after\n')
                self.assertEqual(f.transaction_calls, 1)
                self.assertEqual(report['termination']['kind'], 'model_finished')
                self.assertEqual(report['candidate']['verification_status'], 'unverified')
                self.assertEqual([item['action'] for item in f.observations[-2:]], ['apply_edits', 'finish'])
                self.assertEqual(ledger.summary()['attempts'], 6)

    def test_legal_inline_retry_preserves_existing_three_tool_contract(self):
        f = self.pipeline()
        invalid = f.legal_inline()
        invalid['diagnosis'].update({name: VALUE for name in EXTRAS})
        report, p, _ = f.run_native([f.actions[0], invalid, f.legal_inline(), f.finish()], max_attempts=6)
        self.save(self._testMethodName, f, p, report)
        self.assert_unknown(self.receipts(f)[2], 'diagnosis.id', EXTRAS,
                            list(diagnosis_schema()['properties']))
        self.assert_wire(f, p, 2)
        rejected = next(item for item in f.observations if not item['receipt']['ok'])
        self.assertIsNone(rejected['active_diagnosis'])
        self.assertIsNone(rejected['plan'])
        self.assertEqual(rejected['pending_recovery'], [])
        self.assertTrue(rejected['edit_failures'])
        self.assertEqual(f.transaction_calls, 1)
        self.assertEqual(f.fixture.file.read_bytes(), b'after\n')
        self.assertEqual(report['termination']['kind'], 'model_finished')

    def test_nested_list_extra_points_to_exact_gap_without_registering_values(self):
        data = diagnosis('fill_gap', [gap(), gap()])
        data['gaps'][1]['id'] = 'G-second'
        data['gaps'][1]['target']['host_only'] = VALUE
        for protocol in ('responses', 'chat_completions'):
            with self.subTest(protocol=protocol):
                call = self.parse({'action': 'record_diagnosis', 'diagnosis': data}, protocol).calls[0]
                self.assertIsNone(call.decision)
                self.assertIsNone(call.recovery_decision)
                self.assert_unknown(call.refusal, 'diagnosis.gaps[1].target.host_only', ['host_only'],
                    list(diagnosis_schema()['properties']['gaps']['items']['properties']['target']['properties']))

    def test_rejected_nested_gap_is_not_registered_before_model_correction(self):
        f = self.pipeline()
        data = deepcopy(f.legal_inline()['diagnosis'])
        data.pop('candidate_plan')
        data['next_action'] = 'fill_gap'
        data['gaps'] = [{
            'id': 'G-rejected', 'question': 'Does the observed source match the log?',
            'target': {'tool': 'read_file', 'path': native_fixture.PATH, 'offset': 0,
                       'limit': 7, 'host_only': VALUE},
            'expected_discriminator': 'Current source at its observed hash.', 'status': 'open'}]
        report, p, _ = f.run_native([f.actions[0], {'action': 'record_diagnosis', 'diagnosis': data},
            {'action': 'record_diagnosis', 'diagnosis': f.legal_inline()['diagnosis']},
            {'action': 'apply_edits', 'edits': f.legal_inline()['edits']}, f.finish()], max_attempts=7)
        self.save(self._testMethodName, f, p, report)
        self.assert_unknown(self.receipts(f)[2], 'diagnosis.gaps[0].target.host_only', ['host_only'],
            list(diagnosis_schema()['properties']['gaps']['items']['properties']['target']['properties']))
        self.assert_wire(f, p, 2)
        bad = f.observations[2]
        self.assertIsNone(bad['active_diagnosis'])
        self.assertIsNone(bad['plan'])
        self.assertEqual(bad['pending_recovery'], [])
        self.assertNotIn('G-rejected', [item['id'] for item in report['workflow']['gaps']])
        self.assertEqual(f.transaction_calls, 1)
        self.assertEqual(f.fixture.file.read_bytes(), b'after\n')
        self.assertEqual(report['termination']['kind'], 'model_finished')

    def test_anyof_object_branch_does_not_hide_extra_field_or_accept_it(self):
        registry = specs()
        record = next(item for item in registry if item['name'] == 'record_diagnosis')
        record['parameters']['properties']['diagnosis'] = {
            'anyOf': [diagnosis_schema(), {'type': 'null'}], 'additionalProperties': True}
        data = diagnosis('finish', [])
        data['host_only'] = VALUE
        call = self.parse({'action': 'record_diagnosis', 'diagnosis': data}, tool_specs=registry).calls[0]
        self.assertIsNone(call.decision)
        self.assert_unknown(call.refusal, 'diagnosis.host_only', ['host_only'],
                            list(diagnosis_schema()['properties']))

    def test_unknown_feedback_is_bounded_and_does_not_echo_host_values(self):
        data = diagnosis('finish', [])
        data.update({f'host_{n:02}': VALUE for n in range(40)})
        receipt = self.parse({'action': 'record_diagnosis', 'diagnosis': data}).calls[0].refusal
        correction = receipt['schema_correction']
        self.assertEqual(correction['field'], 'diagnosis.host_00')
        self.assertEqual(correction['unknown_fields'], [f'host_{n:02}' for n in range(8)])
        self.assertEqual(correction['unknown_field_count'], 40)
        self.assertEqual(correction['omitted_unknown_fields'], 32)
        self.assertLess(len(json.dumps(receipt)), 2400)
        self.assertNotIn(VALUE, json.dumps(receipt))

    def test_required_type_and_enum_errors_remain_strict_and_precise(self):
        f = self.pipeline()
        for defect, location in (('missing', 'diagnosis'),
                                 ('risks', 'diagnosis.candidate_plan.risks'),
                                 ('stage', 'diagnosis.stage')):
            with self.subTest(defect=defect):
                data = deepcopy(f.legal_inline()['diagnosis'])
                data['host_only'] = VALUE
                if defect == 'missing':
                    data.pop('hypothesis')
                elif defect == 'risks':
                    data['candidate_plan']['risks'] = [VALUE]
                else:
                    data['stage'] = VALUE
                call = self.parse({'action': 'record_diagnosis', 'diagnosis': data}).calls[0]
                self.assertIsNone(call.decision)
                self.assertEqual(call.refusal['schema_correction']['field'], location)
                self.assertNotIn(VALUE, json.dumps(call.refusal))
                if defect == 'risks':
                    self.assertEqual(call.refusal['schema_correction']['expected_type'], 'string')
                if defect == 'missing':
                    self.assertEqual(call.refusal['required_fields'], ['hypothesis'])

    def test_unbounded_or_nonidentifier_field_names_are_not_reflected(self):
        for name in ('SECRET_AS_FIELD_' + 'x' * 4000, 'secret.with.punctuation\n' + VALUE):
            with self.subTest(kind='long' if len(name) > 100 else 'nonidentifier'):
                data = diagnosis('finish', [])
                data[name] = VALUE
                receipt = self.parse({'action': 'record_diagnosis', 'diagnosis': data}).calls[0].refusal
                self.assert_unknown(receipt, 'diagnosis.<unknown-field>', ['<unknown-field>'],
                                    list(diagnosis_schema()['properties']))
                self.assertNotIn(name, json.dumps(receipt))
                self.assertLess(len(json.dumps(receipt)), 2400)

    def test_transaction_failure_latch_survives_unknown_diagnosis_fields(self):
        f = self.pipeline()
        invalid = f.legal_inline()
        invalid['diagnosis']['host_only'] = VALUE
        publish = SourceTools._publish
        def interrupted(tools, directory, entry, side):
            if side == 'after':
                raise OSError('Synthetic publication interruption')
            return publish(tools, directory, entry, side)
        with patch.object(SourceTools, '_publish', interrupted):
            report, p, _ = f.run_native([f.actions[0], f.legal_inline(), invalid, f.finish()], max_attempts=7)
        self.save(self._testMethodName, f, p, report)
        before, after = [item for item in f.observations if item['action'] == 'apply_edits']
        self.assertEqual(before['receipt']['error_code'], 'edit_transaction_failed')
        self.assertEqual(after['receipt']['schema_correction']['field'], 'diagnosis.host_only')
        self.assertEqual(after['pending_recovery'], [native_fixture.PATH])
        old = next(iter(before['edit_failures'].values()))
        new = next(iter(after['edit_failures'].values()))
        self.assertTrue(old['transaction_rejection'])
        self.assertEqual(new['transaction_rejection'], old['transaction_rejection'])
        self.assertFalse(new['previous_rejection_removed'])
        self.assertGreaterEqual(new['submissions'], old['submissions'])
        self.assertLessEqual(new['remaining_corrections'], old['remaining_corrections'])
        self.assertIn('read_file', f.request(p, 2)[0])
        self.assertEqual(f.transaction_calls, 1)
        self.assertEqual(f.fixture.file.read_bytes(), native_fixture.SOURCE)
        journals = list((f.fixture.output / 'source-state').rglob('journal.json'))
        self.assertTrue(journals)
        self.assertTrue(all(json.loads(path.read_text(encoding='utf-8'))['status'] == 'rolled_back' for path in journals))

    def test_true_stale_source_recovery_survives_later_unknown_field_refusal(self):
        f = self.pipeline()
        stale = f.legal_inline()
        stale['edits'][0]['expected_sha256'] = '0' * 64
        invalid = deepcopy(stale)
        invalid['diagnosis']['host_only'] = VALUE
        report, p, _ = f.run_native([f.actions[0], stale, invalid, f.finish()], max_attempts=7)
        self.save(self._testMethodName, f, p, report)
        before, after = [item for item in f.observations if item['action'] == 'apply_edits']
        self.assertFalse(before['receipt']['ok'])
        self.assertEqual(after['receipt']['schema_correction']['field'], 'diagnosis.host_only')
        self.assertEqual(before['pending_recovery'], [native_fixture.PATH])
        self.assertEqual(after['pending_recovery'], before['pending_recovery'])
        old = next(iter(before['edit_failures'].values()))
        new = next(iter(after['edit_failures'].values()))
        self.assertGreaterEqual(new['submissions'], old['submissions'])
        self.assertGreaterEqual(new['attempts'], old['attempts'])
        self.assertLessEqual(new['remaining_corrections'], old['remaining_corrections'])
        self.assertIn('read_file', f.request(p, 2)[0])
        self.assertEqual(f.transaction_calls, 0)
        self.assertEqual(f.fixture.file.read_bytes(), native_fixture.SOURCE)
        self.assertFalse(report['candidate']['modified_paths'])

    def test_last_request_is_finish_only_and_preserves_unresolved_correction(self):
        f = self.pipeline()
        invalid = f.legal_inline()
        invalid['diagnosis']['host_only'] = VALUE
        report, p, _ = f.run_native([f.actions[0], invalid, f.finish()], max_attempts=3)
        self.save(self._testMethodName, f, p, report)
        tools, facts = f.request(p, 2)
        self.assertEqual(tools, ['finish'])
        self.assertEqual(facts['budget']['allowed_tools'], tools)
        self.assertEqual(facts['repair_workflow']['expected_next_actions'], tools)
        self.assertEqual(facts['budget']['finalize_reason'], 'last_call')
        self.assertEqual(facts['repair_workflow']['schema_correction']['field'], 'diagnosis.host_only')
        self.assertTrue(facts['repair_workflow']['schema_correction']['deferred_until_resumed'])
        self.assertEqual(f.transaction_calls, 0)
        self.assertEqual(f.fixture.file.read_bytes(), native_fixture.SOURCE)
        self.assertEqual(report['termination']['kind'], 'model_finished')

    def test_duplicate_ids_and_truncated_native_responses_still_stop_execution(self):
        data = diagnosis('finish', [])
        data['host_only'] = VALUE
        for protocol in ('responses', 'chat_completions'):
            for defect in ('duplicate', 'truncated'):
                with self.subTest(protocol=protocol, defect=defect):
                    envelope = runtime_fixture.RuntimeTests.native_envelope(protocol, 1,
                        {'action': 'record_diagnosis', 'diagnosis': data}, '')
                    if protocol == 'responses':
                        if defect == 'duplicate':
                            call = next(item for item in envelope['output'] if item['type'] == 'function_call')
                            envelope['output'].append(deepcopy(call))
                        else:
                            envelope['status'] = 'incomplete'
                    elif defect == 'duplicate':
                        calls = envelope['choices'][0]['message']['tool_calls']
                        calls.append(deepcopy(calls[0]))
                    else:
                        envelope['choices'][0]['finish_reason'] = 'length'
                    batch = provider(protocol=protocol, provider_id='deepseek', tool_specs=specs()).parse(envelope)
                    self.assertIsNotNone(batch.error)
                    self.assertTrue(all(call.decision is None for call in batch.calls))


if __name__ == '__main__':
    unittest.main()
