"""Production local provider and both native feedback loops; synthetic HTTP/builds."""
import json
from pathlib import Path
import tempfile
import unittest

from src.budget import Ledger
from src.case_adapter import CaseContext
from src.controller import AutoRepairClient
from src.provider import provider_from_environment
from src.runtime import RoundTimeBudget

class OverLimitContinuationTests(unittest.TestCase):
    def run_episode(self,protocol,invalid=None):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        root=Path(temporary.name)
        for folder in ('input','output','work/repo'):(root/folder).mkdir(parents=True)
        (root/'input/case.json').write_text(json.dumps({'case_id':'offline-over-limit',
            'platform':{'source_arch':'arm64','target_arch':'amd64'}}))
        (root/'input/initial-build.log').write_text('synthetic failure\n')
        (root/'work/repo/code').write_text('0\n')
        (root/'token').write_text('offline-secret')
        context=CaseContext.load(root,mode='development');requests=[];validations=[];clock=[0.]
        budget=RoundTimeBudget(1200,clock=lambda:clock[0])
        provider=provider_from_environment(Ledger(root/'output/ledger.json',30),root/'output/wire',{
            'BB_MODEL_PROVIDER':'novacode','BB_MODEL_BASE_URL':'https://ai.novacode.top/v1',
            'BB_MODEL_NAME':'gpt-5.6-luna','BB_MODEL_TOKEN_FILE':str(root/'token')})
        counts={}
        def transport(raw):
            clock[0]+=1
            body=json.loads(raw);info=json.loads(body['messages'][1]['content']);n=info['build_attempt']
            step=counts.get(n,0);counts[n]=step+1;requests.append((n,step))
            if step==0:name,args='get_file_content_tool',{'file_path':'code'}
            elif step==1:
                read=json.loads(body['messages'][-1]['content'])
                name,args='edit_file_tool',{'file_path':'code','version_id':read['version_id'],
                    'replacements':[{'old_text':str(n-1),'new_text':str(n)}]}
            else:name,args='finish',{'summary':'synthetic candidate, independent build pending'}
            response={'model':'gpt-5.6-luna','usage':{'prompt_tokens':100,'completion_tokens':16001},
                'choices':[{'finish_reason':'tool_calls','message':{'role':'assistant','content':None,
                'tool_calls':[{'type':'function','id':f'{n}-{step}',
                    'function':{'name':name,'arguments':json.dumps(args)}}]}}]}
            if invalid=='length':response['choices'][0]['finish_reason']='length'
            elif invalid=='refusal':response['choices'][0]['message']['refusal']='fixture refusal'
            elif invalid=='format':response['choices'][0]['message']['tool_calls'][0]['function']['arguments']={}
            return response
        provider.transport=transport
        class Backend:
            round_managed=True
            def feedback(inner,candidate,round_number):
                validations.append(round_number);clock[0]+=5000
                if protocol=='agent-feedback-v2':budget.account_build_wait(5000)
                log=root/'output'/f'feedback-{round_number}.log';log.write_text('synthetic feedback')
                status='success' if round_number==3 else 'build_failed'
                return {'candidate_hash':candidate,'status':status,'log_path':str(log),
                    'artifacts':[{'name':'offline-fixture.deb'}] if status=='success' else [],
                    'target_build_started':True,'patch_review':{'status':'pass'}}
            def __call__(inner,candidate):return inner.feedback(candidate,inner.round)
            def request(inner,candidate,round_number,operation='validate',arguments=None):
                return inner.feedback(candidate,round_number)
        backend=Backend();backend.protocol=protocol
        client=AutoRepairClient(context,provider,feedback_backend=backend,time_budget=budget)
        result=client.run()
        return root,result,requests,validations,provider

    def test_complete_over_limit_calls_continue_all_three_rounds_in_v1_and_v2(self):
        for protocol in ('agent-feedback-v1','agent-feedback-v2'):
            with self.subTest(protocol=protocol),self.assertLogs('src.local_chat',level='WARNING') as logs:
                root,result,requests,validations,provider=self.run_episode(protocol)
                self.assertEqual(result['build_status'],'success',result)
                self.assertEqual([r['round'] for r in result['rounds']],[1,2,3])
                self.assertEqual(result['build_attempts'],3)
                self.assertEqual(validations,[1,2,3])
                self.assertEqual(requests,[(n,step) for n in (1,2,3) for step in (0,1,2)])
                self.assertEqual((root/'work/repo/code').read_text(),'3\n')
                self.assertEqual(provider.ledger.summary()['http_calls'],9)
                self.assertEqual(provider.ledger.summary()['unpriced_http_calls'],9)
                self.assertTrue(all(r['usage']['output_tokens']==16001 for r in provider.ledger.load()['records']))
                self.assertEqual(len(logs.records),9)
                self.assertEqual(len(list(provider.trace.glob('*-warning.json'))),9)
                self.assertTrue(all(r['agent_elapsed_seconds']<1200 for r in result['rounds']))
                self.assertEqual(sum(r['build_elapsed_seconds'] for r in result['rounds']),15000)

    def test_invalid_over_limit_reply_stops_without_edit_or_next_round(self):
        for protocol in ('agent-feedback-v1','agent-feedback-v2'):
            for invalid,code in (('length','response_output_limit'),('refusal','official_response_refusal'),
                                 ('format','official_invalid_tool_calls')):
                with self.subTest(protocol=protocol,invalid=invalid),self.assertNoLogs('src.local_chat',level='WARNING'):
                    root,result,requests,validations,provider=self.run_episode(protocol,invalid)
                    self.assertEqual(result['model_status'],'model_error',result)
                    self.assertEqual(result['stop_reason'],code)
                    self.assertEqual(requests,[(1,0)])
                    self.assertEqual(validations,[])
                    self.assertEqual((root/'work/repo/code').read_text(),'0\n')
                    self.assertEqual(provider.ledger.summary()['http_calls'],1)
                    self.assertEqual(list(provider.trace.glob('*-warning.json')),[])
