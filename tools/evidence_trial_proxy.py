"""Isolated DeepSeek Chat bridge for the authorized H/A/D first-round trial.

The experiment runner owns cohort admission and the Agent process deadline.
This bridge owns the single upstream transport, durable intent, and spend gate.
"""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
from http.client import HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
import json
import math
import os
from pathlib import Path
import secrets
import threading
import time


MODEL = 'deepseek-flash'
MODEL_VERSION = 'DeepSeek-V4.1-Flash-1017'
UPSTREAM_URL = 'https://api.deepseek.com/chat/completions'
LIMIT_CNY = Decimal('10')
RESERVE_CNY = Decimal('2.225152')
MAX_ARM_REQUESTS = 30
MAX_ARM_TOKENS = 480000
MAX_ARM_SECONDS = 1200
MAX_REQUEST_SECONDS = 600
MAX_BODY_BYTES = 4 * 1024 * 1024
RATES = {'peak': ('0.04', '2', '8'), 'off_peak': ('0.02', '1', '4')}


class TrialProxyBlocked(RuntimeError):
    """The trial gate declined an operation without exposing credentials."""


def _amount(value):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise TrialProxyBlocked('invalid CNY amount') from None
    if not number.is_finite() or number < 0:
        raise TrialProxyBlocked('invalid CNY amount')
    return number


def _money(number):
    return format(number.normalize(), 'f') if number else '0'


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _charge(usage, tier):
    hit, miss, output = map(Decimal, RATES[tier])
    return (hit * usage['prompt_cache_hit_tokens'] + miss * usage['prompt_cache_miss_tokens'] +
            output * usage['completion_tokens']) / Decimal(1000000)


def official_model_metadata(legacy, key):
    connection = HTTPSConnection('api.deepseek.com', timeout=30)
    try:
        connection.request('GET', '/models', headers={'Authorization': 'Bearer ' + key,
                                                       'Accept': 'application/json'})
        response = connection.getresponse()
        body = response.read(1048577)
        if response.status != 200 or len(body) > 1048576:
            raise ValueError()
        rows = [row for row in legacy._parse_json(body)['data'] if row.get('id') == MODEL]
        if len(rows) != 1 or (rows[0].get('owned_by'), rows[0].get('name'), rows[0].get('context_window')) != (
                'deepseek', 'DeepSeek-V4.1-Flash', 1048576):
            raise ValueError()
        return {field: rows[0][field] for field in ('id', 'owned_by', 'name', 'context_window', 'max_output_tokens')}
    except Exception:
        raise TrialProxyBlocked('official DeepSeek model metadata unavailable or changed') from None
    finally:
        connection.close()


