"""Separate old-route shared-authority proxy. Importing performs no I/O."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import stat
from threading import Lock
import time
import traceback

RATES = {'cache_hit':'0.02', 'cache_miss':'1', 'output':'4'}
USAGE = ('prompt_tokens','completion_tokens','total_tokens','prompt_cache_hit_tokens','prompt_cache_miss_tokens')
RESERVE = '2.225152'


class OldRouteBlocked(ValueError):
    def __init__(self, code, *, original_error=None):
        self.code = code
        self.original_error = original_error
        super().__init__(code)


class OldRouteUncertain(OldRouteBlocked):
    """One funded attempt is undetermined. It must never be retried."""


def need(value, code):
    if not value:
        raise OldRouteBlocked(code)


def account_identity(key):
    return sha256(b'evidence-release061-deepseek-credential-v1\0' + key.encode('utf-8')).hexdigest()


def aware(value):
    value = datetime.fromisoformat(value) if isinstance(value, str) else value
    need(isinstance(value, datetime) and value.utcoffset() is not None, 'old_route_aware_time_required')
    return value


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def digest(value):
    return sha256(encoded(value)).hexdigest()


def request_identity(period_id, stage_sha256, request_key):
    if not (isinstance(period_id, str) and period_id and
            isinstance(stage_sha256, str) and re.fullmatch('[a-f0-9]{64}', stage_sha256) and
            type(request_key) is int and request_key > 0):
        raise ValueError('old_route_request_identity_invalid')
    return digest(dict(period_id=period_id, stage_sha256=stage_sha256, request_key=request_key))


def private_write(path, data):
    """Exclusive evidence: caller never replaces prior request or response bytes."""
    path = Path(path)
    need(path.parent.resolve() == path.parent and not path.is_symlink(), 'old_route_evidence_path_unsafe')
    with path.open('xb') as stream:
        stream.write(data); stream.flush(); os.fsync(stream.fileno())
    path.chmod(0o600)


def file_reference(path):
    path=Path(path)
    need(path.is_absolute() and path.resolve()==path and stat.S_ISREG(path.lstat().st_mode)
         and not path.is_symlink() and path.stat().st_nlink==1,'old_route_plain_reference_required')
    raw=path.read_bytes()
    return dict(path=str(path),bytes=len(raw),sha256=sha256(raw).hexdigest())


def checked_json(reference):
    need(set(reference)=={'path','bytes','sha256'} and file_reference(reference['path'])==reference,
         'old_route_hash_reference_changed')
    return json.loads(Path(reference['path']).read_bytes())


class OldRouteGateway:
    """One Case proxy; independent instances may POST concurrently.

    The injected authority exclusively owns policy validation and the original
    shared budget file/lock. A gateway never registers a group, creates a claim,
    releases an unknown, or reconstructs an old in-memory send capability.
    remaining_seconds must use the original Agent entry time, never a new timer.
    """
    def __init__(self, *, group_ref, claim_ref, stage_request, authority_factory,
                 legacy_proxy, credential_provider, account_getter, tariff,
                 remaining_seconds, storage_root, period_id, model,
                 account_identity_sha256, clock=None, monotonic=None, loopback=None,
                 lease_factory=None, max_requests=2**63-1, max_tokens=2**63-1):
        need(stage_request.get('round') == 1 and type(stage_request.get('round')) is int,
             'old_route_first_round_required')
        self.group_ref, self.claim_ref, self.request = deepcopy(group_ref), deepcopy(claim_ref), deepcopy(stage_request)
        self._factory = authority_factory; self._lease_factory = lease_factory
        self._legacy = legacy_proxy; self._credential = credential_provider
        self._account_getter = account_getter; self._tariff = tariff
        self._remaining_seconds = remaining_seconds
        self._clock = clock or (lambda:datetime.now(timezone.utc)); self._monotonic = monotonic or time.monotonic
        self.period_id, self.model = period_id, deepcopy(model)
        self.account_identity_sha256 = account_identity_sha256
        need(type(max_requests) is int and max_requests > 0 and type(max_tokens) is int and max_tokens > 0,
             'old_route_request_limits_invalid')
        self.max_requests, self.max_tokens = max_requests, max_tokens
        self.root = Path(storage_root).absolute()
        need(not self.root.is_symlink() and self.root.resolve() == self.root, 'old_route_storage_path_unsafe')
        self.root.mkdir(parents=True, exist_ok=False)
        self.root.chmod(0o700)
        self._inflight = Lock(); self._session = Lock(); self._loopback = loopback
        self._token = self.token_file = self.base_url = None; self._accepting = False
        self._failed = False; self._last_failure = None; self._request_count = 0
        self._issuer_pid = os.getpid()
        self._source = file_reference(Path(__file__).resolve())
        group=checked_json(self.group_ref);claim=checked_json(self.claim_ref)
        need(group.get('schema')=='buildbench-old-route-group-authorization-v1'
             and group.get('scope')=='new_fixed200_R1_same_authority'
             and group.get('explicit_human_authorization') is True and group.get('allow_new_group_repeat_R1') is True
             and group.get('fixed_denominator')==200 and group.get('max_workers')==4
             and group.get('agent_total_seconds')==1200 and group.get('gateway_module')==self._source
             and group.get('period_id')==period_id and group.get('model')==model
             and group.get('account_identity_sha256')==account_identity_sha256
             and group.get('experiment_id')==stage_request.get('experiment_id'),
             'old_route_source_group_not_authorized')
        need(claim.get('schema')=='buildbench-old-route-claim-v1'
             and claim.get('group_id')==group['group_id'] and claim.get('group_sha256')==self.group_ref['sha256']
             and claim.get('stage_request')==self.request and claim.get('request_sha256')==digest(self.request)
             and claim.get('claim_id')==digest({k:v for k,v in claim.items() if k!='claim_id'})
             and all(claim.get(k)==self.request.get(k) for k in ('case_id','task_id'))
             and claim.get('worker',{}).get('pid')==self._issuer_pid,
             'old_route_claim_identity_changed')
        self._claim_body=deepcopy(claim)
        self._stage_record=dict(schema='buildbench-old-route-stage-v1',group=deepcopy(group_ref),
            claim=deepcopy(claim_ref),request=deepcopy(stage_request),request_sha256=digest(stage_request))
        self._write(self.root/'stage.json',self._stage_record)

    @property
    def last_failure(self):
        return deepcopy(self._last_failure)

    @property
    def stage_reference(self):
        return file_reference(self.root/'stage.json')

    @property
    def closed_reference(self):
        path=self.root/'closed.json'
        if not path.exists():return None
        reference=file_reference(path)
        expected=encoded(self._stage_record)+b'\n'
        if reference['bytes']!=len(expected) or reference['sha256']!=sha256(expected).hexdigest():return None
        return reference

    @contextmanager
    def _lease(self, *, drain=False):
        authority = self._factory()
        context = self._lease_factory(authority, drain=drain) if self._lease_factory else authority.lease(drain=drain)
        with context as value:
            yield value if value is not None else authority

    def _write(self, path, value):
        private_write(path, encoded(value)+b'\n')

    def _remaining(self):
        value = self._remaining_seconds()
        need(type(value) in (int,float) and math.isfinite(value) and 0 < value <= 1200,
             'old_route_Case_deadline_elapsed')
        return min(600, value)

    def _time(self, account=None, row=None):
        # Tariff callback can read frozen metadata; take the clock AFTER it.
        tariff = deepcopy(self._tariff())
        remaining = self._remaining()
        now = aware(self._clock())
        need(tariff.get('rates_cny_per_m') == RATES and now < aware(tariff['valid_until']),
             'old_route_tariff_expired_or_changed')
        need(self._legacy._off_peak_interval(now, math.ceil(remaining)), 'old_route_request_requires_valley')
        if account is not None:
            need(timedelta(0) <= now-aware(account['observed_at']) <= timedelta(seconds=60)
                 and now < aware(account['pricing_valid_until']), 'old_route_account_observation_expired')
        if row is not None:
            elapsed = (now-aware(row['sent_at'])).total_seconds()
            need(0 <= elapsed < row['max_seconds'], 'old_route_send_marker_expired')
            remaining = min(remaining, row['max_seconds']-elapsed)
        return now, remaining, tariff

    def _account(self, key):
        account = deepcopy(self._account_getter(key))
        now, _, tariff = self._time()
        need(account.get('source') == 'authenticated_read_only_provider_api'
             and account.get('currency') == 'CNY' and account.get('model') == self.model
             and account.get('account_identity_sha256') == self.account_identity_sha256,
             'old_route_account_identity_changed')
        cash = Decimal(str(account['cash_cny']))
        need(cash.is_finite() and cash >= 0, 'old_route_account_balance_invalid')
        account.update(pricing_valid_until=tariff['valid_until'], rates_cny_per_m=RATES)
        self._time(account)
        return account

    def _failure(self, error, phase, *, directory=None, intent_id=None, entered=False, key='', secondary=None,
                 response_http_status=None):
        secrets = [x for x in (key, self._token) if isinstance(x,str) and x]
        def redact(value):
            for secret in secrets: value=value.replace(secret,'[REDACTED]')
            return value
        def evidence(exc):
            code=getattr(exc,'code',None)
            code=redact(code) if isinstance(code,str) and re.fullmatch('[a-zA-Z0-9_]{1,160}',code) else 'external_error'
            value=dict(type=type(exc).__name__, code=code,
                frames=[dict(file=redact(frame.filename),line=frame.lineno,function=frame.name)
                        for frame in traceback.extract_tb(exc.__traceback__)])
            if callable(getattr(exc,'as_dict',None)):
                try:
                    metadata=exc.as_dict()
                    value['metadata']={k:(redact(v) if isinstance(v,str) else v) for k,v in metadata.items()
                        if k in ('code','operation','retryable','retry_after_seconds','wait_scope','http_status','attempts','cash_cny','cash_commitments_cny',
                                 'releasable_live_reservations_cny','minimum_reserve_cny','cap_remaining_cny','account_observed_at')
                        and (v is None or type(v) in (str,bool,int,float))}
                except Exception:pass
            return value
        value=dict(schema='buildbench-old-route-dispatch-failure-v1',status='failed',phase=phase,
            group=deepcopy(self.group_ref),claim=deepcopy(self.claim_ref),task_id=self.request['task_id'],
            request_sha256=digest(self.request),intent_id=intent_id,entered_transport=entered,
            response_http_status=response_http_status,
            billing='undetermined' if intent_id else 'no_native_intent_confirmed',exception=evidence(error))
        if secondary is not None:value['secondary_exception']=evidence(secondary)
        self._last_failure=deepcopy(value)
        try:
            path=(directory or self.root)/('failure-'+os.urandom(8).hex()+'.json')
            self._write(path,value)
            self._last_failure['diagnostic_ref']=dict(path=str(path),bytes=path.stat().st_size,
                sha256=sha256(path.read_bytes()).hexdigest())
        except Exception:pass  # Diagnosis cannot hide the original failure or authorize a POST.

    def _cleanup(self, identity):
        with self._lease(drain=True) as authority:
            row=authority.snapshot(self.group_ref,self.claim_ref)['requests'].get(identity)
            if row is None:return
            if row['status']=='reserved':authority.cancel(self.group_ref,self.claim_ref,identity)
            elif row['status']=='sending':authority.unknown(self.group_ref,self.claim_ref,identity)

    def handle_request(self, payload, *, raw_agent=None):
        need(self._inflight.acquire(blocking=False),'old_route_one_request_per_Case')
        identity=None; directory=None; phase='handler_admission'; entered=False; key='';response_status=None
        funded=False
        try:
            need(not self._failed and os.getpid()==self._issuer_pid,'old_route_Case_stopped_or_wrong_process')
            self._time()
            mapped=self._legacy.ChatProxy._map_request(self,deepcopy(payload))
            wire=self._legacy._json_bytes(mapped)
            agent=raw_agent if raw_agent is not None else self._legacy._json_bytes(payload)
            need(isinstance(agent,bytes) and self._legacy._parse_json(agent)==payload,'old_route_agent_wire_changed')
            bound=max(len(agent),len(wire))+512; output=mapped['max_tokens']
            need(type(output) is int and 0 < output <= 16000 and bound <= 1048576,'old_route_token_envelope_invalid')
            phase='account_GET'
            key=self._credential()
            need(isinstance(key,str) and key and not any(ch.isspace() for ch in key)
                 and account_identity(key)==self.account_identity_sha256,'old_route_credential_identity_changed')
            need(all(secret.encode() not in agent+wire for secret in (key,self._token) if secret),
                 'old_route_request_contains_credential')
            account=self._account(key)  # Never inside an authority lease.
            phase='reservation'
            # Persist exact input first. No partially written wire can gain a send marker.
            directory=self.root/('request-'+os.urandom(16).hex());directory.mkdir(mode=0o700)
            private_write(directory/'agent-request.json',agent);private_write(directory/'upstream-request.json',wire)
            cash_wait_start=None;cash_wait_attempts=0
            while True:
                need(cash_wait_start is None or self._monotonic()-cash_wait_start<120,'old_route_cash_wait_exhausted')
                try:
                    with self._lease() as authority:
                        compact=callable(getattr(authority,'request_history',None)) and callable(getattr(authority,'prepare_send',None))
                        if compact:
                            history=authority.request_history(self.group_ref,self.claim_ref,self.request)
                            rows=list(history.values())
                        else:
                            authority.validate_claim(self.group_ref,self.claim_ref,self.request)
                            snapshot=authority.snapshot(self.group_ref,self.claim_ref)
                            need(snapshot['period_id']==self.period_id,'old_route_period_changed')
                            need(snapshot.get('group_dispatch_allowed') is True,'old_route_group_dispatch_blocked')
                            rows=[row for row in snapshot['requests'].values()
                                  if row.get('intent',{}).get('stage_sha256')==digest(self.request)]
                        need(len(rows)<self.max_requests and all(row['status']=='settled' for row in rows),
                             'old_route_Case_unresolved_or_request_limit')
                        need(sum(row['usage']['total_tokens'] for row in rows)+bound+output <= self.max_tokens,
                             'old_route_Case_token_limit')
                        need(not any(row['intent']['payload_sha256']==sha256(wire).hexdigest() for row in rows),
                             'old_route_request_replay')
                        now, maximum, _ = self._time(account)
                        identity=request_identity(self.period_id,digest(self.request),len(rows)+1)
                        intent=dict(id=identity,period_id=self.period_id,scope='runner200',status='reserved',
                            stage_sha256=digest(self.request),request_key=len(rows)+1,payload_sha256=sha256(wire).hexdigest(),
                            input_token_upper_bound=bound,output_token_limit=output,reservation_cny=RESERVE,cost_cny=None)
                        need(cash_wait_start is None or self._monotonic()-cash_wait_start<120,'old_route_cash_wait_exhausted')
                        if compact:
                            row=authority.prepare_send(self.group_ref,self.claim_ref,self.request,intent,account,maximum)
                        else:
                            authority.reserve(self.group_ref,self.claim_ref,self.request,intent,account,maximum)
                            reserved=authority.snapshot(self.group_ref,self.claim_ref)['requests'][identity]
                            need(reserved['status']=='reserved' and reserved['intent']==intent,'old_route_reservation_not_durable')
                            self._time(account)
                            authority.mark_sending(self.group_ref,self.claim_ref,identity)
                            row=deepcopy(authority.snapshot(self.group_ref,self.claim_ref)['requests'][identity])
                        need(row['status']=='sending' and row['intent']==intent and isinstance(row.get('sent_at'),str),
                             'old_route_send_marker_not_durable')
                        self._time(account,row)
                        # Draft only: a failed lease exit cannot create a send capability.
                        draft=dict(schema='buildbench-old-route-send-ticket-v1',group=deepcopy(self.group_ref),
                            claim=deepcopy(self.claim_ref),request=deepcopy(self.request),native_row=row,
                            account=deepcopy(account),source=deepcopy(self._source),issuer_pid=self._issuer_pid,
                            agent_sha256=sha256(agent).hexdigest(),upstream_sha256=sha256(wire).hexdigest())
                    funded=True  # A successful lease exit, before any further cutoff can fail.
                    need(cash_wait_start is None or self._monotonic()-cash_wait_start<120,'old_route_cash_wait_exhausted')
                    break
                except Exception as waiting:
                    metadata=waiting.as_dict() if callable(getattr(waiting,'as_dict',None)) else {}
                    if not (getattr(waiting,'code',None)=='old_route_cash_reservations_wait'
                            and metadata.get('retryable') is True and metadata.get('wait_scope')=='cash_commitments'
                            and not funded and not entered):raise
                    if cash_wait_start is None:cash_wait_start=self._monotonic()
                    need(identity is not None and not any((directory/name).exists() for name in
                        ('send-ticket.json','transport-entry.json','response-receipt.json')),'old_route_cash_wait_has_dispatch_evidence')
                    with self._lease(drain=True) as observer:
                        history=observer.request_history(self.group_ref,self.claim_ref,self.request)
                        need(identity not in history,'old_route_cash_wait_identity_already_written')
                    now_mono=self._monotonic()
                    remaining=self._remaining()
                    delay=min(2.,120-(now_mono-cash_wait_start),remaining)
                    need(delay>0,'old_route_cash_wait_exhausted')
                    cash_wait_attempts+=1
                    self._write(directory/('cash-wait-%04d.json'%cash_wait_attempts),dict(
                        schema='buildbench-old-route-cash-wait-v1',intent_id=identity,request_sha256=digest(self.request),
                        elapsed_seconds=now_mono-cash_wait_start,delay_seconds=delay,diagnostic=metadata,
                        model_transport_entered=False,Native_identity_absent=True))
                    time.sleep(delay)  # No Native lease or funded request is held here.
                    need(self._monotonic()-cash_wait_start<120,'old_route_cash_wait_exhausted')
                    self._time();phase='account_GET';account=self._account(key);phase='reservation'
            funded=True  # Original lease exited successfully; no second observe lease.
            phase='ticket_evidence'
            ticket=deepcopy(draft); ticket_sha=digest(ticket)
            fixed_wire=bytes(wire); fixed_mapped=json.loads(fixed_wire); fixed_key=key; fixed_account=deepcopy(account)
            self._write(directory/'send-ticket.json',dict(ticket=ticket,ticket_sha256=ticket_sha))
            self._write(directory/'transport-entry.json',dict(schema='buildbench-old-route-transport-entry-v1',
                boundary='about_to_enter_transport_not_delivery',intent_id=identity,ticket_sha256=ticket_sha))
            phase='send_boundary'
            need(digest(ticket)==ticket_sha and ticket['request']==self.request and
                 ticket['group']==self.group_ref and ticket['claim']==self.claim_ref and
                 ticket['source']==self._source and os.getpid()==ticket['issuer_pid'] and
                 sha256(Path(__file__).read_bytes()).hexdigest()==ticket['source']['sha256'] and
                 account_identity(fixed_key)==self.account_identity_sha256 and self.model==fixed_account['model'],
                 'old_route_send_ticket_changed')
            _,timeout,_=self._time(fixed_account,row)  # After ALL evidence/source I/O.
            need(cash_wait_start is None or self._monotonic()-cash_wait_start<120,'old_route_cash_wait_exhausted')
            phase='transport';entered=True
            response=self._legacy.ChatProxy._real_send(self,fixed_mapped,fixed_key,timeout)
            response=self._legacy.ChatProxy._normalize_response(response)
            response_status=response.status
            phase='response_evidence'
            saved=response.body
            for secret in (fixed_key,self._token):
                if secret:saved=saved.replace(secret.encode(),b'[REDACTED]')
            private_write(directory/'upstream-response.raw',saved)
            need(saved==response.body,'old_route_upstream_reflected_credential')
            decoded=self._legacy._parse_json(response.body)
            need(response.status==200 and isinstance(decoded,dict) and isinstance(decoded.get('id'),str)
                 and decoded['id'] and decoded.get('model') in ('deepseek-flash',fixed_account['model']['version']),
                 'old_route_response_identity_unconfirmed')
            usage=decoded.get('usage')
            need(isinstance(usage,dict) and all(type(usage.get(k)) is int and usage[k]>=0 for k in USAGE),
                 'old_route_response_usage_unconfirmed')
            usage={k:usage[k] for k in USAGE}
            need(usage['prompt_tokens']<=bound and usage['completion_tokens']<=output and
                 usage['prompt_tokens']+usage['completion_tokens']==usage['total_tokens'] and
                 usage['prompt_cache_hit_tokens']+usage['prompt_cache_miss_tokens']==usage['prompt_tokens'],
                 'old_route_response_usage_outside_bound')
            response_sha=sha256(response.body).hexdigest()
            receipt=dict(schema='evidence-release-runner-response-v1',intent_id=identity,
                payload_sha256=intent['payload_sha256'],response_sha256=response_sha,usage=usage,
                sent_at=row['sent_at'],completed_at=aware(self._clock()).isoformat())
            self._write(directory/'response-receipt.json',receipt)
            phase='settlement'
            receipt_reference=file_reference(directory/'response-receipt.json')
            with self._lease(drain=True) as authority:
                authority.settle(self.group_ref,self.claim_ref,identity,usage,response_sha,
                                 response_receipt=receipt_reference)
            self._last_failure=None
            return response
        except Exception as error:
            secondary=None
            if identity is not None:
                try:self._cleanup(identity)
                except Exception as cleanup_error:secondary=cleanup_error
            self._failed=True
            self._failure(error,phase,directory=directory,intent_id=identity,entered=entered,key=key,secondary=secondary,
                          response_http_status=response_status)
            cls=OldRouteUncertain if funded else OldRouteBlocked
            code='old_route_upstream_outcome_unknown' if funded else (
                error.code if isinstance(error,OldRouteBlocked) else 'old_route_request_blocked')
            raise cls(code,original_error=error) from None
        finally:self._inflight.release()

    @contextmanager
    def session(self):
        need(self._session.acquire(blocking=False),'old_route_session_already_started')
        primary=None
        try:
            need(not (self.root/'closed.json').exists(),'old_route_session_cannot_restart')
            with self._lease() as authority:
                authority.validate_claim(self.group_ref,self.claim_ref,self.request)
            self.token_file=self.root/'loopback-token.ephemeral'
            need(self._loopback is not None,'old_route_reviewed_loopback_required')
            with self._loopback(self):
                yield dict(task_id=self.request['task_id'],request_sha256=digest(self.request),
                    base_url=self.base_url,token_file=str(self.token_file),stage=file_reference(self.root/'stage.json'))
        except BaseException as error:
            primary=error
            raise
        finally:
            try:
                self._write(self.root/'closed.json',self._stage_record)
            except Exception as secondary:
                self._failure(primary or secondary,'session_cleanup',secondary=secondary if primary else None)
                if primary is None:raise
            finally:self._session.release()
