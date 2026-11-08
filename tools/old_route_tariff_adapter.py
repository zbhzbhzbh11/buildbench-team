"""Real hooks for the single-owner tariff maintenance state machine.

Only the explicit CLI performs external operations. Frozen runtime contexts and
credentials are loaded in short-lived subprocesses, never in the controller.
No model API, ledger mutation, signals, or stage replay exists in this module.
"""
import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
from types import ModuleType

PRICING_URL = 'https://api-docs.deepseek.com/zh-cn/quick_start/pricing/'
RATES = {'cache_hit': '0.02', 'cache_miss': '1', 'output': '4'}
MINIMUM_START_SECONDS = 1320
TTL = timedelta(hours=4)
RESERVE = Decimal('2.225152')


class AdapterWait(RuntimeError):
    def __init__(self, code, *, retry_after_seconds=0):
        self.code = code
        self.retryable = True
        self.retry_after_seconds = retry_after_seconds
        super().__init__(code)


def need(value, code):
    if not value: raise AdapterWait(code)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def digest(value): return hashlib.sha256(encoded(value)).hexdigest()


def plain(value):
    p = Path(value)
    need(p.is_absolute() and p.resolve() == p and not any(x.is_symlink() for x in (p, *p.parents)), 'plain_path_required')
    return p


def ref(path):
    p = plain(path); info = p.stat()
    need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'regular_single_link_reference_required')
    raw = p.read_bytes()
    return dict(path=str(p), bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())


def raw_checked(reference):
    need(isinstance(reference, dict) and set(reference) == {'path', 'bytes', 'sha256'}, 'reference_shape_invalid')
    p = plain(reference['path']); raw = p.read_bytes()
    need(ref(p) == reference and len(raw) == reference['bytes'] and hashlib.sha256(raw).hexdigest() == reference['sha256'], 'reference_changed')
    return raw


def checked(reference): return json.loads(raw_checked(reference))


def once(path, value=None, *, raw=None):
    p = plain(path); p.parent.mkdir(parents=True, exist_ok=True)
    data = encoded(value) + b'\n' if raw is None else raw
    if p.exists(): need(p.read_bytes() == data, 'immutable_record_changed')
    else:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data); stream.flush(); os.fsync(stream.fileno())
        if os.name == 'posix':
            directory_fd = os.open(p.parent, os.O_RDONLY | os.O_DIRECTORY)
            try: os.fsync(directory_fd)
            finally: os.close(directory_fd)
    return ref(p)


def aware(value):
    result = datetime.fromisoformat(value) if isinstance(value, str) else value
    need(isinstance(result, datetime) and result.tzinfo is not None, 'aware_time_required')
    return result


def utc(): return datetime.now(timezone.utc).isoformat()


def safe_failure(error):
    # Never stringify the original exception or retain headers/credential text.
    code = error.code if isinstance(error, AdapterWait) else 'isolated_operation_wait'
    delay = getattr(error, 'retry_after_seconds', 0)
    delay = delay if type(delay) in (int, float) and 0 <= delay < float('inf') else 0
    return dict(ok=False, code=code, retry_after_seconds=delay, error_type=type(error).__name__)


def load_module(reference, name):
    raw = raw_checked(reference)
    module = ModuleType(name); module.__file__ = reference['path']; sys.modules[name] = module
    exec(compile(raw, module.__file__, 'exec', dont_inherit=True), module.__dict__)
    return module


def process_identity(pid=None):
    pid = os.getpid() if pid is None else pid
    fields = Path('/proc', str(pid), 'stat').read_text().rsplit(')', 1)[1].split()
    return dict(pid=pid, proc_start_ticks=int(fields[19]), boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip())


def process_dead(identity):
    try:
        p = Path('/proc', str(identity['pid']), 'stat')
        fields = p.read_text().rsplit(')', 1)[1].split()
        return fields[0] in ('Z', 'X') or process_identity(identity['pid']) != identity
    except FileNotFoundError: return True
    except (OSError, ValueError, KeyError, IndexError, TypeError): return False


def validate_adoption(policy, group_ref, scheduler):
    state = json.loads(Path(policy['authority_lock']).with_name('authority.json').read_bytes())
    registration = state.get('old_route_groups', {}).get(policy['group_id'])
    need(registration is not None, 'adopt_registration_pending')
    need(registration['group_authorization'] == group_ref and registration['scheduler'] == scheduler,
        'adopt_scheduler_identity_changed')
    return scheduler


def lock_records(path):
    p = plain(path); info = p.stat(); rows = []
    target = (os.major(info.st_dev), os.minor(info.st_dev), info.st_ino)
    for line in Path('/proc/locks').read_text().splitlines():
        words = line.split()
        try:
            if words[1] == '->': words.pop(1)
            major, minor, inode = words[5].split(':')
            if (int(major, 16), int(minor, 16), int(inode)) == target:
                rows.append(dict(type=words[1], kind=words[2], mode=words[3], pid=int(words[4])))
        except (ValueError, IndexError): continue
    return dict(path=str(p), device=info.st_dev, inode=info.st_ino, records=rows)


