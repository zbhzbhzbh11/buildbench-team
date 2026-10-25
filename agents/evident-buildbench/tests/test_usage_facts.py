import json,unittest,time
from test_official_provider import OfficialProviderTests,chat
from src.controller import specs

class UsageFacts(OfficialProviderTests):
    def exercise(self,usage):
        p=self.provider();reply=chat();reply['choices'][0]['finish_reason']='length';reply['usage']=usage
        p.transport=lambda raw:reply
        with self.assertRaises(Exception):p.request([{'role':'user','content':'fixture'}],specs(['finish']),'case')
        return json.loads(sorted((self.root/'wire').glob('*-error.json'))[-1].read_text()),self.ledger.load()['records'][-1]
    def test_B01_B08_truncated_known_usage(self):
        d,row=self.exercise({'prompt_tokens':123,'completion_tokens':16000})
        self.assertTrue(d.get('usage_known'));self.assertTrue(d.get('response_received'))
        self.assertEqual(d.get('usage_facts'),row.get('usage_facts'))
        self.assertEqual(d['usage_facts']['values'],{'input_tokens':123,'output_tokens':16000})
        self.assertEqual(len(self.ledger.load()['records']),1)
    def test_B06_B15_partial_zero(self):
        d,row=self.exercise({'prompt_tokens':0,'completion_tokens':False})
        self.assertEqual(d.get('usage_facts',{}).get('status'),'partial')
        self.assertEqual(d['usage_facts']['values'],{'input_tokens':0})
        self.assertFalse(d['usage_known']);self.assertEqual(row['usage_facts'],d['usage_facts'])
    def test_B02_B08_parse_failure_after_usage_keeps_one_record(self):
        p=self.provider();reply=chat();reply['choices']=[]
        reply['usage']={'prompt_tokens':7,'completion_tokens':9};p.transport=lambda raw:reply
        with self.assertRaises(Exception):p.request([{'role':'user','content':'fixture'}],specs(['finish']),'case')
        rows=self.ledger.load()['records'];self.assertEqual(len(rows),1)
        diag=json.loads(next((self.root/'wire').glob('*-error.json')).read_text())
        self.assertTrue(diag['usage_known']);self.assertTrue(diag['response_received'])
        self.assertEqual(diag['usage_facts'],rows[0]['usage_facts'])
        self.assertEqual(diag['usage_facts']['values'],{'input_tokens':7,'output_tokens':9})
    def test_B13_empty_is_missing(self):
        d,row=self.exercise({});self.assertFalse(d.get('usage_known'))
        self.assertEqual(d.get('usage_facts',{}).get('status'),'missing')
    def test_B05_B14_valid_zero_and_invalid_types(self):
        from src.usage import usage_facts
        self.assertEqual(usage_facts({'usage':{'input_tokens':0,'output_tokens':0}})['status'],'complete')
        for value in (-1,True,'12',[],{}):
            facts=usage_facts({'usage':{'input_tokens':value,'output_tokens':0}})
            self.assertEqual(facts['fields']['input_tokens'],'invalid');self.assertEqual(facts['values'],{'output_tokens':0})
    def test_B09_B17_diagnostics_do_not_account_twice(self):
        d,row=self.exercise({'prompt_tokens':3,'completion_tokens':5});p=self.provider()
        before=self.ledger.load()
        p._diagnostic(row['id'],ValueError('bad parse'),'same','case',0,time.monotonic(),False,chat())
        self.assertEqual(before,self.ledger.load())
        updated=json.loads((self.root/'wire'/(row['id']+'-error.json')).read_text())
        self.assertEqual(updated['usage_facts'],d['usage_facts'])
    def test_B16_B18_responses_non_protocol_is_received(self):
        from src.provider import Provider
        p=Provider('fixture',self.ledger,self.root/'wire',transport=lambda raw:None,usage_only=True)
        with self.assertRaises(ValueError):p.request([],[],'case')
        diag=json.loads(next((self.root/'wire').glob('*-error.json')).read_text())
        self.assertTrue(diag['response_received']);self.assertFalse(diag['usage_known'])
        self.assertEqual(len(self.ledger.load()['records']),1)

for name in list(OfficialProviderTests.__dict__):
    if name.startswith('test_'):setattr(UsageFacts,name,None)
del OfficialProviderTests