class TrialProxy:
    def __init__(self, root, legacy, credential_loader, project_remaining, *, peak_allowed,
                 model_version=MODEL_VERSION, clock=None, upstream=None, balance=None, check_dispatch=None,
                 account_available=None, durable_send_intent=False):
        if type(peak_allowed) is not bool or model_version != MODEL_VERSION:
            raise TrialProxyBlocked('trial tariff or model identity is invalid')
        if (upstream is None) != (balance is None):
            raise TrialProxyBlocked('offline execution requires both transport and balance doubles')
        if legacy.UPSTREAM_URL != UPSTREAM_URL:
            raise TrialProxyBlocked('pinned transport endpoint mismatch')
        self.root = Path(root)
        self.ledger_path = self.root / 'trial-ledger.json'
        self.token_file = self.root / 'trial-proxy-token.ephemeral'
        self._lock_path = self.root / 'trial-ledger.lock'
        self._legacy = legacy
        self._money_gate = importlib.import_module(legacy.__package__ + '.money_gate')
        self._credential_loader = credential_loader
        self._project_remaining = project_remaining
        self._account_available = account_available
        self._durable_send_intent = durable_send_intent
        self._check_dispatch = check_dispatch
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._upstream = upstream
        self._balance = balance
        self._identity = {'schema': 'evidence-had-trial-ledger.1', 'limit_cny': '10',
                          'peak_allowed': peak_allowed, 'requested_model': MODEL,
                          'model_version': model_version, 'simulation_only': upstream is not None}
        self._inflight = threading.Lock()
        self._lifecycle = threading.Lock()
        self._active = None
        self._accepting = False
        self._token = None
        self.base_url = None
        with self._money_gate.locked_file(self._lock_path):
            if not self.ledger_path.exists():
                self._write({**self._identity, 'arms': {}, 'intents': {}, 'halt_reason': None})
            self._read()

    def _write(self, state):
        self._money_gate.atomic_write(self.ledger_path, self._legacy._json_bytes(state))

    def _read(self):
        try:
            state = self._legacy._parse_json(self.ledger_path.read_bytes())
            if any(state[key] != value for key, value in self._identity.items()):
                raise ValueError()
            arms, intents = state['arms'], state['intents']
            if not isinstance(arms, dict) or not isinstance(intents, dict) or len(arms) > 15:
                raise ValueError()
            if state['halt_reason'] is not None and not isinstance(state['halt_reason'], str):
                raise ValueError()
            if sum(row['status'] == 'active' for row in arms.values()) > 1:
                raise ValueError()
            for row in arms.values():
                if row['status'] not in ('active', 'ended') or type(row['later_arms']) is not int:
                    raise ValueError()
                self._legacy._aware(row['started_at'])
            pending_states = ('reserved', 'settled', 'unknown')
            if self._durable_send_intent:
                pending_states += ('sending', 'canceled')
            for row in intents.values():
                if row['arm'] not in arms or row['status'] not in pending_states:
                    raise ValueError()
                if _amount(row['reserve_cny']) != RESERVE_CNY:
                    raise ValueError()
                if row['status'] == 'settled':
                    usage = self._money_gate.valid_usage(row['usage'])
                    charge = _amount(row['actual_cny'])
                    if charge != _charge(usage, row['settlement_tier']) or charge > RESERVE_CNY:
                        raise ValueError()
            if sum(self._totals(state)) > LIMIT_CNY:
                raise ValueError()
            return state
        except (OSError, AttributeError, TypeError, ValueError, KeyError, TrialProxyBlocked,
                self._money_gate.MoneyGateError, self._legacy.ProxyBlocked):
            raise TrialProxyBlocked('trial ledger invalid or incompatible') from None

    @staticmethod
    def _totals(state):
        intents = state['intents'].values()
        settled = sum((_amount(row['actual_cny']) for row in intents if row['status'] == 'settled'), Decimal(0))
        reserved = sum((_amount(row['reserve_cny']) for row in intents
                        if row['status'] in ('reserved', 'sending', 'unknown')), Decimal(0))
        return settled, reserved

    def summary(self):
        with self._money_gate.locked_file(self._lock_path):
            state = self._read()
            settled, reserved = self._totals(state)
            reason = state['halt_reason']
            if self._active is None and reserved and reason is None:
                reason = 'unresolved_prior_intent'
            return {'limit_cny': '10', 'settled_cny': _money(settled), 'reserved_cny': _money(reserved),
                    'available_cny': _money(LIMIT_CNY - settled - reserved), 'halted': reason is not None,
                    'halt_reason': reason, 'intent_count': len(state['intents']), 'arm_count': len(state['arms'])}

    def _now(self):
        try:
            return self._legacy._aware(self._clock())
        except Exception:
            raise TrialProxyBlocked('trial clock unavailable') from None

    def _check_window(self, moment, seconds):
        if not self._identity['peak_allowed'] and not self._legacy._off_peak_interval(moment, math.ceil(seconds)):
            raise TrialProxyBlocked('requested interval requires peak authorization')

    def _check_stop(self):
        if os.path.lexists(self.root.parent / 'STOP'):
            raise TrialProxyBlocked('trial STOP is present')
        if self._check_dispatch is not None:
            self._check_dispatch()

    def _funds(self):
        key = None
        try:
            project = _amount(self._project_remaining())
            if self._upstream is not None:
                account = _amount(self._balance())
            else:
                key = self._credential_loader()
                if not isinstance(key, str) or not key or any(char.isspace() for char in key):
                    raise ValueError()
                account = _amount(self._legacy.ChatProxy._official_get_balance(self, key))
            if self._account_available is not None:
                account = _amount(self._account_available(account))
            return project, account, key
        except Exception:
            raise TrialProxyBlocked('verified project headroom or official CNY balance unavailable') from None

    def _spend_gate(self, state, project, account, later_arms):
        settled, reserved = self._totals(state)
        if state['halt_reason'] is not None or reserved:
            raise TrialProxyBlocked('trial halted or a prior intent remains unresolved')
        used = settled + reserved
        required = RESERVE_CNY * (1 + later_arms)
        if min(LIMIT_CNY - used, project - used, account) < required:
            raise TrialProxyBlocked('insufficient CNY reservation for this request and later arms')

    def _arm_gate(self, state, case_arm):
        if (case_arm in state['arms'] or len(state['arms']) >= 15 or
                any(row['status'] == 'active' for row in state['arms'].values())):
            raise TrialProxyBlocked('arm already started, another arm is active, or trial arm cap reached')

    @contextmanager
    def arm(self, case_arm, later_arms=0):
        if (not isinstance(case_arm, str) or not case_arm or len(case_arm) > 256 or
                any(ord(char) < 32 for char in case_arm) or type(later_arms) is not int or not 0 <= later_arms <= 2):
            raise TrialProxyBlocked('invalid trial arm identity or later-arm count')
        if not self._lifecycle.acquire(blocking=False):
            raise TrialProxyBlocked('another local arm is active')
        try:
            self._check_stop()
            self._check_window(self._now(), MAX_ARM_SECONDS)
            with self._money_gate.locked_file(self._lock_path):
                state = self._read()
                self._arm_gate(state, case_arm)
                self._spend_gate(state, LIMIT_CNY, LIMIT_CNY, later_arms)
            project, account, key = self._funds()
            del key
            self._check_stop()
            started = self._now()
            self._check_window(started, MAX_ARM_SECONDS)
            with self._money_gate.locked_file(self._lock_path):
                state = self._read()
                self._arm_gate(state, case_arm)
                self._spend_gate(state, project, account, later_arms)
                state['arms'][case_arm] = {'status': 'active', 'started_at': started.isoformat(),
                                           'later_arms': later_arms, 'project_headroom_cny': _money(project),
                                           'account_balance_cny': _money(account)}
                self._write(state)
            self._active = (case_arm, started, time.monotonic(), later_arms)
            try:
                with self._loopback():
                    yield self
            finally:
                # A stopped Agent may have left one already-dispatched POST.
                # Wait for its bounded result before another arm can be admitted.
                with self._inflight, self._money_gate.locked_file(self._lock_path):
                    self._active = None
                    state = self._read()
                    state['arms'][case_arm]['status'] = 'ended'
                    self._write(state)
        finally:
            self._lifecycle.release()

    def _remaining(self, moment):
        _, started, monotonic_started, _ = self._active
        elapsed = max((moment - started).total_seconds(), time.monotonic() - monotonic_started)
        remaining = min(MAX_REQUEST_SECONDS, MAX_ARM_SECONDS - elapsed)
        if remaining <= 0 or moment < started:
            raise TrialProxyBlocked('arm deadline elapsed or its clock moved backward')
        self._check_window(moment, remaining)
        return remaining

    def _request_gate(self, state, identity, intent_id, reserved_tokens):
        if intent_id in state['intents']:
            raise TrialProxyBlocked('this arm already recorded the exact upstream request')
        requests = [row for row in state['intents'].values() if row['arm'] == identity]
        used = sum(row.get('usage', {}).get('total_tokens', 0) for row in requests)
        if len(requests) >= MAX_ARM_REQUESTS or used + reserved_tokens > MAX_ARM_TOKENS:
            raise TrialProxyBlocked('arm request count or cumulative token reservation exceeded')

    def _redact(self, raw, key):
        for secret in (self._token, key):
            if secret:
                raw = raw.replace(secret.encode('utf-8'), b'[REDACTED]')
        return raw

    def _save_audit(self, directory, filename, raw, key):
        redacted = self._redact(raw, key)
        self._money_gate.atomic_write(directory / filename, redacted)
        return {'wire_sha256': _sha(raw), 'saved_sha256': _sha(redacted), 'redacted': raw != redacted}

    def _unknown(self, intent_id, reason):
        with self._money_gate.locked_file(self._lock_path):
            state = self._read()
            state['intents'][intent_id]['status'] = 'unknown'
            state['halt_reason'] = reason
            self._write(state)

    def _mark_sending(self, intent_id, moment):
        with self._money_gate.locked_file(self._lock_path):
            state = self._read()
            row = state['intents'][intent_id]
            if row['status'] != 'reserved':
                raise TrialProxyBlocked('request reservation is not open')
            row.update(status='sending', send_intent_at=moment.isoformat())
            self._write(state)

    def _cancel_before_sending(self, intent_id):
        with self._money_gate.locked_file(self._lock_path):
            state = self._read()
            row = state['intents'][intent_id]
            if row['status'] != 'reserved' or 'send_intent_at' in row:
                return False
            row.update(status='canceled', cancel_reason='no_durable_send_intent')
            self._write(state)
            return True

    def _settlement_tier(self, moment, started_monotonic):
        try:
            finished = self._now()
            elapsed = max((finished - moment).total_seconds(), time.monotonic() - started_monotonic)
            if finished >= moment and self._legacy._off_peak_interval(moment, math.ceil(elapsed)):
                return 'off_peak'
        except (TrialProxyBlocked, OverflowError):
            pass
        return 'peak'

    def _settle(self, intent_id, response, receipt, requested_output, moment, started_monotonic):
        try:
            decoded = self._legacy._parse_json(response.body)
            if (response.status != 200 or not isinstance(decoded, dict) or
                    not isinstance(decoded.get('id'), str) or not decoded['id'] or
                    decoded.get('model') not in (MODEL, self._identity['model_version'])):
                raise ValueError()
            usage = self._money_gate.valid_usage(decoded.get('usage'))
            if usage['completion_tokens'] > requested_output:
                raise ValueError()
            tier = self._settlement_tier(moment, started_monotonic)
            actual = _charge(usage, tier)
            if actual > RESERVE_CNY:
                raise ValueError()
        except (TypeError, ValueError, UnicodeError, TrialProxyBlocked, self._money_gate.MoneyGateError):
            self._unknown(intent_id, 'response_identity_or_usage_unknown')
            return
        with self._money_gate.locked_file(self._lock_path):
            state = self._read()
            record = state['intents'][intent_id]
            record.update(status='settled', actual_cny=_money(actual), usage=usage, settlement_tier=tier,
                          response_model=decoded['model'], response_wire_sha256=receipt['response']['wire_sha256'])
            used = sum(row.get('usage', {}).get('total_tokens', 0) for row in state['intents'].values()
                       if row['arm'] == record['arm'])
            if used > MAX_ARM_TOKENS:
                state['halt_reason'] = 'arm_token_limit_exceeded_in_confirmed_usage'
            self._write(state)

    def handle_request(self, payload, *, raw_agent=None):
        if not self._inflight.acquire(blocking=False):
            raise TrialProxyBlocked('only one upstream request can be in flight')
        try:
            return self._handle_request(payload, raw_agent)
        finally:
            self._inflight.release()

    def _handle_request(self, payload, raw_agent):
        if self._active is None or not self._accepting:
            raise TrialProxyBlocked('an admitted arm is required')
        self._check_stop()
        identity, _, _, later_arms = self._active
        try:
            mapped = self._legacy.ChatProxy._map_request(self, payload)
            upstream_wire = self._legacy._json_bytes(mapped)
            agent_wire = raw_agent if raw_agent is not None else self._legacy._json_bytes(payload)
        except (TypeError, ValueError, self._legacy.ProxyBlocked):
            raise TrialProxyBlocked('request does not match the frozen Chat contract') from None
        reserved_tokens = len(agent_wire) + 512 + mapped['max_tokens']
        intent_id = _sha(identity.encode('utf-8') + b'\0' + upstream_wire)
        self._remaining(self._now())
        with self._money_gate.locked_file(self._lock_path):
            state = self._read()
            self._request_gate(state, identity, intent_id, reserved_tokens)
            self._spend_gate(state, LIMIT_CNY, LIMIT_CNY, later_arms)
        project, account, key = self._funds()
        self._check_stop()
        if self._redact(upstream_wire, key) != upstream_wire:
            raise TrialProxyBlocked('request contains a bridge credential')
        moment = self._now()
        self._remaining(moment)
        with self._money_gate.locked_file(self._lock_path):
            state = self._read()
            self._request_gate(state, identity, intent_id, reserved_tokens)
            self._spend_gate(state, project, account, later_arms)
            state['intents'][intent_id] = {'arm': identity, 'status': 'reserved', 'reserve_cny': _money(RESERVE_CNY),
                                           'reserved_case_tokens': reserved_tokens, 'reserved_at': moment.isoformat(),
                                           'project_headroom_cny': _money(project), 'account_balance_cny': _money(account),
                                           'later_arms_hold_cny': _money(RESERVE_CNY * later_arms),
                                           'upstream_request_sha256': _sha(upstream_wire)}
            self._write(state)
        try:
            directory = self.root / 'audit' / intent_id
            receipt = {'intent_id': intent_id, 'arm': identity, 'requested_model': MODEL,
                       'expected_backend': self._identity['model_version'],
                       'agent_request': self._save_audit(directory, 'agent-request.json', agent_wire, key),
                       'upstream_request': self._save_audit(directory, 'upstream-request.json', upstream_wire, key)}
            moment = self._now()
            timeout = self._remaining(moment)
            receipt.update(dispatch_at=moment.isoformat(), timeout_seconds=timeout,
                           dispatch_tier='off_peak' if self._legacy._off_peak(moment) else 'peak')
            self._money_gate.atomic_write(directory / 'dispatch.json', self._legacy._json_bytes(receipt))
            self._check_stop()
            moment = self._now()
            timeout = self._remaining(moment)
            receipt.update(dispatch_at=moment.isoformat(), timeout_seconds=timeout,
                           dispatch_tier='off_peak' if self._legacy._off_peak(moment) else 'peak')
            if self._durable_send_intent:
                self._mark_sending(intent_id, moment)
            started_monotonic = time.monotonic()
            if self._upstream is None:
                response = self._legacy.ChatProxy._real_send(self, mapped, key, timeout)
            else:
                response = self._upstream(deepcopy(mapped), url=UPSTREAM_URL,
                                          headers={'Content-Type': 'application/json'}, timeout=timeout)
            response = self._legacy.ChatProxy._normalize_response(response)
            receipt.update(status=response.status, response=self._save_audit(directory, 'upstream-response.raw', response.body, key))
            self._money_gate.atomic_write(directory / 'receipt.json', self._legacy._json_bytes(receipt))
        except Exception:
            if self._durable_send_intent and self._cancel_before_sending(intent_id):
                raise TrialProxyBlocked('request canceled before any send intent') from None
            self._unknown(intent_id, 'transport_or_audit_outcome_unknown')
            raise TrialProxyBlocked('upstream outcome unknown; reservation retained') from None
        self._settle(intent_id, response, receipt, mapped['max_tokens'], moment, started_monotonic)
        return self._legacy.UpstreamResponse(response.status, self._redact(response.body, key), response.headers)

    @contextmanager
    def _loopback(self):
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _reply(self, status, body):
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Connection', 'close')
                self.end_headers()
                self.close_connection = True
                self.wfile.write(body)

            def do_POST(self):
                if self.path != '/v1/chat/completions':
                    self._reply(404, b'{"error":{"message":"unknown trial route"}}')
                    return
                expected = ('Bearer ' + token).encode('ascii')
                if not hmac.compare_digest(self.headers.get('Authorization', '').encode('utf-8'), expected):
                    self._reply(401, b'{"error":{"message":"invalid trial token"}}')
                    return
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 < length <= MAX_BODY_BYTES or self.headers.get('Transfer-Encoding'):
                        raise ValueError()
                    self.connection.settimeout(10)
                    raw = self.rfile.read(length)
                    if len(raw) != length:
                        raise ValueError()
                    payload = proxy._legacy._parse_json(raw)
                    result = proxy.handle_request(payload, raw_agent=raw)
                except (ValueError, OSError):
                    self._reply(400, b'{"error":{"message":"invalid trial request"}}')
                except TrialProxyBlocked as error:
                    self._reply(503, proxy._legacy._json_bytes({'error': {'message': str(error), 'type': 'trial_gate'}}))
                except Exception:
                    self._reply(503, b'{"error":{"message":"trial failure; inspect durable intent"}}')
                else:
                    self._reply(result.status, result.body)

        token = secrets.token_urlsafe(48)
        descriptor = os.open(self.token_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        server = worker = None
        try:
            with os.fdopen(descriptor, 'wb') as stream:
                stream.write(token.encode('ascii'))
                stream.flush()
                os.fsync(stream.fileno())
            self._token = token
            server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
            worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
            worker.start()
            self.base_url = f'http://127.0.0.1:{server.server_address[1]}/v1'
            self._accepting = True
            yield
        finally:
            self._accepting = False
            if server is not None:
                if worker is not None and worker.is_alive():
                    server.shutdown()
                    worker.join()
                server.server_close()
            self.base_url = None
            with self._inflight:
                self._token = None
                self.token_file.unlink(missing_ok=True)
