import hashlib,json,os,pathlib,tempfile,unittest
from src.case_adapter import CaseContext
from src.controller import AutoRepairClient
from src.runtime import RoundTimeBudget


def reply(name,args,identifier):
    return {'status':'completed','output':[{'type':'function_call','call_id':str(identifier),
            'name':name,'arguments':json.dumps(args)}]}


class IntegratedFeedbackGuidance(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=pathlib.Path(self.temp.name)
        for folder in ('input','output','work/repo/debian'):(self.root/folder).mkdir(parents=True)
        (self.root/'input/case.json').write_text(json.dumps({'case_id':'toy-case',
            'platform':{'source_arch':'aarch64','target_arch':'x86_64'}}))
        (self.root/'input/initial-build.log').write_text('original symbol failure\n')
        (self.root/'work/repo/code').write_text('0\n')
        for number in range(30):(self.root/'work/repo'/('reference-'+str(number))).write_text('reference '+str(number))
        self.ctx=CaseContext.load(self.root,mode='development');self.requests=[];self.builds=[];self.now=0.

    def budget(self):return RoundTimeBudget(1200,clock=lambda:self.now)

    def backend(self,statuses):
        outer=self
        class Backend:
            round_managed=True
            def __call__(inner,candidate):
                outer.builds.append(candidate);outer.now+=5000
                n=len(outer.builds);log=outer.ctx.output/('build-'+str(n)+'.log');log.write_text('fresh validation '+str(n))
                return {'candidate_hash':candidate,'status':statuses[n-1],'log_path':str(log),
                    'artifacts':[{'name':'fixture.deb'}] if statuses[n-1]=='success' else []}
        return Backend()

    def test_second_round_no_new_edit_is_not_misreported_as_a_new_candidate(self):
        outer=self;counts={}
        class Model:
            def request(inner,items,tools,stage,force=None):
                n=json.loads(items[1]['content'])['build_attempt'];counts[n]=counts.get(n,0)+1
                outer.requests.append(n)
                if n==1:
                    outputs=[json.loads(i['output']) for i in items if i.get('type')=='function_call_output']
                    if not outputs:return reply('get_file_content_tool',{'file_path':'code'},len(outer.requests))
                    if 'content' in outputs[-1]:return reply('edit_file_tool',{'file_path':'code','version_id':outputs[-1]['version_id'],
                        'replacements':[{'old_text':'0','new_text':'1'}]},len(outer.requests))
                    return reply('finish',{'summary':'first candidate'},len(outer.requests))
                if force:return reply('finish',{'summary':'no defensible new change in second round'},len(outer.requests))
                return reply('get_file_content_tool',{'file_path':'reference-'+str(counts[n]-1)},len(outer.requests))
        result=AutoRepairClient(self.ctx,Model(),feedback_backend=self.backend(['build_failed']),time_budget=self.budget()).run()
        self.assertEqual(result['stop_reason'],'tool_round_limit_no_candidate',result)
        self.assertEqual(result['candidate_status'],'modified')  # First-round edit is still retained.
        self.assertEqual(len(self.builds),1);self.assertEqual(len(result['rounds']),2)
        self.assertEqual(set(self.requests),{1,2});self.assertEqual((self.ctx.repo/'code').read_text(),'1\n')

    @unittest.skipIf(os.name=='nt','POSIX symlink behavior is verified in WSL')
    def test_all_three_native_rounds_keep_guidance_internal_alias_edits_and_symbol_policy(self):
        symbol=self.ctx.repo/'debian/libtoy1.symbols.amd64';symbol.write_text('libtoy.so.1 libtoy1 #MINVER#\n template_0@Base 1\n')
        (self.ctx.repo/'symbols-alias').symlink_to('debian/libtoy1.symbols.amd64')
        rules=self.ctx.repo/'debian/rules';rules.write_text('#!/usr/bin/make -f\n%:\n\tdh $@\n')
        before_rules=rules.read_bytes();outer=self;counts={};starts=[]
        class Model:
            def request(inner,items,tools,stage,force=None):
                context=json.loads(items[1]['content']);n=context['build_attempt'];step=counts.get(n,0);counts[n]=step+1
                outer.requests.append((n,step));outer.assertIsNone(force)
                outer.assertIn('Symbol metadata policy',items[0]['content'])
                outer.assertIn('unverified candidate',items[0]['content'])
                if step==0:starts.append(context)
                note='\n'.join(i.get('content','') for i in items if i.get('role')=='user')
                if step<3:return reply('search_files',{'path':'.','query':'missing-'+str(step)},len(outer.requests))
                outer.assertIn('[search_convergence]',note)
                if step<20:return reply('get_file_content_tool',{'file_path':'reference-'+str(step)},len(outer.requests))
                outer.assertIn('[analysis_checkpoint]',note)
                if step==20:return reply('get_file_content_tool',{'file_path':'symbols-alias'},len(outer.requests))
                if step==21:
                    read=json.loads(items[-1]['output'])
                    return reply('edit_file_tool',{'file_path':read['resolved_path'],'version_id':read['version_id'],
                        'replacements':[{'old_text':f'template_{n-1}@Base','new_text':f'template_{n}@Base'}]},len(outer.requests))
                return reply('finish',{'summary':'symbol metadata candidate with retained checks; ABI pending'},len(outer.requests))
        client=AutoRepairClient(self.ctx,Model(),feedback_backend=self.backend(['build_failed','candidate_rejected','success']),time_budget=self.budget())
        result=client.run()
        self.assertEqual(result['build_status'],'success');self.assertEqual(len(self.builds),3)
        self.assertEqual([s['build_attempt'] for s in starts],[1,2,3])
        self.assertIn('template_3@Base',symbol.read_text());self.assertEqual(rules.read_bytes(),before_rules)
        self.assertEqual(starts[2]['evidence']['feedback']['status'],'candidate_rejected')
        self.assertIn('fresh validation 2',pathlib.Path(starts[2]['evidence']['feedback']['log_path']).read_text())
        self.assertEqual(sum(e.get('reason')=='analysis_checkpoint' for e in client.events),3)
        self.assertEqual(sum(e.get('reason')=='empty_search_streak' for e in client.events),3)
        self.assertTrue(all(r['agent_elapsed_seconds']<1200 for r in result['rounds']))
        self.assertEqual(sum(r['build_elapsed_seconds'] for r in result['rounds']),15000)
        self.assertEqual((self.root/'input/initial-build.log').read_text(),'original symbol failure\n')


if __name__=='__main__':unittest.main()
