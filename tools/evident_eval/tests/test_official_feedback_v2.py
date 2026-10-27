import hashlib,json,os,pathlib,shutil,tempfile,time,unittest
from unittest.mock import patch
from tools.evident_eval import official_suite as suite
from tools.evident_eval.source import inventory,save
from tools.evident_eval.tests import test_official_feedback as fixtures


STUB='''
def provider_from_environment(ledger,wire,environ=None):
    import pathlib,os,json,hashlib,time
    root=pathlib.Path(os.environ['BB_WORKSPACE']);positions={}
    class Model:
        def request(self,items,tools,stage,force=None):
            (root/'output/model-host-capabilities.json').write_text(json.dumps(json.loads(items[1]['content']).get('host_capabilities')))
            if os.environ.get('OFFLINE_MODE') in ('crash_after_edit','stop_after_edit','hang_after_edit'):
                (root/'work/repo/code').write_text('unvalidated candidate\\n')
                if os.environ['OFFLINE_MODE']=='crash_after_edit':os._exit(7)
                if os.environ['OFFLINE_MODE']=='stop_after_edit':(root.parents[3]/'STOP').write_text('fixture stop')
                time.sleep(20)
            if os.environ.get('OFFLINE_MODE')=='hang':
                import subprocess,sys
                subprocess.Popen([sys.executable,'-c','import time,pathlib,sys;time.sleep(2);pathlib.Path(sys.argv[1]).write_text("late")',str(root/'output/late-writer')])
                time.sleep(20)
            n=json.loads(items[1]['content'])['build_attempt'];i=positions.get(n,0);positions[n]=i+1
            if os.environ.get('OFFLINE_MODE')=='review' and n==2:name,args='finish',{'summary':'finish remaining review, no source change'}
            elif os.environ.get('OFFLINE_MODE')=='investigate' and n==2:
                name,args=('continue_repair',{'tool_name':'query_dependencies','arguments':'{"query":"module.mod"}','reason':'look up missing module'}) if i==0 else ('finish',{'summary':'next concrete lookup'})
            elif force or i%2==1:name,args='finish',{'summary':'candidate; unverified'}
            else:
                text=(root/'work/repo/code').read_text()
                name,args='modify_file_tool',{'file_path':'code','new_content':str(int(text)+1)+'\\n','expected_hash':hashlib.sha256(text.encode()).hexdigest()}
            return {'status':'completed','output':[{'type':'function_call','call_id':str(n)+'-'+str(i),'name':name,'arguments':json.dumps(args)}]}
    return Model()
'''


