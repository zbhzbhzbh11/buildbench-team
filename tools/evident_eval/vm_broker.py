"""Authenticated loopback broker: sole host ledger, durable single-send journal.

The frozen Agent keeps its reserve/transport/settle protocol. The host verifies
the payload, performs exactly one Provider HTTP attempt and settles real usage.
An ambiguous attempt is durable unknown; neither retries nor restart resend it.
Credentials and bearer tokens exist only in host memory, never in the journal.
"""
import base64
import contextlib
import copy
import datetime
import hashlib
import hmac
import http.server
import json
import pathlib
import re
import threading
from urllib.parse import urlsplit

from . import vm_authority as authority
from .vm_account import credential_identity, official_http
from .vm_bridge import PACKAGE_SHA


MAX_BODY = 16*1024*1024


def _json(raw):
    def reject_constant(value): raise ValueError('json_nonfinite_forbidden')
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result: raise ValueError('json_duplicate_key_forbidden')
            result[key] = value
        return result
    value = json.loads(raw, parse_constant=reject_constant, object_pairs_hook=unique)
    if not isinstance(value, dict): raise ValueError('json_object_required')
    return value


def _request_id(value):
    if not isinstance(value, str) or not re.fullmatch('[1-9][0-9]{0,18}', value):
        raise ValueError('request_id_monotonic_decimal_required')
    return value


