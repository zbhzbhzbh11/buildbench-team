"""One explicit new Case on the existing financial authority; no batch path."""
import argparse
from contextlib import ExitStack
from copy import deepcopy
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import stat
import sys
import tarfile
from types import ModuleType, SimpleNamespace

CASE = 'lp-noble-uhub-6d84782cad'


def ref(path):
    path = Path(path)
    raw = path.read_bytes()
    return dict(path=str(path), bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())


def checked(reference):
    path = Path(reference['path'])
    raw = path.read_bytes()
    if (not path.is_absolute() or path.is_symlink() or path.resolve() != path
            or len(raw) != reference['bytes'] or hashlib.sha256(raw).hexdigest() != reference['sha256']):
        raise ValueError('single_case_reference_changed')
    return json.loads(raw)


def module(reference, name):
    path = Path(reference['path'])
    raw = path.read_bytes()
    if (not path.is_absolute() or path.is_symlink() or path.resolve() != path
            or len(raw) != reference['bytes'] or hashlib.sha256(raw).hexdigest() != reference['sha256']):
        raise ValueError('single_case_module_changed')
    value = ModuleType(name)
    value.__file__ = str(path)
    sys.modules[name] = value
    exec(compile(raw, str(path), 'exec', dont_inherit=True), value.__dict__)
    return value


def validate_launch(launch, policy, config):
    if not (launch.get('schema') == 'buildbench-single-case-launch-v1'
            and policy.get('schema') == 'buildbench-single-case-group-authorization-v1'
            and policy.get('scope') == 'single_case_R1_same_authority'
            and policy.get('case_id') == CASE
            and policy.get('fixed_denominator') == policy.get('max_workers') == 1
            and policy.get('allow_new_group_repeat_R1') is False
            and policy.get('agent_total_seconds') == config.get('agent_total_seconds') == 1200
            and config.get('max_rounds') == 1
            and config.get('website_write_enabled') is False
            and config.get('experiment_id') == policy.get('experiment_id')
            and [row.get('case_id') for row in config.get('cases', [])] == [CASE]):
        raise ValueError('single_case_launch_scope_invalid')


def load(launch_path):
    launch_ref = ref(launch_path)
    launch = checked(launch_ref)
    policy = checked(launch['group_authorization'])
    config = checked(policy['config'])
    validate_launch(launch, policy, config)
    if (launch['operator'] != ref(Path(__file__).resolve())
            or policy['runner_module'] != launch['operator']):
        raise ValueError('single_case_actual_operator_changed')
    previous_launch = checked(launch['predecessor_launch'])
    if previous_launch['group_authorization'] != policy['predecessor_group']:
        raise ValueError('single_case_predecessor_changed')
    old = module(previous_launch['operator'], '_onecase_bound_loader')
    context = old.load_context(launch['predecessor_launch'])
    if policy['authority_base_module'] != context.policy['authority_module']:
        raise ValueError('single_case_authority_base_changed')
    if policy['gateway_base_module'] != context.policy['gateway_module']:
        raise ValueError('single_case_gateway_base_changed')
    authority_mod = module(policy['authority_module'], '_onecase_authority_adapter')
    gateway_mod = module(policy['gateway_module'], '_onecase_gateway_adapter')
    authority_class = authority_mod.make_authority_class(context.modules['authority'])
    gateway_class = gateway_mod.make_gateway_class(context.modules['gateway'])
    prior_factory = context.authority_factory

    def authority_factory():
        return authority_class(prior_factory().budget, launch['group_authorization'])

    def tariff():
        value = checked(policy['pricing'])
        if value['model'] != context.model or value['rates_cny_per_m'] != {
                'cache_hit': '0.02', 'cache_miss': '1', 'output': '4'}:
            raise ValueError('single_case_frozen_tariff_changed')
        return {k: value[k] for k in ('valid_until', 'rates_cny_per_m')}

    context.launch, context.launch_ref = launch, launch_ref
    context.policy, context.config = policy, config
    context.group_ref = launch['group_authorization']
    context.freeze_sha256 = policy['freeze']['sha256']
    context.authority_factory = authority_factory
    context.gateway_module = SimpleNamespace(OldRouteGateway=gateway_class)
    context.tariff = tariff
    context.group_root = Path(config['hosted_rounds']['batch_root'])
    context.artifact_root = Path(launch_path).parent.parent / 'model-artifacts-v1'
    context.control_root = context.group_root / 'control'
    context.case_root = context.group_root / 'cases'
    context.storage_root = Path(policy['authority_lock']).parent / 'old-route-stages' / policy['group_id']
    context.recovery_directories, context.prior_executed_cases = {}, frozenset()
    return context


