"""Host-only adapter for the immutable formal entry and fixed three-case budget.

Production executes ``python -B -m src.main``. Only urllib transport is wrapped;
Agent planning, SYSTEM, retrieval, tools, retries, transactions and output remain
the pinned module's behavior. Preflight executes that same module in a disposable
copy, captures the real Plan, then stops before either reservation. This host is
serial, fail-closed, and never permits a production Case to start twice.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from pathlib import Path


class RuntimeBindingError(RuntimeError):
    pass


def file_sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _json(path):
    def pairs(items):
        if len(items) != len(dict(items)): raise RuntimeBindingError('duplicate_json_keys')
        return dict(items)
    try:
        path = Path(path)
        if path.is_symlink(): raise RuntimeBindingError('state_link_rejected')
        return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=pairs,
            parse_constant=lambda _: (_ for _ in ()).throw(RuntimeBindingError('invalid_number')))
    except (OSError, ValueError, UnicodeError):
        raise RuntimeBindingError('state_missing_or_corrupt') from None


def save_new(path, value):
    """Create a durable record exactly once; a partial file remains a hard stop."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(value, ensure_ascii=True, allow_nan=False, indent=2) + '\n').encode()
    with path.open('xb') as stream:
        stream.write(payload); stream.flush(); os.fsync(stream.fileno())


def _atomic(path, value):
    path = Path(path)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.pending')
    save_new(temp, value)
    os.replace(temp, path)


def _no_links(path):
    path = Path(path).absolute()
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise RuntimeBindingError('bound_path_link_rejected')
    return str(path)


def _ledger_limits(calls, cost='1'):
    return ({'max_attempts':None,'max_cny':cost,'provider_limits':None,'stage_limits':None}
        if calls is None else {'max_attempts':calls,'max_cny':cost,'provider_limits':{'deepseek':calls}})


def _same_ledger_limits(actual, expected):
    """Bind exact caps while accepting Ledger's equal Decimal spellings."""
    if type(actual) is not dict or set(actual) != set(expected):
        return False
    if any(actual[key] != value for key, value in expected.items() if key != 'max_cny'):
        return False
    try:
        if type(actual['max_cny']) is not str:
            return False
        amount, wanted = Decimal(actual['max_cny']), Decimal(expected['max_cny'])
        return amount.is_finite() and amount == wanted
    except (InvalidOperation, TypeError, ValueError):
        return False


def _seed_valid(path, calls=12):
    state = _json(path)
    from src.budget import Ledger
    Ledger._validate(state)
    if (not _same_ledger_limits(state['limits'], _ledger_limits(calls))
            or state['records'] or state['provider_pricing']):
        raise RuntimeBindingError('source_ledger_not_zero_fixed_12_1')
    return state


def initialize_case_registry(registry_path, bindings: list[dict], history: dict, *, development=None):
    """Bind the exact three old zero-ledger byte strings to one canonical home.

    Intent is written before seeds. Any interrupted initialization is preserved
    and rejected on restart, rather than reseeding a missing ledger.
    """
    registry_path = Path(_no_links(registry_path))
    if registry_path.exists(): raise RuntimeBindingError('case_registry_already_exists')
    if len(bindings) != 3: raise RuntimeBindingError('three_fixed_bindings_required')
    contract = _development_contract(development)[1] if development is not None else None
    calls = contract['round_limits']['per_case_http'] if contract else 12
    items, homes, identities = [], set(), set()
    for wanted, raw in enumerate(bindings, 1):
        item = deepcopy(raw)
        if item['index'] != wanted or not item['case_id'] or item['case_id'] in identities:
            raise RuntimeBindingError('case_order_or_identity_invalid')
        identities.add(item['case_id'])
        for key in ('workspace', 'source_ledger_path', 'ledger_path', 'case_budget_path'):
            item[key] = _no_links(item[key])
        workspace = Path(item['workspace'])
        output = workspace / 'output/runtime-state'
        if (Path(item['ledger_path']) != output / 'budget-ledger.json'
                or Path(item['case_budget_path']) != output / 'case-budget.json'
                or item['workspace'] in homes):
            raise RuntimeBindingError('canonical_budget_path_invalid')
        homes.add(item['workspace'])
        source = Path(item['source_ledger_path'])
        _seed_valid(source, calls)
        if contract:
            entry = contract['partitions'][contract['round_id'] + ':case' + str(wanted)]
            if entry['local_path'] != item['ledger_path'] or entry['case_id'] != item['case_id']:
                raise RuntimeBindingError('development_registry_partition_changed')
        if file_sha(source) != item['source_ledger_sha256']:
            raise RuntimeBindingError('source_ledger_sha_mismatch')
        if Path(item['ledger_path']).exists() or Path(item['case_budget_path']).exists():
            raise RuntimeBindingError('canonical_seed_already_exists')
        item.update(status='not_started', checkpoint_ledger_sha256=item['source_ledger_sha256'],
            checkpoint_case_budget_sha256=None, agent_sha256=None, attempt=None)
        items.append(item)
    state = dict(schema_version='fixed-threecase-model-registry.1',
        phase='initializing', nonce=uuid.uuid4().hex, history=deepcopy(history),
        limits={'max_http':contract['round_limits']['case_http'] if contract else 36,'max_cny':'3'}, cases=items)
    if development is not None:
        state['development'] = {key:value for key,value in development.items() if key!='partition_id'}
    save_new(registry_path, state)
    for item in items:
        target = Path(item['ledger_path']); target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as stream:
            stream.write(Path(item['source_ledger_path']).read_bytes()); stream.flush(); os.fsync(stream.fileno())
    state['phase'] = 'ready'; _atomic(registry_path, state)
    return state


