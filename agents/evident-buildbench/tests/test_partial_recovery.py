"""Offline protocol doubles; these do not establish real repair success."""
import copy
import hashlib
import json
import unittest
from unittest.mock import patch

import test_controller as fixture
from test_controller import call, response, Sequence
from test_hosted_chat import chat_response
from src.controller import AutoRepairClient
from src.provider import Provider
from src.budget import Ledger
from src.hosted_chat import HostedChatProvider


def truncated(*outputs):
    return {'status':'incomplete','incomplete_details':{'reason':'max_output_tokens'},
            'output':list(outputs),'usage':{'input_tokens':20,'output_tokens':16000}}


class PartialRecovery(unittest.TestCase):
    setUp = fixture.Controller.setUp

    def partial(self, old='old', new='new'):
        return call('replace_text_tool', {'file_path':'README','old_text':old,'new_text':new,
                    'expected_hash':hashlib.sha256((old+'\n').encode()).hexdigest()})

    def client(self, transport, max_rounds=6):
        ledger=Ledger(self.root/'ledger',30)
        provider=Provider('offline-placeholder',ledger,self.root/'wire',transport=transport,retries=0)
        return AutoRepairClient(self.ctx,provider,max_rounds=max_rounds,delivery_policy='after_delivery',
            feedback_backend=lambda _:self.fail('build during Agent forbidden')), ledger

    def test_truncation_switches_to_partial_edit_with_metered_next_turn(self):
        seen=[]
        def transport(raw):
            payload=json.loads(raw);seen.append(payload)
            if len(seen)==1:return truncated(call('modify_file_tool',{'file_path':'README',
                'new_content':'BAD','expected_hash':hashlib.sha256(b'old\n').hexdigest()}))
            if len(seen)==2:
                self.assertEqual((self.ctx.repo/'README').read_bytes(),b'old\n')
                self.assertNotIn('BAD',json.dumps(payload['input']))
                names={tool['name'] for tool in payload['tools']}
                self.assertIn('replace_text_tool',names);self.assertNotIn('modify_file_tool',names)
                return response(self.partial())
            return response(call('finish',{'summary':'mechanical edit, unverified'}))
        client,ledger=self.client(transport)
        client.state.findings['old']={'candidate_hash':client.initial_hash,'result':'cached'}
        result=client.run()
        self.assertEqual(result['stop_reason'],'model_finish')
        self.assertEqual((self.ctx.repo/'README').read_bytes(),b'new\n')
        self.assertEqual(result['build_attempts'],0)
        self.assertEqual(len(seen),3);self.assertEqual(ledger.summary()['http_calls'],3)
        self.assertEqual([p['max_output_tokens'] for p in seen],[16000]*3)
        self.assertEqual(ledger.summary()['reserved_cny'],0)
        self.assertAlmostEqual(ledger.summary()['spent_cny'],.12828)
        self.assertEqual(len(client.state.history),1)
        self.assertEqual(client.state.findings,{})
        self.assertEqual(client.state.history[0]['edit']['path'],'README')

    def test_recovery_consumes_round_cap_including_finish(self):
        seen=[]
        def transport(raw):
            payload=json.loads(raw);seen.append(payload)
            if len(seen)==1:return truncated()
            self.assertEqual([t['name'] for t in payload['tools']],['finish'])
            return response(call('finish',{'summary':'no remaining edit turn'}))
        client,_=self.client(transport,max_rounds=2)
        self.assertEqual(client.run()['stop_reason'],'model_finish')
        self.assertEqual(len(seen),2)
        self.assertEqual((self.ctx.repo/'README').read_bytes(),b'old\n')

    def test_recovery_cannot_execute_unadvertised_full_file_tool(self):
        values=iter([truncated(),response(call('modify_file_tool',{'file_path':'README',
            'new_content':'BAD','expected_hash':hashlib.sha256(b'old\n').hexdigest()})),
            response(call('finish',{'summary':'cannot fit'}))])
        client,_=self.client(lambda _:next(values))
        self.assertEqual(client.run()['stop_reason'],'model_finish')
        self.assertEqual((self.ctx.repo/'README').read_bytes(),b'old\n')
        self.assertFalse(next(e['result'] for e in client.events if e.get('tool')=='modify_file_tool')['success'])

    def test_last_turn_truncation_has_no_extra_request(self):
        seen=[]
        def transport(raw):seen.append(raw);return truncated(self.partial())
        client,_=self.client(transport,max_rounds=1)
        self.assertEqual(client.run()['stop_reason'],'response_output_limit')
        self.assertEqual(len(seen),1)
        self.assertEqual((self.ctx.repo/'README').read_bytes(),b'old\n')

    def test_partial_noop_does_not_reset_stagnation(self):
        outputs=[response(self.partial(new='old')) for _ in range(2)]
        outputs.append(response(call('finish',{'summary':'no progress'})))
        provider=Sequence(outputs)
        client=AutoRepairClient(self.ctx,provider,max_rounds=10,stagnation=2,delivery_policy='after_delivery')
        self.assertEqual(client.run()['stop_reason'],'model_finish')
        self.assertEqual(len(client.state.history),0)
        self.assertEqual(len(provider.requests),3)

    def test_hosted_truncation_can_recover_without_partial_assistant_history(self):
        token=self.root/'token';token.write_text('offline-placeholder')
        provider=HostedChatProvider({'BB_MODEL_BASE_URL':'http://127.0.0.1:9/v1',
            'BB_MODEL_NAME':'fixture','BB_MODEL_TOKEN_FILE':str(token)},self.root/'wire')
        first=chat_response(finish='length');first['choices'][0]['message']['tool_calls'][0]['function']['arguments']='{"BROKEN'
        second=chat_response(name='replace_text_tool',arguments=self.partial()['arguments'])
        third=chat_response();third['choices'][0]['message']['tool_calls'][0]['id']='finish-2'
        values=iter([first,second,third]);seen=[]
        def transport(raw):seen.append(json.loads(raw));return copy.deepcopy(next(values))
        with patch.object(provider,'http',side_effect=transport):
            client=AutoRepairClient(self.ctx,provider,delivery_policy='after_delivery')
            result=client.run()
        self.assertEqual(result['stop_reason'],'model_finish')
        self.assertEqual((self.ctx.repo/'README').read_bytes(),b'new\n')
        self.assertEqual(len(seen),3)
        self.assertNotIn('BROKEN',json.dumps(seen[1]['messages']))
        self.assertIsNone(provider.summary()['last_error'])

    def test_successful_partial_edit_does_not_grant_second_recovery(self):
        values=iter([truncated(),response(self.partial()),truncated(self.partial('new','BAD'))])
        seen=[]
        def transport(raw):seen.append(raw);return next(values)
        client,_=self.client(transport)
        result=client.run()
        self.assertEqual(result['stop_reason'],'response_output_limit')
        self.assertEqual((self.ctx.repo/'README').read_bytes(),b'new\n')
        self.assertEqual(len(seen),3)

    def test_hosted_recovery_keeps_original_deadline(self):
        from src.deadline import Deadline
        token=self.root/'token';token.write_text('offline-placeholder')
        now=[0]
        provider=HostedChatProvider({'BB_MODEL_BASE_URL':'http://127.0.0.1:9/v1',
            'BB_MODEL_NAME':'fixture','BB_MODEL_TOKEN_FILE':str(token)},self.root/'wire',
            deadline=Deadline(1,clock=lambda:now[0]))
        seen=[]
        def transport(raw):
            seen.append(raw);now[0]=2
            return chat_response(finish='length')
        with patch.object(provider,'http',side_effect=transport):
            result=AutoRepairClient(self.ctx,provider,delivery_policy='after_delivery').run()
        self.assertEqual(result['stop_reason'],'DeadlineExpired')
        self.assertEqual((self.ctx.repo/'README').read_bytes(),b'old\n')
        self.assertEqual(len(seen),1)


if __name__=='__main__':unittest.main()
