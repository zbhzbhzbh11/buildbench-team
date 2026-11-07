"""Account admission fixtures: no upstream traffic, model or native ledger writes."""
import json
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
import socket
import unittest
from unittest.mock import patch

from tools import evidence_release_runner_gateway as gateway
from tools.tests import test_evidence_release_runner_gateway as fixtures


class AccountAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.GatewayTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.obj = self.fixture.make()
        self.sleeps = []
        self.obj._account_sleep = self.sleeps.append
        guard = patch.object(socket, 'create_connection', side_effect=AssertionError('upstream I/O forbidden'))
        guard.start(); self.addCleanup(guard.stop)

    def test_transient_timeout_recovers_with_bounded_backoff(self):
        calls = []
        def balance(owner, key):
            calls.append(key)
            if len(calls) < 3:
                raise TimeoutError('Bearer fixture-key provider response must never be saved')
            return '64'
        self.fixture.bridge.ChatProxy._official_get_balance = balance
        self.assertTrue(self.obj.admit('c')['allowed'])
        self.assertEqual(len(calls), 3)
        self.assertEqual(self.sleeps, [1, 2])
        self.assertEqual(self.fixture.sends, 0)
        self.assertFalse(self.fixture.budget.rows)

    def test_exhausted_transient_wait_is_account_wide_and_redacted(self):
        calls = []
        def balance(owner, key):
            calls.append(key)
            raise TimeoutError('Bearer fixture-key; cash=9999; raw provider body')
        self.fixture.bridge.ChatProxy._official_get_balance = balance
        result = self.obj.admit('c')
        self.assertEqual(len(calls), 3)
        self.assertEqual(result['code'], 'runner_account_network_timeout')
        self.assertTrue(result['retryable'])
        self.assertEqual(result['wait_scope'], 'shared_account')
        self.assertEqual(result['attempts'], 3)
        self.assertGreater(result['retry_after_seconds'], 0)
        self.assertNotIn('cash_cny', result)
        self.assertFalse((self.fixture.root/'runner-stages').exists())
        proof = result['diagnostic_ref']
        raw_proof = Path(proof['path']).read_bytes()
        self.assertEqual(proof['bytes'], len(raw_proof))
        self.assertEqual(proof['sha256'], gateway.sha(raw_proof))
        evidence = json.loads(raw_proof)
        self.assertEqual(evidence['code'], result['code'])
        raw = json.dumps(evidence)
        for secret in ['fixture-key', '9999', 'raw provider body', 'cash_cny', 'unreflected_commitments_cny']:
            self.assertNotIn(secret, raw)
        self.assertEqual(len(list((self.fixture.root/'account-admission-events').glob('*.json'))), 3)

    def test_insufficient_headroom_is_not_network_unavailable(self):
        self.fixture.balance = '40'
        result = self.obj.admit('c')
        self.assertEqual(result.get('code'), 'runner_account_insufficient_balance')
        self.assertFalse(result['retryable'])
        self.assertEqual(self.sleeps, [])
        self.assertFalse(self.fixture.budget.rows)

    def test_wrong_account_is_not_retried(self):
        self.fixture.gate.period['account_identity_sha256'] = '0' * 64
        result = self.obj.admit('c')
        self.assertEqual(result.get('code'), 'runner_account_identity_changed')
        self.assertFalse(result['retryable'])
        self.assertEqual(self.sleeps, [])

    def test_production_has_classified_read_only_balance_adapter(self):
        self.assertTrue(callable(getattr(gateway, 'official_balance', None)))

    def response(self, status=200, body=None, retry_after=None):
        class Response:
            def __init__(self):
                self.status = status
            def getheader(self, name):
                return retry_after if name == 'Retry-After' else None
            def read(self, size):
                self.requested_size = size
                return body if isinstance(body, bytes) else json.dumps(body if body is not None else {
                    'is_available': True, 'balance_infos': [{'currency': 'CNY', 'total_balance': '64'}]}).encode()
        return Response()

    def http(self, responses, *, close_error=None):
        responses = list(responses)
        calls, closed = [], []
        class Connection:
            def __init__(self, host, timeout):
                calls.append(dict(host=host, timeout=timeout))
                self.value = responses.pop(0)
            def request(self, method, path, headers):
                calls[-1].update(method=method, path=path)
            def getresponse(self):
                if isinstance(self.value, Exception):
                    raise self.value
                return self.value
            def close(self):
                closed.append(True)
                if close_error is not None:
                    raise close_error
        guard = patch.object(gateway.http.client, 'HTTPSConnection', Connection)
        guard.start(); self.addCleanup(guard.stop)
        self.obj._balance_getter = gateway.official_balance
        return calls, closed

    def test_cleanup_error_cannot_replace_401_or_retry_authentication(self):
        calls, closed = self.http([self.response(401)] * 3, close_error=OSError('fixture cleanup'))
        result = self.obj.admit('c')
        self.assertEqual(result['code'], 'runner_account_authentication_failed')
        self.assertFalse(result['retryable'])
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(closed), 1)
        self.assertEqual(self.sleeps, [])

    def test_cleanup_error_does_not_invalidate_complete_200_data(self):
        calls, closed = self.http([self.response()] * 3, close_error=OSError('fixture cleanup'))
        self.assertTrue(self.obj.admit('c')['allowed'])
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(closed), 1)
        self.assertEqual(self.sleeps, [])

    def test_http_429_and_503_retry_without_any_post(self):
        calls, closed = self.http([self.response(429, retry_after='1'),
                                   self.response(503, retry_after='2'), self.response()])
        self.assertTrue(self.obj.admit('c')['allowed'])
        self.assertEqual(self.sleeps, [1, 2])
        self.assertEqual(len(closed), 3)
        self.assertTrue(all(c['method'] == 'GET' and c['path'] == '/user/balance'
                            and c['host'] == 'api.deepseek.com' and c['timeout'] == 5 for c in calls))
        self.assertEqual(self.fixture.sends, 0)

    def test_auth_parse_and_provider_unavailable_are_distinct(self):
        cases = [(self.response(401, body=b'Bearer fixture-key'), 'runner_account_authentication_failed', False),
                 (self.response(403), 'runner_account_authentication_failed', False),
                 (self.response(200, body=b'not json'), 'runner_account_response_invalid_json', False),
                 (self.response(200, body={'is_available': True, 'balance_infos': []}),
                  'runner_account_response_invalid_amount', False)]
        for response, code, retryable in cases:
            with self.subTest(code=code):
                calls, closed = self.http([response])
                result = self.obj.admit('c')
                self.assertEqual(result['code'], code)
                self.assertEqual(result['retryable'], retryable)
                self.assertEqual(len(calls), 1)
                self.assertEqual(closed, [True])
        self.assertEqual(self.fixture.sends, 0)

    def test_server_long_throttle_defers_to_shared_wait_without_early_retry(self):
        calls, _ = self.http([self.response(429, retry_after='1200')])
        result = self.obj.admit('c')
        self.assertEqual(result['code'], 'runner_account_http_429')
        self.assertEqual(result['retry_after_seconds'], 1200)
        self.assertTrue(result['retryable'])
        self.assertEqual(self.sleeps, [])
        self.assertEqual(len(calls), 1)

    def test_http_date_throttle_is_preserved_in_shared_wait(self):
        until = datetime.now(timezone.utc)+timedelta(seconds=1200)
        calls, _ = self.http([self.response(429, retry_after=format_datetime(until, usegmt=True))])
        result = self.obj.admit('c')
        self.assertTrue(1198 <= result['retry_after_seconds'] <= 1200)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.sleeps, [])

    def test_unknown_throttle_waits_and_excessive_hint_requires_attention(self):
        for hint, code, retryable, seconds in [
                ('not an HTTP date', 'runner_account_throttle_hint_undetermined', True, 300),
                ('999999999999999999999999999999', 'runner_account_throttle_hint_out_of_bounds', False, 0)]:
            with self.subTest(hint=hint):
                calls, _ = self.http([self.response(429, retry_after=hint)])
                result = self.obj.admit('c')
                self.assertEqual(result['code'], code)
                self.assertEqual(result['retryable'], retryable)
                self.assertEqual(result['retry_after_seconds'], seconds)
                self.assertEqual(len(calls), 1)
                self.assertEqual(self.sleeps, [])

    def test_provider_unavailability_remains_recoverable_without_invented_cash(self):
        calls, _ = self.http([self.response(body={'is_available': False})] * 3)
        result = self.obj.admit('c')
        self.assertEqual(result['code'], 'runner_account_provider_unavailable')
        self.assertTrue(result['retryable'])
        self.assertEqual(len(calls), 3)
        self.assertNotIn('cash_cny', json.dumps(result))
        self.assertFalse(self.fixture.budget.rows)

    def test_5xx_exhaustion_has_bounded_attempts_and_no_stage_creation(self):
        calls, _ = self.http([self.response(502)] * 3)
        with self.assertRaises(gateway.BalanceAdmissionError) as raised:
            with self.obj.session(self.fixture.request):
                self.fail('failed GET must not admit an Agent stage')
        self.assertEqual(raised.exception.as_dict()['code'], 'runner_account_http_5xx')
        self.assertEqual(len(calls), 3)
        self.assertEqual(self.sleeps, [1, 2])
        self.assertFalse((self.fixture.root/'runner-stages').exists())
        self.assertFalse(self.fixture.budget.rows)

    def test_nonfinite_or_negative_balance_never_passes_gate(self):
        for value in ['NaN', '-1', 'Infinity', None]:
            with self.subTest(value=value):
                self.http([self.response(body={'is_available': True, 'balance_infos': [
                    {'currency': 'CNY', 'total_balance': value}]})])
                result = self.obj.admit('c')
                self.assertEqual(result['code'], 'runner_account_response_invalid_amount')
                self.assertFalse(result['retryable'])

    def test_model_metadata_failure_has_its_own_operation(self):
        calls, _ = self.http([self.response(503)] * 3)
        self.obj._verify_model = gateway.official_model_metadata
        result = self.obj.admit('c')
        self.assertEqual(result['operation'], 'model_metadata')
        self.assertTrue(all(c['path'] == '/models' for c in calls))
        self.assertEqual(result['code'], 'runner_account_http_5xx')

    def test_classified_model_and_balance_success_keep_both_get_gates(self):
        metadata = {'data': [{'id': 'deepseek-flash', 'owned_by': 'deepseek',
                              'name': 'DeepSeek-V4.1-Flash', 'context_window': 1048576,
                              'max_output_tokens': 16384}]}
        calls, _ = self.http([self.response(body=metadata), self.response()])
        self.obj._verify_model = gateway.official_model_metadata
        self.assertTrue(self.obj.admit('c')['allowed'])
        self.assertEqual([c['path'] for c in calls], ['/models', '/user/balance'])
        self.assertTrue(all(c['method'] == 'GET' for c in calls))
        self.assertFalse(self.fixture.budget.rows)

    def test_changed_model_identity_is_not_a_retryable_balance_error(self):
        calls, _ = self.http([self.response(body={'data': [{'id': 'other'}]})])
        self.obj._verify_model = gateway.official_model_metadata
        result = self.obj.admit('c')
        self.assertEqual(result['code'], 'runner_account_model_identity_changed')
        self.assertEqual(result['operation'], 'model_metadata')
        self.assertFalse(result['retryable'])
        self.assertEqual(len(calls), 1)

    def test_evidence_write_failure_does_not_become_success_or_leak_exception(self):
        self.fixture.balance = '40'
        with patch.object(gateway, '_private_write', side_effect=OSError('fixture-key must not escape')):
            result = self.obj.admit('c')
        self.assertEqual(result['code'], 'runner_account_diagnostic_write_failed')
        self.assertFalse(result['allowed'])
        self.assertNotIn('fixture-key', json.dumps(result))
        self.assertFalse(self.fixture.budget.rows)


if __name__ == '__main__':
    unittest.main()
