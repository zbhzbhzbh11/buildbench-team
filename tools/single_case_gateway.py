"""Single-case authorization constructor for the unchanged frozen gateway.

The request, transport, unknown handling, and settlement methods are inherited
verbatim. This module never loads credentials, queries an account, or starts a
session on import or while making the class.
"""
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
from threading import Lock
import time


SCHEMA = 'buildbench-single-case-group-authorization-v1'
SCOPE = 'single_case_R1_same_authority'
RESOURCE_LIMIT = 2**63-1
BASE_SHA256 = '5d702718ebf93379522cdf570eec6b5cd1284cc9d7d0f808428097e56eed1b30'


def _reference(path):
    path = Path(path).resolve()
    raw = path.read_bytes()
    return dict(path=str(path), bytes=len(raw), sha256=sha256(raw).hexdigest())


def make_gateway_class(base_module):
    """Bind the exact 7f7f9ab/9633b9e gateway without altering its module."""
    base_source = _reference(base_module.__file__)
    if base_source['sha256'] != BASE_SHA256:
        raise ValueError('single_case_frozen_gateway_source_changed')
    base = base_module.OldRouteGateway
    need = base_module.need
    digest = base_module.digest

    class SingleCaseGateway(base):
        def __init__(self, *, group_ref, claim_ref, stage_request, authority_factory,
                     legacy_proxy, credential_provider, account_getter, tariff,
                     remaining_seconds, storage_root, period_id, model,
                     account_identity_sha256, clock=None, monotonic=None, loopback=None,
                     lease_factory=None, max_requests=RESOURCE_LIMIT, max_tokens=RESOURCE_LIMIT):
            need(stage_request.get('round') == 1 and type(stage_request.get('round')) is int,
                 'old_route_first_round_required')
            need(_reference(base_module.__file__) == base_source,
                 'single_case_frozen_gateway_source_changed')
            self.group_ref, self.claim_ref, self.request = deepcopy(group_ref), deepcopy(claim_ref), deepcopy(stage_request)
            self._factory = authority_factory; self._lease_factory = lease_factory
            self._legacy = legacy_proxy; self._credential = credential_provider
            self._account_getter = account_getter; self._tariff = tariff
            self._remaining_seconds = remaining_seconds
            self._clock = clock or (lambda: datetime.now(timezone.utc))
            self._monotonic = monotonic or time.monotonic
            self.period_id, self.model = period_id, deepcopy(model)
            self.account_identity_sha256 = account_identity_sha256
            need(type(max_requests) is int and max_requests == RESOURCE_LIMIT
                 and type(max_tokens) is int and max_tokens == RESOURCE_LIMIT,
                 'single_case_resource_limits_changed')
            self.max_requests, self.max_tokens = max_requests, max_tokens
            self.root = Path(storage_root).absolute()
            need(not self.root.is_symlink() and self.root.resolve() == self.root, 'old_route_storage_path_unsafe')
            self._inflight = Lock(); self._session = Lock(); self._loopback = loopback
            self._token = self.token_file = self.base_url = None; self._accepting = False
            self._failed = False; self._last_failure = None; self._request_count = 0
            self._issuer_pid = os.getpid()
            # Inherited handle_request resolves __file__ in the frozen module.
            # Its send-ticket and last-moment source check must retain that
            # exact transport source. The new authorization binds this adapter
            # separately, rather than falsely naming it as the old transport.
            self._source = deepcopy(base_source)
            self._adapter_source = _reference(__file__)
            group = base_module.checked_json(self.group_ref)
            claim = base_module.checked_json(self.claim_ref)
            need(group.get('schema') == SCHEMA and group.get('scope') == SCOPE
                 and group.get('explicit_human_authorization') is True
                 and group.get('allow_new_group_repeat_R1') is False
                 and type(group.get('fixed_denominator')) is int and group['fixed_denominator'] == 1
                 and type(group.get('max_workers')) is int and group['max_workers'] == 1
                 and type(group.get('agent_total_seconds')) is int and group['agent_total_seconds'] == 1200
                 and group.get('gateway_module') == self._adapter_source
                 and group.get('gateway_base_module') == self._source
                 and group.get('period_id') == period_id and group.get('model') == model
                 and group.get('account_identity_sha256') == account_identity_sha256
                 and group.get('experiment_id') == stage_request.get('experiment_id'),
                 'single_case_source_group_not_authorized')
            need(claim.get('schema') == 'buildbench-old-route-claim-v1'
                 and claim.get('group_id') == group['group_id']
                 and claim.get('group_sha256') == self.group_ref['sha256']
                 and claim.get('stage_request') == self.request
                 and claim.get('request_sha256') == digest(self.request)
                 and claim.get('claim_id') == digest({k: v for k, v in claim.items() if k != 'claim_id'})
                 and all(claim.get(k) == self.request.get(k) for k in ('case_id', 'task_id'))
                 and claim.get('worker', {}).get('pid') == self._issuer_pid,
                 'old_route_claim_identity_changed')
            self._claim_body = deepcopy(claim)
            self._stage_record = dict(schema='buildbench-old-route-stage-v1', group=deepcopy(group_ref),
                claim=deepcopy(claim_ref), request=deepcopy(stage_request), request_sha256=digest(stage_request))
            self.root.mkdir(parents=True, exist_ok=False)
            self.root.chmod(0o700)
            self._write(self.root/'stage.json', self._stage_record)

    return SingleCaseGateway
