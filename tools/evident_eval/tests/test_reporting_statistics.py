"""Offline reporting semantics; these tests never run an Agent or a build."""
import copy
import unittest

from tools.evident_eval.reporting_statistics import classify_pass, summarize


def passed(**changes):
    row = dict(case_id='case-0', round=1, official_passed=True,
               candidate_bound=True, source_comparison_verified=True,
               cumulative_modified=True, incremental_modified=True,
               agent_completed=True, delivery_verified=True,
               current_review={'status': 'passed', 'candidate_identity_matches': True},
               local_state='passed')
    row.update(changes)
    return row


class StatisticsTests(unittest.TestCase):
    ids = ['case-%d' % i for i in range(24)]

    def test_unchanged_is_a_pass_subset_not_a_quality_rejection(self):
        row = passed(cumulative_modified=False)
        self.assertEqual(classify_pass(row), 'unchanged_pass')
        result = summarize(self.ids, [row], 1)
        self.assertEqual((result['official_passes'], result['local_confirmed_fixes'],
                          result['unchanged_passes'], result['modified_local_rejected']), (1, 0, 1, 0))
        self.assertEqual(result['local_states']['queued'], 0)

    def test_no_new_edit_in_later_round_does_not_erase_cumulative_edit(self):
        self.assertEqual(classify_pass(passed(round=2, incremental_modified=False)),
                         'local_confirmed_fix')

    def test_resolved_historical_rejection_is_not_permanent(self):
        row = passed(historical_findings=[{'severity': 'rejected'}])
        self.assertEqual(classify_pass(row), 'local_confirmed_fix')

    def test_unresolved_feature_or_abi_question_is_pending_not_violation(self):
        self.assertEqual(classify_pass(passed(current_review={
            'status': 'pending', 'candidate_identity_matches': True})), 'modified_quality_pending')

    def test_actual_current_rejection_preserves_official_pass(self):
        row = passed(current_review={'status': 'not_passed', 'candidate_identity_matches': True})
        self.assertEqual(classify_pass(row), 'modified_local_rejected')
        result = summarize(self.ids, [row], 1)
        self.assertEqual((result['official_passes'], result['modified_local_rejected']), (1, 1))
        self.assertTrue(row['official_passed'])

    def test_insufficient_identity_or_review_stays_unverified(self):
        for changes in ({'candidate_bound': False}, {'source_comparison_verified': False},
                        {'cumulative_modified': None}, {'current_review': None},
                        {'current_review': {'status': 'passed', 'candidate_identity_matches': False}}):
            with self.subTest(changes=changes):
                self.assertEqual(classify_pass(passed(**changes)), 'unverified_pass')

    def test_abnormal_delivery_is_not_local_confirmation(self):
        self.assertEqual(classify_pass(passed(agent_completed=False)), 'modified_local_rejected')
        self.assertEqual(classify_pass(passed(delivery_verified=None)), 'unverified_pass')

    def test_latest_successful_candidate_replaces_older_quality_class_once(self):
        old = passed(current_review={'status': 'not_passed', 'candidate_identity_matches': True})
        new = passed(round=2, historical_findings=['old rejection'], incremental_modified=False)
        one = summarize(self.ids, [old, new], 1)
        two = summarize(self.ids, [old, new], 2)
        self.assertEqual((one['modified_local_rejected'], two['modified_local_rejected']), (1, 0))
        self.assertEqual((two['official_passes'], two['local_confirmed_fixes']), (1, 1))

    def test_later_failed_candidate_does_not_rewrite_prior_official_success(self):
        first = passed()
        later = passed(round=2, official_passed=False, local_state='source_failed')
        result = summarize(self.ids, [first, later], 2)
        self.assertEqual(result['official_passes'], 1)
        self.assertEqual(result['passed_candidates'][0]['round'], 1)

    def test_partition_and_unverified_reconcile_fixed24_denominator(self):
        rows = [passed(case_id='case-%d' % i, **change) for i, change in enumerate((
            {'cumulative_modified': False}, {},
            {'current_review': {'status': 'pending', 'candidate_identity_matches': True}},
            {'current_review': {'status': 'not_passed', 'candidate_identity_matches': True}},
            {'candidate_bound': False}))]
        result = summarize(self.ids, rows, 1)
        self.assertEqual(result['denominator'], 24)
        self.assertEqual(result['official_passes'], 5)
        self.assertEqual(sum(result[k] for k in ('unchanged_passes', 'local_confirmed_fixes',
            'modified_quality_pending', 'modified_local_rejected', 'unverified_passes')), 5)
        self.assertEqual(result['unrun_cases'], 19)

    def test_pending_and_unrun_round_are_not_final_failures(self):
        row = passed(official_passed=False, local_state='building')
        result = summarize(self.ids, [row], 3)
        self.assertFalse(result['requested_round_executed'])
        self.assertEqual(result['requested_round_run_cases'], 0)
        self.assertEqual(result['requested_round_not_run_cases'], 24)
        self.assertFalse(result['complete'])
        self.assertEqual(result['local_states']['building'], 1)
        self.assertEqual(result['official_passes'], 0)

    def test_official_nonpass_is_not_recategorized_and_input_is_unchanged(self):
        row = passed(official_passed=False, official_raw_status='no_fix')
        original = copy.deepcopy(row)
        self.assertIsNone(classify_pass(row))
        summarize(self.ids, [row], 1)
        self.assertEqual(row, original)

    def test_duplicate_or_foreign_case_records_fail_closed(self):
        with self.assertRaises(ValueError):
            summarize(self.ids, [passed(), passed()], 1)
        with self.assertRaises(ValueError):
            summarize(self.ids, [passed(case_id='foreign')], 1)
        with self.assertRaises(ValueError):
            summarize(self.ids + ['case-0'], [], 1)


if __name__ == '__main__':
    unittest.main()