def _registry(path):
    state = _json(path)
    contract = _development_contract({**state['development'],
        'partition_id':state['development']['round_id']+':case1'})[1] if state.get('development') else None
    calls = contract['round_limits']['per_case_http'] if contract else 12
    if (state.get('schema_version') != 'fixed-threecase-model-registry.1'
            or state.get('phase') != 'ready'
            or state.get('limits') != {'max_http':contract['round_limits']['case_http'] if contract else 36,'max_cny':'3'}
            or len(state.get('cases', [])) != 3):
        raise RuntimeBindingError('registry_incomplete_or_invalid')
    for wanted, item in enumerate(state['cases'], 1):
        if item['index'] != wanted: raise RuntimeBindingError('registry_order_invalid')
        for key in ('workspace', 'source_ledger_path', 'ledger_path', 'case_budget_path'):
            _no_links(item[key])
        if file_sha(item['source_ledger_path']) != item['source_ledger_sha256']:
            raise RuntimeBindingError('readonly_source_ledger_changed')
        ledger = _json(item['ledger_path'])
        from src.budget import Ledger
        Ledger._validate(ledger)
        limits = ledger['limits']
        if not _same_ledger_limits(limits, _ledger_limits(calls)):
            raise RuntimeBindingError('canonical_limits_changed')
        if item['status'] != 'running':
            if file_sha(item['ledger_path']) != item['checkpoint_ledger_sha256']:
                raise RuntimeBindingError('canonical_ledger_reseeded_or_changed')
            case = Path(item['case_budget_path'])
            expected = item['checkpoint_case_budget_sha256']
            if expected is None and case.exists() or expected is not None and (not case.exists() or file_sha(case) != expected):
                raise RuntimeBindingError('canonical_case_budget_reseeded_or_changed')
        if item['status'] == 'closed':
            receipt = _json(item['receipt'])
            if (file_sha(item['receipt']) != item['receipt_sha256']
                    or receipt['nonce'] != item['attempt'] or receipt['accounting_closed'] is not True):
                raise RuntimeBindingError('closed_case_receipt_missing_or_changed')
        if (calls is not None and len(ledger['records'])>calls
                or sum(Decimal(r['charged_cny']) for r in ledger['records'])>1):
            raise RuntimeBindingError('registry_case_budget_exceeded')
    return state


def agent_identity(snapshot):
    snapshot = Path(snapshot)
    rows = []
    for path in sorted(snapshot.rglob('*')):
        if path.is_symlink(): raise RuntimeBindingError('agent_snapshot_link')
        if path.is_file():
            relative = path.relative_to(snapshot).as_posix()
            if '__pycache__' in path.parts or path.suffix == '.pyc':
                raise RuntimeBindingError('agent_cache_pollution')
            rows.append([relative, file_sha(path)])
    return _sha(json.dumps(rows, separators=(',', ':')).encode())


def _public_env(environment):
    return {k: v for k, v in environment.items() if k != 'DEEPSEEK_API_KEY'}


def _environment(environment, workspace, *, development=None):
    contract = _development_contract(development)[1] if development is not None else None
    agent_commit = contract['agent']['commit'] if contract else None
    required = {'BB_AGENT_ALLOW_NETWORK': '1', 'BB_AGENT_PROVIDER': 'deepseek',
        'BB_AGENT_MAX_ATTEMPTS': '12', 'BB_AGENT_MAX_SECONDS': '600',
        'BB_AGENT_TOKEN_LIMIT': '80000', 'BB_AGENT_MAX_OUTPUT': '4096',
        'BB_AGENT_MAX_CNY': '1', 'BB_AGENT_RAG': '1',
        'BB_AGENT_INPUT_CNY_PER_M': '2', 'BB_AGENT_OUTPUT_CNY_PER_M': '8',
        'BB_AGENT_CODE_COMMIT': agent_commit or '572af2c9e216b8c53479d2d823f92e991368ceca'}
    if contract and contract.get('http_amendment'):
        required['BB_AGENT_MAX_ATTEMPTS'] = 'unlimited'
    allowed = set(required) | {'BB_AGENT_PRICING_BASIS', 'DEEPSEEK_API_KEY',
        'BB_AGENT_BASE_URL', 'BB_AGENT_MODEL', 'BB_AGENT_CHECKPOINT_ROUNDS', 'BB_AGENT_CONVERGENCE_FRACTION'}
    if set(environment) - allowed or any(str(environment.get(k)) != v for k, v in required.items()):
        raise RuntimeBindingError('fixed_runtime_environment_mismatch')
    if not environment.get('BB_AGENT_PRICING_BASIS') or not environment.get('DEEPSEEK_API_KEY'):
        raise RuntimeBindingError('configured_pricing_or_credential_missing')
    optional = {'BB_AGENT_BASE_URL': 'https://api.deepseek.com', 'BB_AGENT_MODEL': 'deepseek-flash',
        'BB_AGENT_CHECKPOINT_ROUNDS': '2', 'BB_AGENT_CONVERGENCE_FRACTION': '0.35'}
    if any(str(environment.get(k, v)) != v for k, v in optional.items()):
        raise RuntimeBindingError('fixed_profile_or_planner_configuration_changed')
    result = {k: str(v) for k, v in environment.items()}
    result['BB_WORKSPACE'] = str(workspace)
    return result