def idle_facts(state, policy, group_ref, *, finished=process_dead, locks=lock_records):
    """Read-only: immutable identities checked; unknown processes never mean dead."""
    groups = []
    for gid, registration in state.get('old_route_groups', {}).items():
        claims = registration['claims']
        for entry in claims.values():
            if entry['status'] == 'closed': checked(entry['terminal'])
        groups.append(dict(group_id=gid, scheduler_finished=finished(registration['scheduler']),
            all_claims_closed=all(e['status'] == 'closed' for e in claims.values()),
            workers_finished=all(finished(e['claim']['worker']) for e in claims.values())))
    current = state.get('old_route_groups', {}).get(policy['group_id'])
    need(current is not None and current['group_authorization'] == group_ref, 'current_group_registration_changed')
    expected = {r['intent_id']: r for r in policy['old_unknowns']}
    rows = state['runner_intents']
    need({k for k, r in rows.items() if r['status'] == 'unknown'} == set(expected), 'foreign_unknown_intents_wait')
    need(all(digest(rows[k]) == r['record_sha256'] for k, r in expected.items()), 'original_unknown_changed')
    need(digest(state['legacy_opening']) == policy['legacy_opening_sha256'], 'legacy_opening_changed')
    parallel = state.get('parallel_admission')
    parallel_dead = (not parallel or (finished(parallel['scheduler']) and
        all(finished(e['claim']['worker']) for e in parallel.get('claims', {}).values())))
    paths = list(dict.fromkeys([policy['global_lock'], policy['authority_lock'], *policy.get('old_writer_locks', [])]))
    records = [locks(p) for p in paths]
    open_rows = [k for k, r in rows.items() if r['status'] in ('reserved', 'sending')]
    workers_dead = all(g['workers_finished'] for g in groups) and parallel_dead
    closed = all(g['all_claims_closed'] for g in groups)
    parents_dead = all(g['scheduler_finished'] for g in groups) and parallel_dead
    available = not any(r['records'] for r in records)
    return dict(ready=parents_dead and workers_dead and closed and available and not open_rows,
        groups=groups, workers_dead=workers_dead, claims_closed=closed, schedulers_dead=parents_dead,
        original_lock_available=available, locks=records, reserved_sending_ids=open_rows,
        original_unknown_ids=sorted(expected), parallel_processes_dead=parallel_dead)


def load_context(launch_ref):
    launch = checked(launch_ref)
    operator = load_module(launch['operator'], '_tariff_sealed_old_route_context')
    return operator.load_context(launch_ref)


RUNTIME_FIELDS = ('code_commit','operator','source_modules','account_module','dependency_review','fixed_inputs_preflight')
FIXED_PLAN_FIELDS = ('experiment_id','config','freeze','agent_zip','model','native_writer','authority_id','period_id',
    'authority_lock','global_lock','successor_grant_sha256','native_authorization_sha256','budget_amendment',
    'effective_combined_cap_cny','max_workers','agent_total_seconds','fixed_denominator')


def successor_plan(reference, authorization_ref, initial_launch, current_policy):
    plan = checked(reference)
    need(plan.get('schema') == 'buildbench-old-route-maintenance-successor-plan-v1' and
        plan.get('explicit_human_authorization') is True and plan.get('authorization_evidence') == authorization_ref and
        plan.get('initial_launch_ref') == initial_launch and
        plan.get('fixed_identity') == {k: current_policy[k] for k in FIXED_PLAN_FIELDS}, 'successor_plan_identity_changed')
    runtime = plan.get('runtime')
    need(isinstance(runtime, dict) and set(runtime) == set(RUNTIME_FIELDS), 'successor_runtime_shape_invalid')
    expected = {'authority','gateway','queue','worker','execute_worker'}
    need(set(runtime['source_modules']) == expected, 'successor_modules_shape_invalid')
    for r in [runtime['operator'], runtime['account_module'], runtime['dependency_review'],
        runtime['fixed_inputs_preflight'], *runtime['source_modules'].values(), plan['code_review']]: raw_checked(r)
    for key in ('preparation_overlay', 'prepared_input_recoveries', 'input_recovery_module'):
        if key in plan: raw_checked(plan[key])
    need('prepared_input_recoveries' not in plan or 'input_recovery_module' in plan, 'input_recovery_module_required')
    return plan


def authorize(reference, launch_ref, successor_plan_ref=None):
    auth = checked(reference); launch = checked(launch_ref); g = checked(launch['group_authorization'])
    fields = ('experiment_id','config','freeze','period_id','authority_id','effective_combined_cap_cny',
        'max_workers','agent_total_seconds','fixed_denominator','agent_zip','model')
    need(auth.get('schema') == 'buildbench-old-route-automatic-tariff-authorization-v1' and
        auth.get('explicit_human_authorization') is True and auth.get('automatic_tariff_maintenance_authorized') is True and
        all(auth.get(k) == g.get(k) for k in fields) and auth.get('effective_combined_cap_cny') == '200' and
        auth.get('fixed_denominator') == 200 and auth.get('max_workers') == 4 and auth.get('agent_total_seconds') == 1200 and
        auth.get('only_offpeak') is True and auth.get('all_spent_and_unknown_holds_preserved') is True and
        auth.get('paid_stage_replay_authorized') is False and auth.get('topup_or_cap_increase_authorized') is False and
        auth.get('Agent_model_ZIP_strategy_change_authorized') is False, 'maintenance_authorization_identity_changed')
    initial = checked(auth['initial_launch_ref']); original = initial['group_authorization']
    runtime = {k: launch[k] for k in RUNTIME_FIELDS}; original_runtime = {k: initial[k] for k in RUNTIME_FIELDS}
    planned = None if successor_plan_ref is None else successor_plan(successor_plan_ref, reference, auth['initial_launch_ref'], g)
    need(runtime == original_runtime or (planned is not None and runtime == planned['runtime']),
        'maintenance_frozen_sources_changed')
    seen = set(); cursor = launch['group_authorization']
    while cursor != original:
        need(cursor['sha256'] not in seen, 'maintenance_continuation_cycle')
        seen.add(cursor['sha256']); body = checked(cursor)
        need(body.get('maintenance_continuation') is True and body.get('continuation_of') is not None,
            'maintenance_outside_authorized_lineage')
        cursor = body['continuation_of']
    raw_checked(original)
    return auth


