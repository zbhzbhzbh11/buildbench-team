import unittest

from src.evidence import EvidenceState


class DeliveryFeedback(unittest.TestCase):
    def test_export_and_review_failure_remain_actionable_feedback(self):
        state=EvidenceState({})
        for status in ['source_export_failed','review_rejected','review_required','invalid_artifacts']:
            state.update_feedback({'candidate_hash':'new','status':status,'failure_stage':status},'new')
            self.assertEqual(state.current('new')['current_build_status'],status)

    def test_locked_success_without_final_source_identity_is_rejected(self):
        state=EvidenceState({})
        with self.assertRaisesRegex(ValueError,'source_identity'):
            state.update_feedback({'candidate_hash':'new','status':'success','artifacts':[{'name':'toy.deb'}],
                                   'validator':'final_source_locked_local'},'new')
