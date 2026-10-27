"""Real formal loop integration using scripted responses, no model calls."""
import json
import unittest
from src.common import digest
from src.tests import test_direct_controller as fixture


def outputs(history):
    return [json.loads(x['output']) for x in history if x.get('type')=='function_call_output']


def ready(history):
    packet=next(x['review_packet'] for x in reversed(outputs(history)) if 'review_packet' in x)
    inquiry=packet['inquiry']
    ids=inquiry['available_evidence_ids']
    return {'action':'review_candidate','candidate_sha256':packet['candidate_sha256'],
        'decision':'ready','reason':'Observed source and actual diff correct the invalid value.',
        'issue_reviews':[{'issue_id':q['id'],'disposition':'addressed','reason':'This error follows the invalid constant corrected in the diff.',
                          'evidence_ids':ids[:1]} for q in inquiry['issues']]}


class InquiryControllerTests(unittest.TestCase):
    setUp=fixture.DirectTests.setUp
    run_script=fixture.DirectTests.run_script
    edit=fixture.DirectTests.edit

    def test_schema_valid_dual_probe_metadata_reaches_source_edit_and_review(self):
        def edit(history):
            probe=outputs(history)[-1]['inquiry_probe']
            return {**self.edit(),'basis':[{'issue_id':probe['issue_id'],
                'evidence_ids':probe['evidence_ids'],'explanation':'Correct the observed invalid constant'}]}
        report,provider,_=self.run_script([
            {'action':'read_file','path':'input/value.c','inquiry':{
                'issue_id':'Q1','question':'Which definition causes the invalid constant?',
                'purpose':'Read the failing definition'}},
            edit,ready,{'action':'finish'}],candidate_review_enabled=True,tokens=300000)
        self.assertTrue(all(r['ok'] for r in report['tool_results']))
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertIn(b'value = 2',self.file.read_bytes())
        self.assertEqual(len(provider.bodies),4)


    def test_inline_goal_and_patch_basis_work_without_extra_diagnosis_round(self):
        def edit(history):
            r=outputs(history)[-1]['inquiry_probe']
            return {**self.edit(),'basis':[{'issue_id':r['issue_id'],'evidence_ids':r['evidence_ids'],
                                           'explanation':'The observed constant causes the logged mismatch.'}]}
        report,p,_=self.run_script([
            {'action':'read_lines','path':'input/value.c','inquiry':{'issue_id':'Q1','purpose':'Check invalid constant'}},
            edit,ready,{'action':'finish'}],candidate_review_enabled=True,tokens=240000)
        self.assertTrue(all(r['ok'] for r in report['tool_results']))
        self.assertEqual(report['candidate_review']['decision'],'ready')
        self.assertEqual(len(p.bodies),4)
        self.assertFalse(report['inquiry']['root_cause_verified'])

    def test_invented_basis_cannot_change_candidate_and_corrected_request_recovers(self):
        def corrected(history):
            probe=next(x['inquiry_probe'] for x in outputs(history) if x.get('inquiry_probe',{}).get('evidence_ids'))
            return {**self.edit(),'basis':[{'issue_id':'Q1','evidence_ids':probe['evidence_ids'],'explanation':'Fix observed constant'}]}
        report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},
            {**self.edit(),'basis':[{'issue_id':'Q1','evidence_ids':['invented'],'explanation':'Guess'}]},
            corrected,{'action':'finish'}],tokens=240000)
        self.assertFalse(report['tool_results'][1]['ok'])
        self.assertEqual(len(report['inquiry']['patches']),1)
        self.assertIn(b'value = 2',self.file.read_bytes())

    def test_ready_without_issue_explanations_rejected_but_candidate_preserved(self):
        def bad(history):
            packet=outputs(history)[-1]['review_packet']
            return {'action':'review_candidate','candidate_sha256':packet['candidate_sha256'],
                    'decision':'ready','reason':'looks good'}
        report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},self.edit(),bad,
            ready,{'action':'finish'}],candidate_review_enabled=True,tokens=300000)
        self.assertFalse(report['tool_results'][2]['ok'])
        self.assertIn('unexplained',report['tool_results'][2]['error'])
        self.assertEqual(report['candidate_review']['decision'],'ready')

    def test_batched_independent_reads_do_not_inherit_another_calls_new_goal(self):
        report,_,_=self.run_script([[
            {'action':'read_file','path':'input/value.c','inquiry':{'question':'Does a helper produce this constant?','purpose':'Inspect helper use'}},
            {'action':'read_lines','path':'input/value.c','start':1,'count':1}],{'action':'finish'}],tokens=240000)
        a,b=report['tool_results'][:2]
        self.assertEqual(a['inquiry_probe']['issue_id'],'Q2')
        self.assertEqual(b['inquiry_probe']['issue_id'],'Q1')
        self.assertTrue(b['ok'])

    def test_new_issue_tools_and_legacy_reasoning_are_reachable(self):
        def update(history):
            ev=outputs(history)[-1]['inquiry_probe']['evidence_ids']
            return {'action':'update_issue','issue_id':'Q2','status':'supported','explanation':'Observed definition supports this judgment',
                    'evidence_ids':ev,'next_probe':'Inspect its consumer'}
        report,_,_=self.run_script([
            {'action':'open_issue','question':'What defines this value?'},
            {'action':'read_file','path':'input/value.c','inquiry':{'issue_id':'Q2','purpose':'Read definition'}},
            update,{'action':'inspect_inquiry','view':'evidence','issue_id':'Q2'},
            {'action':'record_reasoning','question':'What defines this value?','hypothesis':'A constant initializer',
             'status':'supported','next_probe':'Inspect consumers','evidence':[{'path':'input/value.c','sha256':digest(b'int value = 1;\n'),
                                                                           'offset':0,'end_offset':14}]},
            {'action':'finish'}],tokens=400000)
        self.assertTrue(all(r['ok'] for r in report['tool_results']))
        self.assertEqual(report['inquiry']['issues']['Q2']['hypothesis'],'A constant initializer')

    def test_checkpoint_preserves_goals_and_receipts(self):
        from src.providers import TransportError
        self.run_script([{'action':'read_file','path':'input/value.c','inquiry':{'question':'Why this constant?','purpose':'Check initializer'}},
                         TransportError('model_http_401','authentication',False)],tokens=200000)
        report,_,_=self.run_script([{'action':'inspect_inquiry','view':'evidence','issue_id':'Q2'},
                                   {'action':'finish'}],resume=True,tokens=200000)
        self.assertTrue(report['recovery']['resumed'])
        self.assertTrue(report['tool_results'][0]['items'])

    def test_projection_keeps_questions_but_does_not_authorize_hidden_source(self):
        self.file.write_bytes(b'/* '+b'x'*7000+b' */\nint value = 1;\n')
        report,_,_=self.run_script([
            {'action':'read_file','path':'input/value.c','limit':12000,'inquiry':{'question':'Which constant is invalid?','purpose':'Inspect file'}},
            {'action':'inspect_inquiry'}, {'action':'read_lines','path':'input/value.c','start':2},
            self.edit(version=digest(self.file.read_bytes())),{'action':'finish'}],context_bytes=12000,tokens=400000)
        self.assertEqual(report['inquiry']['issues']['Q2']['question'],'Which constant is invalid?')
        self.assertIn(b'value = 2',self.file.read_bytes())
        self.assertGreater(report['context']['rebuilds'],0)

    def test_new_issue_after_ready_invalidates_that_ready_review(self):
        report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},self.edit(),ready,
            {'action':'open_issue','question':'Does this change also affect a caller?'},
            {'action':'finish'}],candidate_review_enabled=True,max_calls=5,tokens=400000)
        self.assertFalse(report['tool_results'][-1].get('finished',True))
        self.assertIn('review',report['tool_results'][-1]['error'])

    def test_json_protocol_accepts_inline_goals_and_relations_schema(self):
        from src.providers import Provider
        from src.direct_controller import specs
        p=Provider('https://api.deepseek.com','fixture','fixture',provider_id='deepseek',
                   protocol='chat_completions',mode='json',parameters={},tool_specs=specs())
        decision={'action':'inspect_relations','query':'generated.c','inquiry':{'issue_id':'Q1','purpose':'Trace generator'}}
        batch=p.parse({'choices':[{'finish_reason':'stop','message':{'content':json.dumps(decision)}}]})
        self.assertIsNone(batch.error)
        self.assertEqual(batch.calls[0].decision,decision)

    def test_inquiry_counters_do_not_disable_configured_repeated_action_stop(self):
        report,p,_=self.run_script([{'action':'read_file','path':'input/value.c'}]*6+[{'action':'finish'}],
            repeated_action_limit=2,tokens=400000)
        self.assertEqual(report['termination']['kind'],'no_progress')
        self.assertLess(len(p.bodies),7)

    def test_repeated_action_stop_can_still_be_explicitly_disabled(self):
        report,p,_=self.run_script([{'action':'read_file','path':'input/value.c'}]*6+[{'action':'finish'}],
            repeated_action_limit=0,tokens=400000)
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertEqual(len(p.bodies),7)


if __name__=='__main__':unittest.main()
