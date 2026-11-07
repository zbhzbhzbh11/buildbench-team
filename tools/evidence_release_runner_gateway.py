"""Runner200 loopback adapter for the release-owned native budget authority.

Loading this factory only checks frozen files. The successor lease is acquired
by the Runner when admitting a Case, serving a stage, or observing its receipts.
"""
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import ssl
from threading import Lock
import time
import traceback
from types import ModuleType
import sys


OWNER = 'runner200'
MODEL = 'deepseek-flash'
BACKEND = 'DeepSeek-V4.1-Flash-1017'
RESERVE = Decimal('2.225152')
RATES = {'cache_hit':'0.02', 'cache_miss':'1', 'output':'4'}
SNAPSHOT = 'buildbench-joint-incremental-budget-snapshot-v1'
STAGE = 'evidence-release-runner-stage-v1'
RESPONSE = 'evidence-release-runner-response-v1'
TARIFF_RENEWAL_USE = 'evidence-release-runner-tariff-renewal-use-v1'
USAGE = ('prompt_tokens','completion_tokens','total_tokens','prompt_cache_hit_tokens','prompt_cache_miss_tokens')
HEX = re.compile(r'[a-f0-9]{64}\Z')
ACCOUNT_GET_ATTEMPTS = 3
ACCOUNT_GET_TIMEOUT = 5
ACCOUNT_BACKOFF = (1, 2)
ACCOUNT_SHARED_RETRY_SECONDS = 30
NATIVE_LEASE_WAIT_SECONDS = 30.0
NATIVE_LEASE_BACKOFF_SECONDS = 0.01


class BalanceAdmissionError(ValueError):
    """Account-wide admission fact; never includes cash, credentials or raw responses."""

    def __init__(self, code, *, retryable=False, operation='balance', http_status=None,
                 retry_after_seconds=None, cause_type=None):
        super().__init__(code)
        self.code, self.retryable, self.operation = code, retryable, operation
        self.http_status, self.cause_type = http_status, cause_type
        self.provider_retry_after_seconds = retry_after_seconds if http_status in (429, 503) else None
        self.retry_after_seconds = retry_after_seconds if retry_after_seconds is not None else (
            ACCOUNT_SHARED_RETRY_SECONDS if retryable else 0)
        self.attempts, self.diagnostic_ref = 1, None

    def as_dict(self):
        return dict(reason=self.code, code=self.code, retryable=self.retryable,
                    retry_after_seconds=self.retry_after_seconds, wait_scope='shared_account',
                    operation=self.operation, attempts=self.attempts, diagnostic_ref=self.diagnostic_ref)


def _retry_after(value):
    # Do not shorten a valid provider throttle to the caller's normal backoff cap.
    # Unreasonably large hints require operator attention instead of an early GET.
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError('undetermined')
    text = value.strip()
    if text.isascii() and text.isdigit():
        if len(text) > 8:
            raise ValueError('out_of_bounds')
        seconds = int(text)
    else:
        try:
            until = parsedate_to_datetime(text)
            if until.tzinfo is None:
                raise ValueError()
            seconds = max(0, math.ceil((until-datetime.now(timezone.utc)).total_seconds()))
        except (ValueError, TypeError, OverflowError):
            raise ValueError('undetermined') from None
    if seconds > 365*24*60*60:
        raise ValueError('out_of_bounds')
    return seconds


def _account_json(path, key):
    """One bounded read-only GET. Retry policy belongs to the gateway, never a POST."""
    operation = 'balance' if path == '/user/balance' else 'model_metadata'
    connection = http.client.HTTPSConnection('api.deepseek.com', timeout=ACCOUNT_GET_TIMEOUT)
    try:
        connection.request('GET', path, headers={'Authorization': 'Bearer ' + key, 'Accept': 'application/json'})
        response = connection.getresponse()
        status = response.status
        if status != 200:
            hint = None
            if status in (429, 503):
                try:
                    hint = _retry_after(response.getheader('Retry-After'))
                except ValueError as error:
                    bounded = str(error) == 'out_of_bounds'
                    raise BalanceAdmissionError(
                        'runner_account_throttle_hint_out_of_bounds' if bounded
                        else 'runner_account_throttle_hint_undetermined',
                        retryable=not bounded, operation=operation, http_status=status,
                        retry_after_seconds=0 if bounded else 300) from None
            if status in (401, 403):
                code, retryable = 'runner_account_authentication_failed', False
            elif status == 429:
                code, retryable = 'runner_account_http_429', True
            elif 500 <= status <= 599:
                code, retryable = 'runner_account_http_5xx', True
            elif status == 408:
                code, retryable = 'runner_account_http_timeout', True
            else:
                code, retryable = 'runner_account_http_rejected', False
            raise BalanceAdmissionError(code, retryable=retryable, operation=operation,
                                        http_status=status, retry_after_seconds=hint if retryable else 0)
        body = response.read(1048577)
        if len(body) > 1048576:
            raise BalanceAdmissionError('runner_account_response_too_large', operation=operation)
        try:
            value = json.loads(body)
        except (ValueError, UnicodeError):
            raise BalanceAdmissionError('runner_account_response_invalid_json', operation=operation) from None
        if not isinstance(value, dict):
            raise BalanceAdmissionError('runner_account_response_invalid_schema', operation=operation)
        return value
    finally:
        # Cleanup must not replace an HTTP/auth/parse fact, or invalidate a
        # completely read 200 response and spuriously repeat this GET.
        try:
            connection.close()
        except Exception:
            pass


def official_balance(owner, key):
    value = _account_json('/user/balance', key)
    if value.get('is_available') is False:
        raise BalanceAdmissionError('runner_account_provider_unavailable', retryable=True)
    if value.get('is_available') is not True or not isinstance(value.get('balance_infos'), list):
        raise BalanceAdmissionError('runner_account_response_invalid_schema')
    try:
        rows = [row for row in value['balance_infos'] if row.get('currency') == 'CNY']
        if len(rows) != 1:
            raise ValueError()
        return _money(rows[0]['total_balance'])
    except (ValueError, TypeError, KeyError, ArithmeticError, AttributeError):
        raise BalanceAdmissionError('runner_account_response_invalid_amount') from None


def official_model_metadata(legacy, key):
    value = _account_json('/models', key)
    try:
        rows = [row for row in value['data'] if row.get('id') == MODEL]
        if len(rows) != 1 or (rows[0].get('owned_by'), rows[0].get('name'), rows[0].get('context_window')) != (
                'deepseek', 'DeepSeek-V4.1-Flash', 1048576):
            raise ValueError()
        return {field: rows[0][field] for field in ('id', 'owned_by', 'name', 'context_window', 'max_output_tokens')}
    except (ValueError, KeyError, TypeError, AttributeError):
        raise BalanceAdmissionError('runner_account_model_identity_changed', operation='model_metadata') from None


class DispatchUncertain(RuntimeError):
    """Upstream intent remains held. Recovery may only examine saved evidence."""


def need(condition, code):
    if not condition:
        raise ValueError(code)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',',':'), allow_nan=False).encode('utf-8')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(value):
    return sha(encoded(value))


def account_identity(key):
    return sha(b'evidence-release061-deepseek-credential-v1\0' + key.encode('utf-8'))


def _money(value):
    result = Decimal(str(value))
    need(result.is_finite() and result >= 0, 'invalid_account_amount')
    return result


