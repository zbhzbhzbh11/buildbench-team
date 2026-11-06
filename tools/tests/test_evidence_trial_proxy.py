"""Offline transport, spend, and crash-boundary checks for the H/A/D proxy."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
from http.client import HTTPConnection
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
from threading import Event, Thread
import unittest
from urllib.parse import urlsplit

from tools import evidence_trial_proxy as bridge


RESULTS = Path(__file__).resolve().parents[4]
LEGACY = RESULTS / 'generic059-pre-evidence-controller-baseline-20261103' / 'operator_runtime'


def load_legacy():
    directory = Path(os.environ.get('BB_EVIDENCE_TRIAL_LEGACY_ROOT', LEGACY))
    if not (directory / 'generic_hosted/proxy.py').is_file():
        raise unittest.SkipTest('frozen legacy proxy source is not staged')
    sys.path.insert(0, str(directory))
    try:
        return importlib.import_module('generic_hosted.proxy')
    finally:
        sys.path.remove(str(directory))


class TrialProxyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.legacy = load_legacy()

    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[3])
        self.addCleanup(self.workspace.cleanup)
        self.root = Path(self.workspace.name) / 'bridge'
        self.now = datetime(2026, 11, 6, 11, tzinfo=timezone(timedelta(hours=8)))
        self.sent = []
        self.project_cny = '26.1'
        self.balance_cny = '40'

    def proxy(self, *, upstream=None, peak=True):
        return bridge.TrialProxy(self.root, self.legacy, lambda: self.fail('offline credential access'),
                                 lambda: self.project_cny, peak_allowed=peak,
                                 clock=lambda: self.now, upstream=upstream or self.upstream,
                                 balance=lambda: self.balance_cny)

    def upstream(self, payload, **transport):
        self.sent.append((payload, transport))
        return self.response()

    def response(self, **overrides):
        value = {'id': 'provider-request-1', 'model': 'DeepSeek-V4.1-Flash-1017',
                 'choices': [{'message': {'role': 'assistant', 'content': 'fixture'}, 'finish_reason': 'stop'}],
                 'usage': {'prompt_tokens': 100, 'completion_tokens': 20, 'total_tokens': 120,
                           'prompt_cache_hit_tokens': 60, 'prompt_cache_miss_tokens': 40}}
        return {**value, **overrides}

    def request(self, label='fixture', **overrides):
        return {'model': 'deepseek-flash', 'messages': [{'role': 'user', 'content': label}],
                'max_completion_tokens': 16000, 'stream': False, 'n': 1, **overrides}

    def test_peak_reserves_before_post_and_settles_using_cache_tokens(self):
        def observe(payload, **transport):
            ledger = json.loads(proxy.ledger_path.read_bytes())
            [intent] = ledger['intents'].values()
            self.assertEqual(intent['status'], 'reserved')
            self.assertEqual(Decimal(intent['reserve_cny']), Decimal('2.225152'))
            self.assertTrue(list((self.root / 'audit').glob('*/upstream-request.json')))
            return self.upstream(payload, **transport)

        proxy = self.proxy(upstream=observe)
        with proxy.arm('case/H', later_arms=2) as arm:
            self.assertTrue(arm.base_url.startswith('http://127.0.0.1:'))
            self.assertTrue(arm.token_file.is_file())
            response = proxy.handle_request(self.request())
        self.assertEqual(response.status, 200)
        self.assertFalse(arm.token_file.exists())
        self.assertEqual(len(self.sent), 1)
        mapped, transport = self.sent[0]
        self.assertEqual(mapped, {'model': 'deepseek-flash', 'messages': self.request()['messages'],
                                 'max_tokens': 16000, 'stream': False, 'thinking': {'type': 'disabled'},
                                 'temperature': 1})
        self.assertEqual(transport['url'], 'https://api.deepseek.com/chat/completions')
        self.assertLessEqual(transport['timeout'], 600)
        self.assertEqual(Decimal(proxy.summary()['settled_cny']), Decimal('0.0002424'))

    def test_unknown_usage_keeps_reservation_and_halts_across_reopen(self):
        proxy = self.proxy(upstream=lambda payload, **transport: self.response(usage=None))
        with proxy.arm('case/H'):
            self.assertEqual(proxy.handle_request(self.request()).status, 200)
            with self.assertRaises(bridge.TrialProxyBlocked):
                proxy.handle_request(self.request('another'))
        summary = self.proxy().summary()
        self.assertTrue(summary['halted'])
        self.assertEqual(Decimal(summary['reserved_cny']), Decimal('2.225152'))
        self.assertEqual(summary['intent_count'], 1)
        with self.assertRaises(bridge.TrialProxyBlocked), self.proxy().arm('case/A'):
            self.fail('unknown dispatch was reopened')

    def test_live_and_project_headroom_preserve_later_arms(self):
        for field in ('project_cny', 'balance_cny'):
            with self.subTest(field=field):
                original = getattr(self, field)
                setattr(self, field, '6.675455')
                proxy = self.proxy()
                with self.assertRaises(bridge.TrialProxyBlocked), proxy.arm('case/H', later_arms=2):
                    self.fail('arm entered without enough headroom for the full trio')
                self.assertEqual(proxy.summary()['intent_count'], 0)
                setattr(self, field, original)
        self.assertEqual(self.sent, [])

    def test_crossing_peak_boundary_charges_peak(self):
        self.now = self.now.replace(hour=13, minute=59, second=59)

        def crosses(payload, **transport):
            self.now += timedelta(seconds=2)
            return self.upstream(payload, **transport)

        proxy = self.proxy(upstream=crosses)
        with proxy.arm('case/H'):
            proxy.handle_request(self.request())
        self.assertEqual(Decimal(proxy.summary()['settled_cny']), Decimal('0.0002424'))

    def test_entirely_off_peak_request_settles_at_off_peak_prices(self):
        self.now = self.now.replace(hour=20)
        proxy = self.proxy()
        with proxy.arm('case/H'):
            proxy.handle_request(self.request())
        self.assertEqual(Decimal(proxy.summary()['settled_cny']), Decimal('0.0001212'))

    def test_outside_approved_rate_tier_does_not_open_an_arm(self):
        with self.assertRaises(bridge.TrialProxyBlocked), self.proxy(peak=False).arm('case/H'):
            self.fail('peak traffic opened without peak authorization')
        self.assertEqual(self.sent, [])

    def test_replay_and_request_count_are_refused_before_post(self):
        proxy = self.proxy()
        with proxy.arm('case/H'):
            proxy.handle_request(self.request('0'))
            with self.assertRaises(bridge.TrialProxyBlocked):
                proxy.handle_request(self.request('0'))
            for number in range(1, 30):
                proxy.handle_request(self.request(str(number)))
            with self.assertRaises(bridge.TrialProxyBlocked):
                proxy.handle_request(self.request('30'))
        self.assertEqual(len(self.sent), 30)
        with self.assertRaises(bridge.TrialProxyBlocked), self.proxy().arm('case/H'):
            self.fail('started arm was replayed')

    def test_case_token_preview_and_wall_deadline_precede_post(self):
        proxy = self.proxy()
        with proxy.arm('case/H'):
            with self.assertRaises(bridge.TrialProxyBlocked):
                proxy.handle_request(self.request('x' * 480000))
            self.now += timedelta(seconds=1200)
            with self.assertRaises(bridge.TrialProxyBlocked):
                proxy.handle_request(self.request())
        self.assertEqual(self.sent, [])
        self.assertEqual(proxy.summary()['intent_count'], 0)

    def test_parallel_incoming_request_does_not_dispatch(self):
        entered, release = Event(), Event()

        def wait(payload, **transport):
            entered.set()
            release.wait(5)
            return self.upstream(payload, **transport)

        proxy = self.proxy(upstream=wait)
        with proxy.arm('case/H'):
            worker = Thread(target=proxy.handle_request, args=(self.request(),))
            worker.start()
            try:
                self.assertTrue(entered.wait(5))
                with self.assertRaises(bridge.TrialProxyBlocked):
                    proxy.handle_request(self.request('parallel'))
            finally:
                release.set()
                worker.join(5)
        self.assertEqual(len(self.sent), 1)

    def test_unexpected_upstream_model_keeps_reservation(self):
        proxy = self.proxy(upstream=lambda payload, **transport: self.response(model='other-model'))
        with proxy.arm('case/H'):
            proxy.handle_request(self.request())
        self.assertTrue(proxy.summary()['halted'])
        self.assertEqual(proxy.summary()['settled_cny'], '0')

    def test_stop_during_admitted_arm_blocks_before_intent(self):
        proxy = self.proxy()
        with proxy.arm('case/H'):
            (self.root.parent / 'STOP').touch()
            with self.assertRaisesRegex(bridge.TrialProxyBlocked, 'STOP'):
                proxy.handle_request(self.request())
        with self.assertRaisesRegex(bridge.TrialProxyBlocked, 'STOP'), proxy.arm('case/A'):
            self.fail('STOP opened a new arm')
        self.assertEqual(self.sent, [])
        self.assertEqual(proxy.summary()['intent_count'], 0)

    def test_interrupted_dispatch_survives_as_unresolved_reservation(self):
        def interrupt(payload, **transport):
            raise KeyboardInterrupt()

        proxy = self.proxy(upstream=interrupt)
        with self.assertRaises(KeyboardInterrupt), proxy.arm('case/H'):
            proxy.handle_request(self.request())
        reopened = self.proxy()
        self.assertTrue(reopened.summary()['halted'])
        self.assertEqual(reopened.summary()['reserved_cny'], '2.225152')
        with self.assertRaises(bridge.TrialProxyBlocked), reopened.arm('case/A'):
            self.fail('uncertain POST was replayed')

    def test_loopback_auth_and_raw_wire_audit_redact_the_token(self):
        token = ''
        wire = b''

        def reflect(payload, **transport):
            nonlocal wire
            wire = json.dumps(self.response(choices=[{'message': {'content': token}}]), indent=2).encode()
            return self.legacy.UpstreamResponse(200, wire)

        proxy = self.proxy(upstream=reflect)
        original = json.dumps(self.request(), indent=2).encode()
        with proxy.arm('case/H') as arm:
            token = arm.token_file.read_text(encoding='ascii')
            local = urlsplit(arm.base_url)
            http = HTTPConnection(local.hostname, local.port, timeout=5)
            try:
                http.request('POST', '/v1/chat/completions', body=original)
                response = http.getresponse()
                self.assertEqual(response.status, 401)
                response.read()
                http.request('POST', '/v1/chat/completions', body=original,
                             headers={'Authorization': 'Bearer ' + token})
                response = http.getresponse()
                self.assertEqual(response.status, 200)
                returned = response.read()
            finally:
                http.close()
        [receipt_path] = (self.root / 'audit').glob('*/receipt.json')
        receipt = json.loads(receipt_path.read_bytes())
        self.assertEqual((receipt_path.parent / 'agent-request.json').read_bytes(), original)
        self.assertEqual(receipt['agent_request']['wire_sha256'], hashlib.sha256(original).hexdigest())
        self.assertEqual(receipt['response']['wire_sha256'], hashlib.sha256(wire).hexdigest())
        self.assertTrue(receipt['response']['redacted'])
        self.assertEqual(returned, wire.replace(token.encode(), b'[REDACTED]'))
        self.assertEqual((receipt_path.parent / 'upstream-response.raw').read_bytes(), returned)


if __name__ == '__main__':
    unittest.main()