def queue_facts(context, extra_directories=None):
    executable, blocked, unclosed, pending = [], [], [], []
    root = Path(context.group_root)
    directories = dict(context.recovery_directories)
    for cid, folder in (extra_directories or {}).items():
        need(cid not in directories or Path(directories[cid]) == Path(folder), 'recovery_mapping_overlap')
        directories[cid] = folder
    for case in context.config['cases']:
        cid = case['case_id']; folder = Path(directories.get(cid, root / 'cases' / cid))
        plain(folder)
        claimed = (folder / 'worker-process-intent.json').exists()
        execution_path = folder / 'old-route-execution.json'
        result = json.loads(execution_path.read_bytes()) if execution_path.exists() else None
        if result is not None and result.get('status') == 'inputblocked': blocked.append(cid)
        if claimed and not (folder / 'worker-exit.json').exists(): unclosed.append(cid)
        if ((claimed or (folder / 'result.json').exists()) and result is None) or (
            result is not None and result.get('actual_Agent_executed') is not True and result.get('status') != 'inputblocked'):
            pending.append(cid)
        if not claimed and not (folder / 'result.json').exists() and (cid not in context.prior_executed_cases or cid in directories):
            executable.append(cid)
    return dict(executable_cases=executable, inputblocked_cases=blocked, unclosed_queue_cases=unclosed,
        unresolved_execution_cases=pending, remaining_work=bool(executable or blocked or unclosed or pending),
        full200_complete=not (executable or blocked or unclosed or pending))


def recovery_preview(context, launch_ref, plan_ref, authorization_ref):
    if plan_ref is None: return {}
    authorization = authorize(authorization_ref, launch_ref, plan_ref)
    plan = successor_plan(plan_ref, authorization_ref, authorization['initial_launch_ref'], context.policy)
    if plan.get('prepared_input_recoveries') is None or plan['prepared_input_recoveries'] == context.policy.get('prepared_input_recoveries'):
        return {}
    prospective = dict(context.policy, continuation_of=context.group_ref,
        group_id=context.policy['group_id']+'-maintenance', maintenance_continuation=True,
        authorization_evidence=authorization_ref)
    for key in ('preparation_overlay','prepared_input_recoveries','input_recovery_module'):
        if key in plan: prospective[key] = plan[key]
    # This helper is pure metadata validation, not a second runtime context.
    helper = load_module(plan['input_recovery_module'], '_maintenance_bound_input_recovery_preview')
    directories, _, _ = helper.validate(prospective, context.config, plan['prepared_input_recoveries'])
    return directories


def observe_context(context, launch_ref, *, successor_plan_ref=None, authorization_ref=None):
    state_path = Path(context.policy['authority_lock']).with_name('authority.json')
    raw = state_path.read_bytes(); state = json.loads(raw)
    if context.policy['group_id'] not in state.get('old_route_groups', {}):
        return dict(child_status='dead', workers_dead=False, claims_closed=False, fees_reconciled=False,
            original_lock_available=False, reserved_or_sending=False, unresolved_intents=True,
            remaining_work=True, admission_ready=False, next_offpeak_at=None,
            evidence=dict(reason='child_exited_before_native_registration_pending_no_replay', launch=launch_ref))
    facts = idle_facts(state, context.policy, context.group_ref)
    preview = recovery_preview(context, launch_ref, successor_plan_ref, authorization_ref) if facts['ready'] else {}
    queue = queue_facts(context, preview)
    stable = raw == state_path.read_bytes()
    window = context.native.offpeak_interval(datetime.now(timezone.utc), MINIMUM_START_SECONDS)
    stop = state_path.with_name('STOP').exists()
    # Native/register and startup funding check remain authoritative; no GET here.
    ready = facts['ready'] and stable and bool(queue['executable_cases']) and not stop
    return dict(child_status='dead', workers_dead=facts['workers_dead'], claims_closed=facts['claims_closed'],
        fees_reconciled=not facts['reserved_sending_ids'], original_lock_available=facts['original_lock_available'],
        reserved_or_sending=bool(facts['reserved_sending_ids']), unresolved_intents=False,
        remaining_work=queue['remaining_work'] or not facts['workers_dead'] or not facts['claims_closed'] or
            not facts['schedulers_dead'] or bool(facts['reserved_sending_ids']),
        admission_ready=ready and window, next_offpeak_at=next_offpeak(context),
        evidence=dict(idle=facts, queue=queue, native_sha256=hashlib.sha256(raw).hexdigest(), stable=stable,
            launch=launch_ref, offpeak=window, authority_STOP=stop,
            successor_recovery_directories={k:str(v) for k,v in preview.items()},
            reason='inputblocked_pending_no_replay' if queue['inputblocked_cases'] and not queue['executable_cases'] else 'observed'))


def next_offpeak(context):
    start = datetime.now(timezone.utc)
    if context.native.offpeak_interval(start, MINIMUM_START_SECONDS): return start.isoformat()
    start = start.replace(second=0, microsecond=0)
    for minutes in range(1, 8 * 24 * 60):
        candidate = start + timedelta(minutes=minutes)
        if context.native.offpeak_interval(candidate, MINIMUM_START_SECONDS): return candidate.isoformat()
    return None


def account_guard(output, requests):
    """Installed only in isolated account child, after sealed imports."""
    output = plain(output)
    def guard(event, args):
        if event in ('subprocess.Popen', 'os.system', 'os.fork', 'os.kill', 'os.killpg', 'fcntl.flock'):
            raise AdapterWait('account_child_execution_signal_or_lease_forbidden')
        if event == 'open':
            name, mode, flags = args
            if isinstance(name, (str, bytes, os.PathLike)) and isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
                need(Path(name).resolve().is_relative_to(output), 'account_child_production_write_forbidden')
        if event == 'http.client.connect':
            _, host, port = args
            need(host == 'api.deepseek.com' and port == 443, 'account_child_HTTPS_host_forbidden')
        if event == 'http.client.send':
            connection, raw = args
            first = raw.split(b'\r\n', 1)[0].split(b' ')
            need(getattr(connection, 'host', None) == 'api.deepseek.com' and len(first) == 3 and
                first[0] == b'GET' and first[1] in (b'/models', b'/user/balance') and first[2] == b'HTTP/1.1',
                'account_child_POST_or_route_forbidden')
            path = first[1].decode('ascii')
            need(sum(r['path'] == path for r in requests) < 3, 'account_child_GET_bound_exceeded')
            requests.append(dict(method='GET', path=path, at=utc()))
    return guard


