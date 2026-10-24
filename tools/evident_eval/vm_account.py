"""Host-only authenticated, read-only account evidence. Never looks up secrets.

The caller supplies credential bytes in memory. The default HTTP path performs
one request with redirects disabled, and never includes upstream text in errors.
An explicit configured credential profile is not a provider-issued account ID.
"""
import hashlib
import json
import pathlib
import re
import urllib.error
import urllib.request
import uuid
from urllib.parse import urlsplit

from . import vm_authority as authority
from .vm_authority import LiveAccountObservation, _atomic, _money, _utcnow


def credential_identity(credential):
    if not isinstance(credential, bytes) or not credential:
        raise ValueError('provider_credential_bytes_required')
    return hashlib.sha256(b'evident-provider-credential-v1\0'+credential).hexdigest()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def official_http(method, url, credential, data, timeout_seconds):
    """One official HTTP attempt. No proxy redirects, retries or error bodies."""
    credential_identity(credential)
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or not parsed.netloc or parsed.username
            or parsed.password or parsed.query or parsed.fragment):
        raise ValueError('official_https_endpoint_required')
    try:
        authorization = 'Bearer '+credential.decode('ascii')
        if '\r' in authorization or '\n' in authorization:
            raise ValueError('invalid_credential_encoding')
        request = urllib.request.Request(url, data=data, method=method,
            headers={'Authorization': authorization, 'Content-Type': 'application/json'})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        with opener.open(request, timeout=timeout_seconds) as response:
            return response.status, response.read(16*1024*1024+1)
    except Exception:
        raise ValueError('official_provider_http_failed') from None


def observe_account(provider, credential, evidence_dir, *, account_identity_sha256,
                    account_identity_kind='configured_credential_profile',
                    transport=None, timeout_seconds=30, ledger_path=None):
    """Observe with an optional canonical checkpoint held across both GETs.

    ledger_path is trusted host code input, never a guest-provided HTTP field.
    No ledger contents are written. The original byte-zero lock is reused.
    """
    kwargs = dict(account_identity_sha256=account_identity_sha256,
        account_identity_kind=account_identity_kind, transport=transport, timeout_seconds=timeout_seconds)
    if ledger_path is None:
        return _observe_account(provider, credential, evidence_dir, **kwargs)
    if authority.os.name != 'nt' or not authority._same_path(ledger_path, authority.CANONICAL_LEDGER):
        raise ValueError('account_checkpoint_native_canonical_ledger_required')
    path = pathlib.Path(ledger_path)
    with authority.host_lock(str(path)+'.lock', blocking=True):
        book = authority._read(path, 'account_checkpoint_ledger')
        records = book.get('records')
        if (book.get('schema') != 'evident.budget.v1' or authority._money(book.get('limit_cny')) != 200
                or not isinstance(records, list) or len(records) < authority.HISTORICAL_PREFIX_COUNT):
            raise ValueError('account_checkpoint_existing_ledger_required')
        checkpoint = {'schema': 'evident-account-ledger-checkpoint-v1', 'ledger_path': str(path.resolve()),
            'historical_prefix_count': authority.HISTORICAL_PREFIX_COUNT, 'records_count': len(records),
            'records_prefix_sha256': hashlib.sha256(json.dumps(records, sort_keys=True, separators=(',', ':'),
                ensure_ascii=False, allow_nan=False).encode()).hexdigest(),
            'settled': {row['id']: str(row['cost_cny']) for row in records[authority.HISTORICAL_PREFIX_COUNT:]
                        if row['status'] == 'settled'}}
        return _observe_account(provider, credential, evidence_dir, checkpoint=checkpoint, **kwargs)


def _observe_account(provider, credential, evidence_dir, *, account_identity_sha256,
                     account_identity_kind='configured_credential_profile',
                     transport=None, timeout_seconds=30, checkpoint=None):
    """Archive exact balance/models bytes and return a trusted typed observation.

    Injection is a trusted host code/test boundary, never read from configuration.
    Evidence is written only after both HTTP bodies pass identity and model checks.
    """
    identity = credential_identity(credential)
    if (not isinstance(provider, dict) or not provider.get('model')
            or not re.fullmatch('[0-9a-f]{64}', str(account_identity_sha256))
            or account_identity_kind != 'configured_credential_profile'):
        raise ValueError('account_profile_identity_invalid')
    endpoint = urlsplit(provider.get('endpoint', ''))
    if (endpoint.scheme != 'https' or not endpoint.netloc or endpoint.username
            or endpoint.password or endpoint.query or endpoint.fragment):
        raise ValueError('account_provider_endpoint_invalid')
    if isinstance(timeout_seconds, bool) or not 0 < float(timeout_seconds) <= 60:
        raise ValueError('account_timeout_invalid')
    origin = endpoint.scheme+'://'+endpoint.netloc
    send = transport or official_http
    raw = {}; parsed = {}; rows = []
    for kind, suffix in (('balance', '/user/balance'), ('models', '/models')):
        url = origin+suffix
        try:
            status, body = send('GET', url, credential, None, timeout_seconds)
        except Exception:
            raise ValueError('authenticated_account_http_failed') from None
        if type(status) is not int or status != 200 or not isinstance(body, bytes):
            raise ValueError('authenticated_account_http_status_invalid')
        if len(body) > 16*1024*1024 or credential in body:
            raise ValueError('account_response_unsafe')
        try:
            value = json.loads(body.decode('utf-8-sig'))
            if not isinstance(value, dict): raise ValueError()
            if kind == 'balance':
                balances = [x for x in value.get('balance_infos', [])
                            if isinstance(x, dict) and x.get('currency') == 'CNY']
                if value.get('is_available') is not True or len(balances) != 1:
                    raise ValueError()
                available = _money(balances[0].get('total_balance'))
                if available <= 0: raise ValueError()
            elif not any(isinstance(x, dict) and x.get('id') == provider['model']
                         for x in value.get('data', [])):
                raise ValueError()
        except (ValueError, TypeError, UnicodeError):
            raise ValueError('authenticated_balance_or_model_unavailable') from None
        raw[kind] = body; parsed[kind] = value
        rows.append({'kind': kind, 'url': url, 'status': 200, 'method': 'GET',
                     'redirects': 0, 'retries': 0, 'sha256': hashlib.sha256(body).hexdigest()})
    root = pathlib.Path(evidence_dir)
    if root.is_symlink(): raise ValueError('account_evidence_symlink_forbidden')
    root.mkdir(parents=True, exist_ok=True)
    observation_id = uuid.uuid4().hex
    for row in rows:
        path = root/(observation_id+'-'+row['kind']+'.json')
        with path.open('xb') as stream:
            stream.write(raw[row['kind']]); stream.flush()
            import os
            os.fsync(stream.fileno())
        row['path'] = str(path.resolve())
    value = {'schema': 'evident-account-model-balance-v1',
        'source': 'authenticated_read_only_provider_api', 'observed_at': _utcnow().isoformat(),
        'provider': provider, 'account_identity_sha256': account_identity_sha256,
        'account_identity_kind': account_identity_kind, 'credential_identity_sha256': identity,
        'balance_cny': str(available), 'model_id': provider['model'], 'responses': rows}
    if checkpoint is not None: value['ledger_checkpoint'] = checkpoint
    path = root/(observation_id+'-account.json')
    _atomic(path, value)
    return LiveAccountObservation(str(path.resolve()), hashlib.sha256(path.read_bytes()).hexdigest())