def _development_contract(development):
    """Commit overrides exist only inside the authenticated round contract."""
    from tools.development_round_contract import load_contract
    fields = {'authority_path', 'round_id', 'contract_path', 'contract_sha256', 'partition_id', 'agent_commit'}
    if type(development) is not dict or set(development) != fields:
        raise RuntimeBindingError('development_configuration_invalid')
    dev = deepcopy(development)
    for name in ('authority_path', 'contract_path'):
        dev[name] = _no_links(dev[name])
    if file_sha(dev['contract_path']) != dev['contract_sha256']:
        raise RuntimeBindingError('development_contract_sha_mismatch')
    try:
        contract = load_contract(dev['contract_path'])
    except ValueError:
        raise RuntimeBindingError('development_contract_invalid') from None
    if (contract['round_id'] != dev['round_id']
            or _no_links(contract['loop_authority_path']) != dev['authority_path']
            or file_sha(dev['authority_path']) != contract['loop_authority_sha256']
            or contract['agent']['commit'] != dev['agent_commit']):
        raise RuntimeBindingError('development_round_or_authority_changed')
    return dev, contract


def workspace_case_id(workspace):
    """Bind the same merged Case metadata used by the official main entry."""
    from src.case_loader import Workspace
    return Workspace.load(Path(workspace), development=False).metadata.get('case_id')


def _development_binding(development, snapshot, workspace, *, case_index=None, case_id=None, kind='case'):
    """Require a validated round and its exact native execution partition."""
    dev, contract = _development_contract(development)
    native = Path(_no_links(contract['native_root']))
    entry = contract['partitions'].get(dev['partition_id'])
    expected_key = dev['round_id'] + (':smoke' if kind == 'smoke' else ':case' + str(case_index))
    expected_workspace = native / ('smoke' if kind == 'smoke' else f'cases/{case_index}/workspace')
    if (dev['partition_id'] != expected_key or not isinstance(entry, dict)
            or entry['round_id'] != dev['round_id'] or entry['kind'] != kind
            or entry['case_index'] != (0 if kind == 'smoke' else case_index)
            or entry['case_id'] != case_id
            or _no_links(workspace) != str(expected_workspace)
            or _no_links(snapshot) != str(native / 'agent')
            or entry['local_path'] != str(expected_workspace / 'output/runtime-state/budget-ledger.json')
            or entry['max_http'] != contract['round_limits']['smoke_http' if kind=='smoke' else 'per_case_http']
            or Decimal(entry['max_cny']) != (3 if kind == 'smoke' else 1)):
        raise RuntimeBindingError('development_partition_binding_mismatch')
    if kind == 'case' and (contract['case_ids'][case_index-1] != case_id
            or workspace_case_id(expected_workspace) != case_id):
        raise RuntimeBindingError('development_case_identity_changed')
    files = {p.relative_to(snapshot).as_posix(): file_sha(p) for p in Path(snapshot).rglob('*') if p.is_file()}
    if files != contract['agent']['files']:
        raise RuntimeBindingError('development_agent_snapshot_changed')
    return dev, contract, entry


def _development_adapter(config, formal_ledger=None):
    """Open the already registered local partition without reseeding its caps."""
    from src.budget import Ledger, _Store
    from tools.development_loop_budget import DevelopmentLoopBudget, DevelopmentLedgerAdapter
    formal = formal_ledger or Ledger
    kind = 'smoke' if config['mode'] == 'smoke' else 'case'
    dev, contract, entry = _development_binding(config['development'], config['agent_snapshot'],
        config.get('canonical_workspace', config['workspace']), case_index=config.get('case_index'),
        case_id=config.get('case_id'), kind=kind)
    authority = _json(dev['authority_path'])
    shared = DevelopmentLoopBudget(Path(authority['loop_root']) / 'total-budget.json',
        authority_path=dev['authority_path'], create=False)
    partition = shared.summary()['partitions'].get(dev['partition_id'])
    if not partition or any(partition.get(key) != value for key,value in entry.items()):
        raise RuntimeBindingError('development_total_partition_changed')
    state = formal._validate(_json(entry['local_path']))
    if not _same_ledger_limits(state['limits'], _ledger_limits(entry['max_http'],entry['max_cny'])):
        raise RuntimeBindingError('development_local_limits_changed')
    # Ledger.__init__ rewrites limits even when equal. Preflight must only read
    # the canonical seed; main's default provider cap must not tighten this case.
    local = object.__new__(formal)
    local.store = _Store(entry['local_path'])
    return DevelopmentLedgerAdapter(shared, local, dev['partition_id'])


def _case_calls(config):
    if config.get('development'):
        return _development_contract(config['development'])[1]['partitions'][
            config['development']['partition_id']]['max_http']
    return 12


