"""Successful edit reasons stay transaction-bound model judgments, not proof."""
import inspect
import json
import unittest

from src.attempt_context import make_handoff
from src.common import json_bytes
from src.hypothesis_ledger import HypothesisLedger
from src.inquiry_state import InquiryState


class PatchRationaleTests(unittest.TestCase):
    def ledger(self):
        state = InquiryState(log_sha256='a' * 64)
        return HypothesisLedger(state), state

    def bind(self, ledger, transaction='transaction-one', candidate='b' * 64,
             before='a' * 64, edits=None, basis=None, refs=None):
        self.assertIn('transaction_id', inspect.signature(ledger.bind_patch).parameters,
                      'Successful patches cannot yet retain transaction-bound reasons')
        if edits is None:
            edits = [{'path': 'input/value.c', 'kind': 'edit',
                      'reason': 'The observed constant contradicts the current caller contract.'}]
        return ledger.bind_patch(candidate, list(dict.fromkeys(edit['path'] for edit in edits)),
                                 transaction_id=transaction, before_candidate=before,
                                 edits=edits, basis=basis or [], knowledge_refs=refs or [])

    def history(self, ledger):
        self.assertTrue(hasattr(ledger, 'patch_history'), 'Retained successful patch reasons are not accessible')
        return ledger.patch_history()

    def test_reason_is_saved_without_any_manually_recorded_hypothesis(self):
        ledger, _ = self.ledger()
        result = self.bind(ledger)
        records = self.history(ledger)['records']
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['transaction_id'], 'transaction-one')
        self.assertEqual(records[0]['before_candidate_sha256'], 'a' * 64)
        self.assertEqual(records[0]['candidate_sha256'], 'b' * 64)
        self.assertEqual(records[0]['edits'][0]['reason'],
                         'The observed constant contradicts the current caller contract.')
        self.assertEqual(ledger.inspect()['items'], [])
        self.assertEqual(result['transaction_id'], 'transaction-one')

    def test_duplicate_transaction_does_not_append_or_replace_original_reason(self):
        ledger, _ = self.ledger()
        self.bind(ledger)
        self.bind(ledger, edits=[{'path': 'input/value.c', 'kind': 'edit', 'reason': 'A mutated retry.'}])
        history = self.history(ledger)
        self.assertEqual(len(history['records']), 1)
        self.assertEqual(history['omitted_records'], 0)
        self.assertNotIn('A mutated retry.', json.dumps(history))

    def test_same_candidate_reached_by_different_transactions_keeps_both_reasons(self):
        ledger, _ = self.ledger()
        self.bind(ledger, transaction='first')
        self.bind(ledger, transaction='second', before='c' * 64,
                  edits=[{'path': 'input/value.c', 'kind': 'edit', 'reason': 'A different committed transition.'}])
        records = self.history(ledger)['records']
        self.assertEqual([row['transaction_id'] for row in records], ['first', 'second'])
        self.assertEqual([row['candidate_sha256'] for row in records], ['b' * 64, 'b' * 64])
        self.assertEqual(records[1]['before_candidate_sha256'], 'c' * 64)
        self.assertEqual(records[1]['edits'][0]['reason'], 'A different committed transition.')

    def test_multiple_edits_to_same_path_preserve_each_exact_reason(self):
        ledger, _ = self.ledger()
        edits = [{'path': 'input/value.c', 'kind': 'edit', 'reason': '  First reason with whitespace.\n'},
                 {'path': 'input/value.c', 'kind': 'edit', 'reason': '第二个理由：保留原文。'},
                 {'path': 'input/helper.c', 'kind': 'create', 'reason': 'A separate helper is required.'}]
        self.bind(ledger, edits=edits)
        records = self.history(ledger)['records']
        self.assertEqual(records[0]['edits'], edits)

    def test_successful_edit_is_only_a_model_reported_unverified_judgment(self):
        ledger, _ = self.ledger()
        self.bind(ledger)
        row = self.history(ledger)['records'][0]
        self.assertEqual(row['status'], 'committed')
        self.assertEqual(row['judgment'], 'model_reported')
        self.assertEqual(row['target_validation'], 'not_run')
        self.assertFalse(row['grants_source_observation'])
        self.assertFalse(row.get('root_cause_verified', False))
        self.assertFalse(row.get('repair_verified', False))

    def evidence(self, state):
        receipt = {'path': 'input/value.c', 'sha256': 'd' * 64,
                   'offset': 0, 'content': 'int value = 1;\n'}
        identity = state.observe('read_file', {}, receipt)['evidence_ids'][0]
        issue = state.open('Why does this constant violate the contract?')['issue_id']
        basis = state.validate_basis([{'issue_id': issue, 'evidence_ids': [identity],
                                       'explanation': 'The current definition supplies the invalid value.'}])
        return identity, basis

    def test_explicit_basis_and_knowledge_refs_are_isolated_historical_snapshots(self):
        ledger, state = self.ledger()
        _, basis = self.evidence(state)
        refs = [{'id': 'reviewed-guide', 'relation': 'supports', 'reason': 'The observed API has the documented contract.'}]
        saved_basis = json.loads(json.dumps(basis))
        saved_refs = json.loads(json.dumps(refs))
        returned = self.bind(ledger, basis=basis, refs=refs)
        basis[0]['explanation'] = 'Caller mutation'
        basis[0]['evidence'][0]['path'] = 'input/mutated.c'
        refs[0]['reason'] = 'Caller mutation'
        returned['edits'][0]['reason'] = 'Returned-result mutation'
        state.invalidate(['input/value.c'])
        row = self.history(ledger)['records'][0]
        self.assertEqual(row['basis'], saved_basis)
        self.assertEqual(row['knowledge_refs'], saved_refs)
        self.assertEqual(row['evidence_scope'], 'historical_pre_edit')
        self.assertFalse(row['grants_source_observation'])
        self.assertNotIn('mutation', json.dumps(row))

    def test_later_hypothesis_revision_does_not_rewrite_recorded_reason_or_snapshot(self):
        ledger, state = self.ledger()
        source, _ = self.evidence(state)
        hypothesis = ledger.record(claim='Original causal hypothesis.', status='supported',
                                   support_ids=[source], explanation='The observed definition supports this judgment.')
        self.bind(ledger)
        original = json.loads(json.dumps(self.history(ledger)['records'][0]))
        ledger.record(id=hypothesis['id'], claim='A later causal interpretation.',
                      status='investigating', explanation='New evidence needs checking.')
        state.invalidate(['input/value.c'])
        row = self.history(ledger)['records'][0]
        self.assertEqual(row, original)
        self.assertEqual(row['hypothesis_snapshots'][0]['claim'], 'Original causal hypothesis.')
        self.assertEqual(row['association'], 'source_overlap_not_causal_proof')

    def test_json_checkpoint_roundtrip_preserves_reason_and_duplicate_identity(self):
        ledger, state = self.ledger()
        self.bind(ledger)
        clone = HypothesisLedger(state)
        clone.restore(json.loads(json.dumps(ledger.export())))
        self.assertEqual(self.history(clone), self.history(ledger))
        self.bind(clone)
        self.assertEqual(len(self.history(clone)['records']), 1)
        exposed = self.history(clone)
        exposed['records'][0]['edits'][0]['reason'] = 'View mutation'
        self.assertNotIn('View mutation', json.dumps(self.history(clone)))

    def test_legacy_bind_and_checkpoint_do_not_invent_successful_reason_records(self):
        ledger, state = self.ledger()
        old_row = ledger.bind_patch('b' * 64, ['input/value.c'])
        old_state = {'items': {}, 'sequence': 0, 'links': [old_row], 'history': [],
                     'feedback': {'status': 'unavailable', 'items': []}}
        clone = HypothesisLedger(state)
        clone.restore(json.loads(json.dumps(old_state)))
        self.assertEqual(self.history(clone), {'records': [], 'omitted_records': 0, 'legacy_records': 1})
        page = clone.inspect(view='patches')
        self.assertEqual(page['total'], 1)
        self.assertEqual(page['omitted_records'], 0)
        self.assertNotIn('edits', page['items'][0])
        self.assertNotIn('transaction_id', page['items'][0])

    def test_count_limit_evicts_whole_records_and_exposes_omission_after_restore(self):
        ledger, state = self.ledger()
        for number in range(20):
            self.bind(ledger, transaction='transaction-' + str(number))
        history = self.history(ledger)
        self.assertEqual(len(history['records']), 16)
        self.assertEqual(history['omitted_records'], 4)
        self.assertEqual(history['records'][0]['transaction_id'], 'transaction-4')
        self.assertEqual(ledger.inspect(view='patches')['omitted_records'], 4)
        clone = HypothesisLedger(state)
        clone.restore(json.loads(json.dumps(ledger.export())))
        self.assertEqual(self.history(clone), history)

    def test_byte_limit_evicts_whole_records_below_count_limit(self):
        ledger, _ = self.ledger()
        for number in range(10):
            self.bind(ledger, transaction='transaction-' + str(number),
                      edits=[{'path': 'input/value.c', 'kind': 'edit', 'reason': '因' * 3000}])
        history = self.history(ledger)
        self.assertLess(len(history['records']), 10)
        self.assertGreater(history['omitted_records'], 0)
        self.assertLessEqual(len(json_bytes(ledger.export()['links'])), 65536)
        self.assertEqual(len(history['records']) + history['omitted_records'], 10)
        for row in history['records']:
            self.assertEqual(row['edits'][0]['reason'], '因' * 3000)

    def test_single_huge_committed_record_is_omitted_without_raising(self):
        ledger, _ = self.ledger()
        edits = [{'path': f'input/file{index}.c', 'kind': 'edit', 'reason': '巨' * 4096} for index in range(8)]
        self.bind(ledger, edits=edits)
        history = self.history(ledger)
        self.assertEqual(history['records'], [])
        self.assertEqual(history['omitted_records'], 1)
        self.assertLessEqual(len(json_bytes(ledger.export()['links'])), 65536)

    def test_unretainable_new_record_does_not_evict_existing_valid_reasons(self):
        ledger, _ = self.ledger()
        self.bind(ledger, transaction='retain-this-transaction')
        edits = [{'path': f'input/file{index}.c', 'kind': 'edit', 'reason': '巨' * 4096} for index in range(8)]
        self.bind(ledger, transaction='too-large-transaction', edits=edits)
        history = self.history(ledger)
        self.assertEqual([row['transaction_id'] for row in history['records']], ['retain-this-transaction'])
        self.assertEqual(history['omitted_records'], 1)

    def test_automatic_reason_is_not_exported_as_cross_attempt_hypothesis(self):
        ledger, _ = self.ledger()
        reason = 'AUTOMATIC-EDIT-REASON-ONLY-KEEP-IN-THIS-RUN'
        self.bind(ledger, edits=[{'path': 'input/value.c', 'kind': 'edit', 'reason': reason}])
        self.assertIn(reason, json.dumps(self.history(ledger)))
        self.assertNotIn(reason, json.dumps(ledger.handoff()))
        report = {'initial_failure': {'candidates': []}, 'candidate': {'diff': ''},
                  'attempt_context': {'status': 'absent'}, 'edit_analyses': [],
                  'hypothesis_ledger': ledger.report()}
        self.assertNotIn(reason, json.dumps(make_handoff(report)))


if __name__ == '__main__':
    unittest.main()
