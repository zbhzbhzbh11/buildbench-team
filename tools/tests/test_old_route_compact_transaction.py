"""Compound admission uses real temporary Native state, never production."""
import json,os,unittest
from unittest.mock import patch
from tools.tests.test_old_route_authority import Fixture


@unittest.skipUnless(os.name=='posix','Linux Native leases required')
class CompactTransactionTests(unittest.TestCase):
    def test_one_full_financial_validation_and_durable_sending(self):
        f=Fixture(self);f.register();request,claim=f.claim(0)
        self.assertTrue(callable(getattr(f.a,'prepare_send',None)),'compound admission is missing')
        intent=f.p.intent(request)
        with f.lease(f.workers[0]),patch.object(f.a,'_facts',wraps=f.a._facts) as facts:
            self.assertEqual(f.a.request_history(f.group,claim,request),{})
            row=f.a.prepare_send(f.group,claim,request,intent,f.account(),600)
            self.assertEqual(facts.call_count,1)
        self.assertEqual(row['status'],'sending')
        state=json.loads(f.budget.state_path.read_bytes())
        self.assertEqual(state['runner_intents'][intent['id']]['status'],'sending')
        for old in f.body['old_unknowns']:
            self.assertEqual(state['runner_intents'][old['intent_id']],f.before['runner_intents'][old['intent_id']])
