import importlib.util
import unittest


class RepairPlanTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('src.repair_plan'), 'U5 repair feedback missing')
        from src import repair_plan
        self.p = repair_plan

    def test_P25_P26_individual_observations(self):
        record = dict(candidate_hash='c', expected_observation=[dict(observation_id='a', stage='link'), dict(observation_id='b', stage='test')])
        feedback = dict(candidate_hash='c', validation_id='v', observations={
            'a':dict(status='contradicted', evidence_refs=['e'], stage_executed=True)})
        result = self.p.reconcile_observations(record, feedback, lambda ref: ref=='e')
        self.assertEqual([r['status'] for r in result], ['contradicted','unknown'])
        self.assertNotIn('observation_results', record)

    def test_P27_P30_same_failure_branches(self):
        previous = dict(candidate_hash='a', stage='link', signature='hidden', object='one')
        current = dict(candidate_hash='b', stage='link', signature='hidden', object='one')
        for branch in ('change_not_effective','command_not_as_expected','coverage_incomplete','hypothesis_contradicted'):
            result = self.p.record_transition(previous, current, {branch:dict(confirmed=True,evidence_refs=['e'],
                change_effective=True,trial_prerequisites_checked=True,falsification_condition_met=True)}, lambda x:True)
            self.assertIn(branch, result['explanations'])
        current['object']='two'
        self.assertEqual(self.p.record_transition(previous, current, {}, lambda x:True)['classification'], 'unknown')

    def test_P01_P03_P21_records_advise_not_gate(self):
        issues=self.p.validate_repair_record(dict(prerequisites=[dict(name='bundled',state='absent',claimed_exists=True)]), lambda x:True)
        self.assertTrue(issues)
        self.assertTrue(all(i['disposition']=='advise' for i in issues))


if __name__=='__main__': unittest.main()
