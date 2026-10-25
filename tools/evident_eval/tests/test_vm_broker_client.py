"""Explicit offline broker fixtures; no socket, credential, Agent or ledger."""
import base64
import importlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[3]
BINDING = {'session_id': 'fixture-session', 'config_sha256': '1'*64,
           'package_sha256': '2'*64, 'case_id': 'fixture-case', 'round': 1}
RESPONSE = {'status': 'completed', 'model': 'fixture-model', 'output': [],
            'usage': {'input_tokens': 10, 'output_tokens': 2}}


class FakeBroker:
    def __init__(self):
        self.calls = []
        self.fail = None
        self.complete = False

    def __call__(self, method, path, payload, timeout):
        self.calls.append((method, path, payload))
        if path == '/health':
            return {'binding': dict(BINDING), 'status': 'ready', 'expires_at': '2099-01-01T00:00:00Z'}
        if path == '/snapshot':
            return {'binding': dict(BINDING), 'records': [], 'summary': {}}
        if path == '/reserve':
            if self.fail == 'reserve':
                raise TimeoutError('fixture dropped reserve reply')
            return {'request_id': payload['request_id'], 'ticket': 'fixture-ticket-'+str(payload['request_id']), 'status': 'reserved'}
        if path == '/responses':
            if self.fail == 'responses':
                raise TimeoutError('fixture dropped model reply')
            return {'request_id': payload['request_id'], 'ticket': payload['ticket'],
                    'status': 'complete', 'response': RESPONSE}
        if path.startswith('/requests/'):
            if self.complete:
                return {'request_id': path.rsplit('/', 1)[1], 'ticket': 'fixture-ticket-1',
                        'status': 'complete', 'response': RESPONSE}
            return {'request_id': path.rsplit('/', 1)[1], 'ticket': 'fixture-ticket-1', 'status': 'unknown'}
        if path == '/settle':
            return {'ticket': payload['ticket'], 'status': 'settled'}
        raise AssertionError(path)


