import hashlib,json,pathlib,tempfile,unittest
from src.case_adapter import CaseContext
from src.controller import AutoRepairClient
from src import runtime


def reply(name,args,identifier='call'):
    return {'status':'completed','output':[{'type':'function_call','call_id':identifier,'name':name,'arguments':json.dumps(args)}]}


class ManagedFeedback(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=pathlib.Path(self.temp.name)
        for p in ('input','work/repo','output'):(self.root/p).mkdir(parents=True)
        (self.root/'input/case.json').write_text(json.dumps({'case_id':'toy-case','platform':{'source_arch':'aarch64','target_arch':'x86_64'}}))
        (self.root/'input/initial-build.log').write_text('original failure\n')
        (self.root/'work/repo/code').write_bytes(b'0\n');self.ctx=CaseContext.load(self.root,mode='development')
        self.now=0.;self.requests=[];self.builds=[]

    def budget(self):
        cls=getattr(runtime,'RoundTimeBudget',None)
        self.assertTrue(callable(cls),'reuse the original loop with a per-attempt time budget')
        return cls(1200,clock=lambda:self.now)

    def provider(self):
        outer=self
        class Model:
            def request(self,items,tools,stage,force=None):
                outer.now+=300
                context=json.loads(items[1]['content']);outer.requests.append(context)
                calls=[i for i in items if i.get('type')=='function_call_output']
                if calls:return reply('finish',{'summary':'candidate ready; unverified'},str(len(outer.requests)))
                text=(outer.ctx.repo/'code').read_text()
                return reply('modify_file_tool',{'file_path':'code','new_content':str(int(text)+1)+'\n',
                    'expected_hash':hashlib.sha256(text.encode()).hexdigest()},str(len(outer.requests)))
        return Model()

    def backend(self,statuses):
        outer=self
        class Backend:
            round_managed=True
            def __call__(self,candidate):
                outer.builds.append(candidate);outer.now+=10000
                log=outer.root/'output'/('build-'+str(len(outer.builds))+'.log');log.write_text('fresh failure '+str(len(outer.builds)))
                status=statuses[len(outer.builds)-1]
                return {'candidate_hash':candidate,'status':status,'artifacts':[{'name':'toy.deb'}] if status=='success' else [],'log_path':str(log)}
        return Backend()

    def test_original_loop_retains_state_and_excludes_build_wait_from_each_round(self):
        client=AutoRepairClient(self.ctx,self.provider(),feedback_backend=self.backend(['build_failed','build_failed','success']),time_budget=self.budget())
        result=client.run()
        self.assertEqual(result['build_attempts'],3,result)
        self.assertEqual(result['build_status'],'success',result)
        self.assertEqual(result['model_status'],'build_verified')
        self.assertEqual((self.ctx.repo/'code').read_text(),'3\n')
        starts=[r for r in self.requests[::2]]
        self.assertEqual([r['build_attempt'] for r in starts],[1,2,3])
        self.assertGreater(len(starts[2]['evidence']['history']),len(starts[1]['evidence']['history']))
        self.assertIn('fresh failure 2',pathlib.Path(starts[2]['evidence']['feedback']['log_path']).read_text())
        self.assertEqual(len(result['rounds']),3)
        self.assertTrue(all(r['agent_elapsed_seconds']<1200 for r in result['rounds']))
        self.assertEqual(sum(r['build_elapsed_seconds'] for r in result['rounds']),30000)

    def test_success_stops_original_loop_after_first_build(self):
        result=AutoRepairClient(self.ctx,self.provider(),feedback_backend=self.backend(['success']),time_budget=self.budget()).run()
        self.assertEqual(result['build_status'],'success',result);self.assertEqual(len(self.builds),1)

    def test_environment_fault_does_not_consume_other_repair_rounds(self):
        result=AutoRepairClient(self.ctx,self.provider(),feedback_backend=self.backend(['environment_error']),time_budget=self.budget()).run()
        self.assertEqual(result['model_status'],'environment_error',result);self.assertEqual(len(self.builds),1)

    def test_no_candidate_does_not_charge_three_unchanged_rounds(self):
        outer=self
        class Model:
            def request(self,*args,**kwargs):outer.requests.append(1);return reply('finish',{'summary':'unresolved'})
        result=AutoRepairClient(self.ctx,Model(),feedback_backend=self.backend([]),time_budget=self.budget()).run()
        self.assertEqual(result['stop_reason'],'no_new_candidate',result)
        self.assertEqual(len(self.requests),1);self.assertEqual(self.builds,[])

    def test_candidate_rejection_is_correctable_feedback_not_environment_success(self):
        result=AutoRepairClient(self.ctx,self.provider(),feedback_backend=self.backend(['candidate_rejected','success']),time_budget=self.budget()).run()
        self.assertEqual(result['build_status'],'success',result);self.assertEqual(len(self.builds),2)
        self.assertEqual(self.requests[2]['evidence']['feedback']['status'],'candidate_rejected')

    def test_round_soft_limit_still_applies_to_model_and_tools(self):
        outer=self
        class Model:
            def request(self,*args,**kwargs):outer.now+=1201;return reply('finish',{'summary':'late'})
        result=AutoRepairClient(self.ctx,Model(),feedback_backend=self.backend([]),time_budget=self.budget()).run()
        self.assertEqual(result['model_status'],'time_budget_exhausted',result)
        self.assertEqual(self.builds,[])

    def test_three_failed_candidates_end_original_loop_at_three(self):
        result=AutoRepairClient(self.ctx,self.provider(),feedback_backend=self.backend(['build_failed']*3),time_budget=self.budget()).run()
        self.assertEqual(len(self.builds),3);self.assertEqual(result['stop_reason'],'repair_round_limit')

    def test_verification_ends_attempt_before_following_batch_edits(self):
        outer=self
        class Model:
            def request(self,items,tools,stage,force=None):
                outer.now+=300
                text=(outer.ctx.repo/'code').read_text();new=str(int(text)+1)+'\n'
                calls=[]
                for name,args in [('modify_file_tool',{'file_path':'code','new_content':new,'expected_hash':hashlib.sha256(text.encode()).hexdigest()}),
                                  ('check_build_result',{}),
                                  ('modify_file_tool',{'file_path':'code','new_content':'999\n','expected_hash':hashlib.sha256(new.encode()).hexdigest()})]:
                    calls+=reply(name,args,str(len(calls)))['output']
                return {'status':'completed','output':calls}
        result=AutoRepairClient(self.ctx,Model(),feedback_backend=self.backend(['build_failed','success']),time_budget=self.budget()).run()
        self.assertEqual(result['build_status'],'success',result)
        self.assertEqual((self.ctx.repo/'code').read_text(),'2\n')

    def test_reverted_previously_failed_candidate_is_not_built_again(self):
        outer=self;original=self.provider()
        class Model:
            def request(self,items,tools,stage,force=None):
                if json.loads(items[1]['content'])['build_attempt']==2 and not any(i.get('type')=='function_call_output' for i in items):
                    text=(outer.ctx.repo/'code').read_text()
                    return reply('modify_file_tool',{'file_path':'code','new_content':'0\n','expected_hash':hashlib.sha256(text.encode()).hexdigest()},'revert')
                return original.request(items,tools,stage,force)
        result=AutoRepairClient(self.ctx,Model(),feedback_backend=self.backend(['build_failed']),time_budget=self.budget()).run()
        self.assertEqual(result['stop_reason'],'repeated_candidate',result);self.assertEqual(len(self.builds),1)


if __name__=='__main__':unittest.main()
