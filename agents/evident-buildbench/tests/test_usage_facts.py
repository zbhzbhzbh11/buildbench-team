import json,unittest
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
    def test_B13_empty_is_missing(self):
        d,row=self.exercise({});self.assertFalse(d.get('usage_known'))
        self.assertEqual(d.get('usage_facts',{}).get('status'),'missing')

for name in list(OfficialProviderTests.__dict__):
    if name.startswith('test_'):setattr(UsageFacts,name,None)
del OfficialProviderTests