def prepare_official(workspace, agent_snapshot, evidence, *, environment,
                     registry_path, case_index, mode='case', deadline=600, development=None):
    """One-time launch binding. Preflight gets an isolated no-send output home."""
    if mode not in ('case', 'preflight') or deadline != 600 or case_index not in (1, 2, 3):
        raise RuntimeBindingError('invalid_fixed_case_run')
    state = _registry(registry_path); item = state['cases'][case_index-1]
    if _no_links(workspace) != item['workspace']: raise RuntimeBindingError('workspace_moved')
    if development is not None:
        development, contract, entry = _development_binding(development, agent_snapshot, workspace,
            case_index=case_index, case_id=item['case_id'])
        if entry['local_path'] != item['ledger_path']:
            raise RuntimeBindingError('development_canonical_ledger_changed')
        if state.get('development') not in (None, {key:value for key,value in development.items() if key != 'partition_id'}):
            raise RuntimeBindingError('development_registry_round_changed')
        _development_adapter(dict(mode=mode, development=development, agent_snapshot=str(agent_snapshot),
            workspace=str(workspace), case_index=case_index, case_id=item['case_id']), None)
    sha = agent_identity(agent_snapshot)
    normalized_environment = _environment(environment, workspace, development=development)
    public = _public_env(normalized_environment)
    public.pop('BB_WORKSPACE')
    runtime_sha = _sha(json.dumps(public, sort_keys=True, separators=(',', ':')).encode())
    if state.get('runtime_environment_sha256') not in (None, runtime_sha) or state.get('agent_sha256') not in (None, sha):
        raise RuntimeBindingError('cross_case_fixed_runtime_changed')
    if item['agent_sha256'] not in (None, sha): raise RuntimeBindingError('fixed_agent_changed')
    if item['status'] != 'not_started': raise RuntimeBindingError('case_already_started')
    if mode == 'case' and any(i['status'] != 'closed' for i in state['cases'][:case_index-1]):
        raise RuntimeBindingError('previous_case_not_closed')
    evidence = Path(_no_links(evidence)); evidence.mkdir(parents=True, exist_ok=False)
    config = dict(schema_version='official-entry-runtime.1', mode=mode,
        nonce=uuid.uuid4().hex, registry_path=_no_links(registry_path), case_index=case_index,
        case_id=item['case_id'], workspace=item['workspace'], agent_snapshot=_no_links(agent_snapshot),
        agent_sha256=sha, evidence=str(evidence), ledger_path=item['ledger_path'],
        case_budget_path=item['case_budget_path'], deadline_seconds=600)
    if development is not None:
        config['development'] = development
        config['canonical_ledger_path'] = item['ledger_path']
        config['canonical_workspace'] = item['workspace']
        state['development'] = {key:value for key,value in development.items() if key != 'partition_id'}
    if mode == 'preflight':
        scratch = evidence / 'preflight-workspace'
        shutil.copytree(workspace, scratch, ignore=shutil.ignore_patterns('output', '__pycache__', '*.pyc'))
        output = scratch / 'output/runtime-state'; output.mkdir(parents=True)
        shutil.copyfile(item['source_ledger_path'], output / 'budget-ledger.json')
        config.update(workspace=str(scratch), ledger_path=str(output / 'budget-ledger.json'),
            case_budget_path=str(output / 'case-budget.json'))
    else:
        marker = Path(item['ledger_path']).parent / 'production-attempt.json'
        save_new(marker, dict(nonce=config['nonce'], evidence=str(evidence), registry=str(registry_path)))
        item.update(status='running', attempt=config['nonce'], evidence=str(evidence))
    item['agent_sha256'] = sha
    state.update(agent_sha256=sha, runtime_environment_sha256=runtime_sha)
    _atomic(registry_path, state)
    config['environment'] = _environment(environment, config['workspace'], development=development)
    public = {k: deepcopy(v) for k, v in config.items() if k != 'environment'}
    public['environment'] = _public_env(config['environment'])
    save_new(evidence / 'entry-binding.json', public)
    return config


class _RecordedResponse:
    def __init__(self, response, recorder, record):
        self.response, self.recorder, self.record = response, recorder, record
    def __enter__(self):
        try: self.response.__enter__()
        except BaseException as exc:
            self.recorder.record_error(self.record, exc); raise
        return self
    def __exit__(self, *args): return self.response.__exit__(*args)
    def __getattr__(self, key): return getattr(self.response, key)
    def read(self, *args):
        try:
            raw = self.response.read(*args)
        except BaseException as exc:
            self.recorder.record_error(self.record, exc); raise
        self.recorder.record_response(self.record, raw)
        return raw


