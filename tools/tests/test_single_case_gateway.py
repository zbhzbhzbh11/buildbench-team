"""Free boundary tests against the unchanged frozen transport; no network."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta
import importlib.util
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest


HERE = Path(__file__).resolve()
WORKSPACE = HERE.parents[4]
BASE_PATH = WORKSPACE/'tmp/old-route-net-cash-runtime-20261107/tools/old_route_gateway.py'
ADAPTER_PATH = HERE.parents[1]/'single_case_gateway.py'


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SingleCaseGatewayTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(ADAPTER_PATH.is_file(), 'single-case gateway is not implemented')
        self.base = load(BASE_PATH, 'single_case_test_frozen_gateway')
        self.adapter = load(ADAPTER_PATH, 'single_case_test_adapter')
        self.gateway_class = self.adapter.make_gateway_class(self.base)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()
        self.now = datetime.fromisoformat('2026-11-10T17:00:00+08:00')
        self.rows = {}
        self.posts = []
        self.held = False
        self.model = dict(model='deepseek-flash', version='DeepSeek-V4.1-Flash-1017')
        self.payload = dict(model='deepseek-flash', messages=[dict(role='user', content='offline fixture')], max_tokens=10)

    def reference(self, name, value):
        path = self.folder/name
        path.write_bytes(self.base.encoded(value))
        return self.base.file_reference(path)

    def gateway(self, *, group_changes=None, claim_changes=None, **limits):
        g = self.base
        request = dict(experiment_id='independent-one-case', case_id='lp-noble-uhub-6d84782cad', round=1)
        request['task_id'] = g.digest(request)[:32]
        group = dict(schema='buildbench-single-case-group-authorization-v1',
            scope='single_case_R1_same_authority', group_id='one-case', experiment_id=request['experiment_id'],
            explicit_human_authorization=True, allow_new_group_repeat_R1=False,
            fixed_denominator=1, max_workers=1, agent_total_seconds=1200, period_id='period', model=self.model,
            account_identity_sha256=g.account_identity('fixture-key'),
            gateway_module=g.file_reference(ADAPTER_PATH), gateway_base_module=g.file_reference(BASE_PATH))
        group.update(group_changes or {})
        group_ref = self.reference('group.json', group)
        claim = dict(schema='buildbench-old-route-claim-v1', group_id=group['group_id'],
            group_sha256=group_ref['sha256'], case_id=request['case_id'], task_id=request['task_id'],
            request_sha256=g.digest(request), stage_request=request, worker=dict(pid=os.getpid()))
        claim.update(claim_changes or {})
        claim['claim_id'] = g.digest(claim)
        claim_ref = self.reference('claim.json', claim)
        owner = self

        class Authority:
            @contextmanager
            def lease(self, *, drain=False):
                owner.assertFalse(owner.held)
                owner.held = True
                try:
                    yield self
                finally:
                    owner.held = False

            def validate_claim(self, *args):
                owner.assertTrue(owner.held)

            def snapshot(self, *args):
                owner.assertTrue(owner.held)
                return dict(period_id='period', requests=deepcopy(owner.rows), group_dispatch_allowed=True)

            def reserve(self, group_ref, claim_ref, request, intent, account, maximum):
                owner.assertTrue(owner.held)
                owner.rows[intent['id']] = dict(status='reserved', intent=deepcopy(intent),
                    reserve_cny='2.225152', max_seconds=maximum)

            def mark_sending(self, group_ref, claim_ref, identity):
                owner.assertTrue(owner.held)
                owner.rows[identity].update(status='sending', sent_at=owner.now.isoformat())

            def settle(self, group_ref, claim_ref, identity, usage, response_sha256, *, response_receipt=None):
                owner.assertTrue(owner.held)
                owner.assertEqual(g.file_reference(Path(response_receipt['path'])), response_receipt)
                owner.rows[identity].update(status='settled', usage=usage, response_sha256=response_sha256)

            def unknown(self, group_ref, claim_ref, identity):
                owner.rows[identity]['status'] = 'unknown'

            def cancel(self, group_ref, claim_ref, identity):
                owner.rows[identity]['status'] = 'canceled'

        class Legacy:
            _json_bytes = staticmethod(g.encoded)
            _parse_json = staticmethod(json.loads)
            _off_peak_interval = staticmethod(lambda now, seconds: True)

            class ChatProxy:
                _map_request = staticmethod(lambda proxy, payload: dict(payload, thinking=dict(type='disabled'), temperature=1, stream=False))
                _normalize_response = staticmethod(lambda response: response)

                @staticmethod
                def _real_send(proxy, payload, key, timeout):
                    owner.assertFalse(owner.held, 'transport entered with Native lease held')
                    owner.posts.append(payload)
                    if getattr(owner, 'fail_transport', False):
                        raise OSError('offline transport failure')
                    return SimpleNamespace(status=200, headers={}, body=g.encoded(dict(id='fixture',
                        model='deepseek-flash', usage=dict(prompt_tokens=1, completion_tokens=1,
                            total_tokens=2, prompt_cache_hit_tokens=0, prompt_cache_miss_tokens=1))))

        def account(key):
            self.assertFalse(self.held, 'account callback entered with Native lease held')
            return dict(source='authenticated_read_only_provider_api', currency='CNY', cash_cny='100',
                observed_at=self.now.isoformat(), account_identity_sha256=g.account_identity(key), model=self.model)

        return self.gateway_class(group_ref=group_ref, claim_ref=claim_ref, stage_request=request,
            authority_factory=Authority, legacy_proxy=Legacy, credential_provider=lambda: 'fixture-key',
            account_getter=account, tariff=lambda: dict(valid_until=(self.now+timedelta(hours=1)).isoformat(), rates_cny_per_m=g.RATES),
            remaining_seconds=lambda: 1200, storage_root=self.folder/'stage', period_id='period',
            model=self.model, account_identity_sha256=g.account_identity('fixture-key'), clock=lambda: self.now, **limits)

    def test_single_case_authorization_preserves_frozen_method_identity_and_both_sources(self):
        gateway = self.gateway()
        self.assertEqual(gateway._source, self.base.file_reference(BASE_PATH))
        self.assertEqual(gateway._adapter_source, self.base.file_reference(ADAPTER_PATH))
        self.assertEqual(gateway.max_requests, 2**63-1)
        self.assertEqual(gateway.max_tokens, 2**63-1)
        for name, method in self.base.OldRouteGateway.__dict__.items():
            if name != '__init__' and callable(method):
                self.assertIs(getattr(self.gateway_class, name), method, name)

    def test_frozen_send_boundary_settles_once_and_rejects_replay(self):
        gateway = self.gateway()
        self.assertEqual(gateway.handle_request(self.payload).status, 200)
        with self.assertRaises(self.base.OldRouteBlocked):
            gateway.handle_request(self.payload)
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(next(iter(self.rows.values()))['status'], 'settled')

    def test_old_unknown_is_preserved_and_failed_current_send_is_not_retried(self):
        old = dict(status='unknown', reserve_cny='2.225152', intent=dict(stage_sha256='e'*64, payload_sha256='f'*64))
        self.rows['historical-unknown'] = deepcopy(old)
        self.fail_transport = True
        gateway = self.gateway()
        with self.assertRaises(self.base.OldRouteUncertain):
            gateway.handle_request(self.payload)
        with self.assertRaises(self.base.OldRouteBlocked):
            gateway.handle_request(self.payload)
        self.assertEqual(self.rows['historical-unknown'], old)
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(sorted(row['status'] for row in self.rows.values()), ['unknown', 'unknown'])

    def test_fixed200_cannot_borrow_single_case_constructor(self):
        with self.assertRaises(self.base.OldRouteBlocked):
            self.gateway(group_changes=dict(schema='buildbench-old-route-group-authorization-v1',
                scope='new_fixed200_R1_same_authority', fixed_denominator=200, max_workers=4,
                allow_new_group_repeat_R1=True))
        self.assertFalse(self.rows or self.posts)

    def test_wrong_adapter_or_transport_source_never_reserves(self):
        for field in ('gateway_module', 'gateway_base_module'):
            with self.subTest(field=field), self.assertRaises(self.base.OldRouteBlocked):
                self.gateway(group_changes={field: dict(path='wrong', bytes=0, sha256='0'*64)})
        self.assertFalse(self.rows or self.posts)

    def test_wrong_claim_or_narrow_resource_limits_are_rejected(self):
        with self.assertRaises(self.base.OldRouteBlocked):
            self.gateway(claim_changes=dict(request_sha256='0'*64))
        with self.assertRaises(self.base.OldRouteBlocked):
            self.gateway(max_requests=30)
        with self.assertRaises(self.base.OldRouteBlocked):
            self.gateway(max_tokens=480000)
        self.assertFalse(self.rows or self.posts)

    def test_nonliteral_authorization_or_larger_group_is_rejected(self):
        changes = (dict(explicit_human_authorization=1), dict(allow_new_group_repeat_R1=1),
            dict(allow_new_group_repeat_R1=True), dict(allow_new_group_repeat_R1=0),
            dict(fixed_denominator=True), dict(max_workers=True), dict(max_workers=2),
            dict(agent_total_seconds=1201), dict(account_identity_sha256='0'*64))
        for change in changes:
            with self.subTest(change=change), self.assertRaises(self.base.OldRouteBlocked):
                self.gateway(group_changes=change)
        self.assertFalse(self.rows or self.posts)

    def test_factory_rejects_unreviewed_transport_source(self):
        path = self.folder/'unreviewed.py'
        path.write_text('class OldRouteGateway: pass\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'single_case_frozen_gateway_source_changed'):
            self.adapter.make_gateway_class(SimpleNamespace(__file__=str(path)))


if __name__ == '__main__':
    unittest.main()