def collect_materials(context, launch_ref, output, *, install_guard=True):
    """Before/after exact Native bytes surround same-account metadata/balance GET."""
    output = plain(output); output.mkdir(parents=True, exist_ok=True)
    policy = context.policy; path = Path(policy['authority_lock']).with_name('authority.json')
    before = path.read_bytes(); state = json.loads(before)
    idle_before = idle_facts(state, policy, context.group_ref)
    need(idle_before['ready'], 'waiting_natural_drain')
    need(not path.with_name('STOP').exists(), 'authority_STOP_wait')
    requests = []
    if install_guard: sys.addaudithook(account_guard(output, requests))
    before_ref = once(output / 'native-before.json', raw=before)
    ib = once(output / 'idle-before.json', idle_before)
    started = utc(); key = context.credential_provider()
    try: account = context.account_getter(key)
    finally: key = None
    ended = utc()
    need(account.get('source') == 'authenticated_read_only_provider_api' and account.get('currency') == 'CNY' and
        account.get('account_identity_sha256') == policy['account_identity_sha256'] and
        account.get('model') == policy['model'] and Decimal(account['cash_cny']) >= 0, 'same_account_model_required')
    need(aware(started) <= aware(account['observed_at']) <= aware(ended), 'account_observation_time_invalid')
    account_ref = once(output / 'account.json', account)
    after = path.read_bytes(); idle_after = idle_facts(json.loads(after), policy, context.group_ref)
    need(before == after and idle_after['ready'], 'native_changed_during_GET_wait')
    after_ref = once(output / 'native-after.json', raw=after); ia = once(output / 'idle-after.json', idle_after)
    section = context.config['hosted_rounds']['incremental_gateway']
    native_auth = checked(section['authority_authorization'])
    release_path = Path(native_auth['release_runtime']) / 'model-proxy/trial-ledger.json'
    release_ref = ref(release_path); release = checked(release_ref)
    need(release_ref['sha256'] == state['handoff']['release_ledger_sha256'] and
        all(r['status'] == 'settled' for r in release['intents'].values()), 'release_ledger_changed')
    rows = {k: dict(row_sha256=digest(r), actual_cny=r['actual_cny']) for k, r in state['runner_intents'].items() if r['status'] == 'settled'}
    for r in state['runner_intents'].values():
        if r['status'] == 'settled':
            usage = context.native.valid_usage(r['usage'], r.get('intent', {}).get('output_token_limit', 16000))
            need(context.native._charge(usage, 'off_peak') == Decimal(r['actual_cny']), 'settled_usage_price_changed')
    runner_spent = sum((Decimal(r['actual_cny']) for r in rows.values()), Decimal(0))
    release_spent = sum((Decimal(r['actual_cny']) for r in release['intents'].values()), Decimal(0))
    need(release_spent == Decimal(state['handoff']['release_spent_cny']), 'release_handoff_changed')
    unknown = {r['intent_id']: state['runner_intents'][r['intent_id']] for r in policy['old_unknowns']}
    unknown_held = sum((Decimal(r['reserve_cny']) for r in unknown.values()), Decimal(0))
    legacy_held = Decimal(state['legacy_opening']['unknown_reserved_cny']); cash = Decimal(account['cash_cny'])
    query = once(output / 'query.json', dict(schema='buildbench-fixed-account-GET-evidence-v1', started_at=started,
        ended_at=ended, HTTP_requests=requests, actual_GET_count=len(requests), POST=0, models=0, leases=0, production_writes=0))
    preserved = once(output / 'preserved-unknowns.json', dict(original_unknown_rows=unknown,
        legacy_opening=state['legacy_opening'], legacy_opening_sha256=digest(state['legacy_opening'])))
    material = dict(schema='buildbench-cash-net-opening-raw-materials-v1', frozen_launch=launch_ref,
        group_authorization=context.group_ref, native_before=before_ref, native_after=after_ref, native_bytes_unchanged=True,
        idle_before=ib, idle_after=ia, account=account_ref, query=query, runner_spent_cny=str(runner_spent),
        release_ledger_original=release_ref, release_spent_cny=str(release_spent), preserved_unknowns=preserved,
        net_cash_cny=str(cash), net_cash_less_preserved_holds_cny=str(cash-unknown_held-legacy_held),
        remaining_cap_after_spent_and_holds_cny=str(Decimal(policy['effective_combined_cap_cny'])-runner_spent-release_spent-unknown_held),
        capture_completed_at=utc(), production_writes=0, models=0, POST=0, leases=0)
    return once(output / 'materials.json', material)


