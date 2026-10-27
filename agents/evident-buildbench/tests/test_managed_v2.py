import hashlib,json,pathlib,tempfile,unittest
from src.case_adapter import CaseContext
from src.controller import AutoRepairClient
from src.runtime import RoundTimeBudget


class ManagedV2(unittest.TestCase):
    def test_host_capability_reaches_every_round_and_rejection_guides_source_edit(self):
        from test_quilt_policy import quilt_tree, PATCH
        from src.feedback import FeedbackProxyV2
        name=quilt_tree(self.ctx.repo);seen=[];responses=[];outer=self
        declared={'schema_version':1,'provider':'official-feedback-v2','case_id':'toy','source_format':'3.0 (quilt)',
                  'source_root':'.','source_difference_export':{'status':'available','method':'dpkg-source --auto-commit',
                  'scope':'export_copy','old_patch_repair':False},'old_quilt_patch_body_edit':'protected',
                  'patch_metadata_edit':'allowed_with_body_unchanged','manual_quilt_refresh':'unavailable'}
        backend=self.backend([{'status':'build_failed'},{'status':'success','artifacts':[{'name':'toy'}]}])
        backend.host_capabilities=FeedbackProxyV2(self.root/'channel','toy',self.budget,{'host_capabilities':declared}).host_capabilities
        class Model:
            repair_round=0
            def request(self,items,tools,stage,force=None):
                ctx=json.loads(items[1]['content']);seen.append(ctx)
                if not responses:
                    read=outer.client.files.read(name)
                    name_call,args='modify_file_tool',{'file_path':name,'new_content':read['content'].replace('+libs=', '+# broken\n+libs='),'expected_hash':read['sha256']}
                elif len(responses)==1:
                    rejection=json.loads(items[-1]['output'])
                    outer.assertEqual(rejection['error'],'quilt_patch_body_protected')
                    outer.assertEqual(rejection['suggested_source_paths'],['setup.py'])
                    outer.assertFalse(rejection['changed']);outer.assertEqual(outer.requests,[])
                    outer.assertEqual((outer.ctx.repo/name).read_bytes(),PATCH)
                    read=outer.client.files.read('setup.py')
                    name_call,args='modify_file_tool',{'file_path':'setup.py','new_content':'libs=["m"]\n','expected_hash':read['sha256']}
                elif ctx['repair_round']==2 and len(responses)==3:
                    name_call,args=outer.edit()
                else:name_call,args=outer.finish()
                responses.append(name_call)
                return {'status':'completed','output':[{'type':'function_call','call_id':str(len(responses)),'name':name_call,'arguments':json.dumps(args)}]}
        self.client=AutoRepairClient(self.ctx,Model(),feedback_backend=backend,time_budget=self.budget)
        result=self.client.run()
        self.assertEqual({x['repair_round'] for x in seen},{1,2})
        self.assertTrue(all(x['host_capabilities']['source_difference_export']['status']=='available' for x in seen))
        self.assertEqual(result['build_attempts'],2);self.assertEqual(result['validation_requests'],2)
        self.assertEqual((self.ctx.repo/name).read_bytes(),PATCH)

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=pathlib.Path(self.tmp.name)
        for n in ('input','work/repo','output'):(self.root/n).mkdir(parents=True)
        (self.root/'input/case.json').write_text(json.dumps({'case_id':'toy','platform':{'source_arch':'arm64','target_arch':'amd64'}}))
        (self.root/'input/initial-build.log').write_text('old failure')
        (self.root/'work/repo/code').write_text('0\n');self.ctx=CaseContext.load(self.root,mode='development')
        self.clock=0.;self.budget=RoundTimeBudget(1200,clock=lambda:self.clock);self.calls=[];self.requests=[]
    def edit(self):
        text=(self.ctx.repo/'code').read_text()
        return ('modify_file_tool',{'file_path':'code','new_content':str(int(text)+1)+'\n','expected_hash':hashlib.sha256(text.encode()).hexdigest()})
    def finish(self):return ('finish',{'summary':'candidate; not claiming success'})
    def model(self,plans):
        outer=self;positions={}
        class Model:
            def request(self,items,tools,stage,force=None):
                outer.clock+=1;ctx=json.loads(items[1]['content']);n=ctx['build_attempt'];i=positions.get(n,0);positions[n]=i+1
                outer.calls.append((n,i));step=plans.get(n,[])
                name,args=(step[i]() if callable(step[i]) else step[i]) if i<len(step) else outer.finish()
                return {'status':'completed','output':[{'type':'function_call','call_id':f'{n}-{i}','name':name,'arguments':json.dumps(args)}]}
        return Model()
    def backend(self,statuses):
        outer=self
        class Backend:
            round_managed=True;protocol='agent-feedback-v2'
            def request(self,candidate,round_number,operation='validate',arguments=None):
                outer.requests.append((round_number,candidate,operation))
                if operation!='validate':return {'status':'unknown','source':'fixture','reason':'not available'}
                spec=statuses.pop(0);started=spec.get('target_build_started',True)
                if started:
                    outer.clock+=5000;outer.budget.account_build_wait(5000)
                log=outer.root/'output'/f'v-{len(outer.requests)}.log';log.write_text('new failure')
                return {'candidate_hash':candidate,'log_path':str(log),'status':'build_failed','artifacts':[],
                        'target_build_started':started,'patch_review':{'status':'pass'},**spec}
        return Backend()
    def run_case(self,plans,statuses):
        return AutoRepairClient(self.ctx,self.model(plans),feedback_backend=self.backend(statuses),time_budget=self.budget).run()
    def test_R1_second_round_investigation_then_third_round_build(self):
        action=('continue_repair',{'tool_name':'query_dependencies','arguments':'{"query":"module.mod"}','reason':'lookup exact missing module'})
        result=self.run_case({1:[self.edit,self.finish],2:[action,self.finish],3:[self.edit,self.finish]},
                             [{'status':'build_failed'},{'status':'success','artifacts':[{'name':'toy'}]}])
        self.assertEqual([r['round'] for r in result['rounds']],[1,2,3],result)
        self.assertEqual(result['build_attempts'],2);self.assertEqual([r[0] for r in self.requests if r[2]=='validate'],[1,3])
        self.assertEqual([(r[0],r[2]) for r in self.requests],[(1,'validate'),(3,'dependencies'),(3,'validate')])
        self.assertEqual(result['build_status'],'success')
    def test_R2_no_candidate_no_concrete_action_stops(self):
        result=self.run_case({},[]);self.assertEqual(len(result['rounds']),1);self.assertEqual(self.requests,[])
    def test_R3_preflight_rejection_can_be_corrected_in_same_round(self):
        result=self.run_case({1:[self.edit,('check_build_result',{}),self.edit,('check_build_result',{}),self.edit,self.finish]},
            [{'status':'candidate_rejected','target_build_started':False},
             {'status':'candidate_rejected','target_build_started':False},
             {'status':'success','artifacts':[{'name':'toy'}]}])
        self.assertEqual(result['build_attempts'],1,result);self.assertEqual([x[0] for x in self.requests],[1,1,1])
    def test_V1_build_pass_review_reject_reaches_second_round(self):
        result=self.run_case({1:[self.edit,self.finish],2:[self.edit,self.finish]},
            [{'status':'success','artifacts':[{'name':'toy'}],'patch_review':{'status':'rejected','findings':['false SONAME']}},
             {'status':'success','artifacts':[{'name':'toy'}],'patch_review':{'status':'pass'}}])
        self.assertEqual(result['build_attempts'],2,result);self.assertEqual(len(result['rounds']),2)
        self.assertEqual(result['patch_review']['status'],'pass')
    def test_V2_third_review_rejected_preserves_build_pass(self):
        result=self.run_case({n:[self.edit,self.finish] for n in (1,2,3)},[
            {'status':'build_failed'},{'status':'build_failed'},
            {'status':'success','artifacts':[{'name':'toy'}],'patch_review':{'status':'rejected'}}])
        self.assertEqual(result['build_status'],'success',result)
        self.assertEqual(result['patch_review']['status'],'rejected');self.assertEqual(len(result['rounds']),3)
    def test_V3_build_pass_review_pending_is_not_effective_pass(self):
        result=self.run_case({1:[self.edit,self.finish]},[{'status':'success','artifacts':[{'name':'toy'}],'patch_review':{'status':'pending'}}])
        self.assertEqual(result['effective_repair'],'pending');self.assertEqual(result['build_status'],'success')
    def test_Q3_queries_are_charged_and_build_wait_is_separate(self):
        result=self.run_case({1:[('query_dependencies',{'query':'file.h'}),self.edit,self.finish]},
                             [{'status':'success','artifacts':[{'name':'toy'}]}])
        self.assertEqual(result['build_attempts'],1,result)
        self.assertEqual(result['rounds'][0]['build_elapsed_seconds'],5000)
        self.assertLess(result['rounds'][0]['agent_elapsed_seconds'],1200)

    def test_B1_soft_exhaustion_with_concrete_action_can_continue(self):
        outer=self
        def exhaust():outer.clock+=1200;return outer.finish()
        action=('continue_repair',{'tool_name':'query_dependencies','arguments':'{"query":"module.mod"}','reason':'exact missing module'})
        result=self.run_case({1:[action,exhaust],2:[self.edit,self.finish]},[{'status':'success','artifacts':[{'name':'toy'}]}])
        self.assertEqual(len(result['rounds']),2,result);self.assertEqual(result['build_status'],'success')

    def test_B2_soft_exhaustion_without_next_action_stops_case(self):
        outer=self
        def exhaust():outer.clock+=1200;return outer.finish()
        result=self.run_case({1:[exhaust]},[])
        self.assertEqual(len(result['rounds']),1);self.assertEqual(self.requests,[])

    def test_Q5_competition_does_not_expose_host_query(self):
        context=CaseContext.load(self.root,mode='competition')
        client=AutoRepairClient(context,self.model({}),time_budget=self.budget)
        self.assertEqual(client.dispatch('query_dependencies','{"query":"x.h"}')['status'],'unavailable')

    def test_Q3_exact_activity_clock_is_35_not_5035(self):
        self.budget.start_round(1);self.clock+=20;self.clock+=10
        self.clock+=5000;self.budget.account_build_wait(5000);self.clock+=5
        self.assertEqual(self.budget.active_elapsed(),35);self.assertEqual(self.budget.paused,5000)

    def test_v2_preserves_empty_search_convergence_guidance(self):
        searches=[('search_files',{'path':'.','query':'missing-'+str(n)}) for n in range(4)]
        client=AutoRepairClient(self.ctx,self.model({1:searches+[self.finish]}),feedback_backend=self.backend([]),time_budget=self.budget)
        result=client.run()
        self.assertGreaterEqual(result['decision_guidance_count'],1)
        self.assertTrue(any(e.get('reason')=='empty_search_streak' for e in client.events))


if __name__=='__main__':unittest.main()