class TransportRecorder:
    """No extra reads/retries/header mutation; durable intent precedes opener."""
    def __init__(self, config, open_call, *, mark_sent=None):
        self.config, self.open_call, self.mark_sent = config, open_call, mark_sent
        self.wire = Path(config['evidence']) / 'wire'; self.wire.mkdir(exist_ok=True)

    def _pending(self):
        from src.budget import Ledger, CaseBudget
        ledger = Ledger._validate(_json(self.config['ledger_path']))
        case = CaseBudget._validate(_json(self.config['case_budget_path']))
        pending = [r for r in ledger['records'] if not r['settled']]
        tokens = [r for r in case['records'] if not r['settled']]
        limits = ledger['limits']
        expected_calls = _case_calls(self.config) if self.config['mode']=='case' else self.config['max_calls']
        expected_cny = 1 if self.config['mode'] == 'case' else 3
        if (not _same_ledger_limits(limits, _ledger_limits(expected_calls,str(expected_cny)))
                or case['max_calls'] != expected_calls or case['token_limit'] != 80000
                or case['seconds'] != 600):
            raise RuntimeBindingError('live_canonical_caps_changed')
        if len(pending) != 1 or len(tokens) != 1:
            raise RuntimeBindingError('pending_request_identity_ambiguous')
        prior = [_json(p) for p in self.wire.glob('*.sent.json')]
        if ({r['id'] for r in prior} != {r['id'] for r in ledger['records'] if r['settled']}
                or {r['case_record_id'] for r in prior} != {r['id'] for r in case['records'] if r['settled']}):
            raise RuntimeBindingError('live_ledger_prefix_deleted_or_reseeded')
        return pending[0], tokens[0]

    def open(self, request, timeout=None):
        if self.config['mode'] == 'preflight': raise RuntimeBindingError('preflight_network_forbidden')
        ledger, case = self._pending()
        body = request.data
        if (type(body) is not bytes or ledger['input_bytes'] != len(body)
                or case['reserved_tokens'] != len(body)+512+ledger['max_output']
                or request.full_url != 'https://api.deepseek.com/responses'):
            raise RuntimeBindingError('transport_request_binding_mismatch')
        ident = ledger['id']; record = dict(id=ident, case_record_id=case['id'],
            nonce=self.config['nonce'], body_sha256=_sha(body), input_bytes=len(body),
            url=request.full_url, timeout_seconds=timeout, sent=True,
            sent_meaning='durable actual-opener attempt; transmission outcome may be unknown')
        key = os.environ.get('DEEPSEEK_API_KEY', '')
        if key and key.encode() in body: raise RuntimeBindingError('credential_in_request_body')
        save_new(self.wire / (ident + '.request.json'), dict(body=json.loads(body), **record))
        # Any interruption after this record is conservatively an HTTP attempt.
        save_new(self.wire / (ident + '.sent.json'), record)
        if self.mark_sent: self.mark_sent(body_sha256=record['body_sha256'], input_bytes=len(body))
        try:
            response = self.open_call(request, timeout=timeout)
        except BaseException as exc:
            self.record_error(record, exc); raise
        return _RecordedResponse(response, self, record)

    def record_error(self, record, exc):
        # Preserve safe classification only; upstream text may echo credentials.
        error = {'error_type': type(exc).__name__, 'status': getattr(exc, 'code', None)}
        if type(error['status']) is not int: error['status'] = None
        save_new(self.wire / (record['id'] + '.error.json'), error)

    def record_response(self, record, raw):
        key = os.environ.get('DEEPSEEK_API_KEY', '')
        safe = raw.replace(key.encode(), b'[REDACTED]') if key else raw
        # Match Provider's escaped-secret detection while retaining exact raw SHA.
        reflected = False
        try:
            parsed = json.loads(raw)
            from src.providers import Provider
            provider = object.__new__(Provider); provider.key = key
            reflected = bool(key) and provider._secret_in(parsed)
            if reflected: safe = json.dumps(provider._redact(parsed), ensure_ascii=True).encode()
        except (ValueError, UnicodeError):
            pass
        payload = dict(raw_sha256=_sha(raw), raw_bytes=len(raw),
            credential_redacted=safe != raw or reflected, text=safe.decode('utf-8', errors='replace'))
        save_new(self.wire / (record['id'] + '.response.json'), payload)


def install_hooks(config):
    """Transparent urllib interception; planner is only intercepted in no-send mode."""
    import urllib.request
    old_build = urllib.request.build_opener
    from src.request_planner import RequestPlanner
    old_plan = RequestPlanner.plan
    from src import budget as budget_module
    old_ledger = budget_module.Ledger
    main_module = sys.modules.get('src.main')
    old_main_ledger = getattr(main_module, 'Ledger', None)
    adapter = _development_adapter(config, old_ledger) if config.get('development') else None
    if adapter is not None:
        class BoundLedger(old_ledger):
            def __new__(cls, path, *args, **kwargs):
                if _no_links(path) != _no_links(config['ledger_path']):
                    raise RuntimeBindingError('development_main_ledger_path_changed')
                return adapter
        budget_module.Ledger = BoundLedger
        if main_module is not None:
            main_module.Ledger = BoundLedger
    def build(*args, **kwargs):
        opener = old_build(*args, **kwargs)
        recorder = TransportRecorder(config, opener.open,
            mark_sent=adapter.mark_sent if adapter is not None else None)
        class Wrapper:
            def open(self, *args, **kwargs): return recorder.open(*args, **kwargs)
            def __getattr__(self, name): return getattr(opener, name)
        return Wrapper()
    urllib.request.build_opener = build
    if config['mode'] == 'preflight':
        def plan(self, *args, **kwargs):
            planned = old_plan(self, *args, **kwargs)
            if planned.body is None: raise RuntimeBindingError('initial_production_request_cannot_fit')
            save_new(Path(config['evidence']) / 'preflight-request.json', json.loads(planned.body))
            # Run an independent finish-only Plan from the same real context.
            provider, prompt, context, budget, ledger = args
            workflow = kwargs.get('workflow')
            finish = old_plan(self, provider, prompt, context, budget, ledger,
                **{**kwargs, 'remaining_calls': 1})
            if finish.body is None or finish.allowed_tools != ('finish',):
                raise RuntimeBindingError('initial_finish_capacity_unavailable')
            save_new(Path(config['evidence']) / 'preflight-finish-request.json', json.loads(finish.body))
            save_new(Path(config['evidence']) / 'preflight.json', dict(
                normal_request_fits=True, finish_request_fits=True,
                actual_http=0, canonical_deadline_started=False,
                normal_metrics=planned.metrics, finish_metrics=finish.metrics,
                allowed_tools=planned.allowed_tools, stage=kwargs['stage']))
            return replace(planned, body=None, code='host_no_send_preflight')
        RequestPlanner.plan = plan
    def undo():
        urllib.request.build_opener = old_build; RequestPlanner.plan = old_plan
        budget_module.Ledger = old_ledger
        if main_module is not None:
            main_module.Ledger = old_main_ledger
    return undo


def _settle_postmortem(config):
    from src.budget import Ledger, CaseBudget
    ledger_state = _json(config['ledger_path'])
    case_state = _json(config['case_budget_path'])
    pending_ledger = [r for r in ledger_state['records'] if not r['settled']]
    pending_case = [r for r in case_state['records'] if not r['settled']]
    if pending_ledger or pending_case:
        ledger = (_development_adapter(config, Ledger) if config.get('development')
                  else Ledger(config['ledger_path'], 1, 12, {'deepseek': 12}))
        budget = CaseBudget(state_path=config['case_budget_path'], max_calls=_case_calls(config))
        for r in pending_ledger: ledger.settle(r['id'], error='request_failed')
        for r in pending_case: budget.settle(r['id'], error='request_failed')
    return bool(pending_ledger or pending_case)


