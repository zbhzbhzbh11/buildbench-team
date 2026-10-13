"""Repeated public compaction preserves provenance and honest omission counts.

Native fixtures use temporary workspaces and ledgers; no HTTP or target build.
"""
from copy import deepcopy
import json
import unittest

from src.common import digest
from src.tests import test_gap_judgment_scope as fixtures


class CompactionReentryTests(unittest.TestCase):
    def fixture(self):
        obj = fixtures.GapJudgmentScopeTests('runTest')
        self.addCleanup(obj.doCleanups)
        return obj, obj.fixture()

    def test_retained_native_failure_group_preserves_exact_gap_target_and_transitions(self):
        obj, fixture = self.fixture()
        original = fixture.file.read_bytes()
        diagnosis = obj.diagnosis(fixture, 4)
        read = {'action':'read_file','path':'input/main.c','offset':0,'limit':4,
            'evidence':{'gap_id':'G-current','reason':'Inspect the accepted current discriminator.'}}
        report, provider, receipts, captures = obj.run_native(fixture, [
            {'action':'read_file','path':'input/main.c'},
            {'action':'record_diagnosis','diagnosis':diagnosis}, read, read, read, read,
            {'action':'finish','message':'No candidate; target validation remains unverified.'}],
            max_attempts=8, context_bytes=19000)
        self.assertFalse(receipts['call5_0']['ok'])
        self.assertEqual(receipts['call5_0']['reason'],'tool_not_available_in_request')
        self.assertEqual(fixture.file.read_bytes(),original)
        self.assertFalse(report['candidate']['modified_paths'])
        retained = [(i, capture) for i, capture in enumerate(captures)
            if capture[2].metrics['retained_recent_failure_group']]
        self.assertTrue(retained,'The actual controller must retain and recompact a complete failed native group.')
        for i, (context, workflow, plan) in retained:
            with self.subTest(request=i+1):
                facts = json.loads(provider.histories[i][0]['content'])
                public = facts['repair_workflow']
                observation = public['gap_observations']['G-current']
                observed = workflow.gap_observations['G-current']
                self.assertEqual(observation['receipt_sha256'],observed['receipt_sha256'])
                self.assertEqual(observation['attempt'],observed['attempt'])
                self.assertGreater(len(workflow.transitions),0)
                with self.subTest(field='target_ref'):
                    self.assertEqual(observation.get('target_ref'),'current_diagnosis.gaps:G-current')
                    referenced = next(gap for gap in facts['current_diagnosis']['gaps']
                        if gap['id'] == 'G-current')
                    self.assertEqual(referenced['target'],observed['target'])
                with self.subTest(field='omitted_transitions'):
                    self.assertEqual(public.get('omitted_transitions',0),len(workflow.transitions))
                self.assertEqual(len(public['gap_observations'])+public.get('omitted_gap_observations',0),
                    len(workflow.gap_observations))
                self.assertEqual(facts['sources']['input/main.c']['sha256'],digest(original))
                self.assertEqual(context.current_versions['input/main.c'],digest(original))
                self.assertEqual(fixtures.names(provider.bodies[i]),facts['budget']['allowed_tools'])
                self.assertEqual(plan.metrics['body_sha256'],digest(provider.bodies[i]))
                self.assertEqual(plan.metrics['reserved_tokens'],len(provider.bodies[i])+512+plan.max_output)

    def test_actual_finished_candidate_omission_counts_survive_public_reentry(self):
        obj, fixture = self.fixture()
        original = fixture.file.read_bytes()
        diagnosis = obj.diagnosis(fixture,4)
        read = {'action':'read_file','path':'input/main.c','offset':0,'limit':4,
            'evidence':{'gap_id':'G-current','reason':'Inspect the accepted current discriminator.'}}
        candidate = deepcopy(diagnosis)
        candidate.update(next_action='candidate',next_step='Apply this local candidate and finish unverified.',
            missing_information=['Independent target validation'])
        candidate['gaps'][0].update(status='answered',resolution='The registered prefix is actual observed source.')
        candidate['candidate_plan'] = {'changes':[{'path':'input/main.c','sha256':digest(original),
            'old_text':'value = 1','mechanism':'The observed value selects the local interface.'}],
            'behavior_change':'Change the observed local value.','expected_effect':'Use the proposed local interface.',
            'risks':'Independent target validation is unverified.','unresolved':['Independent target build']}
        edit = {'action':'apply_edits','diagnosis':candidate,'edits':[{'kind':'edit','path':'input/main.c',
            'expected_sha256':digest(original),'old_text':'value = 1','new_text':'value = 2',
            'reason':'A bounded generic candidate from the real observed original.'}]}
        report, provider, receipts, captures = obj.run_native(fixture, [
            {'action':'read_file','path':'input/main.c'},
            {'action':'record_diagnosis','diagnosis':diagnosis},read,read,edit,
            {'action':'finish','message':'Candidate applied; independent target validation remains unverified.'}],
            max_attempts=6)
        self.assertTrue(receipts['call5_0']['ok'])
        self.assertEqual(receipts['call5_0']['status'],'committed')
        self.assertTrue(receipts['call6_0']['finished'])
        self.assertEqual(fixtures.names(provider.bodies[-1]),['finish'])
        self.assertEqual(fixture.file.read_bytes(),b'int value = 2;\n')
        facts = json.loads(provider.histories[-1][0]['content'])
        workflow = facts['repair_workflow']
        self.assertEqual(workflow['gap_observations'],{})
        self.assertEqual(workflow['omitted_gap_observations'],1)
        public = deepcopy(facts)
        context = deepcopy(captures[-1][0])
        before_sources = deepcopy(public['sources'])
        before_candidate = deepcopy(public['candidate'])
        before_observations = deepcopy(report['workflow']['gap_observations'])
        # This control uses a real native finish projection, never fabricated
        # historical gaps. The failure-group test above exercises production
        # reentry; this check protects nonzero closing omission metadata too.
        context._compact_facts(public,19000)
        self.assertEqual(public['repair_workflow'].get('omitted_gap_observations',0),
            workflow['omitted_gap_observations'])
        self.assertEqual(public['sources'],before_sources)
        self.assertEqual(public['candidate'],before_candidate)
        self.assertEqual(report['workflow']['gap_observations'],before_observations)

    def test_stale_postcommit_diagnosis_preserves_independent_limits_in_real_finish_wire(self):
        obj, fixture = self.fixture()
        original = fixture.file.read_bytes()
        limits = ['The external input contract remains unverified.',
            'The optional runtime path has not been exercised.']
        diagnosis = obj.diagnosis(fixture,4)
        diagnosis.update(next_action='candidate',gaps=[],missing_information=limits,
            next_step='Apply this local candidate and finish with all independent limitations.')
        diagnosis['source_evidence'][0].update(offset=0,end_offset=len(original))
        diagnosis['candidate_plan'] = {'changes':[{'path':'input/main.c','sha256':digest(original),
            'old_text':'value = 1','mechanism':'The observed value selects the local interface.'}],
            'behavior_change':'Change the observed local value.','expected_effect':'Use the proposed local interface.',
            'risks':'Independent target and runtime validation are unverified.','unresolved':limits}
        edit = {'action':'apply_edits','diagnosis':deepcopy(diagnosis),'edits':[{'kind':'edit',
            'path':'input/main.c','expected_sha256':digest(original),'old_text':'value = 1',
            'new_text':'value = 2','reason':'A bounded generic candidate from the real observed original.'}]}
        report, provider, receipts, captures = obj.run_native(fixture,[
            {'action':'read_file','path':'input/main.c'},
            {'action':'record_diagnosis','diagnosis':diagnosis},edit,
            {'action':'finish','message':'Candidate applied; external input, runtime and target remain unverified.'}],
            max_attempts=4)
        self.assertTrue(receipts['call2_0']['ok'])
        self.assertEqual(receipts['call2_0']['missing_information'],limits)
        self.assertTrue(receipts['call3_0']['ok'])
        self.assertEqual(receipts['call3_0']['status'],'committed')
        self.assertTrue(receipts['call4_0']['finished'])
        self.assertEqual(len(provider.bodies),4)
        self.assertEqual(fixture.file.read_bytes(),b'int value = 2;\n')
        context, workflow, plan = captures[-1]
        self.assertEqual(context.current_versions['input/main.c'],digest(fixture.file.read_bytes()))
        self.assertNotIn('input/main.c',context.sources)
        self.assertFalse(context.visible)
        self.assertEqual(context.diagnosis['status'],'stale_after_source_change')
        facts = json.loads(provider.histories[-1][0]['content'])
        self.assertEqual(fixtures.names(provider.bodies[-1]),['finish'])
        self.assertEqual(facts['budget']['allowed_tools'],['finish'])
        self.assertEqual(facts['repair_workflow']['expected_next_actions'],['finish'])
        self.assertEqual(facts['current_diagnosis']['status'],'stale_after_source_change')
        self.assertTrue(facts['current_diagnosis']['summary_not_evidence'])
        self.assertEqual(facts['candidate']['verification_status'],'unverified')
        self.assertEqual(facts['candidate']['candidate_sha256'],report['candidate']['candidate_sha256'])
        self.assertEqual(facts['candidate']['committed_transaction']['transaction_id'],
            receipts['call3_0']['transaction_id'])
        for limit in limits:
            with self.subTest(limit=limit,projection='private_stale'):
                self.assertIn(limit,context.diagnosis['missing_information'])
            with self.subTest(limit=limit,projection='actual_finish_wire'):
                self.assertIn(limit,facts['current_diagnosis']['missing_information'])
        self.assertEqual(plan.metrics['reserved_tokens'],len(provider.bodies[-1])+512+plan.max_output)
        self.assertLessEqual(plan.metrics['reserved_tokens'],plan.metrics['remaining_tokens_before'])


if __name__ == '__main__':
    unittest.main()