def prepare(context):
    result = context.worker_module.prepare(context.config, CASE,
        context.case_root / CASE, freeze_sha256=context.freeze_sha256)
    # This is source-only preparation; it cannot acquire a financial claim.
    return result


def capture_native(context):
    budget = context.authority_factory().budget
    with budget.lease(context.native.RUNNER_OWNER,
            successor_authorization_sha256=context.policy['successor_grant_sha256'],
            observe_only=True):
        state = deepcopy(budget._state(context.native.RUNNER_OWNER))
    return state


def worker(context):
    scheduler = checked(context.queue.ref(context.group_root / 'scheduler.json'))
    context.scheduler_identity = scheduler['identity']
    result = context.execute_worker_module.execute(context, CASE)
    context.queue.once(context.group_root / 'worker-result.json', result)
    return result


def export_handoff(context, before, returncode):
    q = context.queue
    after = capture_native(context)
    q.once(context.group_root / 'native-after.json', after)
    context.artifact_root.mkdir(parents=True, exist_ok=False)
    if any(after['runner_intents'].get(key) != row for key, row in before['runner_intents'].items()):
        raise ValueError('single_case_prior_financial_rows_changed')
    for key in ('legacy_opening', 'handoff', 'parallel_admission', 'runner_unknown_isolations',
                'budget_cap_amendment'):
        if after.get(key) != before.get(key):
            raise ValueError('single_case_prior_financial_identity_changed:' + key)
    if any(after.get('old_route_groups', {}).get(key) != value
           for key, value in before.get('old_route_groups', {}).items()):
        raise ValueError('single_case_prior_groups_changed')
    result_path = context.group_root / 'worker-result.json'
    result = q.read(result_path) if result_path.exists() else None
    folder = context.case_root / CASE
    source = folder / 'workspace/work/repo/input'
    files = {}
    if source.is_dir():
        archive = context.artifact_root / 'candidate-worktree.tar'
        with tarfile.open(archive, 'x', format=tarfile.PAX_FORMAT, dereference=False) as stream:
            stream.add(source, arcname='repo', recursive=True)
        files['observed_full_worktree'] = ref(archive)
    for name in ('agent-result.json', 'console.log', 'process-start-v2.json', 'process-exit.json',
                 'process-cleanup-v1.json'):
        path = folder / 'workspace/output' / name
        if path.exists():
            files[name] = ref(path)
    output = folder / 'workspace/output'
    if output.is_dir():
        archive = context.artifact_root / 'agent-output.tar'
        with tarfile.open(archive, 'x', format=tarfile.PAX_FORMAT, dereference=False) as stream:
            stream.add(output, arcname='output', recursive=True)
        files['original_Agent_outputs'] = ref(archive)
    requests = {k: v for k, v in after['runner_intents'].items() if k not in before['runner_intents']}
    request_hash = q.digest(context.worker_module._request(context.config, CASE, context.freeze_sha256))
    if any(row.get('old_route_group') != context.group_ref or
           row.get('intent', {}).get('stage_sha256') != request_hash for row in requests.values()):
        raise ValueError('single_case_foreign_new_financial_row')
    financial = dict(request_status_counts={}, request_count=len(requests),
                     actual_cny='0', original_unknowns_preserved=True,
                     legacy_opening_preserved=True, parallel_claims_preserved=True)
    from decimal import Decimal
    financial['actual_cny'] = str(sum((Decimal(r['actual_cny']) for r in requests.values()
                                    if r['status'] == 'settled'), Decimal(0)))
    for row in requests.values():
        counts = financial['request_status_counts']
        counts[row['status']] = counts.get(row['status'], 0) + 1
    budget = context.authority_factory().budget
    with budget.lease(context.native.RUNNER_OWNER,
            successor_authorization_sha256=context.policy['successor_grant_sha256'],
            observe_only=True):
        financial['native_snapshot'] = budget.snapshot()
    # Do not export the entire account request history into the small handoff.
    snap = financial['native_snapshot']
    financial['native_snapshot'] = {k: snap[k] for k in ('effective_combined_cap_cny',
        'combined_remaining_cny', 'halted', 'quarantined_unknown_cny', 'blocking_unresolved_cny')}
    handoff = dict(schema='buildbench-riscv061-model-stage-handoff-v1', case_id=CASE,
        observed_at=datetime.now(timezone.utc).isoformat(), launch=context.launch_ref,
        agent_zip=context.config['agent']['zip'], worker_returncode=returncode,
        actual_Agent_executed=result.get('actual_Agent_executed') if result else None,
        result=result, files=files, model_requests={k: {x: row[x] for x in
            ('status', 'reserve_cny', 'actual_cny', 'response_receipt') if x in row}
            for k, row in requests.items()}, financial=financial,
        target_build='root_to_verify_same_frozen_RISC_V_environment',
        repair_success=None, final_version_confirmed=False, website_actions=0)
    q.once(context.artifact_root.parent / 'handoff.model-stage.v1.json', handoff)
    return handoff


