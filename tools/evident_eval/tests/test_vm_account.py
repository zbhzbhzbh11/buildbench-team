"""Explicit synthetic account tests: no real account or credential lookup."""
import datetime
import hashlib
import importlib
import importlib.util
import json
import pathlib
import tempfile
import unittest
import urllib.error
import urllib.request


PROVIDER = {'name': 'synthetic', 'model': 'synthetic-model',
            'endpoint': 'https://synthetic.invalid/responses', 'protocol': 'responses'}


class AccountTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.vm_account'),
                             'authenticated read-only account observation is required')
        return importlib.import_module('tools.evident_eval.vm_account')

    def test_archives_exact_authenticated_read_only_responses_without_credential(self):
        m = self.module(); calls = []
        def transport(method, url, credential, data, timeout):
            calls.append((method, url, credential, data, timeout))
            value = ({'is_available': True, 'balance_infos': [
                {'currency': 'CNY', 'total_balance': '100'}]} if url.endswith('/balance')
                else {'data': [{'id': 'synthetic-model'}]})
            return 200, json.dumps(value).encode()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            observed = m.observe_account(PROVIDER, b'synthetic-secret-only', tmp,
                account_identity_sha256='1'*64, transport=transport)
            evidence = json.loads(pathlib.Path(observed.evidence_path).read_bytes())
            self.assertEqual(evidence['balance_cny'], '100')
            self.assertEqual(evidence['account_identity_kind'], 'configured_credential_profile')
            self.assertEqual(evidence['credential_identity_sha256'],
                m.credential_identity(b'synthetic-secret-only'))
            self.assertEqual(len(calls), 2)
            self.assertEqual([x[:2] for x in calls], [('GET', 'https://synthetic.invalid/user/balance'),
                                                       ('GET', 'https://synthetic.invalid/models')])
            for row in evidence['responses']:
                raw = pathlib.Path(row['path']).read_bytes()
                self.assertEqual(hashlib.sha256(raw).hexdigest(), row['sha256'])
            for path in pathlib.Path(tmp).iterdir():
                self.assertNotIn(b'synthetic-secret-only', path.read_bytes())

    def test_http_error_redirect_bad_model_and_secret_echo_fail_without_retry(self):
        m = self.module()
        for status, raw in ((302, b'{}'), (401, b'synthetic-secret-only'),
                            (200, b'{"data":[]}'),
                            (200, b'{"secret":"synthetic-secret-only"}')):
            calls = []
            def transport(*args):
                calls.append(args)
                return status, raw
            with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
                with self.assertRaises(ValueError) as caught:
                    m.observe_account(PROVIDER, b'synthetic-secret-only', tmp,
                        account_identity_sha256='1'*64, transport=transport)
                self.assertNotIn('synthetic-secret-only', str(caught.exception))
                self.assertEqual(len(calls), 1)

    def test_typed_live_observation_extends_stale_freeze_without_config_mutation(self):
        m = self.module()
        from tools.evident_eval import vm_authority as a
        from tools.evident_eval.tests import test_vm_authority as tests
        from unittest.mock import patch
        helper=tests.HostAuthorityTests();self.addCleanup(helper.doCleanups)
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root=pathlib.Path(tmp);cfg,ledger,_=helper.fixture(a,root)
            path=pathlib.Path(cfg['vm_authority']['account_evidence_path'])
            original=json.loads(path.read_bytes()); stale=dict(original)
            stale['observed_at']=(datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(seconds=301)).isoformat()
            cfg['vm_authority']['account_evidence_sha256']=tests.write(path,stale)
            freeze_path=pathlib.Path(cfg['vm_authority']['refreeze_path'])
            freeze=json.loads(freeze_path.read_bytes())
            freeze.update(account_evidence_sha256=cfg['vm_authority']['account_evidence_sha256'],
                          config_sha256=a.bound_config_sha256(cfg))
            cfg['vm_authority']['refreeze_sha256']=tests.write(freeze_path,freeze)
            fresh=root/'fresh.json';sha=tests.write(fresh,original)
            with patch.object(a,'CANONICAL_LEDGER',ledger):
                with self.assertRaisesRegex(ValueError,'fresh'):a.paid_gate(cfg)
                self.assertTrue(hasattr(a,'LiveAccountObservation'),'trusted typed account observation is required')
                observation=a.LiveAccountObservation(str(fresh),sha)
                before=json.dumps(cfg,sort_keys=True)
                grant=a.paid_gate(cfg,live_account=lambda:observation)
                self.assertEqual(grant['available_balance_cny'],'100')
                self.assertEqual(json.dumps(cfg,sort_keys=True),before)
                wrong=dict(original);wrong['credential_identity_sha256']='9'*64
                sha=tests.write(fresh,wrong)
                with self.assertRaises(ValueError):
                    a.paid_gate(cfg,live_account=lambda:a.LiveAccountObservation(str(fresh),sha))
                stale['source']='unauthenticated_snapshot'
                cfg['vm_authority']['account_evidence_sha256']=tests.write(path,stale)
                freeze.update(account_evidence_sha256=cfg['vm_authority']['account_evidence_sha256'],
                              config_sha256=a.bound_config_sha256(cfg))
                cfg['vm_authority']['refreeze_sha256']=tests.write(freeze_path,freeze)
                sha=tests.write(fresh,original)
                with self.assertRaisesRegex(ValueError,'identity'):
                    a.paid_gate(cfg,live_account=lambda:a.LiveAccountObservation(str(fresh),sha))

    def test_default_http_has_one_attempt_no_redirect_and_sanitized_failure(self):
        m=self.module()
        from unittest.mock import patch
        class Opener:
            def __init__(self):self.calls=[]
            def open(self,request,timeout):
                self.calls.append((request,timeout))
                raise urllib.error.HTTPError(request.full_url,302,'synthetic-secret-only',{},None)
        opener=Opener();handlers=[]
        def build(*items):handlers.extend(items);return opener
        with patch.object(m.urllib.request,'build_opener',side_effect=build):
            with self.assertRaises(ValueError) as caught:
                m.official_http('GET','https://synthetic.invalid/models',b'synthetic-secret-only',None,10)
        self.assertNotIn('synthetic-secret-only',str(caught.exception))
        self.assertEqual(len(opener.calls),1)
        request=opener.calls[0][0]
        self.assertEqual(request.get_header('Authorization'),'Bearer synthetic-secret-only')
        self.assertNotIn('synthetic-secret-only',request.full_url)
        self.assertTrue(any(isinstance(x,m._NoRedirect) for x in handlers))
        self.assertTrue(any(isinstance(x,urllib.request.ProxyHandler) and x.proxies=={} for x in handlers),
                        'official credentials must bypass inherited proxy settings')


if __name__ == '__main__': unittest.main()