class OfficialV2(unittest.TestCase):
    def setUp(self):
        self.h=fixtures.OfficialFeedback(methodName='runTest');self.h.setUp();self.addCleanup(self.h.doCleanups)
        self.h.config['repair_protocol']='agent-feedback-v2'
        self.h.row['acceptance_manifest']={'version':'fixture-v1','case_id':'toy-case','checks':[
            {'id':name,'required':True,'applicable':True} for name in ('build','artifacts','patch_review')]}
        with (self.h.run/'agent/src/provider.py').open('a') as f:f.write(STUB)
        self.prechecks=0;self.precheck_rejects=0
    def phase(self,run,command,cwd,env,log,output,timeout):
        if command[command.index('-m')+1]=='tools.evident_eval.preflight_v2':
            self.prechecks+=1;output=pathlib.Path(output);output.mkdir(parents=True)
            log=output/'preflight.log';log.write_text('exact preflight failure')
            save(output/'preflight.json',{'status':'candidate_rejected' if self.prechecks<=self.precheck_rejects else 'pass',
                 'log_path':str(log),'patch_review':{'status':'pass'},'source_audit':str(output/'export/source-audit.json')})
            return 0
        return self.h.official_phase(run,command,cwd,env,log,output,timeout)
    def episode(self,statuses,mode='',seconds=1200):
        self.h.statuses=statuses
        env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1','EVIDENT_LEDGER':str(self.h.run/'ledger.json'),'OFFLINE_MODE':mode}
        with patch.object(suite.official,'verify_profile',return_value={'build':{'timeout_seconds':30}}):
            return suite.run_feedback_episode(self.h.run,self.h.row,{**self.h.config,'agent_seconds':seconds},
                                              self.h.baseline,env,self.h.marks.append,phase_runner=self.phase)
    def test_protocol_is_explicit_and_legacy_default_unchanged(self):
        self.assertEqual(suite.model_settings({'repair_protocol':'agent-feedback-v2'})['repair_protocol'],'agent-feedback-v2')
        self.assertEqual(suite.model_settings({})['repair_protocol'],'agent-feedback-v1')

    def test_readiness_requires_a_v2_capable_agent_package(self):
        (self.h.run/'agent/src/managed.py').unlink()
        self.assertFalse(suite.feedback_entry_ready(self.h.run,{'repair_protocol':'agent-feedback-v2','repair_rounds':3}))

    def test_prepared_export_identity_mismatch_stops_before_target_build(self):
        from tools.evident_eval import official
        audit=self.h.run/'bad-audit.json';save(audit,{'status':'verified','candidate_hash':'other'})
        with patch.object(official,'verify_profile',return_value={'build':{'timeout_seconds':10}}), \
             patch.object(official,'preflight'),patch.object(official,'run_logged') as build:
            with self.assertRaisesRegex(ValueError,'prepared_export_candidate_mismatch'):
                official.validate({'case_id':'toy-case','case_dir':'/offline'},self.h.run/'validate-output',self.h.ws,prepared_export=audit)
        build.assert_not_called()
    def test_real_agent_proxy_host_three_rounds(self):
        result=self.episode(['build_failed','build_failed','success'])
        self.assertEqual(len(self.h.builds),3,result);self.assertEqual(result['agent_processes_started'],1)
        self.assertEqual(result['agent']['build_status'],'success');self.assertEqual(len(result['agent']['rounds']),3)

    def test_agent_crash_retains_actual_modified_candidate_without_agent_receipt(self):
        result=self.episode([],mode='crash_after_edit')
        self.assertEqual(result['status'],'agent_failed')
        self.assertEqual(result['candidate_status'],'modified')
        self.assertEqual(result['changed_paths'],['code'])
        self.assertEqual(result['final_candidate']['status'],'unverified')
        self.assertEqual(self.h.builds,[])

    def test_stop_preserves_snapshot_before_propagating_interruption(self):
        with self.assertRaises(InterruptedError):self.episode([],mode='stop_after_edit')
        result=json.loads((self.h.ws.parent/'native-agent/result.json').read_text())
        self.assertEqual(result['stop_reason'],'user_stop')
        self.assertEqual(result['candidate_status'],'modified')
        self.assertEqual(self.h.builds,[])

    def test_hard_timeout_retains_modified_candidate_without_starting_validation(self):
        result=self.episode([],mode='hang_after_edit',seconds=1)
        self.assertEqual(result['stop_reason'],'round_hard_time_limit')
        self.assertEqual(result['candidate_status'],'modified')
        self.assertEqual(result['final_candidate']['status'],'unverified')
        self.assertEqual(self.h.builds,[])

    def test_prepared_quilt_capability_is_visible_to_actual_agent_process(self):
        repo=self.h.ws/'work/repo';(repo/'debian/source').mkdir(parents=True)
        (repo/'debian/source/format').write_text('3.0 (quilt)\n')
        (self.h.ws/'input/source/toy.orig.tar.gz').write_bytes(b'offline fixture material')
        shutil.rmtree(self.h.ws/'original-source');shutil.copytree(repo,self.h.ws/'original-source')
        self.h.row['initial_tree']=inventory(repo)
        result=self.episode(['success'])
        workspace=self.h.ws.parent/'native-agent/workspace'
        caps=json.loads((workspace/'output/model-host-capabilities.json').read_text())
        self.assertEqual(caps['source_difference_export']['status'],'available',result)
        self.assertEqual(caps['initial_tree_hash'],hashlib.sha256(json.dumps(self.h.row['initial_tree'],sort_keys=True).encode()).hexdigest())
        policy=json.loads((workspace/'output/trajectory.json').read_text())[0]
        self.assertEqual(policy['event'],'quilt_policy_initialized')
        self.assertTrue(policy['policy']['active'])
        self.assertEqual(policy['host_capabilities'],caps)
    def test_export_rejection_does_not_build_and_corrected_candidate_uses_same_round(self):
        self.precheck_rejects=1
        result=self.episode(['success'])
        self.assertEqual(result['agent_processes_started'],1)
        self.assertEqual(self.prechecks,2,result)
        self.assertEqual(len(self.h.builds),1,result)
        self.assertEqual(len(result['agent']['rounds']),1,result)
        self.assertEqual(result['agent']['validation_requests'],2,result)
        self.assertEqual(result['agent']['build_attempts'],1,result)
        self.assertEqual(result['agent']['build_status'],'success',result)
    def test_R1_second_round_without_build_third_round_still_legal(self):
        result=self.episode(['build_failed','success'],mode='investigate')
        self.assertEqual(len(self.h.builds),2,result);self.assertEqual(len(result['agent']['rounds']),3)
        self.assertEqual([x['round'] for x in result['rounds']],[1,3])
    def test_Q3_real_wait_excludes_only_build(self):
        self.h.delay=2.1
        result=self.episode(['success'],seconds=2)
        self.assertEqual(result['agent']['build_status'],'success',result)
    def test_B4_blocked_model_is_killed_and_no_following_worker_starts(self):
        start=time.monotonic();result=self.episode([],mode='hang',seconds=1)
        self.assertLess(time.monotonic()-start,5);self.assertEqual(self.h.builds,[])
        self.assertEqual(result['status'],'agent_failed',result)
        time.sleep(1.4)
        self.assertFalse((pathlib.Path(result['workspace'])/'output/late-writer').exists(),'old process group can still write')

    def test_V1_postbuild_review_rejection_is_returned_to_next_round(self):
        from tools.evident_eval.official_feedback_v2 import Backend
        self.assertTrue(callable(getattr(Backend,'post_review',None)),'post-build review entry missing')
        calls=[]
        def review(backend,feedback,preflight,deadline):
            calls.append(1)
            return {**feedback,'patch_review':{'status':'rejected' if len(calls)==1 else 'pass'},'checks':{}}
        with patch.object(Backend,'post_review',review):result=self.episode(['success','success'])
        self.assertEqual(len(self.h.builds),2,result);self.assertEqual(len(result['agent']['rounds']),2)
    def test_B3_V5_resume_timed_out_review_without_another_build(self):
        from tools.evident_eval.official_feedback_v2 import Backend
        self.assertTrue(callable(getattr(Backend,'post_review',None)),'resumable post-build review missing')
        calls=[]
        def review(backend,feedback,preflight,deadline):
            calls.append(1)
            return {**feedback,'patch_review':{'status':'pending' if len(calls)==1 else 'pass'},
                    'review_pending_action':len(calls)==1,'checks':{}}
        with patch.object(Backend,'post_review',review):result=self.episode(['success'],mode='review')
        self.assertEqual(len(self.h.builds),1,result);self.assertEqual(len(result['agent']['rounds']),2)
        self.assertEqual(result['agent']['patch_review']['status'],'pass');self.assertEqual(len(calls),2)

    def test_C1_same_request_is_idempotent_and_different_candidate_cannot_reuse_id(self):
        from tools.evident_eval.official_feedback_v2 import Backend
        from tools.evident_eval.official_feedback import candidate_hash
        backend=Backend(self.h.run,self.h.row,self.h.config,self.h.ws,self.h.baseline,os.environ,self.h.marks.append,self.phase)
        (self.h.ws/'work/repo/code').write_text('1\n');self.h.statuses=['build_failed']
        request={'protocol':'agent-feedback-v2','case_id':'toy-case','round':1,'validation_id':'a'*32,
                 'candidate_hash':candidate_hash(self.h.ws/'work/repo'),'remaining_seconds':1200,'operation':'validate','arguments':{}}
        with patch.object(suite.official,'verify_profile',return_value={'build':{'timeout_seconds':30}}):
            first=backend.handle(request);again=backend.handle(request)
        self.assertEqual(first,again);self.assertEqual(len(self.h.builds),1)
        (self.h.ws/'work/repo/code').write_text('2\n')
        with self.assertRaisesRegex(ValueError,'reused_request_identity'):
            backend.handle({**request,'candidate_hash':candidate_hash(self.h.ws/'work/repo')})

    def test_review_I1_real_review_expiry_keeps_build_fact_and_resumes(self):
        from tools.evident_eval.official_feedback_v2 import Backend
        calls=[]
        def review(backend,feedback,preflight,deadline):
            calls.append(1)
            if len(calls)==1:time.sleep(2.1)
            return {**feedback,'patch_review':{'status':'pending' if len(calls)==1 else 'pass'},
                    'review_pending_action':len(calls)==1}
        with patch.object(Backend,'post_review',review):result=self.episode(['success'],mode='review',seconds=2)
        self.assertEqual(result['agent']['build_attempts'],1,result)
        self.assertEqual(result['agent']['build_status'],'success',result)
        self.assertEqual(len(result['agent']['rounds']),2,result)
        self.assertEqual(result['agent']['patch_review']['status'],'pass',result)
        self.assertEqual(len(self.h.builds),1)

    def test_review_I2_abandoned_or_changed_request_cannot_start_build(self):
        from tools.evident_eval.official_feedback_v2 import Backend
        from tools.evident_eval.official_feedback import candidate_hash
        for mode in ('abandoned','during_preflight','changed','later_round','expired','agent_exited'):
            with self.subTest(mode=mode):
                (self.h.ws/'work/repo/code').write_text('0\n')
                backend=Backend(self.h.run,self.h.row,self.h.config,self.h.ws,self.h.baseline,os.environ,self.h.marks.append,self.phase)
                (self.h.ws/'work/repo/code').write_text('1\n')
                identifier=hashlib.md5(mode.encode()).hexdigest()
                channel=self.h.ws/'output/feedback'
                request={'protocol':'agent-feedback-v2','case_id':'toy-case','round':1,'validation_id':identifier,
                    'candidate_hash':candidate_hash(self.h.ws/'work/repo'),'remaining_seconds':1200,'activity_deadline':time.monotonic()+1200,
                    'operation':'validate','arguments':{}}
                if mode=='abandoned':save(channel/'abandoned'/(identifier+'.json'),{'validation_id':identifier})
                if mode=='expired':request['activity_deadline']=time.monotonic()-1
                def phase(*args):
                    value=self.phase(*args)
                    if mode=='during_preflight':save(channel/'abandoned'/(identifier+'.json'),{'validation_id':identifier})
                    if mode=='changed':(self.h.ws/'work/repo/code').write_text('2\n')
                    if mode=='later_round':save(channel/'runtime.json',{'round':2})
                    if mode=='agent_exited':
                        from unittest.mock import Mock
                        backend.agent_process=Mock();backend.agent_process.poll.return_value=0
                    return value
                backend.phase_runner=phase
                with patch.object(suite.official,'verify_profile',return_value={'build':{'timeout_seconds':30}}):
                    result=backend.handle(request)
                self.assertFalse(result['target_build_started'],result)
                self.assertIn(result['status'],('unverified','cancelled'))
                (channel/'runtime.json').unlink(missing_ok=True)
        self.assertEqual(self.h.builds,[])

    def test_review_I3_unbuilt_candidate_cannot_inherit_baseline_stack(self):
        from tools.evident_eval.official_feedback_v2 import Backend
        from tools.evident_eval.official_feedback import candidate_hash
        pathlib.Path(self.h.baseline['log_path']).write_text('#0 0x1234 baseline_only_function\n')
        backend=Backend(self.h.run,self.h.row,self.h.config,self.h.ws,self.h.baseline,os.environ,self.h.marks.append,self.phase)
        (self.h.ws/'work/repo/code').write_text('1\n');candidate=candidate_hash(self.h.ws/'work/repo')
        result=backend.handle({'protocol':'agent-feedback-v2','case_id':'toy-case','round':1,'validation_id':'d'*32,
            'candidate_hash':candidate,'remaining_seconds':1200,'operation':'diagnostics','arguments':{}})
        self.assertEqual(result['status'],'unknown');self.assertEqual(result['reason'],'candidate_material_unavailable')
        self.assertNotIn('baseline_only_function',json.dumps(result))


if __name__=='__main__':unittest.main()