class RemoteBrokerClientTests(unittest.TestCase):
    def module(self):
        spec = importlib.util.find_spec('tools.evident_eval.vm_broker_client')
        self.assertIsNotNone(spec, 'guest broker client is missing')
        return importlib.import_module('tools.evident_eval.vm_broker_client')

    def client(self, rpc, **kwargs):
        mod = self.module()
        client = mod.BrokerClient('http://127.0.0.1:39871', 'fixture-token', BINDING,
                                  rpc=rpc, **kwargs)
        client.verify_health(1200)
        return client

    def test_reserve_raw_transport_settle_preserves_provider_contract(self):
        rpc = FakeBroker()
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module()
            client = self.client(rpc)
            ledger = mod.RemoteLedger(client, Path(tmp)/'rpc.json')
            ticket = ledger.reserve('0.50', 'fixture-case')
            self.assertEqual(ledger.transport(b'{"model":"fixture-model"}', 7), RESPONSE)
            ledger.settle(ticket, '0.000018', RESPONSE['usage'])
            ledger.reserve('0.50', 'fixture-case')
            reserves = [p for _, path, p in rpc.calls if path == '/reserve']
            self.assertEqual([p['request_id'] for p in reserves], ['1', '2'])
            wire = next(p for _, path, p in rpc.calls if path == '/responses')
            self.assertEqual(base64.b64decode(wire['raw_b64']), b'{"model":"fixture-model"}')
            self.assertEqual(wire['ticket'], 'fixture-ticket-1')
            self.assertEqual(wire['request_id'], '1')
            self.assertNotIn('fixture-token', (Path(tmp)/'rpc.json').read_text())

    def test_unknown_response_is_queried_once_without_resending_or_retrying(self):
        rpc = FakeBroker(); rpc.fail = 'responses'
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module()
            ledger = mod.RemoteLedger(self.client(rpc), Path(tmp)/'rpc.json')
            ledger.reserve('0.50', 'fixture-case')
            with self.assertRaises(mod.BrokerUncertain):
                ledger.transport(b'{}', 7)
            with self.assertRaises(mod.BrokerUncertain):
                ledger.reserve('0.50', 'fixture-case')
            self.assertFalse(issubclass(mod.BrokerUncertain, Exception))
            self.assertEqual(sum(path == '/responses' for _, path, _ in rpc.calls), 1)
            self.assertEqual(sum(path == '/requests/1' for _, path, _ in rpc.calls), 1)
            again = mod.RemoteLedger(self.client(rpc), Path(tmp)/'rpc.json')
            with self.assertRaises(mod.BrokerUncertain):
                again.reserve('0.50', 'fixture-case')

    def test_complete_old_response_is_replayed_after_lost_reply(self):
        rpc = FakeBroker(); rpc.fail = 'responses'; rpc.complete = True
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module()
            ledger = mod.RemoteLedger(self.client(rpc), Path(tmp)/'rpc.json')
            ledger.reserve('0.50', 'fixture-case')
            self.assertEqual(ledger.transport(b'{}', 7), RESPONSE)
            self.assertEqual(sum(path == '/responses' for _, path, _ in rpc.calls), 1)

    def test_ambiguous_reserve_persists_identity_and_never_starts_transport(self):
        rpc = FakeBroker(); rpc.fail = 'reserve'
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module(); state = Path(tmp)/'rpc.json'
            ledger = mod.RemoteLedger(self.client(rpc), state)
            with self.assertRaises(mod.BrokerUncertain):
                ledger.reserve('0.50', 'fixture-case')
            self.assertEqual(json.loads(state.read_text())['next_request_id'], 2)
            self.assertEqual(sum(path == '/reserve' for _, path, _ in rpc.calls), 1)
            self.assertFalse(any(path == '/responses' for _, path, _ in rpc.calls))

    def test_health_binding_and_loopback_refusal_precede_reservation(self):
        mod = self.module()
        for url in ('https://api.example.test', 'http://127.0.0.1:1/else',
                    'http://user@127.0.0.1:1', 'http://localhost:1'):
            with self.assertRaises(ValueError):
                mod.BrokerClient(url, 'fixture-token', BINDING, rpc=FakeBroker())
        rpc = FakeBroker()
        client = mod.BrokerClient('http://127.0.0.1:39871', 'fixture-token',
                                  {**BINDING, 'round': 2}, rpc=rpc)
        with self.assertRaises(ValueError):
            client.verify_health(1200)
        self.assertFalse(any(path == '/reserve' for _, path, _ in rpc.calls))

    def test_foreign_response_ticket_is_rejected_before_provider_receives_output(self):
        rpc = FakeBroker()
        def foreign(method, path, payload, timeout):
            value = rpc(method, path, payload, timeout)
            if path == '/responses': value['ticket'] = 'foreign-ticket'
            return value
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module(); ledger = mod.RemoteLedger(self.client(foreign), Path(tmp)/'rpc.json')
            ledger.reserve('.5', 'fixture-case')
            with self.assertRaises(mod.BrokerUncertain):
                ledger.transport(b'{}', 1)

    def test_snapshot_foreign_binding_is_rejected(self):
        rpc = FakeBroker()
        def foreign(method, path, payload, timeout):
            value = rpc(method, path, payload, timeout)
            if path == '/snapshot': value['binding'] = {**BINDING, 'round': 2}
            return value
        with self.assertRaises(ValueError):
            self.client(foreign).snapshot()

    def admitted_config(self):
        return {'package_sha256': BINDING['package_sha256'],
            'hosted_smoke_receipt': 'Z:/unavailable-host-only/smoke.json',
            'hosted_smoke_receipt_sha256': '3'*64,
            'log_archive_audit': 'Z:/unavailable-host-only/audit.json',
            'log_archive_audit_sha256': '4'*64,
            'max_build_attempts': 0, 'controlled_runtime': {'delivery_policy': 'after_delivery'},
            'vm_broker': {'url': 'http://127.0.0.1:39871', 'binding': dict(BINDING),
                          'config_binding_sha256': BINDING['config_sha256']}}

    def test_guest_path_bypass_requires_smoke_and_log_admission_from_bound_host(self):
        mod = self.module(); cfg = self.admitted_config(); rpc = FakeBroker()
        case = {'case_id': 'fixture-case', 'external_round': {'number': 1}}
        for admission in (None, {'package_sha256': '2'*64,
                'hosted_smoke_receipt_sha256': '3'*64, 'log_archive_audit_sha256': '5'*64}):
            def call(self, method, path, payload=None, timeout=30):
                value = rpc(method, path, payload, timeout)
                if admission is not None: value['host_admission'] = admission
                return value
            with patch.object(mod.BrokerClient, 'call', new=call), self.assertRaises(ValueError):
                mod.from_config(cfg, 'fixture-token', case, 1200)
        self.assertFalse(any(path == '/reserve' for _, path, _ in rpc.calls))

    def test_matching_host_admission_accepts_host_only_paths_without_reading_them(self):
        mod = self.module(); cfg = self.admitted_config(); rpc = FakeBroker()
        expected = {'package_sha256': '2'*64, 'hosted_smoke_receipt_sha256': '3'*64,
                    'log_archive_audit_sha256': '4'*64}
        def call(self, method, path, payload=None, timeout=30):
            return {**rpc(method, path, payload, timeout), 'host_admission': expected}
        with patch.object(mod.BrokerClient, 'call', new=call):
            client = mod.from_config(cfg, 'fixture-token', {'case_id': 'fixture-case',
                'external_round': {'number': 1}}, 1200)
        self.assertTrue(client.verified)


if __name__ == '__main__':
    unittest.main()
