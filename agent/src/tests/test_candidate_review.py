"""Candidate review is evidence-bound self-review, never build verification."""
import unittest
from src.common import AgentError
from src.candidate_review import build_review_packet, parse_review_result, request_phase
from src.tests import test_direct_controller as fixture


class PacketTests(unittest.TestCase):
    def test_missing_context_cannot_be_ready(self):
        packet = build_review_packet([], {'candidate_sha256': 'a'*64, 'diff': 'x'}, [])
        with self.assertRaises(AgentError):
            parse_review_result({'decision':'ready', 'candidate_sha256':'a'*64,
                                 'reason':'looks good'}, packet)

    def test_hash_and_claims_are_checked(self):
        packet = build_review_packet([{'line':1}],
            {'candidate_sha256':'a'*64, 'diff':'-one\n+two'}, [{'path':'input/a', 'sha256':'b'*64}])
        result = parse_review_result({'decision':'ready', 'candidate_sha256':'a'*64,
                                     'reason':'causal change; tests preserved'}, packet)
        self.assertFalse(result['local_repair_verified'])
        with self.assertRaises(AgentError):
            parse_review_result({**result, 'candidate_sha256':'c'*64}, packet)

    def test_phase_reserves_edit_and_review_space_without_forcing_patch(self):
        self.assertEqual(request_phase(2, False, False), 'edit')
        self.assertEqual(request_phase(2, True, False), 'review')
        self.assertEqual(request_phase(1, True, True), 'finish')


class ReviewLoopTests(unittest.TestCase):
    setUp = fixture.DirectTests.setUp
    run_script = fixture.DirectTests.run_script
    edit = fixture.DirectTests.edit

    def test_duplicate_read_does_not_duplicate_source_in_history(self):
        report, _, _ = self.run_script([
            {'action':'read_file','path':'input/value.c'},
            {'action':'read_file','path':'input/value.c'}, {'action':'finish'}])
        second = report['tool_results'][1]
        self.assertTrue(second.get('already_visible'))
        self.assertNotIn('text',second)
    def test_review_is_charged_same_ledger_and_finish_bound_to_hash(self):
        def review(history):
            import json
            packet = json.loads(next(x['output'] for x in reversed(history)
                                     if x.get('type') == 'function_call_output'))['review_packet']
            return {'action':'review_candidate', 'candidate_sha256':packet['candidate_sha256'],
                    'decision':'ready', 'reason':'Observed constant changed, no callers or tests affected.',
                    'issue_reviews':[{'issue_id':q['id'],'disposition':'addressed',
                        'reason':'The invalid constant in this log is corrected by the observed diff.',
                        'evidence_ids':packet['inquiry']['available_evidence_ids'][:1]} for q in packet['inquiry']['issues']]}
        report, provider, ledger = self.run_script([
            {'action':'read_file','path':'input/value.c'}, self.edit(), review,
            {'action':'finish'}], candidate_review_enabled=True)
        self.assertEqual(ledger.summary()['attempts'],4)
        self.assertEqual(report['candidate_review']['decision'],'ready')
        self.assertEqual(report['candidate']['verification_status'],'unverified')
        self.assertEqual(report['target_validation'],'not_run')

    def test_finish_without_review_requests_review_instead_of_claiming_success(self):
        report, _, _ = self.run_script([
            {'action':'read_file','path':'input/value.c'}, self.edit(), {'action':'finish'}],
            candidate_review_enabled=True, max_calls=3)
        self.assertEqual(report['termination']['kind'],'budget_exhausted')
        self.assertEqual(report['candidate_review']['decision'],'not_reviewed')

