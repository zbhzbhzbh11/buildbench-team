import json
import os
import pathlib
import tempfile
import unittest
from unittest.mock import patch
from src.budget import Ledger
from src.provider import provider_from_environment


class NovaCodeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        # Synthetic offline test prices, not vendor pricing.
        self.env = {'EVIDENT_PROVIDER': 'novacode', 'NOVACODE_API_KEY': 'test-key',
                    'NOVACODE_INPUT_CNY_PER_M': '10',
                    'NOVACODE_CACHED_INPUT_CNY_PER_M': '2',
                    'NOVACODE_OUTPUT_CNY_PER_M': '30'}

    def provider(self, **changes):
        return provider_from_environment(Ledger(self.root/'ledger.json'), self.root/'trace', {**self.env, **changes})

    def test_explicit_profile_does_not_change_legacy_default(self):
        p = self.provider()
        self.assertEqual(p.model, 'gpt-5.6-luna')
        self.assertEqual(p.endpoint, 'https://ai.novacode.top/v1/responses')
        self.assertEqual(str(p.output_cny_per_m), '30')
        old = provider_from_environment(Ledger(self.root/'old.json'), self.root/'old', {'DEEPSEEK_API_KEY':'old-key'})
        self.assertEqual(old.model, 'deepseek-flash')

    def test_profile_rejects_endpoint_or_model_substitution(self):
        for change in ({'NOVACODE_RESPONSES_URL':'http://invalid/responses'}, {'NOVACODE_MODEL':'gpt-6-luna'}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'novacode_profile_mismatch'):
                self.provider(**change)

    def test_explicit_metered_mode_requires_own_prices(self):
        for field in ('NOVACODE_INPUT_CNY_PER_M','NOVACODE_CACHED_INPUT_CNY_PER_M','NOVACODE_OUTPUT_CNY_PER_M'):
            env = dict(self.env, NOVACODE_BILLING_MODE='metered'); env.pop(field)
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'novacode_pricing_required'):
                provider_from_environment(Ledger(self.root/'ledger.json'), self.root/'trace', env)

    def test_key_file_and_missing_key_never_fall_back(self):
        key = self.root/'key'; key.write_text('private-key\n')
        p = self.provider(NOVACODE_API_KEY='', NOVACODE_API_KEY_FILE=str(key))
        self.assertEqual(p.key, 'private-key')
        with self.assertRaisesRegex(ValueError, 'credential_unavailable'):
            self.provider(NOVACODE_API_KEY='', DEEPSEEK_API_KEY='do-not-use')

    def test_explicit_proxy_is_scoped_and_storage_disabled(self):
        p = self.provider(NOVACODE_HTTPS_PROXY='http://127.0.0.1:18797', NOVACODE_BILLING_MODE='metered')
        seen=[]
        p.transport=lambda raw: seen.append(json.loads(raw)) or {
            'status':'completed','output':[], 'usage':{'input_tokens':100,'output_tokens':10}}
        p.request([{'role':'user','content':'synthetic'}], [], 'offline')
        self.assertFalse(seen[0]['store'])
        self.assertEqual(p.https_proxy, 'http://127.0.0.1:18797')
        self.assertAlmostEqual(p.ledger.summary()['spent_cny'], .0013)
        self.assertEqual(p.retries, 2)

    def test_usage_only_records_unknown_cost_without_money_limit(self):
        env={'EVIDENT_PROVIDER':'novacode','NOVACODE_API_KEY':'key'}
        ledger=Ledger(self.root/'usage.json', .000001)
        p=provider_from_environment(ledger,self.root/'trace',env)
        p.transport=lambda raw: {'status':'completed','output':[], 'usage':{'input_tokens':100,'output_tokens':10}}
        for _ in range(3): p.request([{'role':'user','content':'synthetic'}], [], 'probe')
        summary=ledger.summary()
        self.assertEqual(summary['http_calls'],3)
        self.assertEqual(summary['unpriced_http_calls'],3)
        self.assertFalse(summary['cost_complete'])
        self.assertEqual(summary['reserved_cny'],0)
        for row in ledger.load()['records']:
            self.assertEqual(row['status'],'unpriced')
            self.assertIsNone(row['cost_cny'])
            self.assertEqual(row['usage']['input_tokens'],100)

    def test_usage_only_timeout_retains_unknown_usage(self):
        p=self.provider(NOVACODE_TIMEOUT_RETRIES='0')
        def fail(raw): raise TimeoutError()
        p.transport=fail
        with self.assertRaises(TimeoutError):p.request([], [], 'timeout')
        self.assertIsNone(p.ledger.load()['records'][0]['usage'])
        self.assertFalse(p.ledger.summary()['cost_complete'])

    def test_malformed_proxy_rejected(self):
        with self.assertRaisesRegex(ValueError, 'invalid_provider_proxy'):
            self.provider(NOVACODE_HTTPS_PROXY='file:///private')

    def test_formal_worker_selects_novacode_and_records_unknown_cost(self):
        from src.main import run_worker
        for name in ('input','work/repo','output'):(self.root/name).mkdir(parents=True,exist_ok=True)
        (self.root/'input/case.json').write_text(json.dumps({'case_id':'synthetic-luna-probe',
            'platform':{'source_arch':'x86_64','target_arch':'aarch64'}}))
        (self.root/'input/initial-build.log').write_text('Synthetic fixture only; no package build.')
        (self.root/'work/repo/README').write_text('Synthetic file.\n')
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):return False
            def read(self):return json.dumps({'status':'completed','output':[{'type':'function_call',
                'call_id':'synthetic-finish','name':'finish','arguments':'{"summary":"fixture only"}'}],
                'usage':{'input_tokens':100,'output_tokens':10}}).encode()
        env={'BB_WORKSPACE':str(self.root),'EVIDENT_LEDGER':str(self.root/'formal-ledger.json'),
             'EVIDENT_PROVIDER':'novacode','NOVACODE_API_KEY':'offline-key','NOVACODE_BILLING_MODE':'usage_only',
             'NOVACODE_HTTPS_PROXY':''}
        with patch.dict(os.environ,env),patch('urllib.request.urlopen',return_value=Response()) as transport:
            self.assertEqual(run_worker(),0)
        body=json.loads(transport.call_args.args[0].data)
        self.assertEqual(body['model'],'gpt-5.6-luna')
        result=json.loads((self.root/'output/case-result.json').read_text(encoding='utf-8'))
        self.assertFalse(result['budget']['cost_complete'])
        self.assertEqual(result['budget']['unpriced_http_calls'],1)
        self.assertEqual(result['build_status'],'unverified')

    def test_proxy_http_uses_scoped_opener(self):
        p=self.provider(NOVACODE_HTTPS_PROXY='http://127.0.0.1:18797')
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):return False
            def read(self):return b'{"status":"completed","output":[]}'
        with patch('urllib.request.build_opener') as build,patch('urllib.request.urlopen') as direct:
            build.return_value.open.return_value=Response()
            p.http(b'{}')
        self.assertEqual(build.call_args.args[0].proxies,{'https':'http://127.0.0.1:18797'})
        direct.assert_not_called()


if __name__ == '__main__':
    unittest.main()