def seal_successor(previous_child, tariff, materials_ref, output, *, now=None, authorization_ref=None, successor_plan_ref=None):
    now = aware(now or utc()); output = plain(output)
    need(authorization_ref is not None, 'maintenance_authorization_required')
    authorization = authorize(authorization_ref, previous_child['launch'], successor_plan_ref)
    launch = checked(previous_child['launch']); previous = launch['group_authorization']; g = deepcopy(checked(previous))
    p = checked(tariff['reference']); raw_checked(p['raw_ref']); materials = checked(materials_ref)
    need(p.get('source_url') == PRICING_URL and p.get('offpeak_policy_verified') is True and p.get('http_status') == 200 and
        p['model'] == g['model'] and p['rates_cny_per_m'] == RATES, 'unsupported_rate_wait')
    need(aware(p['observed_at']) <= now and now + timedelta(seconds=MINIMUM_START_SECONDS) < aware(p['valid_until']) and
        aware(p['valid_until']) <= aware(p['observed_at']) + TTL, 'fresh_tariff_window_required')
    need(materials['frozen_launch'] == previous_child['launch'] and materials['group_authorization'] == previous and
        materials['native_bytes_unchanged'] is True and materials['native_before']['sha256'] == materials['native_after']['sha256'] and
        checked(materials['idle_before'])['ready'] and checked(materials['idle_after'])['ready'], 'opening_material_identity_changed')
    raw = raw_checked(materials['native_before']); state = json.loads(raw)
    need(Path(g['authority_lock']).with_name('authority.json').read_bytes() == raw, 'native_changed_before_seal_wait')
    # Repeat all live-process/locks checks after GET, immediately before sealing.
    need(idle_facts(state, g, previous)['ready'], 'waiting_natural_drain')
    need(Decimal(materials['net_cash_less_preserved_holds_cny']) >= RESERVE and
        Decimal(materials['remaining_cap_after_spent_and_holds_cny']) >= RESERVE, 'cash_or_cap_wait')
    need(g['effective_combined_cap_cny'] == '200' and g['max_workers'] == 4 and g['agent_total_seconds'] == 1200 and
        g['fixed_denominator'] == 200 and launch['code_commit'] == g['code_commit'], 'frozen_execution_identity_changed')
    need(g.get('explicit_human_authorization') is True, 'automatic_maintenance_authorization_missing')
    for reference in [launch['operator'], launch['account_module'], launch['dependency_review'],
        *launch['source_modules'].values(), g['native_writer'], g['config'], g['freeze']]: raw_checked(reference)
    output.mkdir(parents=True, exist_ok=True)
    auth = once(output / 'authorization-evidence.json', dict(schema='buildbench-old-route-maintenance-scope-evidence-v1',
        explicit_human_authorization=True, source_kind='inherited_explicit_user_automatic_tariff_maintenance',
        previous_authorization=g['authorization_evidence'], same_experiment=g['experiment_id'], fixed_denominator=200,
        automatic_maintenance_authorization=authorization_ref,
        max_workers=4, created_at=now.isoformat(), original_200_cap_unchanged=True, all_unknowns_preserved=True,
        original_fees_never_reset=True, paid_stage_replay_authorized=False, Agent_ZIP_model_strategy_unchanged=True,
        website_operations_authorized=False, topup_authorized=False,
        automatic_tariff_maintenance_scope='Hash-bound explicit automatic maintenance authorization; unchanged execution and original shared period.'))
    rows = {k: dict(row_sha256=digest(r), actual_cny=r['actual_cny']) for k, r in state['runner_intents'].items() if r['status'] == 'settled'}
    index = once(output / 'cash-opening-settled-index.json', dict(schema='buildbench-old-route-cash-opening-settled-index-v1',
        snapshot_sha256=materials['native_before']['sha256'], rows=rows, runner_spent_cny=materials['runner_spent_cny']))
    g.update(group_id=g['group_id']+'-maintenance', continuation_of=previous, maintenance_continuation=True,
        authorization_evidence=authorization_ref, pricing=tariff['reference'])
    g.pop('additional_zero_dispatch_recoveries', None)
    if successor_plan_ref is not None:
        plan = successor_plan(successor_plan_ref, authorization_ref, authorization['initial_launch_ref'], g)
        launch.update(deepcopy(plan['runtime']))
        g.update(code_commit=launch['code_commit'], runner_module=launch['operator'])
        for name, key in dict(authority='authority_module', gateway='gateway_module', queue='queue_module',
            worker='worker_module', execute_worker='execute_worker_module').items():
            g[key] = launch['source_modules'][name]
        for key in ('preparation_overlay', 'prepared_input_recoveries', 'input_recovery_module'):
            if key in plan: g[key] = deepcopy(plan[key])
    fields = ('group_id','experiment_id','config','freeze','authority_id','period_id','authority_lock',
        'native_authorization_sha256','successor_grant_sha256','account_identity_sha256','model','native_writer',
        'authority_module','authorization_evidence')
    query = checked(materials['query']); account = checked(materials['account'])
    need(query['POST'] == query['models'] == query['leases'] == 0 and account['account_identity_sha256'] == g['account_identity_sha256'] and
        account['model'] == g['model'] and aware(query['started_at']) <= aware(account['observed_at']) <= now and
        now - aware(account['observed_at']) <= timedelta(seconds=60), 'fresh_same_account_material_required')
    opening = once(output / 'cash-opening.json', dict(schema='buildbench-old-route-cash-opening-v1',
        scope='net_balance_opening_with_full_unresolved_holds', explicit_human_authorization=True,
        **{k: g[k] for k in fields}, native_snapshot=materials['native_before'], snapshot_observed_at=query['started_at'],
        snapshot_time_basis='native_bytes_identical_before_and_after_the_recorded_GET_interval', runner_settled_index=index,
        opening_runner_spent_cny=materials['runner_spent_cny'], release_ledger=materials['release_ledger_original'],
        opening_release_spent_cny=materials['release_spent_cny'], opening_balance=materials['account'],
        opening_net_cash_cny=materials['net_cash_cny'], input_materials=materials_ref, query_evidence=materials['query'],
        original_unknowns_evidence=materials['preserved_unknowns'], issued_at=now.isoformat()))
    review = once(output / 'source-review.json', dict(schema='buildbench-old-route-automatic-tariff-maintenance-review-v1',
        code_commit=launch['code_commit'], code_changed=launch['code_commit'] != checked(previous)['code_commit'],
        previous_source=previous, previous_source_review=g['code_review'],
        operator=launch['operator'], source_modules=launch['source_modules'], native_writer=g['native_writer'],
        adapter_module=ref(Path(__file__).resolve()), new_pricing=tariff['reference'], cash_opening=opening,
        successor_plan=successor_plan_ref, approved_runtime_review=None if successor_plan_ref is None else plan['code_review'],
        scope_evidence=auth,
        input_materials=materials_ref, same_Agent_model_ZIP_config_freeze=True, same_200_cap=True,
        all_fees_and_holds_preserved=True, no_live_frozen_file_replacement=True, requires_natural_idle=True))
    g.update(cash_opening=opening, code_review=review, issued_at=now.isoformat())
    group = once(output / 'group-authorization.json', g); launch['group_authorization'] = group
    launch_ref = once(output / 'launch.json', launch)
    return dict(launch=launch_ref, group_authorization=group, epoch_directory=str(output), predecessor=previous_child)