def close_official(config, returncode, *, timed_out=False):
    """Close accounting after process exit, including interrupted unknown usage."""
    evidence = Path(config['evidence'])
    if agent_identity(config['agent_snapshot']) != config['agent_sha256']:
        raise RuntimeBindingError('agent_changed_during_run')
    if config['mode'] == 'preflight':
        if type(returncode) is not int or returncode != 0 or timed_out:
            raise RuntimeBindingError('preflight_official_process_failed')
        _registry(config['registry_path'])
        if config.get('development'):
            _development_adapter(config)
        preflight = _json(evidence / 'preflight.json')
        result = dict(actual_http=0, accounting_closed=True, returncode=returncode,
            preflight=preflight, mode='preflight', command=[sys.executable, '-B', '-m', 'src.main'])
        save_new(evidence / 'runtime-receipt.json', result); return result
    postmortem = _settle_postmortem(config)
    from src.budget import Ledger, CaseBudget
    ledger = Ledger._validate(_json(config['ledger_path']))
    case = CaseBudget._validate(_json(config['case_budget_path']))
    sent = [_json(p) for p in sorted((evidence / 'wire').glob('*.sent.json'))] if (evidence / 'wire').exists() else []
    ids = {r['id'] for r in sent}; local_ids = {r['id'] for r in ledger['records']}
    case_ids = {r['id'] for r in case['records']}
    if ids != local_ids or {r['case_record_id'] for r in sent} != case_ids or len(sent) != len(ids):
        raise RuntimeBindingError('transport_and_canonical_records_mismatch')
    for r in sent:
        request = _json(evidence / 'wire' / (r['id'] + '.request.json'))
        actual = next(v for v in ledger['records'] if v['id'] == r['id'])
        token = next(v for v in case['records'] if v['id'] == r['case_record_id'])
        if not any((evidence / 'wire' / (r['id'] + suffix)).exists() for suffix in ('.response.json', '.error.json')):
            if not timed_out:
                raise RuntimeBindingError('wire_response_or_failure_evidence_missing')
            process_path = evidence / 'process.json'; process = _json(process_path)
            if (process.get('timed_out') is not True or process.get('process_exit_confirmed') is not True
                    or process.get('nonce') != config['nonce'] or process.get('case_id') != config['case_id']
                    or process.get('returncode') != returncode or returncode == 0
                    or process.get('deadline_seconds') != config['deadline_seconds']
                    or process.get('command') != [sys.executable, '-B', '-m', 'src.main']
                    or process.get('cwd') != str(config['agent_snapshot'])
                    or actual['usage'] is not None or token['usage'] is not None):
                raise RuntimeBindingError('inflight_timeout_process_evidence_untrusted')
            # A killed child cannot save a transport exception. Keep a separate
            # host terminal record; never manufacture Provider/Agent output or
            # release the unknown usage reservation for this actual attempt.
            save_new(evidence / 'wire' / (r['id'] + '.host-no-response.json'), dict(
                schema_version='official-entry-host-no-response.1', source='host_only',
                reason='confirmed_model_deadline_process_kill', id=r['id'],
                case_record_id=r['case_record_id'], nonce=config['nonce'],
                body_sha256=r['body_sha256'], process_sha256=file_sha(process_path),
                response_observed=False, unknown_usage_reserved=True))
        if (request['body_sha256'] != r['body_sha256'] or actual['input_bytes'] != r['input_bytes']
                or actual['settled'] != token['settled'] or actual['usage'] != token['usage']):
            raise RuntimeBindingError('transport_accounting_inconsistent')
    cap = _case_calls(config)
    if (cap is not None and len(sent)>cap or sum(Decimal(r['charged_cny']) for r in ledger['records'])>1
            or sum(r['charged_tokens'] for r in case['records'])>80000):
        raise RuntimeBindingError('case_authorized_budget_exceeded')
    report_path = Path(config['workspace']) / 'output/runtime-state/run-report.json'
    result = dict(mode='case', nonce=config['nonce'], case_id=config['case_id'],
        returncode=returncode, actual_http=len(sent), accounting_closed=True,
        timed_out=timed_out, agent_report_present=report_path.is_file(),
        agent_report_path=str(report_path) if report_path.is_file() else None,
        host_termination={'kind':'host_model_timeout', 'code':'production_600_second_deadline',
            'source':'host_only; not an Agent report'} if timed_out else None,
        postmortem_settled=postmortem, ledger=Ledger._summary(ledger),
        known_tokens=sum(r['charged_tokens'] for r in case['records'] if r['usage'] is not None),
        unknown_reserved_tokens=sum(r['charged_tokens'] for r in case['records'] if r['usage'] is None),
        unknown_attempts=sum(r['usage'] is None for r in ledger['records']),
        unknown_reserved_cny=float(sum(Decimal(r['charged_cny']) for r in ledger['records'] if r['usage'] is None)),
        cost_cny=float(sum(Decimal(r['charged_cny']) for r in ledger['records'])),
        command=[sys.executable, '-B', '-m', 'src.main'],
        model_seconds=max(0, case['last_seen']-case['started']))
    state = _registry(config['registry_path']); item = state['cases'][config['case_index']-1]
    if item['status'] != 'running' or item['attempt'] != config['nonce']:
        raise RuntimeBindingError('case_attempt_registry_mismatch')
    if config.get('development'):
        result['development'] = deepcopy(config['development'])
        result['development_budget'] = _development_adapter(config, Ledger).summary()
    save_new(evidence / 'runtime-receipt.json', result)
    item.update(status='closed', checkpoint_ledger_sha256=file_sha(config['ledger_path']),
        checkpoint_case_budget_sha256=file_sha(config['case_budget_path']), actual_http=len(sent),
        cost_cny=str(result['cost_cny']), receipt=str(evidence / 'runtime-receipt.json'),
        receipt_sha256=file_sha(evidence / 'runtime-receipt.json'))
    _atomic(config['registry_path'], state)
    return result


