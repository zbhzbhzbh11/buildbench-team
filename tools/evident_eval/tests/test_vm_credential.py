"""Configured credential reading only; fixture secrets never reach repr/metadata."""
import importlib
import importlib.util
import unittest


class CredentialTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.vm_credential'))
        return importlib.import_module('tools.evident_eval.vm_credential')

    def test_only_configured_profile_and_key_form_memory_only_credential(self):
        m=self.module()
        c=m.parse_configured(b'export BB_DEV_MODEL_NAME=deepseek-flash\nexport BB_DEV_MODEL_BASE_URL=https://api.deepseek.com\n',b'sk-synthetic-secret\n',{'path':'fixture'})
        self.assertEqual(c.profile['model'],'deepseek-flash')
        self.assertEqual(c.secret,b'sk-synthetic-secret')
        self.assertNotIn('sk-synthetic-secret',repr(c))
        self.assertNotIn('sk-synthetic-secret',str(c.metadata))

    def test_unconfigured_endpoint_wrong_model_and_missing_secret_fail_closed(self):
        m=self.module()
        for model,url,key in [('other','https://api.deepseek.com',b'fixture'),('deepseek-flash','http://untrusted.invalid',b'fixture'),('deepseek-flash','https://api.deepseek.com',b'')]:
            env=('BB_DEV_MODEL_NAME='+model+'\nBB_DEV_MODEL_BASE_URL='+url+'\n').encode()
            with self.subTest(model=model,url=url),self.assertRaises(ValueError):m.parse_configured(env,key,{})


if __name__=='__main__':unittest.main()
