import json
import pathlib
import tempfile
import time
import unittest
from unittest.mock import patch
from src.budget import Ledger
from src.provider import Provider, provider_from_environment
from src.runtime import TimeBudget, TimeBudgetExceeded


def completed():
    return {'status':'completed','output':[{'type':'function_call','call_id':'final',
        'name':'finish','arguments':'{"summary":"ok"}'}],
        'usage':{'input_tokens':10,'output_tokens':1}}


class TimeoutRetryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=pathlib.Path(self.temp.name)

    def provider(self,transport,**kwargs):
        return Provider('key',Ledger(self.root/'ledger'),self.root/'wire',transport=transport,
                        retries=2,usage_only=True,**kwargs)

    def test_timeout_then_success_retries_identical_input_and_keeps_unknown_usage(self):
        calls=[]
        def transport(raw):
            calls.append(raw)
            if len(calls)==1:raise TimeoutError('transient')
            return completed()
        p=self.provider(transport)
        with patch('src.provider.time.sleep') as wait:
            result=p.request([{'role':'user','content':'x'}],[],'retry')
        self.assertEqual(result['output'][0]['call_id'],'final')
        self.assertEqual(len(calls),2);self.assertEqual(calls[0],calls[1])
        self.assertEqual(wait.call_args.args[0],2)
        records=p.ledger.load()['records']
        self.assertIsNone(records[0]['usage']);self.assertEqual(records[1]['usage']['input_tokens'],10)
        error=json.loads(next((self.root/'wire').glob('*-error.json')).read_text())
        self.assertTrue(error['retry_scheduled']);self.assertEqual(error['attempt'],1)

    def test_three_timeouts_stop_after_two_retries(self):
        calls=[]
        def transport(raw):calls.append(raw);raise TimeoutError('temporary')
        p=self.provider(transport)
        with patch('src.provider.time.sleep') as wait,self.assertRaises(TimeoutError):p.request([],[],'retry')
        self.assertEqual(len(calls),3)
        self.assertEqual([x.args[0] for x in wait.call_args_list],[2,4])
        self.assertEqual(p.ledger.summary()['http_calls'],3)

    def test_no_retry_when_total_budget_expired(self):
        clock=[0];budget=TimeBudget(started=0,clock=lambda:clock[0])
        calls=[]
        def transport(raw):calls.append(raw);clock[0]=1140;raise TimeoutError()
        p=self.provider(transport,time_budget=budget)
        with self.assertRaises(TimeBudgetExceeded):p.request([],[],'budget')
        self.assertEqual(len(calls),1)

    def test_non_timeout_and_incomplete_response_are_not_retried(self):
        for error in (ValueError('bad request'),None):
            calls=[]
            def transport(raw):
                calls.append(raw)
                if error:raise error
                return {'status':'incomplete','output':[]}
            p=self.provider(transport)
            with self.assertRaises(ValueError):p.request([],[],'invalid')
            self.assertEqual(len(calls),1)

    def test_late_response_from_timed_out_attempt_is_not_returned(self):
        calls=[]
        def transport(raw):
            calls.append(raw)
            if len(calls)==1:
                time.sleep(.08)
                result=completed();result['output'][0]['call_id']='stale';return result
            return completed()
        p=self.provider(transport,timeout=.02)
        with patch.object(p,'_wait_before_retry'):
            result=p.request([],[],'late')
        self.assertEqual(result['output'][0]['call_id'],'final')
        self.assertIsNone(p.ledger.load()['records'][0]['usage'])

    def test_novacode_defaults_to_two_retries_and_can_restore_zero(self):
        env={'EVIDENT_PROVIDER':'novacode','NOVACODE_API_KEY':'key'}
        ledger=Ledger(self.root/'config-ledger')
        self.assertEqual(provider_from_environment(ledger,self.root/'trace',env).retries,2)
        self.assertEqual(provider_from_environment(ledger,self.root/'trace',dict(env,NOVACODE_TIMEOUT_RETRIES='0')).retries,0)
        with self.assertRaisesRegex(ValueError,'invalid_timeout_retries'):
            provider_from_environment(ledger,self.root/'trace',dict(env,NOVACODE_TIMEOUT_RETRIES='99'))


if __name__=='__main__':unittest.main()