def run_official(workspace, agent_snapshot, evidence, *, environment, registry_path,
                 case_index, mode='case', shared_loop=None, deadline=600, development=None):
    if shared_loop is not None: raise RuntimeBindingError('production_cannot_borrow_smoke_budget')
    config = prepare_official(workspace, agent_snapshot, evidence, environment=environment,
        registry_path=registry_path, case_index=case_index, mode=mode, deadline=deadline,
        development=development)
    evidence = Path(config['evidence'])
    hook = evidence / 'host-hook'; hook.mkdir()
    # Site customization failure otherwise prints a warning and main continues.
    # Explicit immediate exit is essential to never run without the recorder.
    save_new(evidence / 'hook-config.json', {k: v for k, v in config.items() if k != 'environment'})
    code = ('import os\ntry:\n'
        ' import json\n from tools.threecase_evaluation_runtime import install_hooks\n'
        ' with open(os.environ["BB_HOST_HOOK_CONFIG"],encoding="utf-8") as f: install_hooks(json.load(f))\n'
        'except BaseException:\n os._exit(78)\n')
    (hook / 'sitecustomize.py').write_text(code, encoding='utf-8')
    base = {k: v for k, v in os.environ.items() if not k.startswith('BB_') and k not in
        ('DEEPSEEK_API_KEY', 'LUNA_API_KEY', 'LONGCAT_API_KEY', 'PYTHONPATH')}
    base.update(config['environment'])
    base.update(PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1', BB_HOST_HOOK_CONFIG=str(evidence / 'hook-config.json'),
        PYTHONPATH=os.pathsep.join([str(hook), str(Path(agent_snapshot).absolute()), str(Path(__file__).resolve().parents[1])]))
    command = [sys.executable, '-B', '-m', 'src.main']
    started = time.monotonic(); timed_out = False
    with (evidence / 'stdout.log').open('xb') as out, (evidence / 'stderr.log').open('xb') as err:
        process = subprocess.Popen(command, cwd=agent_snapshot, env=base, stdout=out, stderr=err)
        try: returncode = process.wait(timeout=deadline if mode == 'case' else 90)
        except subprocess.TimeoutExpired:
            timed_out = True; process.kill(); returncode = process.wait()
    secret = config['environment']['DEEPSEEK_API_KEY'].encode()
    for path in (evidence / 'stdout.log', evidence / 'stderr.log'):
        if secret in path.read_bytes(): path.write_bytes(path.read_bytes().replace(secret, b'[REDACTED]'))
    save_new(evidence / 'process.json', dict(command=command, cwd=str(agent_snapshot),
        returncode=returncode, elapsed_seconds=time.monotonic()-started, timed_out=timed_out,
        nonce=config['nonce'], case_id=config['case_id'], deadline_seconds=deadline,
        process_exit_confirmed=True,
        public_environment=_public_env(config['environment'])))
    return close_official(config, returncode, timed_out=timed_out)


SMOKE_SUFFIX = ('\nSynthetic communication test: read input/probe.txt and actual log line1; '
    'record typed candidate diagnosis citing log line1 and observed source/hash; '
    'apply the unique before-to-after edit; finish alone. No target build.')


def _assert_loaded_source(snapshot):
    """Direct smoke API must execute the same module bytes as the frozen package."""
    snapshot = Path(snapshot)
    for name, module in list(sys.modules.items()):
        if name == 'src' or name.startswith('src.'):
            origin = getattr(module, '__file__', None)
            if origin and Path(origin).suffix == '.py':
                relative = Path('src').joinpath(*name.split('.')[1:])
                target = snapshot / relative / '__init__.py' if Path(origin).name == '__init__.py' else snapshot / relative.with_suffix('.py')
                if not target.is_file() or file_sha(origin) != file_sha(target):
                    raise RuntimeBindingError('loaded_formal_module_differs_from_snapshot')


