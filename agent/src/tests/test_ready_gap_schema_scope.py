"""Real native/controller/wire correction boundaries; temp fixtures only."""
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from src.common import digest
from src.context_manager import ContextManager
from src.request_planner import RequestPlanner
from src.source_tools import SourceTools
from src.tests import test_gap_soft_forecast_phase as fixtures
from src.tests import test_runtime as runtime


class ReadyGapSchemaScopeTests(unittest.TestCase):
    def setUp(self):
        self.helper = fixtures.GapSoftForecastPhaseTests('runTest')
        self.addCleanup(self.helper.doCleanups)

    def scenario(self, stem, *, status='open'):
        f, path, body, dx, first, reads = self.helper.fixture(stem)
        for gap in dx['gaps']:
            gap['status'] = status
        invalid = deepcopy(dx)
        invalid.update(id='host-only-rejected-id', source_versions={path: digest(body)},
                       status='hypothesis', root_cause_confirmed=True,
                       environment_ref='initial.environment')
        return f, path, body, dx, first, reads, {'action': 'record_diagnosis', 'diagnosis': invalid}

    def run_native(self, f, script, label, **options):
        return self.helper.native(f, script, label=label, **options)

    def finish(self):
        return {'action': 'finish', 'message': 'Independent native finish; candidate and target unverified.'}

    def assert_wire(self, provider, index, expected, reason=None):
        body = json.loads(provider.bodies[index])
        facts = json.loads(body['input'][0]['content'])
        names = [item['name'] for item in body['tools']]
        self.assertEqual(names, expected)
        self.assertEqual(facts['initial']['available_tools'], expected)
        self.assertEqual(facts['budget']['allowed_tools'], expected)
        self.assertEqual(facts['repair_workflow']['expected_next_actions'], expected)
        if reason:
            self.assertEqual(facts['budget']['request_scope_reason'], reason)
        return facts

    def seed(self, stem, *, ready=True, status='open'):
        f, path, body, dx, first, reads, invalid = self.scenario(stem, status=status)
        script = [first, {'action': 'record_diagnosis', 'diagnosis': dx}]
        if ready:
            script.append(reads)
        script.extend([invalid, self.finish()])
        report, provider, receipts, captures = self.run_native(f, script, stem)
        failed = len(script) - 1
        self.assertFalse(receipts['call' + str(failed) + '_0']['ok'])
        self.assertTrue(receipts['call' + str(failed) + '_0']['schema_correction'])
        self.assertEqual([d['id'] for d in report['diagnosis']], ['D1', 'D2'])
        self.assertEqual(report['candidate']['modified_paths'], [])
        self.assertEqual(f.file.read_bytes(), body)
        c, w, plan = captures[-1]
        self.assertEqual(w.pending_recovery, set())
        self.assertFalse(w.edit_failures)
        self.assertEqual([gap['id'] for gap in w.gaps if gap['status'] in ('open', 'still_open')], ['G1', 'G2'])
        return f, path, body, dx, reads, provider, c, w, plan

    def candidate(self, f, path, body, dx, reads):
        candidate = deepcopy(dx)
        candidate.update(hypothesis_status='supported', next_action='candidate',
                         missing_information=[], next_step='Apply one observed local candidate.')
        for gap in candidate['gaps']:
            gap.update(status='answered', resolution='The exact current declaration was observed.')
        candidate['source_evidence'].extend(
            {'path': read['path'], 'sha256': digest((f.file.parent / Path(read['path']).name).read_bytes()),
             'offset': 0, 'end_offset': len((f.file.parent / Path(read['path']).name).read_text(encoding='utf-8'))}
            for read in reads)
        candidate['candidate_plan'] = {
            'changes': [{'kind': 'edit', 'path': path, 'sha256': digest(body),
                         'old_text': 'observed = 1', 'mechanism': 'Change this observed local declaration.'}],
            'behavior_change': 'Use the proposed local value.', 'expected_effect': 'Exercise a valid local candidate.',
            'risks': 'Target behavior remains unverified.', 'unresolved': ['Independent target build.']}
        return candidate

    def test_ready_native_rejection_keeps_exact_correction_triad(self):
        for stem, status in (('renamed_origin', 'open'), ('another_source', 'still_open')):
            with self.subTest(stem=stem, status=status):
                f, path, body, dx, reads, p, c, w, plan = self.seed(stem, status=status)
                facts = self.assert_wire(p, 4, ['record_diagnosis', 'apply_edits', 'finish'],
                                         'diagnosis_schema_correction')
                self.assertEqual(plan.allowed_tools, ('record_diagnosis', 'apply_edits', 'finish'))
                self.assertTrue(w._gap_judgment_ready(c))
                self.assertEqual(set(w.gap_observations), {'G1', 'G2'})
                for source in (path, *(read['path'] for read in reads)):
                    self.assertTrue(facts['sources'][source]['model_visible_ranges'])
                    self.assertEqual(facts['sources'][source]['sha256'], c.current_versions[source])
                self.assertTrue(facts['repair_workflow']['schema_correction'])

    def test_legal_inline_retry_edits_but_out_of_scope_read_is_rejected(self):
        f, path, body, dx, first, reads, invalid = self.scenario('retry_origin')
        candidate = self.candidate(f, path, body, dx, reads)
        edit = {'action': 'apply_edits', 'diagnosis': candidate, 'edits': [
            {'kind': 'edit', 'path': path, 'expected_sha256': digest(body), 'old_text': 'observed = 1',
             'new_text': 'observed = 2', 'reason': 'A model-authored observed local candidate.'}]}
        report, p, receipts, captures = self.run_native(f, [first,
            {'action': 'record_diagnosis', 'diagnosis': dx}, reads, invalid, reads[0], edit, self.finish()],
            'legal-inline-retry')
        self.assert_wire(p, 4, ['record_diagnosis', 'apply_edits', 'finish'], 'diagnosis_schema_correction')
        self.assertEqual(receipts['call5_0']['error_code'], 'tool_not_available_in_request')
        self.assertTrue(receipts['call6_0']['ok'])
        self.assertEqual(receipts['call6_0']['status'], 'committed')
        self.assertTrue(receipts['call7_0']['finished'])
        self.assertEqual(f.file.read_bytes(), body.replace(b'observed = 1', b'observed = 2'))
        self.assertEqual(report['candidate']['modified_paths'], [path])
        self.assertEqual(report['candidate']['verification_status'], 'unverified')
        self.assertFalse(report['workflow']['pending_recovery'])
        self.assertEqual(len(list((f.output / 'source-state').rglob('journal.json'))), 1)
        self.assertEqual(captures[4][1].reads_since_diagnosis, 1)

    def test_unread_accepted_gap_keeps_only_its_legal_read_and_executes(self):
        f, path, body, dx, first, reads, invalid = self.scenario('unread_contract')
        report, p, receipts, _ = self.run_native(f, [first,
            {'action': 'record_diagnosis', 'diagnosis': dx}, invalid, reads, self.finish()],
            'unread-schema-correction')
        facts = self.assert_wire(p, 3, ['read_file', 'record_diagnosis', 'finish'], 'gap_evidence')
        self.assertTrue(facts['repair_workflow']['schema_correction'])
        self.assertTrue(receipts['call4_0']['ok'])
        self.assertTrue(receipts['call4_1']['ok'])
        self.assertEqual(report['workflow']['rehydration_reads'], 0)
        self.assertFalse(report['candidate']['modified_paths'])

    def test_unknown_gap_cannot_use_schema_rejection_to_register_itself(self):
        f, path, body, dx, first, reads, invalid = self.scenario('unknown_gap')
        fabricated = deepcopy(reads[0])
        fabricated['evidence']['gap_id'] = 'not-accepted'
        report, p, receipts, captures = self.run_native(f, [first,
            {'action': 'record_diagnosis', 'diagnosis': dx}, invalid, fabricated, reads, self.finish()],
            'unknown-gap-native')
        self.assert_wire(p, 3, ['read_file', 'record_diagnosis', 'finish'], 'gap_evidence')
        self.assertFalse(receipts['call4_0']['ok'])
        self.assertEqual(receipts['call4_0']['error_code'], 'active_gap_required')
        self.assertNotIn('not-accepted', report['workflow']['gap_observations'])
        self.assertTrue(receipts['call5_0']['ok'])
        self.assertTrue(receipts['call5_1']['ok'])
        self.assertEqual(captures[4][1].reads_since_diagnosis, 0)
        self.assertFalse(report['workflow']['pending_recovery'])
        self.assertEqual(f.file.read_bytes(), body)

    def test_body_loss_and_changed_hash_cannot_fake_ready_gap_visibility(self):
        for condition in ('body_loss', 'changed_hash'):
            with self.subTest(condition=condition):
                f, path, body, dx, reads, p, c, w, _ = self.seed(condition)
                missing = reads[0]['path']
                if condition == 'body_loss':
                    runtime.evict_model_original(c, missing, 0, c.sources[missing]['total'])
                else:
                    c.sync({**c.current_versions, missing: digest(b'changed original\n')})
                current, view, planned = self.helper.probe(f, p, c, w, self.helper.budget(),
                                                          label=condition + '-probe')
                self.assertEqual(fixtures.tools(planned.body), ['read_file', 'record_diagnosis', 'finish'])
                self.assertEqual(planned.metrics['request_scope_reason'], 'gap_evidence')
                self.assertFalse(view._gap_judgment_ready(current))
                self.assertFalse(current.visible.get(missing))
                self.assertEqual(view.gap_observations, w.gap_observations)

    def test_forged_or_partial_gap_observation_never_narrows_to_correction_triad(self):
        for condition in ('no_receipt', 'wrong_target', 'missing_one'):
            with self.subTest(condition=condition):
                f, path, body, dx, reads, p, c, w, _ = self.seed('binding_' + condition)
                if condition == 'no_receipt':
                    w.gap_observations['G1'].pop('receipt_sha256')
                elif condition == 'wrong_target':
                    w.gap_observations['G1']['target']['path'] = path
                else:
                    w.gap_observations.pop('G2')
                current, view, plan = self.helper.probe(f, p, c, w, self.helper.budget(), label=condition)
                self.assertEqual(fixtures.tools(plan.body), ['read_file', 'record_diagnosis', 'finish'])
                self.assertEqual(plan.metrics['request_scope_reason'], 'gap_evidence')
                self.assertFalse(view._gap_judgment_ready(current))
                self.assertEqual(view.pending_recovery, set())

    def test_real_stale_hash_and_rolled_back_transaction_survive_schema_rejection(self):
        for condition in ('old_hash', 'transaction'):
            with self.subTest(condition=condition):
                f, path, body, dx, first, reads, invalid = self.scenario('recovery_' + condition)
                candidate = self.candidate(f, path, body, dx, reads)
                edit = {'action': 'apply_edits', 'diagnosis': candidate, 'edits': [
                    {'kind': 'edit', 'path': path, 'expected_sha256': '0' * 64 if condition == 'old_hash' else digest(body),
                     'old_text': 'observed = 1', 'new_text': 'observed = 2', 'reason': 'Synthetic source candidate.'}]}
                publish = SourceTools._publish
                def fail_after(tools, directory, entry, side):
                    if side == 'after':
                        raise OSError('injected actual transaction publication failure')
                    return publish(tools, directory, entry, side)
                with patch.object(SourceTools, '_publish', fail_after if condition == 'transaction' else publish):
                    report, p, receipts, captures = self.run_native(f, [first,
                        {'action': 'record_diagnosis', 'diagnosis': dx}, reads, edit, invalid, self.finish()], condition)
                self.assertFalse(receipts['call4_0']['ok'])
                self.assertFalse(receipts['call5_0']['ok'])
                self.assertIn(path, report['workflow']['pending_recovery'])
                self.assertTrue(report['workflow']['edit_failures'])
                self.assertIn('read_file', fixtures.tools(p.bodies[5]))
                self.assertNotEqual(captures[5][2].metrics['request_scope_reason'], 'diagnosis_schema_correction')
                self.assertEqual(f.file.read_bytes(), body)
                self.assertFalse(report['candidate']['modified_paths'])
                if condition == 'transaction':
                    self.assertTrue(any(x.get('transaction_rejection') for x in report['workflow']['edit_failures'].values()))
                    journals = list((f.output / 'source-state').rglob('journal.json'))
                    self.assertEqual(len(journals), 1)
                    self.assertEqual(json.loads(journals[0].read_text())['status'], 'rolled_back')

    def test_truncated_native_diagnosis_uses_trusted_ready_scope_with_output_growth(self):
        f, path, body, dx, first, reads, invalid = self.scenario('truncated_ready')
        truncated = {'raw_envelope': {'status': 'incomplete', 'usage': {'input_tokens': 30, 'output_tokens': 20},
            'output': [{'type': 'function_call', 'call_id': 'truncated_diagnosis', 'name': 'record_diagnosis',
                        'arguments': '{"diagnosis":{"stage":"compile"'}]}}
        report, p, receipts, captures = self.run_native(f, [first,
            {'action': 'record_diagnosis', 'diagnosis': dx}, reads, truncated, self.finish()], 'truncated-native')
        self.assert_wire(p, 4, ['record_diagnosis', 'apply_edits', 'finish'], 'gap_judgment_ready')
        self.assertEqual(report['requests'][4]['max_output'], 4096)
        self.assertEqual(p.output_limits[3:5], [2048, 4096])
        self.assertEqual(captures[4][0].last_error, 'output_incomplete')
        self.assertFalse(report['workflow']['pending_recovery'])
        self.assertEqual([d['id'] for d in report['diagnosis']], ['D1', 'D2'])
        self.assertTrue(receipts['call5_0']['finished'])
        c, w, _ = captures[4]
        _, _, last = self.helper.probe(f, p, c, w, self.helper.budget(), label='truncated-last', calls=1)
        self.assertEqual(last.allowed_tools, ('finish',))
        self.assertEqual(last.max_output, 4096)
        self.assertEqual(last.metrics['finalize_reason'], 'last_call')

    def test_truncation_without_trusted_workflow_scope_is_not_forced_to_three_tools(self):
        f, path, body, dx, first, reads, invalid = self.scenario('untrusted_truncation')
        truncated = {'raw_envelope': {'status': 'incomplete', 'usage': {'input_tokens': 30, 'output_tokens': 20},
            'output': [{'type': 'function_call', 'call_id': 'untrusted_diagnosis', 'name': 'record_diagnosis',
                        'arguments': '{"diagnosis":{"stage":"compile"'}]}}
        report, p, receipts, captures = self.run_native(f, [truncated, self.finish()], 'no-trusted-scope')
        self.assertEqual(fixtures.tools(p.bodies[1]), list(p.specs))
        self.assertIsNone(captures[1][2].allowed_tools)
        self.assertEqual(p.output_limits, [2048, 4096])
        self.assertEqual(len(report['diagnosis']), 1)
        self.assertFalse(captures[1][0].sources)
        self.assertFalse(report['workflow']['pending_recovery'])
        self.assertTrue(receipts['call2_0']['finished'])

    def test_exact_capacity_last_call_and_unsent_budget_protection(self):
        f, path, body, dx, reads, p, c, w, _ = self.seed('finish_priority')
        _, _, high = self.helper.probe(f, p, c, w, self.helper.budget(), label='high')
        # The Planner can shrink output/history before selecting finish. Locate
        # the actual current wire boundary, rather than reusing the larger probe.
        low, upper = 12000, high.metrics['finish_capacity']['normal_and_finish_reserved_tokens']
        while low < upper:
            middle = (low + upper) // 2
            _, _, measured = self.helper.probe(f, p, c, w, self.helper.budget(middle),
                                                label='boundary-' + str(middle))
            if measured.code is None and measured.allowed_tools != ('finish',):
                upper = middle
            else:
                low = middle + 1
        limit = low
        for delta in (-1, 1):
            _, view, plan = self.helper.probe(f, p, c, w, self.helper.budget(limit + delta),
                                             label='capacity-' + str(delta))
            self.assertEqual(plan.allowed_tools == ('finish',), delta < 0)
            self.assertEqual(view.pending_recovery, set())
            if delta > 0:
                self.assertEqual(set(fixtures.tools(plan.body)), {'record_diagnosis', 'apply_edits', 'finish'})
        _, _, last = self.helper.probe(f, p, c, w, self.helper.budget(), label='last', calls=1)
        self.assertEqual(last.allowed_tools, ('finish',))
        self.assertEqual(last.metrics['finalize_reason'], 'last_call')
        self.assertEqual(json.loads(last.body)['tool_choice'], {'type': 'function', 'name': 'finish'})
        b = self.helper.budget(10000 + 1512)
        reservation = b.reserve(300, 700)
        b.settle(reservation, error='unknown timeout')
        _, _, unknown = self.helper.probe(f, p, c, w, b, label='unknown')
        self.assertEqual(unknown.allowed_tools, ('finish',))
        self.assertEqual(json.loads(unknown.history[0]['content'])['budget']['unknown_reserved_tokens'], 1512)
        _, _, unpaid = self.helper.probe(f, p, c, w, self.helper.budget(), label='unpaid', fee=.00001)
        self.assertIsNotNone(unpaid.code)
        self.assertIsNone(unpaid.body)

    def uncited_body_loss_after_rejection(self, status):
        f, path, body, dx, first, reads, invalid = self.scenario('portable_uncited')
        extra_path = 'input/uncited_original.txt'
        extra = b'Uncited but truly observed initial source.\n'
        (f.file.parent / Path(extra_path).name).write_bytes(extra)
        if status == 'semantic':
            invalid = {'action': 'record_diagnosis', 'diagnosis': deepcopy(dx)}
            invalid['diagnosis']['source_evidence'][0]['sha256'] = '0' * 64
        report, p, receipts, captures = self.run_native(f, [[first, {'action': 'read_file', 'path': extra_path}],
            {'action': 'record_diagnosis', 'diagnosis': dx}, reads, invalid, self.finish()],
            status + '-uncited-native')
        self.assertTrue(receipts['call1_1']['ok'])
        self.assertFalse(receipts['call4_0']['ok'])
        c, w, _ = captures[-1]
        loss = runtime.evict_model_original(c, extra_path, 0, len(extra))
        self.assertTrue(loss['raw_receipts_and_audit_preserved'])
        self.assertTrue(c.sources[extra_path]['observed_ranges'])
        marker = 'schema_correction' if status == 'schema' else 'diagnosis_correction'
        self.assertIn(marker, receipts['call4_0'])
        self.assertIn(marker, c.workflow)
        return f, path, reads, p, c, w, extra_path

    def pending_gap_budget_scope(self, status, limit):
        f, path, reads, p, c, w, extra = self.uncited_body_loss_after_rejection(status)
        # Readiness is the real preflight premise. A later honest finish view
        # deliberately omits originals and cannot still claim this visibility.
        self.assertTrue(w._gap_judgment_ready(c))
        self.assertIsNone(RequestPlanner.correction_scope(c, w))
        self.assertFalse(c.visible.get(extra))
        for required in (path, *(read['path'] for read in reads)):
            self.assertTrue(c.visible[required])
            self.assertEqual(c.current_versions[required], c.sources[required]['sha256'])
        current, view, plan = self.helper.probe(f, p, c, w, self.helper.budget(limit),
                                              label=status + '-uncited-' + str(limit))
        self.assertEqual(view.pending_recovery, set())
        self.assertFalse(view.edit_failures)
        self.assertEqual(view.gap_observations, w.gap_observations)
        facts = json.loads(plan.history[0]['content'])
        key = 'schema_correction' if status == 'schema' else 'diagnosis_correction'
        self.assertIn(key, facts['repair_workflow'])
        tools = fixtures.tools(plan.body)
        self.assertIn(tools, [['record_diagnosis', 'apply_edits', 'finish'], ['finish']],
                      'Pending correction must not enter ordinary two-tool gap-budget fallback.')
        if tools != ['finish']:
            reason = 'diagnosis_schema_correction' if status == 'schema' else 'diagnosis_source_correction'
            self.assertEqual(plan.metrics['request_scope_reason'], reason)
            self.assertEqual(facts['budget']['request_scope_reason'], reason)
            self.assertEqual(facts['budget']['allowed_tools'], tools)
        else:
            self.assertEqual(json.loads(plan.body)['tool_choice'], {'type': 'function', 'name': 'finish'})
            self.assertFalse(current.visible)
            self.assertTrue(all(not source['model_visible_ranges'] for source in facts['sources'].values()))
        self.assertEqual(plan.metrics['reserved_tokens'], len(plan.body) + 512 + plan.max_output)
        self.assertLessEqual(plan.metrics['reserved_tokens'], limit)

    def test_uncited_body_loss_keeps_pending_schema_correction_label(self):
        self.pending_gap_budget_scope('schema', 80000)

    def test_pressure_cannot_drop_apply_from_pending_schema_correction(self):
        for limit in (24000, 22000):
            with self.subTest(limit=limit):
                self.pending_gap_budget_scope('schema', limit)

    def test_semantic_pending_ready_scope_has_same_three_tool_boundary(self):
        for limit in (80000, 24000):
            with self.subTest(limit=limit):
                self.pending_gap_budget_scope('semantic', limit)


if __name__ == '__main__':
    unittest.main()
