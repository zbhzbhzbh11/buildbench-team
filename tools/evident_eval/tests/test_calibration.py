import unittest
from tools.evident_eval.calibration import assess_pair, summarize


class Calibration(unittest.TestCase):
    def row(self, **changes):
        row = dict(case_id='case-a', run_id='DV-a', source_fingerprint='a'*64,
                   evidence_grade=1, same_candidate=True, local_status='success',
                   official_status='passed', quality_status='held')
        row.update(changes)
        return row

    def test_unbuilt_is_unknown_not_a_matching_failure(self):
        r=assess_pair(self.row(local_status='unverified', official_status='failed'))
        self.assertFalse(r['eligible']); self.assertEqual(r['exclusion'], 'local_not_build_verdict')

    def test_original_fallback_does_not_validate_failed_candidate(self):
        r=assess_pair(self.row(same_candidate=False, source_origin='original_fallback'))
        self.assertFalse(r['eligible'])

    def test_system_error_is_not_source_build_failure(self):
        r=assess_pair(self.row(local_status='build_failed', official_status='system_error'))
        self.assertFalse(r['eligible'])

    def test_summary_does_not_count_logs_only_or_missing_identity(self):
        s=summarize([self.row(evidence_grade=2), self.row(evidence_grade=3)])
        self.assertEqual(s['eligible_observations'],0)
        self.assertEqual(s['excluded_observations'],2)

    def test_quality_hold_is_separate_from_official_build_acceptance(self):
        r=assess_pair(self.row())
        self.assertEqual(r['combination'],'local_pass_official_pass')
        self.assertEqual(r['quality_status'],'held')

    def test_repeated_candidate_is_not_an_independent_case_or_sample(self):
        s=summarize([self.row(),self.row(run_id='DV-b')])
        self.assertEqual(s['eligible_observations'],2)
        self.assertEqual(s['unique_paired_candidates'],1)
        self.assertEqual(s['unique_paired_cases'],1)

    def test_distinct_candidates_same_case_are_distinct_pairs_not_cases(self):
        s=summarize([self.row(),self.row(source_fingerprint='b'*64,official_status='failed')])
        self.assertEqual(s['unique_paired_candidates'],2)
        self.assertEqual(s['unique_paired_cases'],1)
        self.assertEqual(s['matrix']['local_pass_official_fail'],1)

    def test_missing_fingerprint_or_run_excluded_even_if_asserted_same(self):
        for field in ('source_fingerprint','run_id'):
            self.assertFalse(assess_pair(self.row(**{field:None}))['eligible'])

    def test_local_timeout_and_build_failure_are_distinct_raw_states(self):
        rows=[self.row(local_status='timeout',official_status='failed'),
              self.row(source_fingerprint='b'*64,local_status='build_failed',official_status='passed')]
        s=summarize(rows)
        self.assertEqual(s['matrix']['local_fail_official_fail'],1)
        self.assertEqual(s['matrix']['local_fail_official_pass'],1)


if __name__=='__main__': unittest.main()