def run_smoke(snapshot, workspace, evidence, shared_config, generation, environment):
    """One new preparation smoke, charged only to the existing shared ledger.

    This explicitly uses the formal Controller smoke stage, because main's
    production stage is case1. The exact previously approved probe instruction
    is preserved here and is never used by ``run_official``.
    """
    if (shared_config.get('generation') != generation or shared_config.get('create') is not False
            or not generation or not Path(shared_config.get('path', '')).is_absolute()):
        raise RuntimeBindingError('smoke_generation_not_root_approved')
    from src.case_loader import Workspace
    from src.controller import run, SYSTEM
    from src.budget import Ledger, CaseBudget
    from src.providers import Provider
    from src.runtime_config import RuntimeConfig
    from src.tool_registry import specs
    from tools.loop_budget import SharedLoopBudget, SmokeLedgerAdapter
    _assert_loaded_source(snapshot)
    sha = agent_identity(snapshot)
    development = None
    if shared_config.get('dev') is True:
        from tools.development_round_contract import load_contract
        contract = load_contract(shared_config['contract_path'])
        development = {name: shared_config[name] for name in ('authority_path', 'contract_path', 'contract_sha256')}
        development.update(round_id=contract['round_id'], agent_commit=contract['agent']['commit'],
            partition_id=shared_config.get('partition_id', generation))
        development, contract, entry = _development_binding(development, snapshot, workspace, kind='smoke')
        if generation != development['partition_id']:
            raise RuntimeBindingError('development_smoke_partition_changed')
        authority = _json(development['authority_path'])
        if _no_links(shared_config['path']) != str(Path(authority['loop_root']) / 'total-budget.json'):
            raise RuntimeBindingError('development_smoke_total_path_changed')
        smoke_config = dict(mode='smoke', development=development, agent_snapshot=_no_links(snapshot),
            workspace=_no_links(workspace), ledger_path=entry['local_path'])
        ledger = _development_adapter(smoke_config, Ledger)
        shared = ledger.shared
    else:
        shared = SharedLoopBudget(shared_config['path'], create=False, **shared_config['authority'])
    before = shared.summary()
    available = (min(6,before['limits']['max_attempts']-before['attempts'])
        if before['limits']['max_attempts'] is not None else None)
    if available is not None and available<3:
        raise RuntimeBindingError('shared_remaining_cannot_fit_read_edit_finish')
    calls = entry['max_http'] if development else available
    evidence = Path(_no_links(evidence)); evidence.mkdir(parents=True, exist_ok=True)
    save_new(evidence / 'smoke-attempt.json', dict(generation=generation,
        snapshot_sha256=sha, shared_identity=before['identity'], before_actual_http=before['actual_http'],
        workspace=_no_links(workspace), max_http=calls, max_cny='3', once=True))
    workspace = Path(_no_links(workspace)); output = workspace / 'output/runtime-state'
    output.mkdir(parents=True, exist_ok=True)
    local_path = Path(entry['local_path']) if development else evidence / 'preparation-ledger.json'
    if local_path.exists() and _json(local_path)['records']:
        raise RuntimeBindingError('preparation_ledger_already_used')
    if development:
        local = ledger.local
    else:
        local = Ledger(local_path, 3, calls, {'deepseek': calls})
        ledger = SmokeLedgerAdapter(shared, local, generation)
    config = dict(mode='smoke', evidence=str(evidence), ledger_path=str(local_path), max_calls=calls,
        case_budget_path=str(output / 'case-budget.json'), nonce=uuid.uuid4().hex)
    if development:
        config.update(development=development, agent_snapshot=_no_links(snapshot), workspace=str(workspace))
    budget = CaseBudget(seconds=600, token_limit=80000, max_calls=calls,
        state_path=config['case_budget_path'])
    env = _environment(environment, workspace, development=development)
    old_env = os.environ.copy()
    try:
        os.environ.update(env)
        runtime_config = RuntimeConfig.from_env()
        provider = Provider(runtime_config.base_url, runtime_config.api_key, runtime_config.model,
            provider_id=runtime_config.provider, protocol=runtime_config.protocol,
            mode=runtime_config.mode, parameters=runtime_config.parameters, timeout=60, tool_specs=specs())
        recorder = TransportRecorder(config, provider.opener.open, mark_sent=ledger.mark_sent)
        provider.opener = recorder
        report = run(Workspace.load(workspace, development=False), provider, ledger, budget, output,
            stage='smoke', max_attempts=calls, max_output=4096, input_price=2, output_price=8,
            pricing_basis=runtime_config.pricing_basis, code_commit=env['BB_AGENT_CODE_COMMIT'],
            instruction=SYSTEM+SMOKE_SUFFIX, rag_enabled=True,
            checkpoint_rounds=runtime_config.checkpoint_rounds,
            convergence_fraction=runtime_config.convergence_fraction)
    finally:
        os.environ.clear(); os.environ.update(old_env)
    if agent_identity(snapshot) != sha: raise RuntimeBindingError('agent_changed_during_smoke')
    after = shared.summary(); local_summary = local.summary(); case = budget.summary()
    sent = [_json(p) for p in sorted((evidence / 'wire').glob('*.sent.json'))]
    outer = [r for r in after['records'] if r['generation'] == generation and r['accounting'] != 'cancelled']
    if (len(sent) != len(local_summary['records']) or len(sent) != len(outer)
            or len(sent) != after['actual_http']-before['actual_http']
            or any(not r['sent'] or not r['settled'] for r in outer)
            or {r['id'] for r in sent} != {r['local_id'] for r in outer}
            or {r['case_record_id'] for r in sent} != {r['id'] for r in case['records']}):
        raise RuntimeBindingError('smoke_wire_budget_not_closed')
    typed = any(d.get('next_action') == 'candidate' and d.get('candidate_plan') for d in report['diagnosis'])
    disk = (workspace / 'work/repo/input/probe.txt').read_bytes() == b'after\n'
    # Actual receipt/transaction evidence is retained in runtime-state; the host
    # separately audits read → diagnosis → committed transaction → finish.
    result = dict(schema_version='preparation-smoke-runtime.1', generation=generation,
        actual_http=len(sent), ledger=local_summary, case_budget=case,
        shared_before_actual_http=before['actual_http'], shared_after_actual_http=after['actual_http'],
        shared_summary=after, report=report, typed_diagnosis_observed=typed,
        disk_check=disk, interface_passed=typed and disk and report['termination']['kind']=='model_finished',
        production_instruction_override=True, snapshot_sha256=sha, accounting_closed=True,
        instruction_sha256=_sha((SYSTEM+SMOKE_SUFFIX).encode()))
    if development:
        result['development'] = deepcopy(development)
    save_new(evidence / 'smoke-runtime-receipt.json', result)
    return result
