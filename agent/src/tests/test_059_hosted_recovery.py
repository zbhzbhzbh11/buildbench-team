import json
from copy import deepcopy
import unittest
from src.budget import CaseBudget
from src.case_loader import Workspace
from src.direct_controller import run, specs
from src.hosted_provider import HostedProvider
from src.hosted_delivery import delivery_specs
from src.platform_usage import PlatformLedger
from src.tests import test_direct_controller as fixture


class HostedRecoveryTests(unittest.TestCase):
    setUp = fixture.DirectTests.setUp
    edit = fixture.DirectTests.edit

    def execute(self, steps):
        token = self.root/'token'
        token.write_text('synthetic-platform-secret')
        env = {'BB_MODEL_BASE_URL':'http://127.0.0.1:12345/v1',
               'BB_MODEL_NAME':'fixture','BB_MODEL_TOKEN_FILE':str(token)}
        bodies = []
        remaining = iter(steps)

        class Scripted(HostedProvider):
            def complete_prepared(provider, body):
                bodies.append(json.loads(body))
                step = next(remaining)
                calls = step if isinstance(step,list) else [step]
                message = {'role':'assistant','content':None,'reasoning_content':'synthetic reasoning',
                    'tool_calls':[{'id':f'call-{len(bodies)}-{i}','type':'function','function':{
                        'name':call['action'],'arguments':json.dumps({k:v for k,v in call.items() if k!='action'})}}
                        for i,call in enumerate(calls)]}
                return provider.parse({'choices':[{'finish_reason':'tool_calls','message':message}],
                    'usage':{'prompt_tokens':50,'completion_tokens':10}})

        provider = Scripted(env, tool_specs=delivery_specs(specs()))
        ledger = PlatformLedger(self.root/'output/platform.json')
        report = run(Workspace.load(self.root, development=False), provider, ledger,
            CaseBudget(seconds=1200, token_limit=240000, max_calls=12), self.root/'output/runtime',
            direct_delivery=True, rag_enabled=False)
        return report, bodies, ledger.summary()

    def test_confirmed_oversized_batch_refuses_every_call_then_repairs_with_paired_history(self):
        reads = [{'action':'read_file','path':'input/value.c'} for _ in range(9)]
        report, bodies, usage = self.execute([reads, {'action':'read_file','path':'input/value.c'},
                                             self.edit(), {'action':'finish'}])
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(self.file.read_bytes(), b'int value = 2;\n')
        self.assertEqual(usage['attempts'], 4)
        self.assertEqual(usage['unknown_attempts'], 0)
        self.assertTrue(all(not v['ok'] for v in report['tool_results'][:9]))
        messages = bodies[1]['messages']
        self.assertEqual(len([v for v in messages if v['role']=='tool']), 9)
        assistant = next(v for v in messages if v['role']=='assistant')
        self.assertEqual(assistant['reasoning_content'], 'synthetic reasoning')
        self.assertCountEqual([v['id'] for v in assistant['tool_calls']],
                              [v['tool_call_id'] for v in messages if v['role']=='tool'])
        notice=json.loads(bodies[0]['messages'][-1]['content'])['budget']
        self.assertIsNone(notice['money']['remaining_cny'])
        self.assertIsNone(notice['money']['reserved_cny'])
        self.assertEqual(notice['money']['accounting'],'platform_managed')
        self.assertEqual(report['target_validation'], 'not_run')

    def test_oversized_batch_containing_mutation_executes_no_partial_changes(self):
        report, _, usage = self.execute([[self.edit() for _ in range(9)], {'action':'finish'}])
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(self.file.read_bytes(), b'int value = 1;\n')
        self.assertEqual(report['candidate']['modified_paths'], [])
        self.assertEqual(usage['attempts'], 2)

    def test_rejected_oversized_ids_cannot_be_reused_as_a_new_response(self):
        token=self.root/'token'; token.write_text('synthetic-platform-secret')
        provider=HostedProvider({'BB_MODEL_BASE_URL':'http://127.0.0.1:12345/v1',
            'BB_MODEL_NAME':'fixture','BB_MODEL_TOKEN_FILE':str(token)},tool_specs=delivery_specs(specs()))
        calls=[{'id':f'id-{i}','type':'function','function':{'name':'finish','arguments':'{}'}} for i in range(9)]
        envelope={'choices':[{'finish_reason':'tool_calls','message':{'role':'assistant','content':None,
            'tool_calls':calls}}],'usage':{'prompt_tokens':50,'completion_tokens':10}}
        self.assertEqual(provider.parse(envelope).error, 'too_many_tool_calls')
        envelope['choices'][0]['message']['tool_calls']=calls[:1]
        self.assertEqual(provider.parse(envelope).error, 'hosted_duplicate_call_id')

    def test_oversized_response_without_confirmed_usage_is_not_recoverable(self):
        from src.providers import ModelResponse
        batch=ModelResponse(error='too_many_tool_calls',pairable=True,status='tool_calls',usage=None)
        self.assertFalse(HostedProvider.recoverable_response(batch))

    def test_nonpairable_or_incomplete_response_is_not_recoverable(self):
        from src.providers import ModelResponse
        for fields in ({'pairable':False,'status':'tool_calls'}, {'pairable':True,'status':'length'}):
            batch=ModelResponse(error='too_many_tool_calls',usage={'prompt_tokens':50,'completion_tokens':10},**fields)
            self.assertFalse(HostedProvider.recoverable_response(batch))

    def test_oversized_batch_never_masks_invalid_envelope_refusal_or_call_identity(self):
        token=self.root/'token';token.write_text('synthetic-platform-secret')
        env={'BB_MODEL_BASE_URL':'http://127.0.0.1:12345/v1','BB_MODEL_NAME':'fixture','BB_MODEL_TOKEN_FILE':str(token)}
        calls=[{'id':f'rejected-{i}','type':'function','function':{'name':'finish','arguments':'{}'}} for i in range(9)]
        base={'choices':[{'finish_reason':'tool_calls','message':{'role':'assistant','content':None,
            'tool_calls':calls}}],'usage':{'prompt_tokens':50,'completion_tokens':10}}
        for fault in ('role','content','refusal','duplicate','incomplete','usage'):
            with self.subTest(fault=fault):
                envelope=deepcopy(base);message=envelope['choices'][0]['message']
                if fault=='role':message['role']='user'
                elif fault=='content':message['content']={'not':'valid assistant text'}
                elif fault=='refusal':message['refusal']='Model refuses this request'
                elif fault=='duplicate':message['tool_calls'][-1]['id']='rejected-0'
                elif fault=='incomplete':envelope['choices'][0]['finish_reason']='length'
                else:envelope['usage']={}
                provider=HostedProvider(env,tool_specs=delivery_specs(specs()))
                response=provider.parse(envelope)
                self.assertTrue(response.error)
                self.assertFalse(provider.recoverable_response(response))
