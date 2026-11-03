import importlib.util
import unittest


class WorkflowPacingTests(unittest.TestCase):
    def plan(self, remaining, durations, calls=5):
        self.assertIsNotNone(importlib.util.find_spec('src.workflow_pacing'))
        from src.workflow_pacing import time_plan
        return time_plan(remaining,[{'sent':True,'duration_seconds':n,'error':None} for n in durations],calls)

    def test_longer_responses_trigger_convergence_before_same_call_count(self):
        self.assertTrue(self.plan(600,[90,90])['converge'])
        self.assertFalse(self.plan(600,[2,2])['converge'])

    def test_no_observed_latency_does_not_invent_a_remaining_call_quota(self):
        value=self.plan(600,[])
        self.assertFalse(value['converge'])
        self.assertIsNone(value['estimated_remaining_requests'])
        self.assertTrue(value['planning_only'])

    def test_more_workflow_steps_reserve_more_time_without_ending_the_attempt(self):
        self.assertTrue(self.plan(300,[40],5)['converge'])
        self.assertFalse(self.plan(300,[40],1)['converge'])

    def test_latency_uses_upper_quartile_not_only_the_last_fast_response(self):
        self.assertTrue(self.plan(500,[70,70,70,1])['converge'])

    def test_unsent_failed_or_invalid_samples_are_not_successful_latency(self):
        self.assertIsNotNone(importlib.util.find_spec('src.workflow_pacing'))
        from src.workflow_pacing import time_plan
        result=time_plan(600,[{'sent':False,'duration_seconds':600},
            {'sent':True,'error':'deadline','duration_seconds':600},
            {'sent':True,'duration_seconds':float('nan')},
            {'sent':True,'duration_seconds':1,'error':None}],5)
        self.assertFalse(result['converge'])
        self.assertEqual(result['latency_samples'],1)