class RealHooks:
    def __init__(self, root, collector_ref, *, process_dead=process_dead, authorization_ref=None, successor_plan_ref=None):
        self.root = plain(root); self.collector_ref = collector_ref; self.process_dead = process_dead
        self.authorization_ref = authorization_ref
        self.successor_plan_ref = successor_plan_ref
        self.children = {}
        self.module_reference = ref(Path(__file__).resolve())

    def _sources(self):
        raw_checked(self.module_reference)
        for reference in (self.authorization_ref,self.successor_plan_ref):
            if reference is not None: raw_checked(reference)

    def clock(self): return datetime.now(timezone.utc)

    def preparation_contract(self):
        self._sources()
        return dict(schema='buildbench-old-route-metadata-preparation-contract-v1',
            metadata_and_readonly_GET_only=True, claims=False, funding=False, model_POST=False,
            controller_spawn=False, retire_before_spawn_only=True, adapter_module=self.module_reference,
            authorization=self.authorization_ref, successor_plan=self.successor_plan_ref)

    def _operation(self, action, request, directory):
        self._sources()
        directory = plain(directory); directory.mkdir(parents=True, exist_ok=True)
        request = dict(request, adapter_module=self.module_reference)
        request_ref = once(directory / (action+'-request.json'), request)
        argv = [sys.executable, '-X', 'utf8', '-B', str(Path(__file__).resolve()), '_operation',
            '--action', action, '--request', request_ref['path'], '--expected-request-sha256', request_ref['sha256']]
        with (directory / (action+'-console.log')).open('xb') as stream:
            result = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                timeout=180, env=child_environment())
        response = directory / (action+'-response.json')
        need(response.exists(), 'isolated_operation_response_missing')
        value = json.loads(response.read_bytes())
        if result.returncode != 0 or value.get('ok') is not True:
            raise AdapterWait(value.get('code', 'isolated_operation_wait'), retry_after_seconds=value.get('retry_after_seconds', 0))
        return value['result']

    def observe(self, now_iso, child):
        self._sources()
        self.children = {pid: p for pid, p in self.children.items() if p.poll() is None}
        if not self.process_dead(child['scheduler']):
            return dict(child_status='alive', workers_dead=False, claims_closed=False, fees_reconciled=False,
                original_lock_available=False, reserved_or_sending=False, unresolved_intents=False,
                remaining_work=True, admission_ready=False, next_offpeak_at=None,
                evidence=dict(reason='observing_existing_scheduler_no_context_or_GET', scheduler=child['scheduler']))
        directory = self.root / 'observations' / (aware(now_iso).strftime('%Y%m%dT%H%M%S%fZ'))
        return self._operation('observe', dict(launch=child['launch'], successor_plan=self.successor_plan_ref,
            authorization=self.authorization_ref), directory)

    def refresh(self, now_iso, refresh_id):
        self._sources()
        need(re.fullmatch('[a-zA-Z0-9_-]{1,128}', refresh_id), 'refresh_identity_invalid')
        output = self.root / 'pricing' / refresh_id; proof_path = output / 'public-price-proof.json'
        if proof_path.exists(): proof_ref = ref(proof_path); p = checked(proof_ref); raw_checked(p['raw_ref'])
        else:
            collector = load_module(self.collector_ref, '_maintenance_public_tariff_collector')
            try: raw = collector.fetch_public()
            except Exception as error:
                delay = getattr(error, 'retry_after_seconds', 0)
                delay = delay if type(delay) in (int, float) and 0 <= delay < float('inf') else 0
                once(output / 'fetch-error.json', dict(schema='buildbench-old-route-public-price-fetch-failure-v1',
                    source_url=PRICING_URL, observed_at=utc(), code='public_pricing_GET_failed',
                    error_type=type(error).__name__, retry_after_seconds=delay))
                raise AdapterWait('public_pricing_GET_failed', retry_after_seconds=delay) from None
            raw_ref = once(output / 'official-pricing.html', raw=raw)
            fetched_at = utc()
            once(output / 'fetch-evidence.json', dict(schema='buildbench-old-route-public-price-fetch-v1',
                source_url=PRICING_URL, observed_at=fetched_at, http_status=200, raw_ref=raw_ref,
                account_GETs=0, model_POSTs=0))
            try: parsing = collector.extract_tariff(raw)
            except ValueError as error:
                # Never make changed prices look like the Native75 supported price.
                # Capture exact raw bytes even when the strict existing parser refuses.
                if str(error) == 'provider_tariff_changed':
                    rates = incompatible_rates(collector, raw)
                    if rates is not None:
                        observed = datetime.now(timezone.utc)
                        rejected = dict(schema='buildbench-old-route-unsupported-tariff-observation-v1',
                            source_url=PRICING_URL, observed_at=observed.isoformat(),
                            valid_until=(observed+TTL).isoformat(), model=collector.MODEL,
                            rates_cny_per_m=rates, supported_by_native75=False, raw_ref=raw_ref)
                        rejected_ref = once(output / 'unsupported-price-proof.json', rejected)
                        return dict(reference=rejected_ref, rates=dict(cache_hit=rates['cache_hit'],
                            input=rates['cache_miss'], output=rates['output']),
                            valid_from=rejected['observed_at'], valid_until=rejected['valid_until'],
                            offpeak_until=rejected['valid_until'])
                allowed_codes = {'provider_tariff_changed':'unsupported_rate_wait',
                    'pricing_model_version_or_endpoint_changed':'public_model_identity_changed',
                    'provider_offpeak_policy_changed':'public_offpeak_policy_changed'}
                code = allowed_codes.get(str(error), 'public_pricing_parse_changed')
                once(output / 'parse-error.json', dict(schema='buildbench-old-route-public-price-parse-failure-v1',
                    source_url=PRICING_URL, observed_at=fetched_at, http_status=200,
                    raw_ref=raw_ref, code=code, error_type=type(error).__name__, new_epoch_allowed=False))
                raise AdapterWait(code) from None
            need(collector.OFFPEAK == RATES, 'unsupported_rate_wait')
            observed = datetime.now(timezone.utc)
            p = dict(schema='buildbench-runner200-offpeak-tariff-observation-v1', source_url=PRICING_URL,
                observed_at=observed.isoformat(), valid_until=(observed+TTL).isoformat(), model=collector.MODEL,
                rates_cny_per_m=RATES, offpeak_policy_verified=True, http_status=200, parsing_evidence=parsing, raw_ref=raw_ref)
            proof_ref = once(proof_path, p)
        return tariff_view(proof_ref, p)

    def prepare(self, now_iso, epoch, tariff, previous_child):
        self._sources()
        need(type(epoch) is int and epoch >= 1, 'epoch_invalid')
        output = self.root / 'epochs' / f'{epoch:06d}'
        existing = output / 'prepared-child.json'
        if existing.exists():
            saved = checked(ref(existing))
            self._validate_prepared(saved, tariff, previous_child, output)
            return saved
        # Each failed capture gets a new immutable attempt; partial capture is never resumed.
        attempt = output / ('attempt-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
        materials_ref = self._operation('materials', dict(launch=previous_child['launch']), attempt / 'capture')
        sealed = seal_successor(previous_child, tariff, materials_ref, attempt / 'sealed',
            authorization_ref=self.authorization_ref, successor_plan_ref=self.successor_plan_ref)
        # Cold preflight in another process validates current frozen loader/Native contract.
        self._operation('preflight', dict(launch=sealed['launch']), attempt / 'preflight')
        once(existing, sealed)
        return sealed

    def _validate_prepared(self, saved, tariff, previous_child, output):
        need(plain(saved['epoch_directory']).is_relative_to(output), 'prepared_epoch_directory_changed')
        launch = checked(saved['launch']); policy = checked(launch['group_authorization'])
        need(saved['group_authorization'] == launch['group_authorization'] and
            policy['continuation_of'] == checked(previous_child['launch'])['group_authorization'] and
            policy['pricing'] == tariff['reference'] and saved['predecessor'] == previous_child,
            'prepared_child_binding_changed')
        authorize(self.authorization_ref, saved['launch'], self.successor_plan_ref)
        review = checked(policy['code_review']); scope = checked(review['scope_evidence'])
        opening = checked(policy['cash_opening'])
        need(policy['authorization_evidence'] == self.authorization_ref and
            scope.get('automatic_maintenance_authorization') == self.authorization_ref and
            review.get('successor_plan') == self.successor_plan_ref and opening['group_id'] == policy['group_id'] and
            opening['authorization_evidence'] == policy['authorization_evidence'], 'prepared_authorization_changed')
        snapshot = raw_checked(opening['native_snapshot'])
        need(Path(policy['authority_lock']).with_name('authority.json').read_bytes() == snapshot, 'prepared_native_changed_wait')
        for r in (opening['runner_settled_index'],opening['release_ledger'],opening['opening_balance'],policy['pricing']): raw_checked(r)

    def reconcile_intent(self, now_iso, intent):
        self._sources()
        output = plain(intent['prepared_child']['epoch_directory']); receipt = output / 'child-process.json'
        if receipt.exists():
            value = checked(ref(receipt))
            need(value['intent_id'] == intent['intent_id'] and value['launch'] == intent['prepared_child']['launch'], 'spawn_receipt_identity_changed')
            return dict(status='started', child=dict(intent['prepared_child'], scheduler=value['scheduler']), evidence=ref(receipt))
        # No PID receipt is not proof the Popen never happened. Never re-spawn.
        return dict(status='unknown', evidence=dict(reason='spawn_receipt_absent_no_replay'))

    def spawn(self, now_iso, intent):
        self._sources()
        child = intent['prepared_child']; output = plain(child['epoch_directory'])
        need(not (output / 'spawn-ticket.json').exists(), 'spawn_already_attempted_reconcile_only')
        checked(child['launch'])
        ticket = once(output / 'spawn-ticket.json', dict(intent_id=intent['intent_id'], prepared_child=child,
            adapter_module=ref(Path(__file__).resolve()), created_at=now_iso))
        argv = [sys.executable, '-X', 'utf8', '-B', str(Path(__file__).resolve()), '_operation', '--action', 'launch',
            '--request', ticket['path'], '--expected-request-sha256', ticket['sha256']]
        with (output / 'scheduler-console.log').open('xb') as stream:
            process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                start_new_session=True, env=child_environment())
            self.children[process.pid] = process
        for _ in range(100):
            result = self.reconcile_intent(now_iso, intent)
            if result['status'] == 'started': return result
            time.sleep(.02)
        return dict(status='unknown', evidence=dict(reason='child_start_handshake_pending_no_replay', ticket=ticket))