def run(context):
    q = context.queue
    context.group_root.mkdir(parents=True, exist_ok=True)
    marker = context.group_root / 'launch-intent.json'
    with ExitStack() as stack:
        for name in [context.policy['global_lock'], *context.policy['old_writer_locks']]:
            path = Path(name)
            if path.is_symlink() or path.resolve() != path:
                raise ValueError('single_case_original_lock_path_changed')
            lock = stack.enter_context(path.open('r+b'))
            info = os.fstat(lock.fileno())
            current = path.stat()
            if not stat.S_ISREG(info.st_mode) or (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino):
                raise ValueError('single_case_original_lock_inode_changed')
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        if marker.exists():
            raise ValueError('single_case_launch_intent_exists_no_replay')
        # Complete free source verification before claiming/starting paid work.
        prepare(context)
        now = context.native.datetime.now(context.native.timezone.utc)
        price = checked(context.policy['pricing'])
        if (not context.native.offpeak_interval(context.native.aware(now), 1320)
                or context.native.aware(price['valid_until']) < context.native.aware(now) +
                   context.native.timedelta(seconds=1320)):
            q.once(context.group_root / 'waiting-valley.json', dict(reason='full1320s_valley_required',
                observed_at=now.isoformat(), actual_Agent_executed=False, model_requests=0))
            return dict(status='waiting_valley', actual_Agent_executed=False)
        before = capture_native(context)
        q.once(context.group_root / 'native-before.json', before)
        identity = q.process_identity()
        q.once(context.group_root / 'scheduler.json', dict(identity=identity, launch=context.launch_ref))
        with context.authority_factory().lease() as authority:
            if authority.budget._state(context.native.RUNNER_OWNER) != before:
                raise ValueError('single_case_prelaunch_financial_state_changed')
            authority.register(identity, expected_state_sha256=ref(authority.budget.state_path)['sha256'])
        q.once(marker, dict(launch=context.launch_ref, identity=identity, case_id=CASE))
        with (context.group_root / 'worker-console.log').open('xb') as log:
            process = subprocess.Popen([sys.executable, '-X', 'utf8', '-B', str(Path(__file__).resolve()),
                '--launch', context.launch_ref['path'], '--action', 'worker'],
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            q.once(context.group_root / 'worker-start.json', dict(identity=q.process_identity(process.pid),
                scheduler=identity, launch=context.launch_ref))
            code = process.wait()
        q.once(context.group_root / 'worker-exit.json', dict(returncode=code,
            finished_at=datetime.now(timezone.utc).isoformat()))
        return export_handoff(context, before, code)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--launch', required=True)
    parser.add_argument('--action', required=True, choices=['prepare', 'run', 'worker'])
    args = parser.parse_args()
    context = load(Path(args.launch))
    result = {'prepare': prepare, 'run': run, 'worker': worker}[args.action](context)
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)


if __name__ == '__main__':
    main()
