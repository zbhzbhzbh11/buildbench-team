"""Host broker synthetic tests; temporary ledger only, injected provider HTTP."""
import base64
import concurrent.futures
import copy
import datetime
import hashlib
import importlib
import importlib.util
import inspect
import json
import pathlib
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from tools.evident_eval.tests import test_vm_authority as authority_tests
write = authority_tests.write
from tools.evident_eval import vm_authority as authority
from tools.evident_eval.vm_bridge import PACKAGE_SHA


class BrokerTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.vm_broker'),
                             'host HTTP and idempotent journal broker is required')
        return importlib.import_module('tools.evident_eval.vm_broker')

    def fixture(self, root, transport=None):
        helper = authority_tests.HostAuthorityTests(); self.addCleanup(helper.doCleanups)
        config, ledger, prefix = helper.fixture(authority, root)
        config.update(package_sha256=PACKAGE_SHA, max_output_tokens=16000,
            timeout_seconds=180, pricing={'currency': 'CNY', 'uncached_input_cny_per_m': '2',
            'cached_input_cny_per_m': '.04', 'output_cny_per_m': '8'})
        from tools.evident_eval.vm_account import credential_identity
        config['vm_authority']['credential_identity_sha256'] = credential_identity(b'fake-key')
        evidence_path = pathlib.Path(config['vm_authority']['account_evidence_path'])
        evidence = json.loads(evidence_path.read_bytes())
        evidence['credential_identity_sha256'] = credential_identity(b'fake-key')
        config['vm_authority']['account_evidence_sha256'] = write(evidence_path, evidence)
        freeze_path = pathlib.Path(config['vm_authority']['refreeze_path'])
        freeze = json.loads(freeze_path.read_bytes())
        freeze.update(config_sha256=authority.bound_config_sha256(config),
            credential_identity_sha256=credential_identity(b'fake-key'),
            account_evidence_sha256=config['vm_authority']['account_evidence_sha256'])
        config['vm_authority']['refreeze_sha256'] = write(freeze_path, freeze)
        binding = {'session_id': 'a'*32, 'config_sha256': authority.bound_config_sha256(config),
                   'package_sha256': PACKAGE_SHA, 'case_id': 'synthetic-case', 'round': 1}
        patcher = patch.object(authority, 'CANONICAL_LEDGER', ledger); patcher.start()
        self.addCleanup(patcher.stop)
        calls = []
        result = {'model': 'actual-synthetic-backend', 'status': 'completed', 'output': [],
                  'usage': {'input_tokens': 100, 'output_tokens': 10,
                            'input_tokens_details': {'cached_tokens': 20}}}
        def default_transport(*args):
            calls.append(args)
            return 200, json.dumps(result).encode()
        kwargs = dict(token=b'test-token', credential=b'fake-key', journal_path=root/'broker.json',
            expires_at=(datetime.datetime.now(datetime.timezone.utc)+datetime.timedelta(minutes=20)).isoformat(),
            candidate_hash='c'*64, transport=transport or default_transport)
        broker = self.module().HostBroker(config, binding, **kwargs)
        return broker, config, binding, kwargs, calls, ledger, result

    @staticmethod
    def raw(**changes):
        payload = {'model': 'synthetic-model', 'input': [], 'tools': [],
                   'max_output_tokens': 16000, 'stream': False, 'reasoning': {'effort': 'none'}}
        payload.update(changes)
        return base64.b64encode(json.dumps(payload).encode()).decode()

    def test_request_is_sent_once_replayed_and_exact_guest_settle_verified(self):
        self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root=pathlib.Path(tmp); broker, cfg, binding, kwargs, calls, ledger, result=self.fixture(root)
            reserve = {'request_id': '1', 'amount_cny': '.2', 'stage': 'synthetic-case'}
            first = broker.reserve(reserve)
            self.assertEqual(first, broker.reserve(reserve))
            request = {'request_id': '1', 'ticket': first['ticket'], 'raw_b64': self.raw(), 'timeout_seconds': 10}
            reply = broker.responses(request)
            self.assertEqual(reply['response'], result)
            self.assertEqual(broker.responses(request), reply)
            self.assertEqual(len(calls), 1)
            self.assertEqual(broker.request_status('1')['status'], 'complete')
            settled = broker.settle({'ticket': first['ticket'], 'cost_cny': '.0002408', 'usage': result['usage']})
            self.assertEqual(settled['status'], 'settled')
            with self.assertRaises(ValueError):
                broker.settle({'ticket': first['ticket'], 'cost_cny': '0', 'usage': {}})
            with self.assertRaises(ValueError):
                broker.responses({**request, 'raw_b64': self.raw(input=['changed'])})
            again = self.module().HostBroker(cfg, binding, **kwargs)
            self.assertEqual(again.responses(request), reply)
            snapshot = again.snapshot()
            self.assertEqual(len(snapshot['records']), 1)
            self.assertNotIn('historical-', json.dumps(snapshot))
            self.assertEqual(snapshot['actual_model'], 'actual-synthetic-backend')
            self.assertTrue(callable(getattr(again,'summary',None)), 'host summary should be public')
            self.assertEqual(again.summary()['actual_model'],'actual-synthetic-backend')
            self.assertTrue(callable(getattr(again,'session_records',None)), 'session records should be public')
            self.assertEqual(again.session_records(),snapshot['records'])
            self.assertNotIn(b'fake-key', (root/'broker.json').read_bytes())
            self.assertNotIn(b'test-token', (root/'broker.json').read_bytes())

    def test_invalid_payload_and_underreserve_make_no_provider_request(self):
        self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            broker, *rest = self.fixture(pathlib.Path(tmp)); calls=rest[3]
            ticket=broker.reserve({'request_id':'1','amount_cny':'.01','stage':'synthetic-case'})['ticket']
            for raw in (self.raw(), self.raw(model='other'), self.raw(max_output_tokens=16001)):
                with self.assertRaises(ValueError):
                    broker.responses({'request_id':'1','ticket':ticket,'raw_b64':raw,'timeout_seconds':10})
            self.assertEqual(calls, [])
            self.assertEqual(broker.request_status('1')['status'], 'reserved')

    def test_timeout_missing_usage_and_restart_sending_keep_reservation_unknown(self):
        self.module()
        for outcome in ('timeout', 'missing-usage'):
            calls=[]
            def transport(*args):
                calls.append(args)
                if outcome=='timeout': raise TimeoutError('fake-key must never be logged')
                return 200, b'{"model":"actual-backend","status":"completed","output":[]}'
            with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
                broker,cfg,binding,kwargs,_,ledger,_=self.fixture(pathlib.Path(tmp), transport)
                ticket=broker.reserve({'request_id':'1','amount_cny':'.2','stage':'synthetic-case'})['ticket']
                request={'request_id':'1','ticket':ticket,'raw_b64':self.raw(),'timeout_seconds':10}
                with self.assertRaises(ValueError): broker.responses(request)
                again=self.module().HostBroker(cfg,binding,**kwargs)
                with self.assertRaises(ValueError): again.responses(request)
                self.assertEqual(len(calls),1)
                self.assertEqual(again.request_status('1')['status'],'unknown')
                self.assertEqual(json.loads(ledger.read_bytes())['records'][-1]['status'],'unsettled')

    def test_loopback_http_auth_and_health_binding(self):
        self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            broker,cfg,binding,kwargs,*_=self.fixture(pathlib.Path(tmp))
            server=broker.server(('127.0.0.1',0))
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                base='http://127.0.0.1:'+str(server.server_port)
                with self.assertRaises(urllib.error.HTTPError) as caught: urllib.request.urlopen(base+'/health')
                self.assertEqual(caught.exception.code,401)
                req=urllib.request.Request(base+'/health',headers={'Authorization':'Bearer test-token'})
                with urllib.request.urlopen(req) as stream: health=json.load(stream)
                self.assertEqual(health['binding'],binding)
                with self.assertRaises(ValueError): broker.server(('0.0.0.0',0))
            finally:
                server.shutdown();server.server_close();thread.join(5)

    def test_reservation_intent_restart_reconciles_existing_ticket_without_duplicate(self):
        self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root=pathlib.Path(tmp);broker,cfg,binding,kwargs,calls,ledger,_=self.fixture(root)
            reserve={'request_id':'1','amount_cny':'.2','stage':'synthetic-case'}
            first=broker.reserve(reserve)
            state=json.loads((root/'broker.json').read_bytes())
            state['requests']['1']['status']='preparing';write(root/'broker.json',state)
            again=self.module().HostBroker(cfg,binding,**kwargs)
            self.assertEqual(again.reserve(reserve),first)
            self.assertEqual(len(json.loads(ledger.read_bytes())['records']),77)
            with self.assertRaises(ValueError):again.reserve({**reserve,'stage':'changed'})

    def test_restart_after_send_intent_never_sends_and_blocks_next_reservation(self):
        self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root=pathlib.Path(tmp);broker,cfg,binding,kwargs,calls,ledger,_=self.fixture(root)
            ticket=broker.reserve({'request_id':'1','amount_cny':'.2','stage':'synthetic-case'})['ticket']
            state=json.loads((root/'broker.json').read_bytes())
            state['requests']['1']['status']='sending';write(root/'broker.json',state)
            again=self.module().HostBroker(cfg,binding,**kwargs)
            self.assertEqual(again.request_status('1')['status'],'unknown')
            with self.assertRaises(ValueError):again.reserve({'request_id':'2','amount_cny':'.2','stage':'synthetic-case'})
            self.assertEqual(calls,[])

    def test_concurrent_response_delivery_has_one_canonical_settlement_and_raw_evidence(self):
        self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root=pathlib.Path(tmp);broker,cfg,binding,kwargs,calls,ledger,result=self.fixture(root)
            ticket=broker.reserve({'request_id':'1','amount_cny':'.2','stage':'synthetic-case'})['ticket']
            request={'request_id':'1','ticket':ticket,'raw_b64':self.raw(),'timeout_seconds':10}
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                replies=list(pool.map(lambda _:broker.responses(request),range(16)))
            self.assertTrue(all(r==replies[0] for r in replies))
            self.assertEqual(len(calls),1)
            state=json.loads((root/'broker.json').read_bytes())
            row=state['requests']['1']
            self.assertIn('response_raw_b64',row,'exact upstream response evidence must survive replay')
            raw=base64.b64decode(row['response_raw_b64'])
            self.assertEqual(hashlib.sha256(raw).hexdigest(),row['response_sha256'])

    def test_received_response_can_reconcile_via_status_without_provider_resend(self):
        self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root=pathlib.Path(tmp);broker,cfg,binding,kwargs,calls,ledger,result=self.fixture(root)
            ticket=broker.reserve({'request_id':'1','amount_cny':'.2','stage':'synthetic-case'})['ticket']
            request={'request_id':'1','ticket':ticket,'raw_b64':self.raw(),'timeout_seconds':10}
            broker.responses(request)
            state=json.loads((root/'broker.json').read_bytes())
            state['requests']['1']['status']='received';write(root/'broker.json',state)
            self.assertEqual(broker.request_status('1')['status'],'complete')
            self.assertEqual(len(calls),1)

    def test_canonical_suffix_cannot_be_deleted_and_known_usage_settles_after_account_drop(self):
        self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root=pathlib.Path(tmp);broker,cfg,binding,kwargs,calls,ledger,result=self.fixture(root)
            ticket=broker.reserve({'request_id':'1','amount_cny':'.2','stage':'synthetic-case'})['ticket']
            with broker.ledger.lock():
                book=broker.ledger.load();book['records']=book['records'][:-1]
                with self.assertRaisesRegex(ValueError,'history'):broker.ledger.save(book)
            broker.ledger.available=authority.D('.000001')
            broker.ledger.settle(ticket,'.0002',{'input_tokens':100,'output_tokens':0})
            self.assertEqual(broker.ledger.load()['records'][-1]['status'],'settled')

    def test_remote_ledger_uses_actual_loopback_protocol(self):
        self.module()
        from tools.evident_eval.vm_broker_client import BrokerClient, RemoteLedger
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root=pathlib.Path(tmp);broker,cfg,binding,kwargs,calls,ledger,result=self.fixture(root)
            server=broker.server(('127.0.0.1',0));thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                client=BrokerClient('http://127.0.0.1:'+str(server.server_port),'test-token',binding)
                client.verify_health()
                guest=RemoteLedger(client,root/'client.json')
                ticket=guest.reserve('.2','synthetic-case')
                self.assertEqual(guest.transport(base64.b64decode(self.raw()),timeout_seconds=10),result)
                guest.settle(ticket,'.0002408',result['usage'])
                self.assertEqual(len(client.snapshot()['records']),1)
                self.assertEqual(len(calls),1)
            finally:
                server.shutdown();server.server_close();thread.join(5)

    def test_corrupt_completed_journal_cannot_replay_or_settle_altered_usage(self):
        self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root=pathlib.Path(tmp);broker,cfg,binding,kwargs,calls,ledger,result=self.fixture(root)
            ticket=broker.reserve({'request_id':'1','amount_cny':'.2','stage':'synthetic-case'})['ticket']
            request={'request_id':'1','ticket':ticket,'raw_b64':self.raw(),'timeout_seconds':10}
            broker.responses(request)
            original=json.loads((root/'broker.json').read_bytes())
            for field,new in (('ticket','9'*32),('cost_cny','0'),('stage','other-case'),
                              ('response_raw_b64',base64.b64encode(b'{}').decode())):
                state=copy.deepcopy(original);state['requests']['1'][field]=new;write(root/'broker.json',state)
                with self.assertRaises(ValueError):self.module().HostBroker(cfg,binding,**kwargs)
            self.assertEqual(len(calls),1)

    def test_send_rechecks_account_cap_and_expiry_without_changing_frozen_config(self):
        self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root=pathlib.Path(tmp);broker,cfg,binding,kwargs,calls,ledger,result=self.fixture(root)
            ticket=broker.reserve({'request_id':'1','amount_cny':'.2','stage':'synthetic-case'})['ticket']
            request={'request_id':'1','ticket':ticket,'raw_b64':self.raw(),'timeout_seconds':10}
            def depleted():broker.ledger.available=authority.D('.000001')
            with patch.object(broker.ledger,'_refresh',side_effect=depleted):
                with self.assertRaisesRegex(ValueError,'budget'):broker.responses(request)
            self.assertEqual(calls,[])
            self.assertEqual(broker.request_status('1')['status'],'reserved')
            after=broker.expires+datetime.timedelta(seconds=1)
            with patch.object(authority,'_utcnow',return_value=after):
                with self.assertRaisesRegex(ValueError,'expired'):broker.responses(request)
            self.assertEqual(calls,[])

    def test_account_checkpoint_does_not_charge_already_observed_settled_cost_twice(self):
        self.module()
        from tools.evident_eval.vm_account import observe_account
        self.assertIn('ledger_path',inspect.signature(observe_account).parameters,
                      'live account evidence must archive its canonical ledger checkpoint')
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root=pathlib.Path(tmp);broker,cfg,binding,kwargs,calls,ledger,result=self.fixture(root)
            adapter=broker.ledger
            first=adapter.reserve(60,'synthetic-case');adapter.settle(first,40,{'total_tokens':1})
            evidence_path=pathlib.Path(cfg['vm_authority']['account_evidence_path'])
            evidence=json.loads(evidence_path.read_bytes())
            evidence['observed_at']=(datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(seconds=301)).isoformat()
            cfg['vm_authority']['account_evidence_sha256']=write(evidence_path,evidence)
            frozen_path=pathlib.Path(cfg['vm_authority']['refreeze_path']);freeze=json.loads(frozen_path.read_bytes())
            freeze.update(account_evidence_sha256=cfg['vm_authority']['account_evidence_sha256'],
                          config_sha256=authority.bound_config_sha256(cfg))
            cfg['vm_authority']['refreeze_sha256']=write(frozen_path,freeze)
            adapter.config=cfg
            def account_transport(method,url,credential,data,timeout):
                value=({'is_available':True,'balance_infos':[{'currency':'CNY','total_balance':'80'}]}
                       if url.endswith('/balance') else {'data':[{'id':'synthetic-model'}]})
                return 200,json.dumps(value).encode()
            observations=[]
            def refresh():
                obs=observe_account(cfg['provider'],b'fake-key',root/'fresh',
                    account_identity_sha256='1'*64,ledger_path=ledger,transport=account_transport)
                observations.append(obs);return obs
            adapter.live_account=refresh
            # save() invokes refresh while already holding the original ledger lock.
            with adapter.lock():
                second=adapter.reserve(70,'synthetic-case')
            self.assertTrue(second)
            latest=json.loads(pathlib.Path(observations[-1].evidence_path).read_bytes())
            self.assertEqual(latest['ledger_checkpoint']['settled'][first],'40.0')
            with self.assertRaisesRegex(ValueError,'budget'):adapter.reserve(11,'synthetic-case')

    def test_even_valid_freeze_cannot_bind_a_different_agent_package(self):
        self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root=pathlib.Path(tmp);broker,cfg,binding,kwargs,calls,ledger,result=self.fixture(root)
            cfg['package_sha256']='9'*64
            frozen_path=pathlib.Path(cfg['vm_authority']['refreeze_path']);freeze=json.loads(frozen_path.read_bytes())
            freeze['config_sha256']=authority.bound_config_sha256(cfg)
            cfg['vm_authority']['refreeze_sha256']=write(frozen_path,freeze)
            binding.update(package_sha256='9'*64,config_sha256=authority.bound_config_sha256(cfg))
            kwargs['journal_path']=root/'other-broker.json'
            with self.assertRaisesRegex(ValueError,'binding'):
                self.module().HostBroker(cfg,binding,**kwargs)

    @staticmethod
    def rebind(cfg,binding):
        path=pathlib.Path(cfg['vm_authority']['refreeze_path']);freeze=json.loads(path.read_bytes())
        freeze['config_sha256']=authority.bound_config_sha256(cfg)
        cfg['vm_authority']['refreeze_sha256']=write(path,freeze)
        binding['config_sha256']=authority.bound_config_sha256(cfg)

    def test_real_transport_requires_frozen_config_before_ledger_or_journal(self):
        module=self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root=pathlib.Path(tmp);broker,cfg,binding,kwargs,calls,ledger,result=self.fixture(root)
            kwargs.update(transport=None,journal_path=root/'real-mode.json')
            with self.assertRaisesRegex(ValueError,'freeze'):
                module.HostBroker(cfg,binding,**kwargs)
            self.assertFalse(kwargs['journal_path'].exists())
            self.assertEqual(calls,[])

    def test_real_transport_requires_host_smoke_audit_and_full_episode_price_window(self):
        module=self.module()
        from tools.evident_eval import platform_rounds as platform
        for reject in ('require_smoke','require_log_audit','require_price_window',None):
            with self.subTest(reject=reject),tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
                root=pathlib.Path(tmp);broker,cfg,binding,kwargs,calls,ledger,result=self.fixture(root)
                cfg.update(frozen=True,hosted_smoke_receipt_sha256='1'*64,log_archive_audit_sha256='2'*64)
                self.rebind(cfg,binding)
                kwargs.update(transport=None,journal_path=root/'real-mode.json')
                observed=[]
                def gate(name):
                    def run(*args):
                        observed.append((name,args))
                        if reject==name:raise ValueError('host_admission_fixture_rejected')
                    return run
                with patch.object(platform,'require_smoke',side_effect=gate('require_smoke')),\
                     patch.object(platform,'require_log_audit',side_effect=gate('require_log_audit')),\
                     patch.object(platform,'require_price_window',side_effect=gate('require_price_window')):
                    if reject:
                        with self.assertRaisesRegex(ValueError,'host_admission_fixture_rejected'):
                            module.HostBroker(cfg,binding,**kwargs)
                        self.assertFalse(kwargs['journal_path'].exists())
                    else:
                        production=module.HostBroker(cfg,binding,**kwargs)
                        self.assertEqual([name for name,args in observed],
                            ['require_smoke','require_log_audit','require_price_window'])
                        self.assertEqual(observed[-1][1],(cfg,1200))
                        expected={key:cfg.get(key) for key in ('package_sha256',
                            'hosted_smoke_receipt_sha256','log_archive_audit_sha256')}
                        self.assertEqual(production.health().get('host_admission'),expected)
                self.assertEqual(calls,[])

    def test_injected_transport_echoes_admission_bindings_without_host_file_reads(self):
        module=self.module()
        from tools.evident_eval import platform_rounds as platform
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root=pathlib.Path(tmp);broker,cfg,binding,kwargs,calls,ledger,result=self.fixture(root)
            cfg.update(hosted_smoke_receipt_sha256='1'*64,log_archive_audit_sha256='2'*64)
            self.rebind(cfg,binding);kwargs['journal_path']=root/'injected-mode.json'
            with patch.object(platform,'require_smoke',side_effect=AssertionError('host file read')),\
                 patch.object(platform,'require_log_audit',side_effect=AssertionError('host file read')),\
                 patch.object(platform,'require_price_window',side_effect=AssertionError('host file read')):
                injected=module.HostBroker(cfg,binding,**kwargs)
                expected={key:cfg.get(key) for key in ('package_sha256',
                    'hosted_smoke_receipt_sha256','log_archive_audit_sha256')}
                self.assertEqual(injected.health().get('host_admission'),expected)


if __name__=='__main__': unittest.main()