def child_environment():
    return dict(PATH='/usr/local/bin:/usr/bin:/bin', HOME='/home/han', LC_ALL='C.UTF-8', TZ='UTC', PYTHONDONTWRITEBYTECODE='1')


def incompatible_rates(collector, raw):
    """Read real changed cells for diagnostics only; never authorize new prices."""
    try:
        markup = collector.PricingMarkup(); markup.feed(raw.decode('utf8')); markup.close()
        tables = [t for t in markup.tables if t and any(c[0] == collector.MODEL['model'] for c in t[0])]
        if len(tables) != 1: return None
        header, *rows = collector.grid(tables[0]); column = header.index(collector.MODEL['model'])
        rates = {}
        for row in rows:
            if row[0] != '价格' or row[2] != '空闲时段': continue
            key = collector.PRICE_LABELS.get(collector.compact(row[1]))
            value = re.fullmatch(r'([0-9]+(?:\.[0-9]+)?)元', collector.compact(row[column]))
            if key and value: rates[key] = value[1]
        if set(rates) == set(RATES) and rates != RATES: return rates
    except (AttributeError, ValueError, IndexError, UnicodeError): pass
    return None


def tariff_view(reference, p=None):
    p = checked(reference) if p is None else p
    need(p['rates_cny_per_m'] == RATES, 'unsupported_rate_wait')
    raw_checked(p['raw_ref'])
    return dict(reference=reference, rates=dict(cache_hit='0.02', input='1', output='4'),
        valid_from=p['observed_at'], valid_until=p['valid_until'], offpeak_until=p['valid_until'])


