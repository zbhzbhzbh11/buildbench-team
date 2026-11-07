"""Offline old-route boundary tests; no real credentials, network or authority."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import importlib.util
import hashlib
import http.client
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace, ModuleType
import unittest
from unittest.mock import patch

from tools import old_route_gateway as g


def frozen683_profile(testcase):
    """Read the actual frozen helper; no real credential, account or network."""
    source=Path(__file__).resolve().parents[4]/'tmp/gateway-two-slot-20261107/tools/evidence_release_runner_gateway.py'
    if not source.exists():testcase.skipTest('actual frozen683 helper not present')
    testcase.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(),
        '683a4cd3bf51ec87a2f67503766e648c05d2722c1733de0d0d014577115bf662')
    spec=importlib.util.spec_from_file_location('old_route_frozen683_identity_fixture',source)
    module=importlib.util.module_from_spec(spec)
    with patch.object(sys,'dont_write_bytecode',True):spec.loader.exec_module(module)
    return module.account_identity


class FakeAuthority:
    """One original-lock state; records only, never a real budget."""
    def __init__(self):
        self.lock = threading.Lock(); self.rows = {}; self.local = threading.local()
        self.stop = False; self.exit_failure = False; self.allowed=True

    @property
    def held(self):return getattr(self.local,'held',False)

    @held.setter
    def held(self,value):self.local.held=value

    @contextmanager
    def lease(self, *, drain=False):
        with self.lock:
            self.held = True
            try:
                if self.stop and not drain: raise ValueError('STOP')
                yield self
                if self.exit_failure and not drain: raise ValueError('fixture_lease_exit')
            finally: self.held = False

    def validate_claim(self, group_ref, claim_ref, request):
        assert self.held
        return dict(task_id=request['task_id'], case_id=request['case_id'])

    def snapshot(self, group_ref, claim_ref):
        assert self.held
        return dict(period_id='period', requests=deepcopy(self.rows),group_dispatch_allowed=self.allowed)

    def reserve(self, group_ref, claim_ref, request, intent, account, max_seconds):
        assert self.held
        assert intent['id'] not in self.rows
        self.rows[intent['id']] = dict(status='reserved', intent=deepcopy(intent), reserve_cny='2.225152', max_seconds=max_seconds)

    def mark_sending(self, group_ref, claim_ref, intent_id):
        assert self.held
        self.rows[intent_id].update(status='sending', sent_at='2026-11-07T17:00:00+08:00')

    def settle(self, group_ref, claim_ref, intent_id, usage, response_sha256, *, response_receipt=None):
        assert self.held
        assert response_receipt is not None
        assert g.file_reference(Path(response_receipt['path']))==response_receipt
        self.rows[intent_id].update(status='settled', usage=usage, response_sha256=response_sha256)

    def unknown(self, group_ref, claim_ref, intent_id):
        assert self.held
        self.rows[intent_id]['status'] = 'unknown'

    def cancel(self, group_ref, claim_ref, intent_id):
        assert self.held
        self.rows[intent_id]['status'] = 'canceled'


class Legacy:
    _json_bytes = staticmethod(g.encoded)
    _parse_json = staticmethod(json.loads)
    _off_peak_interval = staticmethod(lambda now, seconds: True)

    class ChatProxy:
        @staticmethod
        def _map_request(owner, payload):
            return dict(payload, thinking={'type':'disabled'}, temperature=1, stream=False)
        @staticmethod
        def _normalize_response(value): return value
        @staticmethod
        def _real_send(owner, payload, key, timeout):
            return owner.test_sender(payload, key, timeout)


class SendTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.native = FakeAuthority(); self.posts=[]; self.now=datetime.fromisoformat('2026-11-07T17:00:00+08:00')
        self.payload=dict(model='deepseek-flash',messages=[{'role':'user','content':'fixture'}],max_tokens=10)

    def gateway(self, suffix='a', group_overrides=None, claim_overrides=None, account_profile=None):
        root=Path(self.tmp.name)/suffix
        profile=account_profile or g.account_identity
        request=dict(experiment_id='new200',case_id=suffix,round=1)
        request['task_id']=g.digest(request)[:32]
        model={'model':'deepseek-flash','version':'DeepSeek-V4.1-Flash-1017'}
        source=Path(g.__file__).absolute()
        def file(name,body):
            path=Path(self.tmp.name)/(suffix+'-'+name);path.write_bytes(g.encoded(body));return g.file_reference(path)
        group=dict(schema='buildbench-old-route-group-authorization-v1',scope='new_fixed200_R1_same_authority',
            group_id='new200',experiment_id='new200',explicit_human_authorization=True,allow_new_group_repeat_R1=True,
            fixed_denominator=200,max_workers=4,agent_total_seconds=1200,period_id='period',model=model,
            account_identity_sha256=profile('fixture-key'),gateway_module=g.file_reference(source))
        group.update(group_overrides or {})
        group_ref=file('group.json',group)
        claim=dict(schema='buildbench-old-route-claim-v1',group_id='new200',group_sha256=group_ref['sha256'],
            case_id=suffix,task_id=request['task_id'],request_sha256=g.digest(request),stage_request=request,
            worker={'pid':g.os.getpid()})
        claim.update(claim_overrides or {})
        claim['claim_id']=g.digest(claim)
        claim_ref=file('claim.json',claim)
        obj=g.OldRouteGateway(group_ref=group_ref, claim_ref=claim_ref,
            stage_request=request,
            authority_factory=lambda:self.native, legacy_proxy=Legacy,
            credential_provider=lambda:'fixture-key',
            account_getter=lambda key:self.account(key),
            tariff=lambda:dict(valid_until=(self.now+timedelta(hours=1)).isoformat(),rates_cny_per_m=g.RATES),
            remaining_seconds=lambda:1200, storage_root=root, period_id='period',
            model=model,
            account_identity_sha256=profile('fixture-key'),clock=lambda:self.now)
        obj.test_sender=self.sender
        return obj

    def account(self,key):
        self.assertFalse(self.native.held,'balance GET acquired native lease')
        return dict(source='authenticated_read_only_provider_api',currency='CNY',cash_cny='100',
            observed_at=self.now.isoformat(),account_identity_sha256=g.account_identity(key),
            model={'model':'deepseek-flash','version':'DeepSeek-V4.1-Flash-1017'})

    def sender(self,payload,key,timeout):
        self.assertFalse(self.native.held,'HTTP acquired native lease')
        self.posts.append(payload)
        return SimpleNamespace(status=200,body=g.encoded(dict(id='fixture',model='deepseek-flash',usage=dict(
            prompt_tokens=1,completion_tokens=1,total_tokens=2,prompt_cache_hit_tokens=0,prompt_cache_miss_tokens=1))),headers={})

    def test_get_and_post_outside_native_lease_one_settlement_and_replay_denied(self):
        obj=self.gateway();result=obj.handle_request(self.payload)
        self.assertEqual(result.status,200);self.assertEqual(len(self.posts),1)
        self.assertEqual(next(iter(self.native.rows.values()))['status'],'settled')
        with self.assertRaises(g.OldRouteBlocked):obj.handle_request(self.payload)
        self.assertEqual(len(self.posts),1)

    def test_compact_native_admission_does_not_copy_full_ledger_snapshots(self):
        calls=[]
        def history(group,claim,request):
            self.assertTrue(self.native.held)
            calls.append('history')
            return {k:deepcopy(v) for k,v in self.native.rows.items()
                    if v['intent']['stage_sha256']==g.digest(request)}
        def prepare(group,claim,request,intent,account,seconds):
            self.assertTrue(self.native.held)
            calls.append('prepare')
            self.native.reserve(group,claim,request,intent,account,seconds)
            self.native.mark_sending(group,claim,intent['id'])
            return deepcopy(self.native.rows[intent['id']])
        self.native.request_history=history
        self.native.prepare_send=prepare
        self.native.snapshot=lambda *args: (_ for _ in ()).throw(AssertionError('full ledger snapshot in request transaction'))
        error=None
        try:self.gateway().handle_request(self.payload)
        except Exception as exc:error=exc
        self.assertIsNone(error,str(error))
        self.assertEqual(calls,['history','prepare'])
        self.assertEqual(len(self.posts),1)
        self.assertEqual(next(iter(self.native.rows.values()))['status'],'settled')

    def test_actual_frozen683_same_key_profile_admits_and_other_key_is_refused(self):
        profile=frozen683_profile(self)
        obj=self.gateway('a',account_profile=profile)
        obj.handle_request(self.payload)
        other=self.gateway('b',account_profile=profile)
        other._credential=lambda:'other-nonsecret-dummy'
        with self.assertRaisesRegex(g.OldRouteBlocked,'old_route_credential_identity_changed'):
            other.handle_request(self.payload)
        self.assertEqual(len(self.posts),1)

    def test_wrong_rawsha_profile_is_refused_against_actual_frozen683(self):
        profile=frozen683_profile(self)
        raw=lambda key:hashlib.sha256(key.encode('utf-8')).hexdigest()
        self.assertNotEqual(raw('fixture-key'),profile('fixture-key'))
        obj=self.gateway(account_profile=raw)
        with self.assertRaisesRegex(g.OldRouteBlocked,'old_route_credential_identity_changed'):
            obj.handle_request(self.payload)
        self.assertFalse(self.posts);self.assertFalse(self.native.rows)

    def test_old_route_does_not_restore_formal_proxy_request_or_token_limits(self):
        obj=self.gateway()
        self.assertEqual(obj.max_requests,2**63-1)
        self.assertEqual(obj.max_tokens,2**63-1)

    def test_source_group_reference_and_claim_are_not_just_labels(self):
        obj=self.gateway()
        data=json.loads(Path(obj.group_ref['path']).read_bytes())
        self.assertEqual(data['gateway_module'],g.file_reference(Path(g.__file__).absolute()))
        self.assertEqual(obj._claim_body['request_sha256'],g.digest(obj.request))

    def test_wrong_source_group_or_claim_never_sends(self):
        for suffix,kw in [('a',{'group_overrides':{'gateway_module':{'sha256':'0'*64}}}),
                          ('b',{'claim_overrides':{'request_sha256':'0'*64}}),
                          ('c',{'claim_overrides':{'worker':{'pid':g.os.getpid()+100000}}})]:
            with self.assertRaises(g.OldRouteBlocked):self.gateway(suffix,**kw)
        self.assertFalse(self.posts);self.assertFalse(self.native.rows)

    def test_old_same_Case_unknown_is_not_redispatched_or_removed(self):
        old=dict(status='unknown',reserve_cny='2.225152',intent={'stage_sha256':'e'*64,'payload_sha256':'f'*64})
        self.native.rows['old_intent']=deepcopy(old)
        self.gateway().handle_request(self.payload)
        self.assertEqual(self.native.rows['old_intent'],old)
        self.assertEqual(len(self.posts),1)

    def test_current_unknown_blocks_only_its_owner_Case(self):
        first=self.gateway()
        first.test_sender=lambda *args:(_ for _ in ()).throw(OSError('fixture transport'))
        with self.assertRaises(g.OldRouteUncertain):first.handle_request(self.payload)
        self.gateway('b').handle_request(self.payload)
        self.assertEqual(sorted(row['status'] for row in self.native.rows.values()),['settled','unknown'])

    def test_group_dispatch_denied_never_reserves_or_posts(self):
        self.native.allowed=False
        with self.assertRaises(g.OldRouteBlocked):self.gateway().handle_request(self.payload)
        self.assertFalse(self.native.rows);self.assertFalse(self.posts)

    def test_four_http_requests_overlap_and_other_case_unknown_does_not_replay(self):
        barrier=threading.Barrier(4);errors=[]
        def sender(payload,key,timeout):
            barrier.wait(timeout=3)
            return self.sender(payload,key,timeout)
        objects=[self.gateway(s) for s in 'abcd']
        for obj in objects:obj.test_sender=sender
        def invoke(obj):
            try:obj.handle_request(self.payload)
            except BaseException as error:errors.append(error)
        threads=[threading.Thread(target=invoke,args=(obj,)) for obj in objects]
        for t in threads:t.start()
        for t in threads:t.join(5)
        self.assertFalse(errors);self.assertEqual(len(self.posts),4)

    def test_network_error_unknown_fullhold_and_no_second_post(self):
        obj=self.gateway()
        def fail(*args):self.posts.append('entered');raise OSError('fixture-key Authorization secret')
        obj.test_sender=fail
        with self.assertRaises(g.OldRouteUncertain):obj.handle_request(self.payload)
        self.assertEqual(next(iter(self.native.rows.values()))['status'],'unknown')
        self.assertEqual(next(iter(self.native.rows.values()))['reserve_cny'],'2.225152')
        with self.assertRaises(g.OldRouteBlocked):obj.handle_request(self.payload)
        self.assertEqual(len(self.posts),1)
        evidence=''.join(p.read_text() for p in Path(self.tmp.name).rglob('*.json'))
        self.assertNotIn('fixture-key',evidence);self.assertNotIn('Authorization secret',evidence)

    def test_unconfirmed_http_status_is_recorded_without_assuming_billing(self):
        obj=self.gateway()
        obj.test_sender=lambda *args:SimpleNamespace(status=500,body=b'{"error":{"type":"internal_error"}}',headers={})
        with self.assertRaises(g.OldRouteUncertain):obj.handle_request(self.payload)
        self.assertEqual(obj.last_failure['response_http_status'],500)
        self.assertEqual(obj.last_failure['billing'],'undetermined')
        self.assertEqual(next(iter(self.native.rows.values()))['status'],'unknown')

    def test_stop_during_post_does_not_prevent_original_settlement(self):
        obj=self.gateway()
        def sender(*args):self.native.stop=True;return self.sender(*args)
        obj.test_sender=sender;obj.handle_request(self.payload)
        self.assertEqual(next(iter(self.native.rows.values()))['status'],'settled')
        with self.assertRaises(g.OldRouteBlocked):obj.handle_request(dict(self.payload,messages=[{'role':'user','content':'next'}]))
        self.assertEqual(len(self.posts),1)

    def test_lease_exit_failure_never_issues_send_ticket(self):
        self.native.exit_failure=True
        with self.assertRaises(g.OldRouteBlocked):self.gateway().handle_request(self.payload)
        self.assertFalse(self.posts)

    def test_slow_boundary_io_expiration_no_post(self):
        obj=self.gateway();original=obj._write
        def write(path,value):
            original(path,value)
            if path.name=='transport-entry.json':self.now+=timedelta(seconds=61)
        obj._write=write
        with self.assertRaises(g.OldRouteUncertain):obj.handle_request(self.payload)
        self.assertFalse(self.posts)

    def test_close_evidence_failure_preserves_primary_body_error(self):
        obj=self.gateway()
        @contextmanager
        def loopback(owner):yield
        obj._loopback=loopback;original=obj._write
        def write(path,value):
            if path.name=='closed.json':raise OSError('fixture cleanup secondary')
            return original(path,value)
        obj._write=write
        with self.assertRaisesRegex(RuntimeError,'fixture primary'):
            with obj.session():raise RuntimeError('fixture primary')
        self.assertIsNone(obj.closed_reference)

    def test_partial_close_file_is_not_a_closed_stage_proof(self):
        obj=self.gateway()
        @contextmanager
        def loopback(owner):yield
        obj._loopback=loopback;original=obj._write
        def write(path,value):
            if path.name=='closed.json':
                path.write_bytes(b'{"partial":');raise OSError('partial close')
            return original(path,value)
        obj._write=write
        with self.assertRaises(OSError):
            with obj.session():pass
        self.assertIsNone(obj.closed_reference)

    def test_boundary_callback_cannot_change_bound_model(self):
        obj=self.gateway();original=obj._write
        def write(path,value):
            original(path,value)
            if path.name=='transport-entry.json':obj.model['version']='unapproved-model'
        obj._write=write
        with self.assertRaises(g.OldRouteUncertain):obj.handle_request(self.payload)
        self.assertFalse(self.posts)

    def test_current_chatproxy_mapping_and_loopback_formal_request_without_network(self):
        project=Path(__file__).resolve().parents[4]
        legacy=project/'测试结果/evidence-decision-real-had-20261106/inputs/legacy-runtime/generic_hosted'
        loopback=project/'tmp/runner-parallel-send-recovery-20261107/tools/evidence_trial_proxy.py'
        if not (legacy/'proxy.py').exists() or not loopback.exists():
            self.skipTest('frozen current host helper fixtures not present')
        package=ModuleType('old_route_legacy_fixture');package.__path__=[str(legacy)]
        sys.modules[package.__name__]=package
        def load(name,path):
            spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec)
            sys.modules[name]=module
            with patch.object(sys,'dont_write_bytecode',True):spec.loader.exec_module(module)
            return module
        bridge=load('old_route_legacy_fixture.proxy',legacy/'proxy.py')
        helper=load('old_route_loopback_fixture',loopback)
        obj=self.gateway();obj._legacy=bridge;obj._loopback=helper.TrialProxy._loopback
        def send(owner,payload,key,timeout):
            raw=self.sender(payload,key,timeout)
            return bridge.UpstreamResponse(raw.status,raw.body,{})
        with patch.object(bridge.ChatProxy,'_real_send',side_effect=send),patch('http.client.HTTPSConnection',side_effect=AssertionError('real external network forbidden')):
            with obj.session() as admitted:
                token=Path(admitted['token_file']).read_text()
                self.assertEqual(admitted['stage'],obj.stage_reference)
                self.assertFalse(self.native.held)
                from urllib.parse import urlsplit
                url=urlsplit(admitted['base_url']);connection=http.client.HTTPConnection(url.hostname,url.port,timeout=3)
                body=dict(self.payload,max_completion_tokens=10,store=False,n=1,parallel_tool_calls=False)
                del body['max_tokens']
                connection.request('POST','/v1/chat/completions',g.encoded(body),{'Authorization':'Bearer '+token,'Content-Type':'application/json'})
                response=connection.getresponse();response.read();connection.close()
                self.assertEqual(response.status,200)
                self.assertIsNone(obj.closed_reference)
            self.assertIsNotNone(obj.closed_reference)
            self.assertEqual((obj.root/'stage.json').read_bytes(),(obj.root/'closed.json').read_bytes())
        self.assertEqual(len(self.posts),1)
        sent=self.posts[0]
        self.assertEqual(sent['thinking'],{'type':'disabled'});self.assertEqual(sent['temperature'],1)
        self.assertEqual(sent['model'],'deepseek-flash');self.assertEqual(sent['max_tokens'],10)
        self.assertNotIn('max_completion_tokens',sent);self.assertNotIn('store',sent)


class GatewayContractTests(unittest.TestCase):
    def test_identity_matches_actual_frozen683_without_account_stub(self):
        profile=frozen683_profile(self)
        dummy='nonsecret-release061-profile-dummy'
        self.assertEqual(g.account_identity(dummy),profile(dummy))
        self.assertNotEqual(g.account_identity(dummy+'-other'),profile(dummy))

    def test_request_identity_is_group_and_task_scoped(self):
        one = g.request_identity('period', 'a' * 64, 1)
        self.assertEqual(one, g.request_identity('period', 'a' * 64, 1))
        self.assertNotEqual(one, g.request_identity('period', 'b' * 64, 1))
        with self.assertRaises(ValueError):
            g.request_identity('period', 'a' * 64, True)


if __name__ == '__main__':
    unittest.main()
