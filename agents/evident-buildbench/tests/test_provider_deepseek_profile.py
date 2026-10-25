import json
from pathlib import Path
import tempfile
import unittest
from src.budget import Ledger
from src.provider import provider_from_environment


class DeepSeekProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)

    def test_frozen_key_file_and_usage_only_have_no_legacy_cost_gate(self):
        key=self.root/'key';key.write_text('synthetic-key\n')
        ledger=Ledger(self.root/'ledger.json',limit=0.000001)
        p=provider_from_environment(ledger,self.root/'wire',{
            'EVIDENT_PROVIDER':'deepseek','DEEPSEEK_API_KEY_FILE':str(key),
            'DEEPSEEK_MODEL':'deepseek-flash','DEEPSEEK_BILLING_MODE':'usage_only'})
        self.assertEqual(p.key,'synthetic-key')
        self.assertEqual(p.model,'deepseek-flash')
        self.assertFalse(p.store)
        self.assertEqual(p.retries,0)
        seen=[]
        p.transport=lambda raw: seen.append(json.loads(raw)) or {'status':'completed','output':[],
            'usage':{'input_tokens':100,'output_tokens':10}}
        p.request([],[],'offline')
        self.assertEqual(ledger.summary()['unpriced_http_calls'],1)
        self.assertIsNone(ledger.load()['records'][0]['cost_cny'])
        self.assertFalse(seen[0]['store'])
        self.assertNotIn('synthetic-key',json.dumps(seen))

    def test_deepseek_profile_cannot_silently_change_endpoint_or_model(self):
        for changed in ({'DEEPSEEK_MODEL':'deepseek-v4-pro'},
                        {'DEEPSEEK_RESPONSES_URL':'https://elsewhere/responses'},
                        {'DEEPSEEK_BILLING_MODE':'unknown'}):
            with self.subTest(changed=changed),self.assertRaises(ValueError):
                provider_from_environment(Ledger(self.root/'ledger.json'),self.root/'wire',
                    {'EVIDENT_PROVIDER':'deepseek','DEEPSEEK_API_KEY':'offline',**changed})


if __name__=='__main__':unittest.main()
