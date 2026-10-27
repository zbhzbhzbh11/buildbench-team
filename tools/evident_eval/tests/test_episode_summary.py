import json
import pathlib
import tempfile
import types
import unittest
from tools.evident_eval import official_feedback_v2 as host
from tools.evident_eval.official_feedback import candidate_hash


class EpisodeSummary(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.ws=pathlib.Path(self.tmp.name)/'episode/workspace'
        for name in ('work/repo','original-source','output'):(self.ws/name).mkdir(parents=True)
        (self.ws/'work/repo/code').write_text('0');(self.ws/'original-source/code').write_text('0')
        self.backend=types.SimpleNamespace(records=[],builds=0)

    def test_modified_no_new_candidate_is_not_reported_as_no_change(self):
        (self.ws/'work/repo/code').write_text('2');h=candidate_hash(self.ws/'work/repo')
        (self.ws/'output/case-result.json').write_text(json.dumps({'candidate_hash':h,'build_status':'unverified',
            'model_status':'completed','stop_reason':'no_new_candidate','patch_review':{'status':'not_run'}}))
        result=host.episode_result(self.ws,self.backend,0)
        self.assertEqual(result['status'],'candidate_not_verified')
        self.assertEqual(result['candidate_status'],'modified')

    def test_failed_h1_is_historical_when_h2_dies_without_result(self):
        (self.ws/'work/repo/code').write_text('1');h1=candidate_hash(self.ws/'work/repo')
        feedback={'candidate_hash':h1,'status':'build_failed','target_build_started':True}
        self.backend.records=[{'candidate_hash':h1,'candidate':feedback}];self.backend.builds=1
        (self.ws/'work/repo/code').write_text('2');h2=candidate_hash(self.ws/'work/repo')
        result=host.episode_result(self.ws,self.backend,7)
        self.assertEqual(result['last_validation']['candidate_hash'],h1)
        self.assertEqual(result['last_validation']['status'],'build_failed')
        self.assertEqual(result['final_candidate'],{'candidate_hash':h2,'status':'unverified','target_build_started':False})
        self.assertEqual(result['changed_paths'],['code'])

    def test_invalid_receipt_still_retains_real_source_hash(self):
        (self.ws/'work/repo/code').write_text('1');(self.ws/'output/case-result.json').write_text('{incomplete')
        result=host.episode_result(self.ws,self.backend,7)
        self.assertEqual(result['candidate_status'],'modified')
        self.assertEqual(result['stop_reason'],'agent_result_invalid')

    def test_completed_build_fact_survives_exit_before_review_record(self):
        (self.ws/'work/repo/code').write_text('1');h=candidate_hash(self.ws/'work/repo')
        self.backend.identity={'case_id':'toy'};self.backend.builds=1
        fact=self.ws.parent/'rounds/002/requests/abc/build-fact.json';fact.parent.mkdir(parents=True)
        fact.write_text(json.dumps({'case_id':'toy','candidate_hash':h,'status':'success','target_build_started':True,
                                   'review_pending_action':True,'artifacts':[{'name':'fixture.deb'}]}))
        result=host.episode_result(self.ws,self.backend,7)
        self.assertEqual(result['status'],'agent_failed')
        self.assertEqual(result['final_candidate']['status'],'success')
        self.assertTrue(result['final_candidate']['review_pending_action'])
        self.assertEqual(result['last_validation']['candidate_hash'],h)

    def test_later_build_fact_for_same_hash_supersedes_earlier_failure(self):
        (self.ws/'work/repo/code').write_text('1');h=candidate_hash(self.ws/'work/repo')
        self.backend.identity={'case_id':'toy'};self.backend.builds=2
        self.backend.records=[{'round':1,'validation_id':'old','candidate_hash':h,
                              'candidate':{'case_id':'toy','candidate_hash':h,'status':'build_failed','target_build_started':True}}]
        data={'case_id':'toy','validation_id':'new','candidate_hash':h,'status':'success','target_build_started':True,
              'review_pending_action':True,'artifacts':[{'name':'fixture.deb'}]}
        fact=self.ws.parent/'rounds/002/requests/new/build-fact.json';fact.parent.mkdir(parents=True);fact.write_text(json.dumps(data))
        result=host.episode_result(self.ws,self.backend,7)
        self.assertEqual(result['final_candidate']['status'],'success')
        self.backend.records.append({'round':2,'validation_id':'new','candidate_hash':h,'candidate':{**data,'review_pending_action':False}})
        self.assertFalse(host.episode_result(self.ws,self.backend,7)['final_candidate']['review_pending_action'])