def _private_write(path, raw):
    need(path.parent.is_dir() and not path.parent.is_symlink(), 'runner_evidence_directory_changed')
    fd = os.open(path, os.O_WRONLY | os.O_EXCL | os.O_CREAT, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    if os.name == 'posix':
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


def _read(path):
    need(path.is_file() and path.resolve() == path, 'runner_evidence_not_plain')
    return json.loads(path.read_bytes())


def _mkdir(path, *, exist_ok=False):
    need(path.parent.resolve() == path.parent, 'runner_evidence_parent_changed')
    path.mkdir(mode=0o700, exist_ok=exist_ok)
    info = path.lstat()
    need(path.resolve() == path and path.is_dir()
         and (os.name != 'posix' or (info.st_uid == os.geteuid() and not info.st_mode & 0o077)),
         'runner_evidence_directory_not_private')


class _Transaction:
    def __init__(self, gateway, request, agent_wire, upstream_wire, mapped):
        self.gateway = gateway
        self.request = request
        self.agent_wire = agent_wire
        self.upstream_wire = upstream_wire
        self.mapped = mapped
        self._key = self._account = self.intent = self.directory = self.deadline = None

    def snapshot(self):
        return self.gateway._snapshot()

    def account(self):
        self._account, self._key = self.gateway._account(self.snapshot())
        return deepcopy(self._account)

    def reserve(self, intent):
        g = self.gateway
        need(self._account is not None and self.intent is None, 'runner_request_reservation_order_changed')
        need(g._redact(self.agent_wire,self._key)==self.agent_wire
             and g._redact(self.upstream_wire,self._key)==self.upstream_wire,
             'runner_request_contains_bridge_credential')
        self.deadline = time.monotonic() + g._remaining()
        self.intent = intent
        g._budget.reserve_runner(intent['id'], account_balance_cny=self._account['cash_cny'],
                                 unreflected_commitments_cny=self._account['unreflected_commitments_cny'],
                                 max_seconds=min(600, self.deadline-time.monotonic()), intent=intent,
                                 stage_request=deepcopy(self.request))
        self.directory = g._stage_directory / intent['id']
        _mkdir(self.directory)
        _private_write(self.directory/'agent-request.json', self.agent_wire)
        _private_write(self.directory/'upstream-request.json', self.upstream_wire)
        if g._renewal_pricing_reference is not None:
            g._record_tariff_renewal(self.directory, g._stage['task_id'], intent['stage_sha256'],
                intent_id=intent['id'], observed_at=self._account['observed_at'],
                pricing_valid_until=self._account['pricing_valid_until'])

    def mark_sending(self, identity):
        need(self.intent is not None and self.intent['id'] == identity, 'runner_send_marker_identity_changed')
        g = self.gateway
        if g._renewal_pricing_reference is not None:
            expiry = g._pricing_valid_until()
            need(expiry.isoformat() == self._account['pricing_valid_until'] and g._clock_gate() < expiry,
                'runner_renewed_tariff_expired_or_changed_before_send')
        g._budget.mark_runner_sending(identity)

    def send(self):
        g = self.gateway
        identity = self.intent['id']
        row = g._budget.runner_records()[identity]
        need(row['status'] == 'sending' and isinstance(row.get('sent_at'),str), 'runner_send_marker_missing')
        try:
            g._clock_gate()
            timeout = min(g._remaining(), self.deadline-time.monotonic())
            need(timeout > 0, 'runner_request_deadline_elapsed')
            # The immutable wire has already been written and bound to the intent.
            response = g._legacy.ChatProxy._real_send(g, self.mapped, self._key, timeout)
            response = g._legacy.ChatProxy._normalize_response(response)
            completed_at = g._clock()
            saved = g._redact(response.body, self._key)
            _private_write(self.directory/'upstream-response.raw', saved)
            need(saved == response.body, 'runner_upstream_reflected_credential')
            decoded = g._legacy._parse_json(response.body)
            need(response.status == 200 and isinstance(decoded, dict) and decoded.get('model') in (MODEL,BACKEND)
                 and isinstance(decoded.get('id'),str) and decoded['id'], 'runner_response_identity_unconfirmed')
            usage = decoded.get('usage')
            need(isinstance(usage,dict) and all(type(usage.get(key)) is int and usage[key] >= 0 for key in USAGE),
                 'runner_usage_unconfirmed')
            usage = {key:usage[key] for key in USAGE}
            need(usage['prompt_tokens'] <= self.intent['input_token_upper_bound']
                 and usage['completion_tokens'] <= self.intent['output_token_limit']
                 and usage['prompt_tokens'] + usage['completion_tokens'] == usage['total_tokens']
                 and usage['prompt_cache_hit_tokens'] + usage['prompt_cache_miss_tokens'] == usage['prompt_tokens'],
                 'runner_usage_outside_bound')
            response_hash = sha(response.body)
            receipt = {'schema':RESPONSE,'intent_id':identity,'payload_sha256':self.intent['payload_sha256'],
                       'response_sha256':response_hash,'usage':usage,'sent_at':row['sent_at'],
                       'completed_at':completed_at.isoformat()}
            _private_write(self.directory/'response-receipt.json', encoded(receipt)+b'\n')
            g._budget.settle_runner(identity, usage=usage, response_sha256=response_hash)
            return response
        except Exception:
            if g._budget.runner_records()[identity]['status'] == 'sending':
                g._budget.mark_runner_unknown(identity)
            raise DispatchUncertain('runner upstream outcome unknown; full reservation retained') from None


def _parallel_claim_body(reference,roots):
    path=Path(reference.get('path',''))
    need(path.is_absolute() and path.resolve()==path and path.is_file() and not path.is_symlink()
         and any(path.is_relative_to(Path(root).resolve()) for root in roots),'parallel_claim_plain_path_required')
    raw=path.read_bytes()
    need(type(reference.get('bytes')) is int and len(raw)==reference['bytes'] and sha(raw)==reference.get('sha256'),
         'parallel_claim_reference_changed')
    value=json.loads(raw)
    need(isinstance(value,dict),'parallel_claim_object_required')
    return value


def _safe_exception_evidence(error,redact,seen=None):
    seen=set() if seen is None else seen
    if id(error) in seen:return {'type':type(error).__name__,'cycle':True}
    seen.add(id(error))
    text=str(error);code=getattr(error,'code',None)
    safe=lambda value:isinstance(value,str) and re.fullmatch(r'(?:runner|parallel|incremental|hosted|native)_[a-z0-9_]+',value) is not None
    value=dict(type=type(error).__name__,module=type(error).__module__,
        message=redact(text) if safe(text) else '[redacted arbitrary exception message]',
        code=code if type(code) is int and 100<=code<=599 else redact(code) if safe(code) else redact(text) if safe(text) else None,
        traceback=[dict(file=redact(frame.filename),line=frame.lineno,function=frame.name)
                   for frame in traceback.extract_tb(error.__traceback__)],
        suppress_context=bool(error.__suppress_context__))
    if len(seen)<8:
        if error.__cause__ is not None:value['cause']=_safe_exception_evidence(error.__cause__,redact,seen)
        if error.__context__ is not None:value['context']=_safe_exception_evidence(error.__context__,redact,seen)
    return value


class _ParallelTransaction(_Transaction):
    """One short reservation transaction, one unlocked POST, one short settlement."""
    def __init__(self,gateway,request,agent_wire,upstream_wire,mapped,account,key):
        super().__init__(gateway,request,agent_wire,upstream_wire,mapped)
        self._account,self._key=deepcopy(account),key
        self._redaction_key=key
        self.parallel_claim=deepcopy(gateway._parallel_claim)
        self._lease_context=None
        self._send_ticket=None;self._send_ticket_sha256=None;self._send_called=False
        self._send_ticket_draft=None;self._final_sending_snapshot=False;self._send_lock=Lock()
        self._issuer_host_pid=os.getpid()
        source=Path(__file__).resolve();raw=source.read_bytes()
        self._ticket_source=dict(path=str(source),bytes=len(raw),sha256=sha(raw))
        self._ticket_claim=_parallel_claim_body(self.parallel_claim,gateway.config['allowed_roots'])

    def __enter__(self):
        self._lease_context=self.gateway._lease()
        entered=False
        try:
            self._lease_context.__enter__();entered=True
            self.gateway._parallel_check(self.request)
            return self
        except BaseException:
            if entered:
                self._lease_context.__exit__(*sys.exc_info())
            self._lease_context=None
            raise

    def __exit__(self,kind,error,traceback):
        cleanup_error=None
        try:
            if error is not None:
                try:self._cleanup_locked()
                except Exception as secondary:cleanup_error=secondary
        finally:
            context=self._lease_context;self._lease_context=None
            try:context.__exit__(kind,error,traceback)
            except BaseException as exit_error:
                self._send_ticket=None;self._send_ticket_draft=None
                self._record_send_failure(error or exit_error,'authority_exit',cleanup_error)
                raise
        if error is not None:
            self._send_ticket_draft=None
            self._record_send_failure(error,'authorization_transaction',cleanup_error)
            return
        try:
            need(self._final_sending_snapshot and self._send_ticket_draft is not None,
                 'parallel_send_ticket_final_snapshot_missing')
        except Exception as issuance_error:
            self._record_send_failure(issuance_error,'ticket_issuance');raise
        # Issuance is after the original gate completed every final check and
        # the native lease exited. Evidence is persisted later without its lock.
        self._send_ticket=deepcopy(self._send_ticket_draft)
        self._send_ticket_sha256=digest(self._send_ticket)
        self._send_ticket_draft=None

    def snapshot(self):
        rows={};value=self.gateway._snapshot(capture_runner_rows=rows)
        if self._send_ticket_draft is not None:
            need(rows.get(self.intent['id'])==self._send_ticket_draft['native_row'],
                 'parallel_send_ticket_final_native_row_changed')
            self._final_sending_snapshot=True
        return value

    def account(self):
        # The authenticated cash/timestamp are never fabricated or refreshed here.
        # Recompute the conservative local obligations after acquiring the lease.
        snapshot=self.snapshot()
        self._account['unreflected_commitments_cny']=str(self.gateway._account_pending(snapshot))
        return deepcopy(self._account)

    def reserve(self,intent):
        g=self.gateway
        need(self._account is not None and self.intent is None,'runner_request_reservation_order_changed')
        need(g._redact(self.agent_wire,self._key)==self.agent_wire and g._redact(self.upstream_wire,self._key)==self.upstream_wire,
             'runner_request_contains_bridge_credential')
        self.deadline=time.monotonic()+g._remaining();self.intent=intent
        g._budget.reserve_runner(intent['id'],account_balance_cny=self._account['cash_cny'],
            unreflected_commitments_cny=self._account['unreflected_commitments_cny'],
            max_seconds=min(600,self.deadline-time.monotonic()),intent=intent,stage_request=deepcopy(self.request),
            parallel_claim=self.parallel_claim)
        self.directory=g._stage_directory/intent['id'];_mkdir(self.directory)
        _private_write(self.directory/'agent-request.json',self.agent_wire)
        _private_write(self.directory/'upstream-request.json',self.upstream_wire)
        if g._renewal_pricing_reference is not None:
            g._record_tariff_renewal(self.directory,g._stage['task_id'],intent['stage_sha256'],intent_id=intent['id'],
                observed_at=self._account['observed_at'],pricing_valid_until=self._account['pricing_valid_until'])

    def mark_sending(self,identity):
        g=self.gateway
        need(self.intent is not None and self.intent['id']==identity,'runner_send_marker_identity_changed')
        if g._renewal_pricing_reference is not None:
            expiry=g._pricing_valid_until()
            need(expiry.isoformat()==self._account['pricing_valid_until'] and g._clock_gate()<expiry,
                 'runner_renewed_tariff_expired_or_changed_before_send')
        g._budget.mark_runner_sending(identity,parallel_claim=self.parallel_claim)
        # Read the complete durable native row inside the original transaction.
        # The gate independently checks its final sending snapshot before exit.
        row=deepcopy(g._budget.runner_records()[identity])
        need(row.get('parallel_claim')==self.parallel_claim and row.get('intent')==self.intent
             and row.get('status')=='sending' and isinstance(row.get('sent_at'),str)
             and row.get('reserve_cny')==str(RESERVE)
             and type(row.get('max_seconds')) in (int,float) and 0<row['max_seconds']<=600,
             'parallel_send_ticket_native_marker_changed')
        observation={key:deepcopy(self._account[key]) for key in ('source','currency','model',
            'account_identity_sha256','observed_at','pricing_valid_until','rates_cny_per_m')}
        self._send_ticket_draft=dict(schema='buildbench-runner-send-ticket-v1',intent_id=identity,
            request_sha256=digest(self.request),payload_sha256=sha(self.upstream_wire),
            parallel_claim=deepcopy(self.parallel_claim),claim_body=deepcopy(self._ticket_claim),
            parallel_authorization=deepcopy(g._parallel_policy.reference),config_sha256=digest(g.config),
            gateway_source=deepcopy(self._ticket_source),native_row=row,
            account_sha256=digest(self._account),account_observation=observation,
            agent_wire_sha256=sha(self.agent_wire),input_token_upper_bound=self.intent['input_token_upper_bound'],
            output_token_limit=self.intent['output_token_limit'],issuer_host_pid=self._issuer_host_pid,
            issuer_worker=deepcopy(self._ticket_claim['worker']))

    def _validated_send_ticket(self):
        g=self.gateway;ticket=self._send_ticket
        need(isinstance(ticket,dict) and digest(ticket)==self._send_ticket_sha256,'parallel_send_ticket_changed')
        source=Path(__file__).resolve();raw=source.read_bytes()
        need(ticket['gateway_source']==self._ticket_source==dict(path=str(source),bytes=len(raw),sha256=sha(raw)),
             'parallel_send_ticket_source_changed')
        claim=_parallel_claim_body(self.parallel_claim,g.config['allowed_roots'])
        native_module=sys.modules.get(type(g._budget).__module__)
        identify=getattr(g._budget,'process_identity',None) or getattr(native_module,'process_identity',None)
        need(callable(identify) and ticket['issuer_host_pid']==self._issuer_host_pid==os.getpid()
             and ticket['issuer_worker']==claim['worker']==identify(), 'parallel_send_ticket_issuer_changed')
        need(ticket['schema']=='buildbench-runner-send-ticket-v1' and ticket['intent_id']==self.intent['id']
             and ticket['request_sha256']==digest(self.request)==self.intent['stage_sha256']
             and ticket['payload_sha256']==sha(self.upstream_wire)==self.intent['payload_sha256']
             and g._legacy._json_bytes(self.mapped)==self.upstream_wire
             and ticket['agent_wire_sha256']==sha(self.agent_wire)
             and ticket['input_token_upper_bound']==self.intent['input_token_upper_bound']==max(len(self.agent_wire),len(self.upstream_wire))+512
             and ticket['output_token_limit']==self.intent['output_token_limit']==self.mapped['max_tokens']
             and ticket['parallel_claim']==self.parallel_claim and ticket['claim_body']==claim
             and claim['request_sha256']==digest(self.request) and claim['task_id']==self.request['task_id']
             and ticket['parallel_authorization']==g._parallel_policy.reference
             and ticket['config_sha256']==digest(g.config) and ticket['account_sha256']==digest(self._account)
             and account_identity(self._key)==ticket['account_observation']['account_identity_sha256'],
             'parallel_send_ticket_binding_changed')
        row=ticket['native_row']
        need(row.get('parallel_claim')==self.parallel_claim and row.get('intent')==self.intent
             and row.get('status')=='sending' and isinstance(row.get('sent_at'),str),
             'parallel_send_ticket_marker_changed')
        return deepcopy(row)

    def _exception_evidence(self,error):
        redact=lambda value:self.gateway._redact(str(value).encode('utf-8',errors='replace'),self._redaction_key).decode('utf-8')
        return _safe_exception_evidence(error,redact)

    def _record_send_failure(self,error,phase,cleanup_error=None,response_status=None):
        try:
            if self.directory is None:return
            g=self.gateway
            record=dict(schema='buildbench-runner-send-failure-v1',status='failed',observed_at=g._clock().isoformat(),
                intent_id=self.intent['id'],request_sha256=digest(self.request),payload_sha256=self.intent['payload_sha256'],
                parallel_claim=deepcopy(self.parallel_claim),phase=phase,exception=self._exception_evidence(error),
                response_http_status=response_status,send_ticket_sha256=self._send_ticket_sha256,
                entered_transport=bool(getattr(self,'_entered_transport',False)),
                delivery_and_billing='undetermined',automatic_model_retry=False)
            if cleanup_error is not None:record['cleanup_error']=self._exception_evidence(cleanup_error)
            g._last_send_failure=deepcopy(record)
            try:
                path=self.directory/('send-failure-v1-'+os.urandom(16).hex()+'.json');raw=encoded(record)+b'\n'
                _private_write(path,raw)
                g._last_send_failure['diagnostic_ref']=dict(path=str(path),bytes=len(raw),sha256=sha(raw))
            except (OSError,ValueError):g._last_send_failure['diagnostic_write_failed']=True

        except Exception:
            self.gateway._last_send_failure=dict(schema='buildbench-runner-send-failure-v1',status='failed',phase=phase,
                entered_transport=bool(getattr(self,'_entered_transport',False)),diagnostic_write_failed=True,
                delivery_and_billing='undetermined',automatic_model_retry=False)

    def _cleanup_locked(self):
        if self.intent is None:return
        g=self.gateway;key=self.intent['id'];row=g._budget.runner_records().get(key,{})
        if row.get('status')=='reserved':g._budget.cancel_runner(key)
        elif row.get('status')=='sending':g._budget.mark_runner_unknown(key)

    def _send_timeout(self,row,account):
        g=self.gateway
        # Pricing validation may read evidence. Take the final time afterwards.
        expiry=g._pricing_valid_until();now=g._clock_gate()
        observed=datetime.fromisoformat(account['observed_at'])
        sent=datetime.fromisoformat(row['sent_at'])
        need(timedelta(0)<=now-sent<timedelta(seconds=row['max_seconds']), 'runner_send_marker_expired')
        need(timedelta(0)<=now-observed<=timedelta(seconds=60) and now<expiry,
             'parallel_account_observation_expired_before_send')
        timeout=min(g._remaining(),self.deadline-time.monotonic())
        need(timeout>0,'runner_request_deadline_elapsed')
        return timeout

    def send(self):
        g=self.gateway;identity=self.intent['id']
        need(self._lease_context is None,'parallel_post_requires_released_native_lease')
        need(self._send_lock.acquire(blocking=False),'parallel_send_ticket_already_consumed')
        try:
            need(not self._send_called,'parallel_send_ticket_already_consumed')
            self._send_called=True
        finally:self._send_lock.release()
        phase='ticket_validation';response_status=None
        try:
            row=self._validated_send_ticket()
            transport_wire=bytes(self.upstream_wire);transport_key=self._key
            transport_mapped=json.loads(transport_wire);transport_account=deepcopy(self._account)
            phase='ticket_persistence'
            _private_write(self.directory/'send-ticket-v1.json',encoded(dict(
                schema='buildbench-runner-send-ticket-evidence-v1',ticket=self._send_ticket,
                ticket_sha256=self._send_ticket_sha256))+b'\n')
            phase='time_and_account_gate'
            timeout=self._send_timeout(row,transport_account)
            # Both credentialed GET and model POST execute without the authority lease.
            phase='transport_entry'
            _private_write(self.directory/'transport-entry-v1.json',encoded(dict(
                schema='buildbench-runner-transport-entry-v1',intent_id=identity,request_sha256=digest(self.request),
                payload_sha256=self.intent['payload_sha256'],send_ticket_sha256=self._send_ticket_sha256,
                observed_at=g._clock().isoformat(),entered_transport=True,
                semantics='stage_boundary_only_not_proof_of_call_execution_delivery_or_billing'))+b'\n')
            phase='final_send_gate'
            need(g._legacy._json_bytes(self.mapped)==transport_wire and self._key==transport_key
                 and os.getpid()==self._issuer_host_pid,'parallel_send_ticket_transport_arguments_changed')
            timeout=self._send_timeout(row,transport_account)
            self._entered_transport=True;phase='transport'
            response=g._legacy.ChatProxy._real_send(g,transport_mapped,transport_key,timeout)
            phase='response_validation';response_status=response.status
            response=g._legacy.ChatProxy._normalize_response(response)
            completed_at=g._clock();saved=g._redact(response.body,transport_key)
            _private_write(self.directory/'upstream-response.raw',saved)
            need(saved==response.body,'runner_upstream_reflected_credential')
            decoded=g._legacy._parse_json(response.body)
            need(response.status==200 and isinstance(decoded,dict) and decoded.get('model') in (MODEL,BACKEND)
                 and isinstance(decoded.get('id'),str) and decoded['id'],'runner_response_identity_unconfirmed')
            usage=decoded.get('usage')
            need(isinstance(usage,dict) and all(type(usage.get(k)) is int and usage[k]>=0 for k in USAGE),'runner_usage_unconfirmed')
            usage={k:usage[k] for k in USAGE}
            need(usage['prompt_tokens']<=self.intent['input_token_upper_bound'] and usage['completion_tokens']<=self.intent['output_token_limit']
                 and usage['prompt_tokens']+usage['completion_tokens']==usage['total_tokens']
                 and usage['prompt_cache_hit_tokens']+usage['prompt_cache_miss_tokens']==usage['prompt_tokens'],
                 'runner_usage_outside_bound')
            response_hash=sha(response.body)
            receipt=dict(schema=RESPONSE,intent_id=identity,payload_sha256=self.intent['payload_sha256'],response_sha256=response_hash,
                usage=usage,sent_at=row['sent_at'],completed_at=completed_at.isoformat())
            _private_write(self.directory/'response-receipt.json',encoded(receipt)+b'\n')
            phase='settlement'
            with g._lease(drain=True):g._budget.settle_runner(identity,usage=usage,response_sha256=response_hash)
            g._last_send_failure=None
            return response
        except Exception as error:
            cleanup_error=None
            try:
                with g._lease(drain=True):self._cleanup_locked()
            except Exception as secondary:cleanup_error=secondary
            self._record_send_failure(error,phase,cleanup_error,response_status)
            failure=DispatchUncertain('runner upstream outcome unknown; full reservation retained')
            failure.original_error=error
            safe=RuntimeError(type(error).__name__+': see redacted stage diagnostic')
            raise failure from safe


class RunnerGateway:
    simulation = False

    def __init__(self, config, request_gate, binding, budget, legacy, credential_loader, pricing_valid_until,
                 *, freeze_sha256, clock=None, loopback=None, case_start=None, validate_request=None,
                 verify_model=None, renewal_pricing_reference=None, cohort_request_limits=None,
                 balance_getter=None, account_sleep=None, parallel_claim=None, parallel_scheduler=None, probe_only=False,
                 native_lease_clock=None, native_lease_sleep=None, native_lease_timeout_seconds=NATIVE_LEASE_WAIT_SECONDS):
        self.config = deepcopy(config)
        self.request_gate = request_gate
        self.binding = deepcopy(binding)
        self._budget, self._legacy = budget, legacy
        self._credential_loader = credential_loader
        self._verify_model = verify_model
        self._balance_getter = balance_getter
        self._account_sleep = account_sleep or time.sleep
        self._pricing_valid_until = pricing_valid_until
        self._renewal_pricing_reference = deepcopy(renewal_pricing_reference)
        self._cohort_request_limits = cohort_request_limits
        self._freeze_sha256 = freeze_sha256
        self._clock = clock or (lambda:datetime.now(timezone.utc))
        if loopback is None:
            from tools.evidence_trial_proxy import TrialProxy
            loopback = TrialProxy._loopback
        self._loopback = loopback
        self._case_start = case_start
        self._validate_request = validate_request
        self._stages = budget.root/'runner-stages'
        self._inflight = Lock()
        self._session = Lock()
        self._stage = self._stage_directory = self._started = self._monotonic = None
        self._token = self.token_file = self.base_url = None
        self._accepting = False
        self._last_account_admission=None
        need(type(native_lease_timeout_seconds) in (int,float) and math.isfinite(native_lease_timeout_seconds)
             and 0<native_lease_timeout_seconds<=NATIVE_LEASE_WAIT_SECONDS,'native_lease_wait_bound_invalid')
        self._native_lease_clock=native_lease_clock or time.monotonic
        self._native_lease_sleep=native_lease_sleep or time.sleep
        self._native_lease_timeout_seconds=float(native_lease_timeout_seconds)
        self._last_native_lease_wait=None
        self._last_send_failure=None
        self._diagnostic_key=None
        self._parallel_policy=getattr(request_gate,'parallel_admission',None)
        self._parallel_claim=deepcopy(parallel_claim)
        self._parallel_scheduler=deepcopy(parallel_scheduler)
        self._parallel_request=None
        need(type(probe_only) is bool,'parallel_probe_only_boolean_required')
        self._probe_only=probe_only
        if self._parallel_policy is None:
            need(not probe_only,'parallel_probe_only_requires_reviewed_admission')
            need(parallel_claim is None and parallel_scheduler is None,'parallel_claim_without_reviewed_admission')
        elif probe_only:
            need(parallel_claim is None and isinstance(parallel_scheduler,dict),'parallel_probe_only_central_without_claim_required')
            with self._lease(observe=True):
                self._budget.bind_parallel_claims(self._parallel_policy.reference,parallel_scheduler)
                # This native check authenticates the current registered central
                # before returning/raising its existing shared account state.
                try:self._budget.require_account_ready(parallel_claim=None)
                except Exception as error:
                    if not callable(getattr(error,'as_dict',None)) or error.as_dict().get('wait_scope')!='shared_account':raise
                    self._remember_account_admission(error)
        else:
            need(isinstance(parallel_claim,dict) and isinstance(parallel_scheduler,dict),'parallel_worker_claim_required')
            claim=_parallel_claim_body(parallel_claim,self.config['allowed_roots'])
            with self._lease(observe=True):
                self._budget.bind_parallel_claims(self._parallel_policy.reference,parallel_scheduler)
                registry=self._budget.snapshot()['parallel_claims']
                entry=registry.get(claim['claim_id'],{})
                need(entry.get('claim_ref')==parallel_claim,'parallel_claim_not_registered')
                self._parallel_request=deepcopy(entry['stage_request'])
                need(self._budget.validate_runner_claim(parallel_claim,self._parallel_request)==claim,'parallel_claim_body_changed')
                self._identity(self._parallel_request)

    def _record_handler_failure(self,error,phase):
        # This is invoked only after the failed context has released its lease.
        try:
            request=self._stage or self._parallel_request
            redact=lambda value:self._redact(str(value).encode('utf-8',errors='replace'),self._diagnostic_key).decode('utf-8')
            evidence=_safe_exception_evidence(error,redact)
            rejected=evidence.get('code') in ('runner_gateway_request_replay','parallel_send_ticket_already_consumed')
            record=dict(schema='buildbench-runner-send-failure-v1',status='rejected' if rejected else 'failed',
                phase=phase,observed_at=self._clock().isoformat(),intent_id=None,
                request_sha256=digest(request) if request else None,task_id=request.get('task_id') if request else None,
                parallel_claim=deepcopy(self._parallel_claim),exception=evidence,entered_transport=False,
                delivery_and_billing='undetermined',automatic_model_retry=False)
            self._last_send_failure=deepcopy(record)
            directory=self._stage_directory
            if directory is None:
                directory=self._budget.root/'runner-admission-events';_mkdir(directory,exist_ok=True)
            path=directory/('handler-failure-v1-'+os.urandom(16).hex()+'.json');raw=encoded(record)+b'\n'
            _private_write(path,raw)
            self._last_send_failure['diagnostic_ref']=dict(path=str(path),bytes=len(raw),sha256=sha(raw))
        except Exception:
            self._last_send_failure=dict(schema='buildbench-runner-send-failure-v1',status='failed',phase=phase,
                entered_transport=False,diagnostic_write_failed=True,delivery_and_billing='undetermined',automatic_model_retry=False)

    @property
    def last_send_failure(self):
        return deepcopy(self._last_send_failure)

    @property
    def last_native_lease_wait(self):
        return deepcopy(self._last_native_lease_wait)

    def _record_native_lease_wait(self,args,attempts,started,acquired,outcome):
        finished=self._native_lease_clock();request=self._stage or self._parallel_request
        record=dict(schema='buildbench-native-authority-contention-v1',observed_at=self._clock().isoformat(),
            experiment_id=self.config['experiment_id'],freeze_sha256=self._freeze_sha256,
            task_id=request.get('task_id') if request else None,request_sha256=digest(request) if request else None,
            parallel_claim=deepcopy(self._parallel_claim),attempts=attempts,outcome=outcome,
            limit_seconds=self._native_lease_timeout_seconds,
            wait_seconds=max(0,(acquired if acquired is not None else finished)-started),
            body_and_exit_seconds=max(0,finished-acquired) if acquired is not None else 0,
            wait_measurement='lease_entry_including_native_validation',
            total_seconds=max(0,finished-started),
            lease_mode='drain' if args.get('drain_only') else 'observe' if args.get('observe_only') else
                'reconcile' if args.get('reconcile_only') else 'writer')
        # Diagnostics are never written while holding the authority lock.
        self._last_native_lease_wait=deepcopy(record)
        try:
            directory=self._budget.root/'native-lease-events';_mkdir(directory,exist_ok=True)
            path=directory/(os.urandom(16).hex()+'.json');raw=encoded(record)+b'\n'
            _private_write(path,raw)
            self._last_native_lease_wait['diagnostic_ref']=dict(path=str(path),bytes=len(raw),sha256=sha(raw))
        except (OSError,ValueError):self._last_native_lease_wait['diagnostic_write_failed']=True

    @contextmanager
    def _parallel_lease(self,args):
        # Only known file-lock contention can wait. A single monotonic deadline
        # bounds all attempts; this never retries a GET, POST or admission error.
        started=self._native_lease_clock();deadline=started+self._native_lease_timeout_seconds
        context=None;attempts=0;acquired=None;outcome='aborted';last_busy=None
        try:
            while True:
                if last_busy is not None and self._native_lease_clock()>=deadline:
                    outcome='exhausted';raise last_busy
                attempts+=1;candidate=self._budget.lease(OWNER,**args)
                try:candidate.__enter__()
                except (ValueError,RuntimeError) as error:
                    if str(error) not in ('budget lease held by another writer','budget owner already holds a lease'):raise
                    last_busy=error
                    remaining=deadline-self._native_lease_clock()
                    if remaining<=0:
                        outcome='exhausted';raise
                    self._native_lease_sleep(min(NATIVE_LEASE_BACKOFF_SECONDS,remaining))
                else:
                    context=candidate;acquired=self._native_lease_clock();outcome='acquired';break
            try:yield
            except BaseException:
                context.__exit__(*sys.exc_info());raise
            else:context.__exit__(None,None,None)
        finally:
            if attempts>1 or outcome=='exhausted':
                self._record_native_lease_wait(args,attempts,started,acquired,outcome)

    def _lease(self, observe=False, reconcile=False, drain=False):
        args = {'successor_authorization_sha256':self.request_gate.period['successor_grant_sha256'],
                'observe_only':observe}
        if reconcile:
            args['reconcile_only'] = True
        if drain:
            need(self._parallel_policy is not None and not observe and not reconcile,'parallel_drain_only_existing_request_required')
            args['drain_only']=True
        if self._parallel_policy is not None:return self._parallel_lease(args)
        return self._budget.lease(OWNER, **args)

    def _clock_gate(self):
        return self.request_gate._clock_gate()

    def _identity(self, request):
        if self._validate_request:
            self._validate_request(request)
        cases = {r['case_id']:r['original_sha256'] for r in self.config['cases']}
        identity = request.get('task_id')
        need(request.get('experiment_id') == self.config['experiment_id']
             and request.get('case_id') in cases and request.get('original_sha256') == cases[request['case_id']]
             and request.get('freeze_sha256') == self._freeze_sha256 and request.get('agent_total_seconds') == 1200
             and type(request.get('round')) is int and 1 <= request['round'] <= 3
             and identity == digest({k:v for k,v in request.items() if k!='task_id'})[:32],
             'runner_gateway_stage_identity_changed')
        return {'schema':STAGE,'task_id':identity,'case_id':request['case_id'],'round':request['round'],
                'request_sha256':digest(request),'successor_grant_sha256':self.request_gate.period['successor_grant_sha256']}

    def _snapshot(self, capture_runner_rows=None):
        period = self.request_gate.period
        snapshot = self._budget.snapshot()
        need(snapshot['owner'] == OWNER, 'runner_gateway_authority_not_owned')
        rows = [{'id':key,'period_id':period['period_id'],'scope':'release061','status':row['status'],
                 'reservation_cny':row['reserve_cny'],'cost_cny':row.get('actual_cny')}
                for key,row in sorted(self._budget.release_records().items()) if row['status'] != 'canceled']
        runner_rows=self._budget.runner_records()
        if capture_runner_rows is not None:capture_runner_rows.update(deepcopy(runner_rows))
        for key,row in sorted(runner_rows.items()):
            original = row.get('intent')
            need(isinstance(original,dict) and original.get('id')==key, 'runner_gateway_unbound_intent')
            if row['status'] != 'canceled':
                rows.append({**original,'status':row['status'],'cost_cny':row.get('actual_cny')})
        value = {**{key:period[key] for key in ('authority_id','period_id','authority_lock','successor_grant_sha256')},
                'schema':SNAPSHOT,'owner':OWNER,'handoff_complete':True,'dispatch_enabled':True,'release_closed':True,
                'halted':snapshot['halted'],'legacy_settlements':{},'requests':rows,
                'effective_combined_cap_cny':snapshot.get('effective_combined_cap_cny','120'),
                'effective_runner_cap_cny':snapshot.get('effective_runner_cap_cny'),
                'budget_cap_amendment':snapshot.get('budget_cap_amendment'),
                'quarantined_unknown_cny':snapshot.get('quarantined_unknown_cny','0'),
                'blocking_unresolved_cny':snapshot.get('blocking_unresolved_cny','0'),
                'quarantined_unknown_intent_ids':snapshot.get('quarantined_unknown_intent_ids',[]),
                'quarantined_case_ids':snapshot.get('quarantined_case_ids',[]),
                'runner_unknown_isolations':snapshot.get('runner_unknown_isolations',{})}
        if self._parallel_policy is not None:
            for key in ('parallel_authorization','parallel_scheduler','parallel_claims','active_claimed_intent_ids',
                        'unowned_open_intent_ids','blocking_unknown_intent_ids','parallel_dispatch_allowed','parallel_blocking_reasons','parallel_account_wait'):
                need(key in snapshot,'parallel_native_classification_missing:'+key)
                value[key]=deepcopy(snapshot[key])
        return value

    def _account_diagnostic(self, error, attempt):
        error.attempts = attempt
        directory = self._budget.root/'account-admission-events'
        try:
            _mkdir(directory, exist_ok=True)
            record = dict(schema='buildbench-account-admission-diagnostic-v1',
                          observed_at=self._clock().isoformat(),
                          account_identity_sha256=self.request_gate.period['account_identity_sha256'],
                          period_id=self.request_gate.period['period_id'], code=error.code,
                          operation=error.operation, retryable=error.retryable, attempts=attempt,
                          max_attempts=ACCOUNT_GET_ATTEMPTS, retry_after_seconds=error.retry_after_seconds,
                          http_status=error.http_status, cause_type=error.cause_type,
                          model_post_sent_by_admission=False)
            path = directory/(os.urandom(16).hex()+'.json')
            raw = encoded(record)+b'\n'
            _private_write(path, raw)
            error.diagnostic_ref = dict(path=str(path), bytes=len(raw), sha256=sha(raw))
        except (OSError, ValueError):
            raise BalanceAdmissionError('runner_account_diagnostic_write_failed', operation=error.operation) from None
        return error

    def _account_read(self, operation, call):
        for attempt in range(1, ACCOUNT_GET_ATTEMPTS+1):
            self._clock_gate()
            try:
                return call()
            except BalanceAdmissionError as error:
                failure = error
            except ssl.SSLCertVerificationError:
                failure = BalanceAdmissionError('runner_account_tls_verification_failed', operation=operation)
            except TimeoutError:
                failure = BalanceAdmissionError('runner_account_network_timeout', retryable=True,
                                                operation=operation, cause_type='TimeoutError')
            except (OSError, http.client.HTTPException):
                failure = BalanceAdmissionError('runner_account_network_unavailable', retryable=True,
                                                operation=operation, cause_type='TransportError')
            except Exception:
                # Legacy/injected callbacks may have already erased the cause. Do not guess.
                failure = BalanceAdmissionError('runner_account_'+operation+'_unavailable', operation=operation)
            failure = self._account_diagnostic(failure, attempt)
            if not failure.retryable or attempt == ACCOUNT_GET_ATTEMPTS:
                raise failure from None
            hint = failure.provider_retry_after_seconds
            if hint is not None and hint > 5:
                # A long provider throttle belongs to the shared wait, not a tight GET loop.
                raise failure from None
            delay = max(ACCOUNT_BACKOFF[attempt-1], hint or 0)
            self._account_sleep(delay)

    def _account_pending(self,snapshot):
        totals=self.request_gate.totals(snapshot)
        return max(totals['legacy_open_holds'],self._budget.legacy_account_commitments())+totals['committed']

    def _account(self, snapshot):
        return self._account_with_pending(self._account_pending(snapshot))

    @property
    def last_account_admission(self):
        return deepcopy(self._last_account_admission)

    def _remember_account_admission(self,error):
        request=self._stage or self._parallel_request
        self._last_account_admission=dict(schema='buildbench-runner-account-admission-failure-v1',
            experiment_id=self.config['experiment_id'],freeze_sha256=self._freeze_sha256,
            case_id=request.get('case_id') if request else None,task_id=request.get('task_id') if request else None,
            request_sha256=digest(request) if request else None,gate=deepcopy(error.as_dict()))

    def _account_with_pending(self,pending):
        try:value=self._read_account_with_pending(pending)
        except BalanceAdmissionError as error:
            self._remember_account_admission(error)
            raise
        self._last_account_admission=None
        if self._parallel_policy is not None:self._diagnostic_key=value[1]
        return value

    def _read_account_with_pending(self,pending):
        # No independent debit proof for this period is inferred from a balance.
        # Retain current-period obligations conservatively until reconciled.
        self._clock_gate()
        try:
            key = self._credential_loader()
        except Exception:
            raise self._account_diagnostic(BalanceAdmissionError(
                'runner_account_credential_unavailable', operation='credential'), 1) from None
        if not (isinstance(key,str) and key and not any(ch.isspace() for ch in key)
                and account_identity(key) == self.request_gate.period['account_identity_sha256']):
            raise self._account_diagnostic(BalanceAdmissionError(
                'runner_account_identity_changed', operation='credential'), 1)
        if self._verify_model is not None:
            self._account_read('model_metadata', lambda:self._verify_model(self._legacy, key))
        def read_balance():
            value = (self._balance_getter or self._legacy.ChatProxy._official_get_balance)(self, key)
            try:
                return _money(value)
            except (ValueError, TypeError, ArithmeticError):
                raise BalanceAdmissionError('runner_account_response_invalid_amount') from None
        cash = self._account_read('balance', read_balance)
        observed = self._clock_gate()
        expires = self._pricing_valid_until()
        need(observed < expires, 'runner_account_pricing_expired')
        if cash < pending+RESERVE:
            raise self._account_diagnostic(BalanceAdmissionError('runner_account_insufficient_balance'), 1)
        return ({'source':'authenticated_read_only_provider_api','currency':'CNY','model':self.config['model'],
                 'account_identity_sha256':self.request_gate.period['account_identity_sha256'],
                 'observed_at':observed.isoformat(),'pricing_valid_until':expires.isoformat(),'rates_cny_per_m':RATES,
                 'cash_cny':str(cash),'unreflected_commitments_cny':str(pending)},key)

    def _require_quiescent(self):
        snapshot = self._snapshot()
        self.request_gate.totals(snapshot)
        need(not snapshot['halted'], 'runner_gateway_unresolved_native_intent')
        if self._stages.exists():
            for directory in self._stages.iterdir():
                opened = _read(directory/'stage.json')
                need(_read(directory/'closed.json') == opened, 'runner_gateway_previous_stage_not_closed')
        return snapshot

    @contextmanager
    def tariff_activation_guard(self):
        """Hold the original native lease while the operator records an idle activation."""
        with self._lease(observe=True):
            self._require_quiescent()
            yield

    def _require_renewal_window(self, now):
        margin = self.config['model_time_gate']['case_margin_seconds']
        need(now + timedelta(seconds=1200 + margin) <= self._pricing_valid_until(),
             'runner_renewed_tariff_window_too_short')

    def _ready(self, *, account=False):
        now = self._clock_gate()
        if self._case_start:
            self._case_start(now)
        if self._renewal_pricing_reference is not None:
            self._require_renewal_window(now)
        snapshot = self._require_quiescent()
        if account:
            self._account(snapshot)
            if self._renewal_pricing_reference is not None:
                now = self._clock_gate()
                if self._case_start:
                    self._case_start(now)
                self._require_renewal_window(now)
        return now

    def _record_tariff_renewal(self, directory, task_id, request_sha256, **details):
        proof = {'schema': TARIFF_RENEWAL_USE, 'task_id': task_id, 'request_sha256': request_sha256,
                 'pricing_receipt': self._renewal_pricing_reference, **details}
        _private_write(directory/'tariff-renewal.json', encoded(proof)+b'\n')

    def _parallel_check(self,request):
        need(not self._probe_only,'parallel_probe_only_cannot_dispatch')
        need(self._parallel_policy is not None and request==self._parallel_request,'parallel_stage_request_changed')
        self._budget.validate_runner_claim(self._parallel_claim,request)
        self._budget.require_account_ready(parallel_claim=self._parallel_claim)
        snapshot=self._snapshot()
        need(snapshot.get('parallel_dispatch_allowed') is True,'parallel_native_dispatch_blocked')
        self._parallel_policy.check_snapshot(snapshot,request,self._parallel_claim)
        return snapshot

    def _parallel_account(self,request,*,starting=False,probe_only=False):
        need(not probe_only or (self._probe_only and request is None),'parallel_probe_only_mode_required')
        now=self._clock_gate()
        if starting:
            if self._case_start:self._case_start(now)
            if self._renewal_pricing_reference is not None:self._require_renewal_window(now)
        probe=None
        try:
            with self._lease():
                if not probe_only:self._budget.validate_runner_claim(self._parallel_claim,request)
                snapshot=self._snapshot()
                if not probe_only:
                    need(not snapshot.get('unowned_open_intent_ids') and not snapshot.get('blocking_unknown_intent_ids'),
                         'parallel_unknown_or_unowned_blocks')
                pending=self._account_pending(snapshot)
                probe=self._budget.begin_account_probe(parallel_claim=self._parallel_claim)
            try:
                account,key=self._account_with_pending(pending)
            except BalanceAdmissionError as error:
                # Only a new, classified GET/credential/model failure increments
                # the shared epoch. Existing native waits are never re-recorded.
                with self._lease():
                    self._budget.record_account_wait(error.as_dict(),parallel_claim=self._parallel_claim,probe_id=probe['probe_id'])
                probe=None
                raise
            with self._lease():
                resumed=self._budget.resume_account(probe['epoch'],account,parallel_claim=self._parallel_claim,probe_id=probe['probe_id'])
                probe=None
                if probe_only:
                    if resumed.get('ready') is not True:
                        try:self._budget.require_account_ready(parallel_claim=None)
                        except Exception as error:
                            if not callable(getattr(error,'as_dict',None)) or error.as_dict().get('wait_scope')!='shared_account':raise
                            self._remember_account_admission(error)
                else:
                    if resumed.get('ready') is not True:
                        self._budget.require_account_ready(parallel_claim=self._parallel_claim)
                        need(False,'parallel_account_probe_not_resumed')
                    self._parallel_check(request)
        except Exception as error:
            if callable(getattr(error,'as_dict',None)):self._remember_account_admission(error)
            raise
        finally:
            if probe is not None:
                # Local expiry/validation failures consume only this GET token;
                # cleanup cannot clear a shared pause or replace the main error.
                try:
                    with self._lease():
                        self._budget.cancel_account_probe(probe['probe_id'],parallel_claim=self._parallel_claim)
                except Exception:pass
        now=self._clock_gate()
        if starting:
            if self._case_start:self._case_start(now)
            if self._renewal_pricing_reference is not None:self._require_renewal_window(now)
        return (account,key,resumed) if probe_only else (account,key)

    def probe_account_ready(self):
        """Central GET-only recovery; no worker claim, stage, intent or POST."""
        need(self._probe_only and self._parallel_policy is not None,'parallel_probe_only_mode_required')
        account,_,resumed=self._parallel_account(None,probe_only=True)
        return {**deepcopy(resumed),'account':deepcopy(account)}

    def _parallel_admit(self,case_id):
        try:
            need(self._parallel_request['case_id']==case_id,'parallel_claim_case_changed')
            account,_=self._parallel_account(self._parallel_request,starting=True)
            with self._lease(observe=True):
                snapshot=self._parallel_check(self._parallel_request)
                need(_money(account['cash_cny'])>=self._account_pending(snapshot)+RESERVE,'parallel_latest_cash_headroom_insufficient')
        except BalanceAdmissionError as error:
            self._record_handler_failure(error,'case_admission')
            return {'allowed':False,**error.as_dict()}
        except (ValueError,RuntimeError,OSError,KeyError,ArithmeticError) as error:
            self._record_handler_failure(error,'case_admission')
            if callable(getattr(error,'as_dict',None)):
                self._remember_account_admission(error)
                return dict(allowed=False,**error.as_dict())
            return dict(allowed=False,reason=str(error))
        if (self._last_send_failure or {}).get('phase')=='case_admission':self._last_send_failure=None
        return dict(allowed=True,reason='native_parallel_claim_and_same_account_admitted')

    @contextmanager
    def _parallel_session(self,request):
        stage=self._identity(request)
        need(request==self._parallel_request,'parallel_claim_stage_changed')
        need(self._session.acquire(blocking=False),'runner_gateway_already_serving_stage')
        try:
            account,_=self._parallel_account(request,starting=True)
            with self._lease():
                snapshot=self._parallel_check(request)
                need(_money(account['cash_cny'])>=self._account_pending(snapshot)+RESERVE,'parallel_latest_cash_headroom_insufficient')
                _mkdir(self._stages,exist_ok=True);directory=self._stages/stage['task_id']
                need(not os.path.lexists(directory),'runner_gateway_stage_already_started')
                _mkdir(directory);_private_write(directory/'stage.json',encoded(stage)+b'\n')
                if self._renewal_pricing_reference is not None:
                    self._record_tariff_renewal(directory,stage['task_id'],stage['request_sha256'],admitted_at=self._clock().isoformat())
            self._stage,self._stage_directory=deepcopy(request),directory
            self._started,self._monotonic=self._clock(),time.monotonic();self.token_file=directory/'loopback-token.ephemeral'
            try:
                with self._loopback(self):
                    yield dict(task_id=stage['task_id'],request_sha256=stage['request_sha256'],base_url=self.base_url,token_file=str(self.token_file))
            finally:
                with self._inflight:self._stage=self._stage_directory=None
                # This is local process closure, not permission to release a native claim.
                _private_write(directory/'closed.json',encoded(stage)+b'\n')
        except Exception as error:
            if callable(getattr(error,'as_dict',None)):self._remember_account_admission(error)
            raise
        finally:self._session.release()

    def _parallel_handle_request(self,payload,*,raw_agent=None):
        need(self._inflight.acquire(blocking=False),'runner_gateway_serial_request_required')
        transaction=None
        try:
            need(self._accepting and self._stage is not None,'runner_gateway_no_admitted_stage');self._remaining()
            mapped=self._legacy.ChatProxy._map_request(self,payload);outgoing=self._legacy._json_bytes(mapped)
            wire=raw_agent if raw_agent is not None else self._legacy._json_bytes(payload)
            with self._lease(observe=True):
                self._budget.validate_runner_claim(self._parallel_claim,self._stage)
                rows=[row for row in self._budget.runner_records().values() if row.get('intent',{}).get('stage_sha256')==digest(self._stage)]
            limits=self.config['hosted_rounds']['agent_env']
            calls,tokens=(min(30,int(limits.get('BB_AGENT_MAX_ATTEMPTS',30))),min(480000,int(limits.get('BB_AGENT_TOKEN_LIMIT',480000)))) if self._cohort_request_limits is None else self._cohort_request_limits
            input_bound=max(len(outgoing),len(wire))+512;output=mapped['max_tokens']
            need(len(rows)<calls and all(row['status']=='settled' for row in rows)
                 and sum(row['usage']['total_tokens'] for row in rows)+input_bound+output<=tokens,'runner_gateway_case_request_or_token_limit')
            need(not any(row['intent']['payload_sha256']==sha(outgoing) for row in rows),'runner_gateway_request_replay')
            account,key=self._parallel_account(self._stage)
            transaction=_ParallelTransaction(self,self._stage,wire,outgoing,mapped,account,key)
            return self.request_gate.dispatch(self._stage,len(rows)+1,sha(outgoing),transaction,transaction.send,
                input_token_upper_bound=input_bound,output_token_limit=output)
        except Exception as error:
            if callable(getattr(error,'as_dict',None)):self._remember_account_admission(error)
            if transaction is None or transaction.intent is None:self._record_handler_failure(error,'handler_admission')
            if transaction is not None and transaction.intent is not None:
                try:
                    with self._lease(drain=True):transaction._cleanup_locked()
                except Exception as secondary:transaction._record_send_failure(error,'outer_cleanup',secondary)
            raise
        finally:self._inflight.release()

    def admit(self, case_id):
        need(not self._probe_only,'parallel_probe_only_cannot_admit')
        if self._parallel_policy is not None:return self._parallel_admit(case_id)
        try:
            need(any(row['case_id']==case_id for row in self.config['cases']), 'runner_gateway_case_not_admitted')
            with self._lease():
                need(case_id not in self._budget.snapshot().get('quarantined_case_ids',[]),
                     'runner_gateway_isolated_case_cannot_restart')
                self._ready(account=True)
        except BalanceAdmissionError as error:
            return {'allowed':False, **error.as_dict()}
        except (ValueError, RuntimeError, OSError, KeyError, ArithmeticError) as error:
            return {'allowed':False,'reason':str(error)}
        return {'allowed':True,'reason':'native_budget_and_same_account_admitted'}

    @contextmanager
    def session(self, request):
        need(not self._probe_only,'parallel_probe_only_cannot_serve_session')
        if self._parallel_policy is not None:
            with self._parallel_session(request) as value:yield value
            return
        stage = self._identity(request)
        need(self._session.acquire(blocking=False), 'runner_gateway_already_serving_stage')
        try:
            with self._lease():
                need(request['case_id'] not in self._budget.snapshot().get('quarantined_case_ids',[]),
                     'runner_gateway_isolated_case_cannot_restart')
                started = self._ready(account=True)
                _mkdir(self._stages, exist_ok=True)
                directory = self._stages/stage['task_id']
                need(not os.path.lexists(directory), 'runner_gateway_stage_already_started')
                _mkdir(directory)
                _private_write(directory/'stage.json', encoded(stage)+b'\n')
                if self._renewal_pricing_reference is not None:
                    self._record_tariff_renewal(directory, stage['task_id'], stage['request_sha256'],
                                               admitted_at=started.isoformat())
                self._stage, self._stage_directory = deepcopy(request), directory
                self._started, self._monotonic = started,time.monotonic()
                self.token_file = directory/'loopback-token.ephemeral'
                try:
                    with self._loopback(self):
                        yield {'task_id':stage['task_id'],'request_sha256':stage['request_sha256'],
                               'base_url':self.base_url,'token_file':str(self.token_file)}
                finally:
                    with self._inflight:
                        self._stage = self._stage_directory = None
                    _private_write(directory/'closed.json', encoded(stage)+b'\n')
        finally:
            self._session.release()

    def _remaining(self):
        wall = (self._clock()-self._started).total_seconds()
        need(wall >= 0, 'runner_stage_clock_moved_backwards')
        elapsed = max(wall, time.monotonic()-self._monotonic)
        remaining = min(600, 1200-elapsed)
        need(remaining > 0, 'runner_stage_deadline_elapsed')
        return remaining

    def _redact(self, raw, key):
        for secret in (self._token,key):
            if secret:
                raw = raw.replace(secret.encode('utf-8'), b'[REDACTED]')
        return raw

    def handle_request(self, payload, *, raw_agent=None):
        need(not self._probe_only,'parallel_probe_only_cannot_send')
        if self._parallel_policy is not None:return self._parallel_handle_request(payload,raw_agent=raw_agent)
        need(self._inflight.acquire(blocking=False), 'runner_gateway_serial_request_required')
        try:
            need(self._accepting and self._stage is not None, 'runner_gateway_no_admitted_stage')
            self._remaining()
            mapped = self._legacy.ChatProxy._map_request(self,payload)
            outgoing = self._legacy._json_bytes(mapped)
            agent_wire = raw_agent if raw_agent is not None else self._legacy._json_bytes(payload)
            input_bound = max(len(outgoing),len(agent_wire)) + 512
            output = mapped['max_tokens']
            stage_sha = digest(self._stage)
            rows = [row for row in self._budget.runner_records().values()
                    if row.get('intent',{}).get('stage_sha256') == stage_sha]
            limits = self.config['hosted_rounds']['agent_env']
            if self._cohort_request_limits is None:
                calls = min(30,int(limits.get('BB_AGENT_MAX_ATTEMPTS',30)))
                tokens = min(480000,int(limits.get('BB_AGENT_TOKEN_LIMIT',480000)))
            else:
                calls, tokens = self._cohort_request_limits
            need(len(rows) < calls and all(r['status']=='settled' for r in rows)
                 and sum(r['usage']['total_tokens'] for r in rows)+input_bound+output <= tokens,
                 'runner_gateway_case_request_or_token_limit')
            need(not any(row['intent']['payload_sha256'] == sha(outgoing) for row in rows), 'runner_gateway_request_replay')
            tx = _Transaction(self,self._stage,agent_wire,outgoing,mapped)
            try:
                return self.request_gate.dispatch(self._stage,len(rows)+1,sha(outgoing),nullcontext(tx),tx.send,
                    input_token_upper_bound=input_bound,output_token_limit=output)
            except Exception:
                if tx.intent is not None:
                    key = tx.intent['id']
                    pending = self._budget.runner_records().get(key, {}).get('status')
                    if pending == 'reserved':
                        self._budget.cancel_runner(key)
                    elif pending == 'sending':
                        self._budget.mark_runner_unknown(key)
                raise
        finally:
            self._inflight.release()

    def request_states(self, request):
        stage = self._identity(request)
        directory = self._stages/stage['task_id']
        with self._lease(observe=True):
            rows = []
            for key,row in self._budget.runner_records().items():
                if row.get('intent',{}).get('stage_sha256') != stage['request_sha256']:
                    continue
                if row['status'] == 'settled':
                    self._verify_response(directory/key,row)
                rows.append({'intent_id':key,'status':row['status']})
            closed = directory.is_dir() and _read(directory/'stage.json') == stage and (directory/'closed.json').is_file()
            if closed:
                need(_read(directory/'closed.json') == stage, 'runner_gateway_stage_close_identity_changed')
        return {'request_sha256':stage['request_sha256'],'closed':bool(closed),'requests':rows}

    @staticmethod
    def _verify_response(directory, row):
        path = directory/'response-receipt.json'
        proof = _read(path)
        intent = row['intent']
        need(proof.get('schema')==RESPONSE and proof.get('intent_id')==intent['id']
             and proof.get('payload_sha256')==intent['payload_sha256'] and proof.get('sent_at')==row['sent_at'],
             'runner_response_receipt_binding_changed')
        upstream = directory/'upstream-request.json'
        response = directory/'upstream-response.raw'
        need(all(p.is_file() and p.resolve()==p for p in (upstream,response)), 'runner_response_evidence_not_plain')
        body = response.read_bytes()
        need(sha(upstream.read_bytes())==intent['payload_sha256'] and sha(body)==proof.get('response_sha256'),
             'runner_response_wire_evidence_changed')
        parsed = json.loads(body)
        need(parsed.get('model') in (MODEL,BACKEND) and isinstance(parsed.get('id'),str) and parsed['id']
             and proof.get('usage')=={key:parsed.get('usage',{}).get(key) for key in USAGE},
             'runner_response_usage_evidence_changed')
        if row['status']=='settled':
            need(proof['response_sha256']==row['response_sha256'] and proof['usage']==row['usage'],
                 'runner_response_settlement_evidence_changed')
        return path

    def recover_request(self, request, intent_id, *, expected_receipt_sha256):
        stage = self._identity(request)
        need(isinstance(intent_id,str) and HEX.fullmatch(intent_id), 'runner_recovery_intent_invalid')
        need(isinstance(expected_receipt_sha256,str) and HEX.fullmatch(expected_receipt_sha256),
             'runner_recovery_receipt_fingerprint_required')
        with self._lease(reconcile=True):
            row = self._budget.runner_records().get(intent_id,{})
            need(row.get('intent',{}).get('stage_sha256') == stage['request_sha256'], 'runner_recovery_stage_changed')
            directory = self._stages/stage['task_id']
            need(_read(directory/'stage.json') == stage, 'runner_recovery_stage_changed')
            receipt = self._verify_response(directory/intent_id,row)
            return self._budget.recover_runner(intent_id,response_receipt=receipt,expected_sha256=expected_receipt_sha256)

    def cancel_request(self, request, intent_id):
        stage = self._identity(request)
        with self._lease(reconcile=True):
            row = self._budget.runner_records().get(intent_id, {})
            need(row.get('intent', {}).get('stage_sha256') == stage['request_sha256']
                 and _read(self._stages/stage['task_id']/'stage.json') == stage,
                 'runner_cancellation_stage_changed')
            return self._budget.cancel_runner(intent_id)


def _checked_ref(reference, roots):
    from tools.evident_eval import case_catalog
    path = case_catalog.check_ref(reference,roots)
    raw = path.read_bytes()
    need(len(raw) == reference['bytes'] and sha(raw) == reference['sha256'], 'runner_gateway_frozen_file_changed')
    return path,raw


def _load_code(name, path, raw, *, package=False):
    existing = sys.modules.get(name)
    if existing is not None:
        need(getattr(existing,'__file__',None) == str(path)
             and getattr(existing,'_runner_gateway_sha256',None) == sha(raw), 'runner_gateway_import_identity_changed')
        return existing
    module = ModuleType(name)
    module.__file__ = str(path)
    module.__package__ = name if package else name.rpartition('.')[0]
    if package:
        module.__path__ = []
    sys.modules[name] = module
    try:
        exec(compile(raw,str(path),'exec',dont_inherit=True),module.__dict__)
    except BaseException:
        sys.modules.pop(name,None)
        raise
    module._runner_gateway_sha256 = sha(raw)
    return module


def open_for_runner(config, authorization, *, request_gate, tariff_policy=None):
    """Load the exact pinned adapter inputs without a lease or credential read."""
    from tools.evident_eval import case_catalog, hosted_budget_period, model_time_gate
    from tools.evident_eval.validation_rounds import authorize
    from tools.evident_eval.validation_rounds_vm import validate_agent_request

    need(isinstance(request_gate,hosted_budget_period.IncrementalRequestGate), 'runner_incremental_gate_required')
    authorize(config,authorization,stage='observe')
    renewal_pricing_reference = None
    cohort_request_limits = None
    if 'tariff_renewal' in authorization:
        from tools.evident_eval.hosted_tariff_renewal import TariffRenewal

        need(isinstance(tariff_policy, TariffRenewal), 'runner_gateway_tariff_policy_required')
        renewal_pricing_reference = tariff_policy.reference
        need(isinstance(renewal_pricing_reference, dict)
             and tariff_policy.authorization_reference == renewal_pricing_reference == authorization['tariff_renewal'],
             'runner_gateway_tariff_authorization_changed')
    else:
        need(tariff_policy is None, 'runner_gateway_tariff_policy_not_authorized')
    roots = config['allowed_roots']
    amendment = None
    if 'budget_amendment' in authorization:
        from tools.evident_eval.hosted_budget_amendment import BudgetAmendment

        amendment = request_gate.budget_amendment
        need(isinstance(amendment,BudgetAmendment) and amendment.reference==authorization['budget_amendment']
             and amendment.config_sha256==digest(config)
             and case_catalog.check_ref(amendment.effective_gateway,roots)==Path(__file__).resolve(),
             'runner_gateway_cap_amendment_not_bound')
    if 'cohort_successor' in authorization:
        from tools.evident_eval.hosted_cohort_successor import CohortTariff

        need(isinstance(tariff_policy, CohortTariff)
             and tariff_policy.cohort_reference==authorization['cohort_successor']
             and tariff_policy.cohort_experiment_id==config['experiment_id']
             and case_catalog.check_ref(amendment.effective_gateway if amendment is not None else tariff_policy.gateway_ref,
                                        roots)==Path(__file__).resolve(),
             'runner_gateway_cohort_scope_not_bound')
        cohort_request_limits = tariff_policy.request_limits
    section = config['hosted_rounds']['incremental_gateway']
    period = request_gate.period
    path,raw = _checked_ref(section['trial_proxy'],roots)
    proxy = _load_code('tools.evidence_trial_proxy',path,raw)
    path,raw = _checked_ref(section['release_budget'],roots)
    if amendment is not None:
        path,raw = _checked_ref(amendment.native_writer,roots)
    authority = _load_code('tools.evidence_release_budget',path,raw)
    path,raw = _checked_ref(section['authority_authorization'],roots)
    auth_path, policy = path,json.loads(raw)
    budget = authority.ReleaseBudget(Path(period['authority_lock']).parent,policy['release_runtime'],auth_path)
    need(not budget.legacy_project_gate and str(budget.lock_path)==period['authority_lock']
         and budget.identity['authority_id']==period['authority_id'], 'runner_gateway_native_authority_changed')
    _, opening_raw = _checked_ref(period['legacy_opening_snapshot'],roots)
    opening = budget.identity['legacy_opening']
    need(sha(opening_raw) == opening['ledger_sha256'] and digest(json.loads(opening_raw)['records']) == opening['records_sha256'],
         'runner_gateway_legacy_opening_not_migration_snapshot')
    legacy = case_catalog.plain(section['legacy_root'])/'generic_hosted'
    need(any(legacy.is_relative_to(case_catalog.plain(root)) for root in roots), 'runner_gateway_legacy_outside_roots')
    for name in ('__init__','money_gate','native','proxy','guest'):
        source = legacy/(name+'.py')
        body = case_catalog.plain(source).read_bytes()
        need(sha(body)==section['legacy_modules'][source.name], 'runner_gateway_legacy_fingerprint_changed')
        _load_code('generic_hosted' if name=='__init__' else 'generic_hosted.'+name,source,body,package=name=='__init__')
    bridge, guest = sys.modules['generic_hosted.proxy'],sys.modules['generic_hosted.guest']
    need(bridge.UPSTREAM_URL == config['model']['endpoint'], 'runner_gateway_endpoint_changed')
    _,funding = _checked_ref(config['provider_funding'],roots)
    binding = json.loads(funding)['joint_authority']

    def pricing_valid_until():
        if tariff_policy is not None:
            return tariff_policy.valid_until()
        _, raw = _checked_ref(section['pricing'],roots)
        receipt = json.loads(raw)
        need(receipt.get('source_url')==bridge.PRICING_URL and receipt.get('model')==config['model']
             and receipt.get('rates_cny_per_m')==RATES, 'runner_gateway_pricing_not_frozen')
        until = datetime.fromisoformat(receipt['valid_until'])
        need(until.utcoffset() is not None, 'runner_gateway_pricing_expiry_invalid')
        return until

    frozen = case_catalog.plain(config['hosted_rounds']['batch_root'])/'freeze.json'
    return RunnerGateway(config,request_gate,binding,budget,bridge,guest._credential_loader,pricing_valid_until,
        freeze_sha256=case_catalog.sha(frozen),loopback=proxy.TrialProxy._loopback,
        case_start=lambda now:model_time_gate.require_case_start(request_gate.time_config,now=now),
        validate_request=validate_agent_request, verify_model=official_model_metadata,
        balance_getter=official_balance,
        parallel_claim=authorization.get('parallel_claim'),parallel_scheduler=authorization.get('parallel_scheduler'),
        probe_only=authorization.get('parallel_probe_only',False),
        renewal_pricing_reference=renewal_pricing_reference,cohort_request_limits=cohort_request_limits)