def operation(action, request_ref):
    request = checked(request_ref); folder = Path(request_ref['path']).parent
    need(request.get('adapter_module') == ref(Path(__file__).resolve()), 'adapter_source_changed')
    if action == 'launch':
        need(request['adapter_module'] == ref(Path(__file__).resolve()), 'adapter_source_changed')
        child = request['prepared_child']; launch = checked(child['launch']); config = checked(checked(launch['group_authorization'])['config'])
        python = config['hosted_rounds']['python']; raw_checked(python); raw_checked(launch['operator'])
        need(Path(sys.executable).resolve() == Path(python['path']).resolve(), 'frozen_python_required')
        once(folder / 'child-process.json', dict(schema='buildbench-old-route-maintenance-child-process-v1',
            intent_id=request['intent_id'], launch=child['launch'], scheduler=process_identity(), started_at=utc()))
        os.execv(python['path'], [python['path'], '-X', 'utf8', '-B', launch['operator']['path'], 'run',
            '--launch', child['launch']['path'], '--expected-launch-sha256', child['launch']['sha256']])
        raise AssertionError('exec unexpectedly returned')
    context = load_context(request['launch'])
    if action == 'observe': result = observe_context(context, request['launch'], successor_plan_ref=request.get('successor_plan'),
        authorization_ref=request.get('authorization'))
    elif action == 'materials': result = collect_materials(context, request['launch'], folder)
    elif action == 'preflight':
        # No lease/register: load_context already checks full source/config/recovery bindings.
        result = dict(launch=request['launch'], status='sealed_cold_context_verified', model_requests=0, ledger_writes=0)
    else: raise AdapterWait('operation_invalid')
    once(folder / (action+'-response.json'), dict(ok=True, result=result))


def main(argv=None):
    sys.dont_write_bytecode = True
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    maintain = sub.add_parser('maintain')
    maintain.add_argument('--state-root', type=Path, required=True)
    maintain.add_argument('--adopt-launch', type=Path, required=True)
    maintain.add_argument('--expected-launch-sha256', required=True)
    maintain.add_argument('--adopt-pid', type=int, required=True)
    maintain.add_argument('--adopt-start-ticks', type=int, required=True)
    maintain.add_argument('--adopt-boot-id', required=True)
    maintain.add_argument('--collector', type=Path, required=True)
    maintain.add_argument('--expected-collector-sha256', required=True)
    maintain.add_argument('--authorization', type=Path, required=True)
    maintain.add_argument('--expected-authorization-sha256', required=True)
    maintain.add_argument('--refresh-ahead-seconds', type=int, default=1800)
    maintain.add_argument('--successor-plan', type=Path)
    maintain.add_argument('--expected-successor-plan-sha256')
    maintain.add_argument('--poll-seconds', type=float, default=30)
    maintain.add_argument('--once', action='store_true')
    internal = sub.add_parser('_operation')
    internal.add_argument('--action', choices=('observe', 'materials', 'preflight', 'launch'), required=True)
    internal.add_argument('--request', type=Path, required=True)
    internal.add_argument('--expected-request-sha256', required=True)
    args = parser.parse_args(argv)
    need(os.name == 'posix' and os.geteuid() == 1000, 'canonical_han_Linux_required')
    if args.command == '_operation':
        request = ref(args.request); need(request['sha256'] == args.expected_request_sha256, 'operation_request_changed')
        try: operation(args.action, request)
        except Exception as error:
            once(args.request.parent / (args.action+'-response.json'), safe_failure(error))
            return 1
        return 0
    root = plain(args.state_root); launch_ref = ref(args.adopt_launch)
    need(launch_ref['sha256'] == args.expected_launch_sha256, 'adopt_launch_changed')
    collector_ref = ref(args.collector); need(collector_ref['sha256'] == args.expected_collector_sha256, 'collector_source_changed')
    authorization_ref = ref(args.authorization)
    need(authorization_ref['sha256'] == args.expected_authorization_sha256, 'maintenance_authorization_changed')
    need((args.successor_plan is None) == (args.expected_successor_plan_sha256 is None), 'successor_plan_hash_required')
    plan_ref = ref(args.successor_plan) if args.successor_plan is not None else None
    if plan_ref is not None: need(plan_ref['sha256'] == args.expected_successor_plan_sha256, 'successor_plan_changed')
    authorize(authorization_ref, launch_ref, plan_ref)
    launch = checked(launch_ref); policy = checked(launch['group_authorization'])
    need(0 < args.poll_seconds <= 60, 'poll_interval_invalid')
    need(args.refresh_ahead_seconds >= 1800, 'refresh_before_case_cutoff_required')
    initial = dict(launch=launch_ref, group_authorization=launch['group_authorization'],
        scheduler=dict(pid=args.adopt_pid, proc_start_ticks=args.adopt_start_ticks, boot_id=args.adopt_boot_id))
    validate_adoption(policy, launch['group_authorization'], initial['scheduler'])
    identity = {k: policy[k] for k in ('experiment_id','config','freeze','model','agent_zip','authority_id','period_id',
        'authority_lock','global_lock','effective_combined_cap_cny','max_workers','agent_total_seconds')}
    identity.update(adapter_module=ref(Path(__file__).resolve()), collector=collector_ref, authorization=authorization_ref)
    if plan_ref is not None: identity['successor_plan'] = plan_ref
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from tools.old_route_tariff_maintenance import MaintenanceController
    controller = MaintenanceController(root, identity=identity, initial_child=initial, initial_tariff=tariff_view(policy['pricing']),
        refresh_ahead_seconds=args.refresh_ahead_seconds)
    hooks = RealHooks(root, collector_ref, authorization_ref=authorization_ref, successor_plan_ref=plan_ref)
    with controller.owner():
        while True:
            value = controller.tick(datetime.now(timezone.utc), hooks)
            print(json.dumps(value, ensure_ascii=False), flush=True)
            if args.once: return 0
            time.sleep(args.poll_seconds)


if __name__ == '__main__':
    try: raise SystemExit(main())
    except AdapterWait as error:
        print(json.dumps(dict(status='recoverable_wait', code=error.code, retryable=True)), flush=True)
        raise SystemExit(2)