class HostBroker:
    def __init__(self, config, binding, *, token, credential, journal_path,
                 expires_at, candidate_hash, live_account=None, transport=None):
        self.config = copy.deepcopy(config)
        self.binding = copy.deepcopy(binding)
        expected_package=PACKAGE_SHA
        if config.get('experiment_mode')=='website_r1':
            from .website_r1_agent import validate as validate_agent
            validate_agent(config);expected_package=config['package_sha256']
        if (not isinstance(binding, dict) or set(binding) != {
                'session_id', 'config_sha256', 'package_sha256', 'case_id', 'round'}
                or not re.fullmatch('[0-9a-f]{32}', str(binding.get('session_id', '')))
                or binding.get('config_sha256') != authority.bound_config_sha256(config)
                or binding.get('package_sha256') != config.get('package_sha256')
                or binding.get('package_sha256') != expected_package
                or not re.fullmatch('[0-9a-f]{64}', str(binding.get('package_sha256', '')))
                or not isinstance(binding.get('case_id'), str) or not binding['case_id']
                or (config.get('case_ids') is not None and binding['case_id'] not in config['case_ids'])
                or type(binding.get('round')) is not int or not 1 <= binding['round'] <= 3
                or not re.fullmatch('[0-9a-f]{64}', str(candidate_hash))):
            raise ValueError('broker_frozen_binding_invalid')
        if transport is not None and not callable(transport):
            raise ValueError('broker_transport_must_be_trusted_callable')
        self.host_admission = {key: config.get(key) for key in (
            'package_sha256', 'hosted_smoke_receipt_sha256', 'log_archive_audit_sha256')}
        if transport is None:
            # Guest cannot dereference native Windows evidence paths. The host
            # verifies them before any ledger/model initialization and attests
            # their already config-bound identities in authenticated health.
            if config.get('frozen') is not True:
                raise ValueError('broker_production_requires_freeze')
            from . import platform_rounds as platform
            platform.require_smoke(config)
            platform.require_log_audit(config)
            platform.require_price_window(config, 1200)
        if (not isinstance(token, bytes) or len(token) < 8 or b'\r' in token or b'\n' in token
                or credential_identity(credential) != config.get('vm_authority', {}).get('credential_identity_sha256')):
            raise ValueError('broker_memory_credential_or_token_invalid')
        try: token.decode('ascii')
        except UnicodeError: raise ValueError('broker_token_ascii_required') from None
        self.token, self.credential = token, credential
        self.expires = authority._date(expires_at, 'broker_session')
        self.expires_at = self.expires.isoformat()
        self.path = pathlib.Path(journal_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.is_symlink(): raise ValueError('broker_journal_symlink_forbidden')
        self.mutex = threading.RLock()
        self.send = official_http if transport is None else transport
        self.ledger = authority.HostLedger(config, live_account=live_account)
        self.max_output = config.get('max_output_tokens')
        pricing = config.get('pricing', {})
        if pricing.get('currency') != 'CNY' or type(self.max_output) is not int or self.max_output <= 0:
            raise ValueError('broker_frozen_pricing_or_output_invalid')
        self.rates = tuple(authority._money(pricing.get(key)) for key in (
            'uncached_input_cny_per_m', 'cached_input_cny_per_m', 'output_cny_per_m'))
        if self.rates[0] <= 0 or self.rates[2] <= 0:
            raise ValueError('broker_positive_reservation_rates_required')
        self.full_binding = {'binding': self.binding, 'runner_git_sha': config['code_commit'],
            'candidate_hash': candidate_hash, 'provider': copy.deepcopy(config['provider']),
            'pricing': copy.deepcopy(pricing), 'max_output_tokens': self.max_output,
            'expires_at': self.expires_at, 'refreeze_sha256': config['vm_authority']['refreeze_sha256']}
        with self._locked():
            if not self.path.exists():
                self._save({'schema': 'evident-vm-broker-journal-v1', 'binding': self.full_binding,
                            'requests': {}, 'actual_model': None})
            state = self._state()
            changed = False
            for row in state['requests'].values():
                if row['status'] == 'sending':
                    row['status'] = 'unknown'; row['unknown_reason'] = 'host_interrupted_after_send_intent'
                    changed = True
                elif row['status'] == 'received':
                    self._finish_received(row); changed = True
            if changed: self._save(state)

    @contextlib.contextmanager
    def _locked(self):
        with self.mutex, authority.host_lock(str(self.path)+'.lock', blocking=True):
            yield

    def _state(self):
        state = authority._read(self.path, 'broker_journal')
        if (state.get('schema') != 'evident-vm-broker-journal-v1'
                or state.get('binding') != self.full_binding or not isinstance(state.get('requests'), dict)):
            raise ValueError('broker_journal_binding_invalid')
        tickets = set()
        for key, row in state['requests'].items():
            _request_id(key)
            expected_ticket = hashlib.sha256((self.binding['session_id']+':'+key).encode()).hexdigest()[:32]
            if (not isinstance(row, dict) or row.get('request_id') != key
                    or row.get('ticket') != expected_ticket or row.get('stage') != self.binding['case_id']
                    or row['ticket'] in tickets or row.get('status') not in {
                        'preparing', 'reserved', 'sending', 'received', 'complete', 'unknown'}
                    or authority._money(row.get('amount_cny')) <= 0):
                raise ValueError('broker_journal_request_invalid')
            if row['status'] in ('received','complete'):
                try:
                    raw = base64.b64decode(row['response_raw_b64'], validate=True)
                    response = _json(raw.decode('utf-8-sig'))
                    cost, usage = self._cost(response)
                    valid = (hashlib.sha256(raw).hexdigest() == row.get('response_sha256')
                        and response == row.get('response') and response.get('model') == row.get('actual_model')
                        and authority._money(row.get('cost_cny')) == cost and row.get('usage') == usage
                        and re.fullmatch('[0-9a-f]{64}', str(row.get('request_sha256',''))))
                except (ValueError, TypeError, KeyError, UnicodeError):
                    valid = False
                if not valid: raise ValueError('broker_journal_response_evidence_invalid')
            tickets.add(row['ticket'])
        return state

    def _save(self, state):
        # Defensive secret check also covers unexpected provider error echoes.
        raw = json.dumps(state, ensure_ascii=False, allow_nan=False).encode()
        if self.credential in raw or self.token in raw:
            raise ValueError('broker_secret_in_persistent_data_forbidden')
        authority._atomic(self.path, state)

    def _admit(self):
        current = authority._utcnow()
        if current >= self.expires: raise ValueError('broker_session_expired')
        pricing = self.config.get('pricing', {})
        end = pricing.get('valid_until') or pricing.get('valid_until_utc')
        if end is not None and current >= authority._date(end, 'provider_pricing'):
            raise ValueError('broker_frozen_pricing_expired')
        if self.config.get('experiment_mode')=='website_r1':
            from .model_time_gate import require_request_start
            require_request_start(self.config,now=current)

    def health(self):
        self._admit()
        return {'binding': copy.deepcopy(self.binding), 'expires_at': self.expires_at,
                'host_admission': copy.deepcopy(self.host_admission), 'status': 'ready'}

    def reserve(self, value):
        self._admit()
        request_id = _request_id(value.get('request_id'))
        amount = authority._money(value.get('amount_cny'))
        stage = value.get('stage')
        if amount <= 0 or stage != self.binding['case_id']:
            raise ValueError('broker_reservation_invalid')
        with self._locked():
            state = self._state(); row = state['requests'].get(request_id)
            if row is not None:
                if authority._money(row['amount_cny']) != amount or row['stage'] != stage:
                    raise ValueError('broker_idempotency_identity_changed')
            else:
                if any(int(key) >= int(request_id) for key in state['requests']):
                    raise ValueError('broker_request_sequence_not_monotonic')
                if any(r['status'] in ('unknown', 'sending', 'received', 'preparing')
                       for r in state['requests'].values()):
                    raise ValueError('broker_unknown_request_requires_reconciliation')
                ticket = hashlib.sha256((self.binding['session_id']+':'+request_id).encode()).hexdigest()[:32]
                row = {'request_id': request_id, 'ticket': ticket, 'amount_cny': str(amount),
                       'stage': stage, 'status': 'preparing'}
                state['requests'][request_id] = row
                self._save(state)  # Intent precedes canonical ledger write.
            if row['status'] == 'preparing':
                if row.get('known_not_sent'):raise ValueError(row['admission_error'])
                try:self.ledger.reserve(amount, stage, ticket=row['ticket'])
                except ValueError as error:
                    if str(error) in ('model_budget_insufficient','batch_model_budget_insufficient'):
                        with self.ledger.lock():
                            exists=any(r['id']==row['ticket'] for r in self.ledger.load()['records'])
                        if not exists:
                            # No reservation exists and responses() cannot send a
                            # preparing request. Preserve a proved zero-send denial.
                            row.update(known_not_sent=True,admission_error=str(error));self._save(state)
                    raise
                row['status'] = 'reserved'; self._save(state)
            return {'request_id': request_id, 'ticket': row['ticket'], 'status': 'reserved'}

    def _validated_request(self, value):
        try:
            encoded = value.get('raw_b64')
            if not isinstance(encoded, str) or len(encoded) > MAX_BODY*2: raise ValueError()
            raw = base64.b64decode(encoded, validate=True)
            if len(raw) > MAX_BODY: raise ValueError()
            payload = _json(raw.decode('utf-8'))
        except (ValueError, TypeError, UnicodeError):
            raise ValueError('broker_request_payload_invalid') from None
        if (payload.get('model') != self.config['provider']['model']
                or type(payload.get('max_output_tokens')) is not int
                or payload['max_output_tokens'] != self.max_output
                or payload.get('stream') is not False
                or payload.get('reasoning') != {'effort': 'none'}
                or not isinstance(payload.get('input'), list) or not isinstance(payload.get('tools'), list)
                or set(payload)-{'model','input','tools','max_output_tokens','stream','reasoning','tool_choice'}):
            raise ValueError('broker_payload_differs_from_frozen_provider')
        timeout = value.get('timeout_seconds')
        try:
            timeout = float(timeout)
            cap = float(self.config.get('timeout_seconds', 180))
        except (TypeError, ValueError):
            raise ValueError('broker_timeout_invalid') from None
        if isinstance(value.get('timeout_seconds'), bool) or not 0 < timeout <= cap:
            raise ValueError('broker_timeout_invalid')
        reservation = (authority.D(len(raw)+8192)*self.rates[0]
                       + authority.D(self.max_output)*self.rates[2])/1000000
        return raw, timeout, reservation

    def _cost(self, response):
        usage = response.get('usage')
        if (not isinstance(usage, dict) or not all(type(usage.get(k)) is int and usage[k] >= 0
                for k in ('input_tokens','output_tokens'))):
            raise ValueError('broker_response_usage_unknown')
        details = usage.get('input_tokens_details')
        cached = details.get('cached_tokens') if isinstance(details, dict) else None
        if type(cached) is not int or not 0 <= cached <= usage['input_tokens']: cached = 0
        cost = (authority.D(usage['input_tokens']-cached)*self.rates[0]
            + authority.D(cached)*self.rates[1]+authority.D(usage['output_tokens'])*self.rates[2])/1000000
        return cost, usage

    def _finish_received(self, row):
        self.ledger.settle(row['ticket'], row['cost_cny'], row['usage'], idempotent=True)
        row['status'] = 'complete'

    @staticmethod
    def _public(row):
        result = {k: copy.deepcopy(row[k]) for k in ('request_id','ticket','status')}
        if row['status'] in ('preparing','sending','received'): result['status'] = 'unknown'
        if row['status'] == 'complete':
            result.update(response=copy.deepcopy(row['response']), actual_model=row['actual_model'])
        return result

    def responses(self, value):
        request_id = _request_id(value.get('request_id'))
        raw, timeout, reservation = self._validated_request(value)
        digest = hashlib.sha256(raw).hexdigest()
        with self._locked():
            state = self._state(); row = state['requests'].get(request_id)
            if row is None or row['ticket'] != value.get('ticket'):
                raise ValueError('broker_request_ticket_mismatch')
            if row.get('request_sha256') not in (None, digest):
                raise ValueError('broker_idempotency_request_changed')
            if row['status'] == 'complete': return self._public(row)
            if row['status'] == 'received':
                self._finish_received(row); self._save(state); return self._public(row)
            if row['status'] != 'reserved': raise ValueError('broker_request_usage_unknown_no_resend')
            self._admit()
            if authority._money(row['amount_cny']) < reservation:
                raise ValueError('broker_request_underreserved')
            # Revalidate current authority/account before the one actual HTTP attempt.
            self.ledger.authorize_reserved(row['ticket'])
            self._admit()  # A slow account observation can cross a billing boundary.
            row.update(status='sending', request_sha256=digest,
                       http_attempt_id=hashlib.sha256((row['ticket']+':1').encode()).hexdigest()[:32],
                       sending_at=authority._utcnow().isoformat(), computed_reservation_cny=str(reservation))
            self._save(state)
            try:
                status, body = self.send('POST', self.config['provider']['endpoint'], self.credential, raw, timeout)
                if type(status) is not int or status != 200 or not isinstance(body, bytes):
                    raise ValueError('provider_http_status_unknown_usage')
                if len(body) > MAX_BODY or self.credential in body or self.token in body:
                    raise ValueError('provider_response_unsafe')
                response = _json(body.decode('utf-8-sig'))
                actual = response.get('model')
                if not isinstance(actual, str) or not actual or len(actual) > 256:
                    raise ValueError('provider_actual_model_missing')
                row['actual_model'] = actual
                if state['actual_model'] is None: state['actual_model'] = actual
                row['response_sha256'] = hashlib.sha256(body).hexdigest()
                row['response_raw_b64'] = base64.b64encode(body).decode('ascii')
                cost, usage = self._cost(response)
                row.update(status='received', response=response, cost_cny=str(cost), usage=usage)
                self._save(state)  # Response durable before canonical settle.
                self._finish_received(row)
                self._save(state)
                return self._public(row)
            except BaseException as exc:
                # A process kill can leave sending; constructor makes it unknown.
                # For ordinary interruption, never persist upstream exception text.
                if row['status'] != 'received':
                    row['status'] = 'unknown'; row['unknown_reason'] = 'provider_attempt_ambiguous_or_usage_unknown'
                self._save(state)
                if isinstance(exc, (KeyboardInterrupt, SystemExit)): raise
                raise ValueError('broker_request_usage_unknown_no_resend') from None

    def settle(self, value):
        cost = authority._money(value.get('cost_cny'))
        with self._locked():
            state = self._state()
            row = next((r for r in state['requests'].values() if r['ticket'] == value.get('ticket')), None)
            if (row is None or row['status'] != 'complete'
                    or authority._money(row['cost_cny']) != cost or row['usage'] != value.get('usage')):
                raise ValueError('broker_guest_settle_must_match_host_usage')
            self.ledger.settle(row['ticket'], cost, row['usage'], idempotent=True)
            return {'ticket': row['ticket'], 'status': 'settled'}

    def request_status(self, request_id):
        request_id = _request_id(request_id)
        with self._locked():
            state = self._state(); row = state['requests'].get(request_id)
            if row is None: raise KeyError('broker_request_not_found')
            if row['status'] == 'received':
                self._finish_received(row); self._save(state)
            return self._public(row)

    def snapshot(self):
        with self._locked():
            state = self._state()
            tickets = {r['ticket'] for r in state['requests'].values()}
            with self.ledger.lock():
                records = [r for r in self.ledger.load()['records'] if r['id'] in tickets]
            spent, held = authority._totals(records)
            return {'binding': copy.deepcopy(self.binding), 'records': records,
                'actual_model': state['actual_model'], 'summary': {'spent_cny': float(spent),
                'reserved_cny': float(held), 'http_calls': len(records)}}

    def summary(self):
        """Session-only accounting and first actual backend identity for the host."""
        value = self.snapshot()
        return {**value['summary'], 'actual_model': value['actual_model']}

    def session_records(self):
        return self.snapshot()['records']

    def server(self, address=('127.0.0.1', 0)):
        if address[0] != '127.0.0.1': raise ValueError('broker_loopback_only')
        broker = self
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args): pass

            def _reply(self, status, value):
                raw = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
                self.send_response(status); self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(raw)));self.end_headers()
                try: self.wfile.write(raw)
                except (BrokenPipeError, ConnectionResetError): pass

            def _handle(self):
                supplied = self.headers.get('Authorization', '').encode('utf-8')
                if not hmac.compare_digest(supplied, b'Bearer '+broker.token):
                    return self._reply(401, {'error':'broker_authentication_required'})
                if '?' in self.path or '#' in self.path:
                    return self._reply(400, {'error':'broker_path_invalid'})
                try:
                    if self.command == 'GET':
                        if self.path == '/health': value = broker.health()
                        elif self.path == '/snapshot': value = broker.snapshot()
                        elif re.fullmatch('/requests/[1-9][0-9]{0,18}', self.path):
                            value = broker.request_status(self.path[len('/requests/'):])
                        else: raise KeyError()
                    else:
                        length = self.headers.get('Content-Length', '')
                        if not re.fullmatch('[0-9]+', length) or not 0 < int(length) <= MAX_BODY*2:
                            raise ValueError('broker_http_body_length_invalid')
                        if self.headers.get('Transfer-Encoding'): raise ValueError('broker_http_encoding_invalid')
                        body = self.rfile.read(int(length))
                        if len(body) != int(length): raise ValueError('broker_http_body_truncated')
                        request = _json(body.decode('utf-8'))
                        handlers = {'/reserve':broker.reserve,'/responses':broker.responses,'/settle':broker.settle}
                        if self.path not in handlers: raise KeyError()
                        value = handlers[self.path](request)
                    self._reply(200, value)
                except KeyError:
                    self._reply(404, {'error':'broker_request_not_found'})
                except (ValueError, TypeError, UnicodeError):
                    # Stable sanitized error, with no raw request/response/exception.
                    self._reply(409, {'error':'broker_request_rejected_or_unknown'})

            do_GET = _handle
            do_POST = _handle
        return http.server.ThreadingHTTPServer(address, Handler)
