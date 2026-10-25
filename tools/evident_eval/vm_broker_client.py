"""Guest-only RPC adapter for the unchanged frozen Responses Provider.

No model credential, ledger copy, or local budget writer belongs here. A lost
reply is reconciled by querying its old identity once, never by sending again.
"""
from __future__ import annotations

import base64
import datetime
import decimal
import json
import math
from pathlib import Path
import re
import urllib.parse
import urllib.request

from .source import save


class BrokerUncertain(BaseException):
    """Bypass the frozen Provider's Exception retry loop after uncertain RPC."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('broker_redirect_refused')


def validate_binding(binding):
    if (not isinstance(binding, dict)
            or not {'session_id', 'config_sha256', 'package_sha256', 'case_id', 'round'} <= binding.keys()
            or not isinstance(binding['session_id'], str) or not binding['session_id']
            or not isinstance(binding['case_id'], str) or not binding['case_id']
            or type(binding['round']) is not int or binding['round'] not in (1, 2, 3)
            or any(not isinstance(binding[k], str) or not re.fullmatch('[0-9a-f]{64}', binding[k])
                   for k in ('config_sha256', 'package_sha256'))):
        raise ValueError('broker_binding_invalid')
    return dict(binding)


class BrokerClient:
    def __init__(self, url, token, binding, *, rpc=None, host_admission=None):
        parsed = urllib.parse.urlsplit(url)
        if (parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', '::1')
                or parsed.username or parsed.password or parsed.path not in ('', '/')
                or parsed.query or parsed.fragment or parsed.port is None):
            raise ValueError('broker_loopback_url_required')
        if not isinstance(token, str) or not token or any(c in token for c in '\r\n'):
            raise ValueError('broker_stdin_token_required')
        self.url, self._token = url.rstrip('/'), token
        self.binding = validate_binding(binding)
        self.host_admission = None if host_admission is None else dict(host_admission)
        self._rpc = rpc
        self.verified = False
        # Ignore inherited HTTP proxies; the SSH reverse-forward is loopback.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def call(self, method, path, payload=None, timeout=30):
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError('broker_timeout_invalid')
        if self._rpc is not None:
            result = self._rpc(method, path, payload, timeout)
        else:
            raw = None if payload is None else json.dumps(payload, separators=(',', ':')).encode('utf-8')
            request = urllib.request.Request(self.url+path, data=raw, method=method,
                headers={'Authorization': 'Bearer '+self._token, 'Content-Type': 'application/json'})
            with self._opener.open(request, timeout=timeout) as response:
                data = response.read(64*1024*1024+1)
            if len(data) > 64*1024*1024:
                raise ValueError('broker_response_too_large')
            result = json.loads(data)
        if not isinstance(result, dict):
            raise ValueError('broker_response_invalid')
        return result

    def verify_health(self, seconds=0):
        self.verified = False
        health = self.call('GET', '/health')
        if health.get('status') != 'ready' or health.get('binding') != self.binding:
            raise ValueError('broker_health_binding_changed')
        if self.host_admission is not None and health.get('host_admission') != self.host_admission:
            raise ValueError('broker_host_admission_changed')
        try:
            end = datetime.datetime.fromisoformat(health['expires_at'].replace('Z', '+00:00'))
            remaining = (end-datetime.datetime.now(datetime.timezone.utc)).total_seconds()
        except (KeyError, TypeError, ValueError):
            raise ValueError('broker_health_expiry_invalid') from None
        if remaining < seconds+5:
            raise ValueError('broker_session_window_insufficient')
        self.verified = True
        self.health = health
        return health

    def snapshot(self):
        if not self.verified:
            raise ValueError('broker_health_required')
        value = self.call('GET', '/snapshot')
        if value.get('binding') != self.binding or not isinstance(value.get('records'), list):
            raise ValueError('broker_session_snapshot_invalid')
        ids = set()
        for row in value['records']:
            if (not isinstance(row, dict) or not isinstance(row.get('id'), str)
                    or row['id'] in ids or row.get('stage') != self.binding['case_id']):
                raise ValueError('broker_session_snapshot_identity_changed')
            ids.add(row['id'])
        return value


class RemoteLedger:
    """Reserve/transport/settle retain the Provider's original call contract."""
    def __init__(self, client, state_path):
        if not client.verified:
            raise ValueError('broker_health_required')
        self.client, self.path = client, Path(state_path)
        if self.path.exists():
            if self.path.is_symlink():
                raise ValueError('broker_journal_symlink')
            self.state = json.loads(self.path.read_text(encoding='utf-8'))
            if (self.state.get('binding') != client.binding
                    or type(self.state.get('next_request_id')) is not int
                    or self.state['next_request_id'] < 1):
                raise ValueError('broker_journal_binding_changed')
        else:
            self.state = {'schema': 'evident-guest-broker-journal-v1', 'binding': client.binding,
                          'next_request_id': 1, 'active': None, 'requests': []}
            self._save()

    def _save(self):
        save(self.path, self.state)

    def _old(self, active):
        try:
            value = self.client.call('GET', '/requests/'+active['request_id'])
            if str(value.get('request_id')) != active['request_id']:
                raise ValueError('broker_reconciled_request_changed')
            if active.get('ticket') is not None and value.get('ticket') != active['ticket']:
                raise ValueError('broker_reconciled_ticket_changed')
            return value
        except Exception:
            return None

    def reserve(self, amount, stage):
        active = self.state['active']
        if active is not None and active['status'] != 'settled':
            raise BrokerUncertain('broker_prior_request_requires_recovery')
        if stage != self.client.binding['case_id']:
            raise ValueError('broker_case_stage_changed')
        value = decimal.Decimal(str(amount))
        if not value.is_finite() or value <= 0:
            raise ValueError('invalid_reservation')
        active = {'request_id': str(self.state['next_request_id']), 'amount_cny': str(value),
                  'stage': stage, 'status': 'reserving'}
        self.state['next_request_id'] += 1
        self.state['active'] = active
        self.state['requests'].append(active)
        self._save()  # Identity is durable before the first request byte.
        try:
            result = self.client.call('POST', '/reserve',
                {k: active[k] for k in ('request_id', 'amount_cny', 'stage')})
        except Exception:
            result = self._old(active)
        if (not isinstance(result, dict) or str(result.get('request_id')) != active['request_id']
                or result.get('status') != 'reserved'
                or not isinstance(result.get('ticket'), str) or not result['ticket']):
            active['status'] = 'unknown'; self._save()
            raise BrokerUncertain('broker_reservation_unknown')
        active.update(ticket=result['ticket'], status='reserved'); self._save()
        return active['ticket']

    def transport(self, raw, timeout_seconds):
        active = self.state['active']
        if active is None or active['status'] != 'reserved':
            raise BrokerUncertain('broker_transport_requires_reserved_ticket')
        active['status'] = 'sending'; self._save()
        payload = {'request_id': active['request_id'], 'ticket': active['ticket'],
                   'raw_b64': base64.b64encode(raw).decode('ascii'), 'timeout_seconds': timeout_seconds}
        try:
            result = self.client.call('POST', '/responses', payload, timeout=timeout_seconds+5)
        except Exception:
            result = self._old(active)
        if (not isinstance(result, dict) or str(result.get('request_id')) != active['request_id']
                or result.get('ticket') != active['ticket'] or result.get('status') != 'complete'
                or not isinstance(result.get('response'), dict)):
            active['status'] = 'unknown'; self._save()
            raise BrokerUncertain('broker_response_unknown')
        active.update(status='received'); self._save()
        return result['response']

    def settle(self, ticket, cost, usage):
        active = self.state['active']
        if (active is None or active.get('ticket') != ticket
                or active['status'] not in ('received', 'settled')):
            raise BrokerUncertain('broker_settle_ticket_changed')
        payload = {'ticket': ticket, 'cost_cny': str(cost), 'usage': usage}
        try:
            result = self.client.call('POST', '/settle', payload)
        except Exception:
            self._old(active)  # Read the old identity; never repeat a POST.
            active['status'] = 'unknown'; self._save()
            raise BrokerUncertain('broker_settlement_unknown') from None
        if result.get('ticket') != ticket or result.get('status') != 'settled':
            active['status'] = 'unknown'; self._save()
            raise BrokerUncertain('broker_settlement_not_confirmed')
        active['status'] = 'settled'; self._save()


def from_config(config, token, case, seconds):
    """Only an exact host-attested session may bypass native ledger access."""
    settings = config['vm_broker']; binding = validate_binding(settings['binding'])
    external = case.get('external_round', {})
    if (binding['case_id'] != case['case_id'] or binding['round'] != external.get('number')
            or binding['package_sha256'] != config.get('package_sha256')
            or binding['config_sha256'] != settings.get('config_binding_sha256')
            or config['controlled_runtime'].get('delivery_policy') != 'after_delivery'
            or config.get('max_build_attempts') != 0):
        raise ValueError('broker_guest_episode_binding_changed')
    admission = {key: config.get(key) for key in (
        'package_sha256', 'hosted_smoke_receipt_sha256', 'log_archive_audit_sha256')}
    for key, value in admission.items():
        if value is not None and (not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value)):
            raise ValueError('broker_frozen_admission_hash_invalid')
    client = BrokerClient(settings['url'], token, binding, host_admission=admission)
    client.verify_health(seconds)
    return client
