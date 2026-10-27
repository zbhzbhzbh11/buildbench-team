"""Local process/time/budget controls around the unchanged staged Agent.

The child imports its Controller/Provider from agent_root. This module supplies
execution controls, never repair instructions, patches or historical answers.
"""
import contextlib
import decimal
import hashlib
import importlib
import json
import math
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import types
import uuid

from .source import save
from .vm_broker_client import BrokerUncertain

D = decimal.Decimal
REPO = pathlib.Path(__file__).resolve().parents[2]


class AgentExpired(BaseException):
    """Must bypass Controller/Provider's ordinary error/retry handlers."""


class RequestExpired(TimeoutError):
    pass


class CandidateSaved(BaseException):
    """Operational stop: do not let the Controller turn this into another attempt."""
    def __init__(self, delivery, seconds):
        self.delivery, self.seconds = delivery, seconds


def _read(path):
    return json.loads(pathlib.Path(path).read_text(encoding='utf-8-sig'))


def _totals(records):
    spent = sum((D(str(x['cost_cny'])) for x in records if x['status'] == 'settled'), D(0))
    held = sum((D(str(x['reservation_cny'])) for x in records if x['status'] != 'settled'), D(0))
    return spent, held


def _provider_parameters(config):
    """Explicit personal development profiles; never select an official model."""
    provider = config.get('provider')
    if config.get('mode') != 'development' or not isinstance(provider, dict):
        raise ValueError('controlled_personal_development_provider_required')
    if provider.get('name') == 'longcat':
        from .runner import provider_parameters
        return provider_parameters(config)
    if (provider.get('name') != 'deepseek' or provider.get('model') != 'deepseek-flash'
            or provider.get('protocol') != 'responses'
            or provider.get('endpoint') != 'https://api.deepseek.com/responses'):
        raise ValueError('controlled_provider_config_invalid')
    pricing = config.get('pricing', {})
    try:
        rates = tuple(D(str(pricing.get(name))) for name in (
            'uncached_input_cny_per_m', 'cached_input_cny_per_m', 'output_cny_per_m'))
    except decimal.InvalidOperation:
        raise ValueError('provider_pricing_invalid') from None
    if (pricing.get('currency') != 'CNY'
            or rates not in ((D(1), D('0.02'), D(4)), (D(2), D('0.04'), D(8)))):
        raise ValueError('provider_pricing_invalid')
    return {'endpoint': provider['endpoint'], 'model': provider['model'],
            'input_cny_per_m': str(rates[0]), 'cached_input_cny_per_m': str(rates[1]),
            'output_cny_per_m': str(rates[2])}


def authorization(config, run):
    """Validate before Ledger.__init__, which otherwise creates new files."""
    control = config['controlled_runtime']
    baseline_bytes = pathlib.Path(control['authorization_baseline']).read_bytes()
    if hashlib.sha256(baseline_bytes).hexdigest() != control.get('authorization_baseline_sha256'):
        raise ValueError('authorization_baseline_changed')
    baseline = json.loads(baseline_bytes.decode('utf-8-sig'))
    path = pathlib.Path(config.get('ledger_path', ''))
    if not path.is_file() or str(path.resolve()) != str(pathlib.Path(baseline['shared_ledger']).resolve()):
        raise ValueError('existing_shared_ledger_required')
    book = _read(path)
    shared_limit = D(200) if (control.get('delivery_policy') == 'after_delivery'
        and baseline.get('authorization_kind') in ('user-platform-rounds-200cny','user-local-rounds-200cny')
        and config.get('budget_cap_cny') == 200) else D(100)
    if D(str(book['limit_cny'])) != shared_limit or D(str(baseline['limit_cny'])) != shared_limit:
        raise ValueError('shared_ledger_limit_must_remain100')
    count = baseline['ledger_records_start']
    if type(count) is not int or count < 0 or len(book['records']) < count:
        raise ValueError('ledger_prefix_missing')
    prefix_path = pathlib.Path(run)/'controlled-ledger-prefix.json'
    prefix = baseline.get('ledger_records_prefix')
    if prefix is None and prefix_path.exists():
        prefix = _read(prefix_path)['records']
    if prefix is None:
        prefix = book['records'][:count]
        save(prefix_path, {'records': prefix})
    if len(prefix) != count or book['records'][:count] != prefix:
        raise ValueError('ledger_prefix_changed')
    spent, held = _totals(prefix)
    if spent != D(baseline['settled_start_cny']) or held != D(baseline['reserved_start_cny']):
        raise ValueError('ledger_prefix_totals_changed')
    if spent + held != D(baseline['baseline_committed_cny']):
        raise ValueError('ledger_prefix_committed_changed')
    limit = D(baseline['additional_limit_cny'])
    scope = baseline.get('additional_budget_scope')
    if scope is None:
        maximum = D(10)  # Original additional-five authorization remains capped.
    elif scope == 'remaining_shared_limit':
        maximum = shared_limit-spent-held
    else:
        raise ValueError('additional_group_limit_invalid')
    if not limit.is_finite() or not 0 < limit <= maximum:
        raise ValueError('additional_group_limit_invalid')
    return path, prefix, limit


class GroupLedger:
    def __init__(self, raw, prefix, limit, budget_error, deadline):
        self.raw, self.prefix, self.limit = raw, prefix, limit
        self.budget_error, self.deadline = budget_error, deadline

    def reserve(self, amount, stage):
        self.deadline.remaining()
        amount = D(str(amount))
        if not amount.is_finite() or amount <= 0:
            raise ValueError('invalid_reservation')
        # One lock covers BOTH checks and the append. No nested Ledger lock.
        with self.raw.lock():
            book = self.raw.load()
            if book['records'][:len(self.prefix)] != self.prefix:
                raise ValueError('ledger_prefix_changed')
            spent, held = _totals(book['records'])
            new_spent, new_held = _totals(book['records'][len(self.prefix):])
            if amount > self.raw.limit-spent-held or amount > self.limit-new_spent-new_held:
                raise self.budget_error('model_budget_insufficient')
            ticket = uuid.uuid4().hex
            book['records'].append({'id': ticket, 'stage': stage,
                                   'reservation_cny': float(amount), 'status': 'unsettled'})
            self.raw.save(book)
        return ticket

    def settle(self, *args):
        return self.raw.settle(*args)


def shared_ledger(config, path, limit):
    """Keep every VM-profile reserve/settle in the native host lock domain."""
    if 'vm_runner' in config:
        from .vm_authority import HostLedger
        ledger = HostLedger(config)
        if ledger.path.resolve() != pathlib.Path(path).resolve():
            raise ValueError('VM_budget_authority_path_changed')
        return ledger
    from src.budget import Ledger
    return Ledger(path, limit)


class WallBudget:
    def __init__(self, started, seconds):
        self.end = started + seconds

    def remaining(self, cap=None):
        left = self.end-time.monotonic()
        if left <= 0:
            raise AgentExpired('agent_deadline')
        return left if cap is None else min(left, cap)

    @contextlib.contextmanager
    def guard(self, cap=None):
        seconds = self.remaining(cap)
        previous_handler = signal.getsignal(signal.SIGALRM)
        previous_timer = signal.getitimer(signal.ITIMER_REAL)
        started = time.monotonic()
        def expire(signum, frame):
            if time.monotonic() >= self.end:
                raise AgentExpired('agent_deadline')
            raise RequestExpired('request_wall_deadline')
        signal.signal(signal.SIGALRM, expire)
        signal.setitimer(signal.ITIMER_REAL, min(seconds, previous_timer[0]) if previous_timer[0] > 0 else seconds)
        try:
            yield
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous_handler)
            if previous_timer[0] > 0:
                left = previous_timer[0]-(time.monotonic()-started)
                if left > 0:
                    signal.setitimer(signal.ITIMER_REAL, left, previous_timer[1])

    def sleep(self, seconds):
        with self.guard():
            time.sleep(seconds)
        self.remaining()


def _processes():
    result = {}
    for p in pathlib.Path('/proc').iterdir():
        if not p.name.isdigit():
            continue
        try:
            fields = (p/'stat').read_text().rsplit(')', 1)[1].split()
            result[int(p.name)] = (int(fields[1]), int(fields[2]), int(fields[19]))
        except (OSError, ValueError, IndexError):
            pass
    return result


def _owned(pid, known=None):
    rows = _processes(); found = {p for p, (parent, group, start) in rows.items() if p != pid and (parent == pid or group == pid)}
    while True:
        updated = found | {p for p, (parent, group, start) in rows.items() if parent in found}
        if updated == found:
            break
        found = updated
    result = dict(known or {})
    result.update({p: rows[p][2] for p in found})
    return result


def _kill_owned(pid, known=None):
    owned = _owned(pid, known); rows = _processes(); killed = []
    for p, started in owned.items():
        if p in rows and rows[p][2] == started:
            try:
                os.kill(p, signal.SIGKILL); killed.append(p)
            except ProcessLookupError:
                pass
    return killed


def cleanup_containers(workspace):
    """Never kill by guessed Case/container name; require exact owned mounts."""
    if not shutil.which('docker'):
        return []
    ws = pathlib.Path(workspace).resolve()
    ids = subprocess.check_output(['docker', 'ps', '-aq'], text=True, timeout=5).split()
    if not ids:
        return []
    rows = json.loads(subprocess.check_output(['docker', 'inspect', *ids], text=True, timeout=5))
    removed = []
    for row in rows:
        mounts = [m.get('Source', '') for m in row.get('Mounts', []) if m.get('Type') == 'bind']
        if not any(pathlib.Path(p).resolve().is_relative_to(ws) for p in mounts):
            continue
        subprocess.run(['docker', 'rm', '-f', row['Id']], check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
        removed.append(row['Id'])
    return removed


def _callable(spec):
    module, name = spec.split(':', 1)
    return getattr(importlib.import_module(module), name)


def _builder(workspace, case, run, config):
    spec = config['controlled_runtime'].get('feedback_factory')
    if spec:
        return _callable(spec)(workspace, case, run, config)
    from .validator import Builder
    from .environment import normalize_arch
    profile = config.get('build_profiles', {}).get(normalize_arch(case['platform']['target_arch']))
    if profile is None:
        raise ValueError('controlled_case_requires_explicit_environment')
    return Builder(workspace, case, run, environment=profile)


def _execution_failure(exc, *, initializing):
    """Keep known contract errors identifiable without publishing arbitrary text."""
    known = {'external_round_evidence_identity_mismatch',
             'independent_quality_feedback_binding_mismatch', 'initial_log_empty',
             'controlled_provider_config_invalid',
             'controlled_personal_development_provider_required',
             'provider_pricing_invalid', 'controlled_case_requires_explicit_environment',
             'broker_guest_requires_frozen_provider', 'credential_unavailable'}
    code = exc.args[0] if isinstance(exc, ValueError) and len(exc.args) == 1 else None
    return {'model_status': 'environment_error', 'stop_reason': type(exc).__name__,
            'build_status': 'unverified',
            'error_code': code if isinstance(code, str) and code in known else 'unclassified_execution_error',
            'error_stage': 'agent_initialization' if initializing else 'agent_execution'}


def _delivery_failure(workspace, exc):
    """Expose bounded, allowlisted facts; arbitrary error/log text stays local."""
    result = {'status': 'failed', 'reason': type(exc).__name__,
              'error': 'source_delivery_exception', 'stage': 'source_delivery',
              'summary': 'Source delivery failed; cause unclassified.',
              'log_status': 'unavailable'}
    if isinstance(exc, TimeoutError):
        result.update(error='source_delivery_timeout', summary='Source delivery timed out.')
        return result
    code, _, claimed_log = str(exc).partition(':')
    known = {
        'source_command_failed': ('source_export', 'Source package command failed.'),
        'expected_one_export_dsc': ('source_identity', 'Expected exactly one exported DSC.'),
        'package_identity_changed': ('source_identity', 'Exported source identity changed.'),
        'dsc_checksum_mismatch': ('source_identity', 'Exported source checksum mismatch.'),
        'unsafe_dsc_reference': ('source_identity', 'Exported source reference is unsafe.'),
        'missing_source_files': ('source_identity', 'Exported source files are missing.'),
        'roundtrip_file_or_mode_changed': ('source_roundtrip_identity', 'Clean unpack changed file content or mode.'),
        'patch_sequence_changed': ('source_roundtrip_identity', 'Clean unpack changed the patch sequence.'),
        'model_tree_changed_during_export': ('source_export_identity', 'Candidate changed during source export.')}
    if not isinstance(exc, ValueError) or code not in known:
        return result
    stage, summary = known[code]
    result.update(error=code, stage=stage, summary=summary)
    root = pathlib.Path(workspace).absolute()
    destination = root/'output/agent-delivery'
    try:
        if code == 'source_command_failed':
            log = pathlib.Path(claimed_log).absolute()
            if log not in (destination/'source-build.log', destination/'roundtrip.log'):
                return result
            if log.name == 'roundtrip.log':
                result['stage'] = 'source_roundtrip_unpack'
        else:
            log = destination/('roundtrip.log' if stage == 'source_roundtrip_identity' else 'source-build.log')
        # The Agent has exited. Still refuse escaped, linked or missing evidence.
        relative = log.relative_to(root)
        if any((root/pathlib.Path(*relative.parts[:n])).is_symlink()
               for n in range(len(relative.parts)+1)):
            return result
        if not log.is_file() or log.stat().st_nlink != 1:
            return result
        with log.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            size = stream.seek(0, os.SEEK_END)
            offset = max(0, size-65536)
            stream.seek(offset)
            tail = stream.read(65536).decode('utf-8', errors='replace')
            if offset:
                tail = tail.partition('\n')[2]  # Ignore a possibly partial record.
        result.update(log_status='available', log=relative.as_posix(),
                      log_sha256=digest, log_bytes=size)
        # Templates, optional numeric locations only: no paths, headers, secrets
        # or arbitrary log lines are copied into the top-level delivery result.
        if code == 'source_command_failed':
            line = re.search(r'^(?:patch: \*{4} malformed|error: corrupt) patch at line (\d{1,9})(?::|$)', tail, re.M)
            if line:
                result.update(detail_code='malformed_patch', summary='Malformed patch at line '+line[1]+'.')
            elif re.search(r'^dpkg-source: error: unexpected end of diff(?:\s|$)', tail, re.M):
                result.update(detail_code='unexpected_end_of_diff', summary='Source command failed: unexpected end of diff.')
    except (OSError, ValueError):
        pass
    return result


def _export_candidate(workspace, config):
    """Source identity only; this function never grants build acceptance."""
    out = workspace/'output'
    exporter = config['controlled_runtime'].get('exporter')
    if exporter:
        export = _callable(exporter)
    else:
        from .source import export_worktree
        export = export_worktree
    try:
        delivery = export(workspace, out/'agent-delivery')
        if delivery.get('status') == 'verified':
            from .source import inventory
            delivery['roundtrip_inventory_sha256'] = hashlib.sha256(
                json.dumps(inventory(out/'agent-delivery/roundtrip'), sort_keys=True).encode()).hexdigest()
        return delivery
    except Exception as exc:
        return _delivery_failure(workspace, exc)


def execute(job, secret):
    """Child only: current staged classes, operational wrappers only."""
    ws = pathlib.Path(job['workspace']); out = ws/'output'; cfg = job['config']
    deadline = WallBudget(job['started_monotonic'], job['seconds'])
    client = None; result = None; first_edit = None; build_seconds = 0; requests = 0
    old_time = None; tool_events = []; active_build = None
    def checkpoint():
        # Controller writes trajectory.json directly. Keep an independent
        # atomic checkpoint so a hard kill cannot destroy the last safe copy.
        save(out/'controlled-trajectory.json', client.events if client else [])
        save(out/'controlled-tools.json', tool_events)
        save(out/'controlled-checkpoint.json', {'first_edit_seconds': first_edit,
            'model_rounds': requests, 'build_attempts': client.builds if client else 0,
            'synchronous_build_feedback_seconds': build_seconds,
            'active_build_started_monotonic': active_build})
    try:
        with deadline.guard():
            guest = 'vm_broker' in cfg
            broker = None
            if guest:
                from .vm_broker_client import from_config, RemoteLedger
                # Validate host Smoke/log admission before importing any Agent
                # context; their frozen evidence paths belong to Windows.
                broker = from_config(cfg, secret, _read(ws/'input/case.json'), deadline.remaining())
            if cfg['controlled_runtime'].get('delivery_policy') == 'after_delivery' and not guest:
                from .platform_rounds import require_smoke,require_log_audit
                require_smoke(cfg);require_log_audit(cfg)
            parameters = _provider_parameters(cfg)
            sys.path.insert(0, job['agent_root'])
            from src.case_adapter import CaseContext
            from src.controller import AutoRepairClient
            from src.file_tools import tree_hash
            from src.budget import Ledger, BudgetExceeded
            from src.provider import Provider
            from src import provider as provider_module
            context = CaseContext.load(ws, 'development')
            if guest:
                ledger = RemoteLedger(broker, out/'broker-rpc-state.json')
                provider_key = 'host-broker-placeholder'
            else:
                path, prefix, group_limit = authorization(cfg, job['run'])
                ledger = GroupLedger(shared_ledger(cfg, path, _read(path)['limit_cny']), prefix, group_limit, BudgetExceeded, deadline)
                provider_key = secret
            factory = cfg['controlled_runtime'].get('provider_factory')
            if guest and factory:
                raise ValueError('broker_guest_requires_frozen_provider')
            provider = (_callable(factory)(provider_key, ledger, out/'wire', cfg, ws) if factory else
                        Provider(provider_key, ledger, out/'wire', retries=cfg['transport_retries'],
                            max_output=cfg['max_output_tokens'], timeout=cfg['timeout_seconds'], **parameters))
            if guest:
                # Supply the adapter before the first Provider request. The
                # frozen Provider's reserve/raw transport/settle stay intact.
                provider.transport = lambda raw: ledger.transport(raw, provider.timeout)
            secret = ''; original_transport = provider.transport
            cap = min(cfg['timeout_seconds'], cfg['controlled_runtime'].get('request_seconds', 600), 600)
            def transport(raw):
                provider.timeout = deadline.remaining(cap)
                attempt = uuid.uuid4().hex
                event = {'attempt_id': attempt, 'started_monotonic': time.monotonic(),
                         'timeout_seconds': provider.timeout, 'request_sha256': hashlib.sha256(raw).hexdigest(),
                         'request_bytes': len(raw)}
                def observe(value):
                    with (out/'transport-observations.jsonl').open('a') as stream:
                        stream.write(json.dumps(value)+'\n'); stream.flush()
                observe({**event, 'kind': 'start'})
                try:
                    with deadline.guard(cap):
                        response = original_transport(raw)
                    deadline.remaining(); event['outcome'] = 'received'; return response
                except BaseException as exc:
                    event.update(outcome='interrupted' if isinstance(exc, AgentExpired) else 'error',
                                 error_type=type(exc).__name__, http_status=getattr(exc, 'code', None))
                    raise
                finally:
                    event.update(kind='end', ended_monotonic=time.monotonic()); observe(event)
            provider.transport = transport
            old_time = provider_module.time; provider_module.time = types.SimpleNamespace(sleep=deadline.sleep)
            deferred = cfg['controlled_runtime'].get('delivery_policy') == 'after_delivery'
            original_backend = None if deferred else _builder(ws, job['case'], pathlib.Path(job['run']), cfg)
            def backend(candidate):
                nonlocal active_build, build_seconds
                deadline.remaining(); active_build = time.monotonic(); checkpoint()
                try:
                    with deadline.guard():
                        return original_backend(candidate)
                finally:
                    build_seconds += time.monotonic()-active_build
                    active_build = None; checkpoint()
            client = AutoRepairClient(context, provider, max_rounds=cfg['max_tool_rounds_per_attempt'],
                max_builds=cfg['max_build_attempts'], stagnation=cfg['stagnation_rounds'], feedback_backend=None if deferred else backend,
                **({'delivery_policy':'after_delivery'} if deferred else {}))
            original_request, original_dispatch, original_verify = provider.request, client.dispatch, client.verify
            def request(*args, **kwargs):
                nonlocal requests
                deadline.remaining(); checkpoint(); requests += 1
                with deadline.guard():
                    return original_request(*args, **kwargs)
            def dispatch(name, raw):
                nonlocal first_edit
                deadline.remaining(); checkpoint(); started = time.monotonic()
                try:
                    with deadline.guard():
                        value = original_dispatch(name, raw)
                    if name in ('modify_file_tool', 'replace_text_tool') and isinstance(value, dict) and value.get('changed') and first_edit is None:
                        first_edit = time.monotonic()-job['started_monotonic']
                    return value
                finally:
                    tool_events.append({'name': name, 'started_monotonic': started, 'ended_monotonic': time.monotonic()})
                    checkpoint()
            def verify():
                deadline.remaining()
                if cfg['controlled_runtime'].get('delivery_policy', 'synchronous_feedback') == 'candidate_first':
                    candidate = tree_hash(context.repo)
                    if candidate == client.initial_hash:
                        from src.feedback import unavailable
                        return {**unavailable(candidate), 'reason': 'no_modified_candidate_to_deliver'}
                    delivery = _export_candidate(ws, cfg)
                    deadline.remaining()
                    raise CandidateSaved(delivery, time.monotonic()-job['started_monotonic'])
                with deadline.guard():
                    return original_verify()
            provider.request, client.dispatch, client.verify = request, dispatch, verify
            result = client.run()
            deadline.remaining(); checkpoint()
            result['agent_delivery'] = _export_candidate(ws, cfg)
            deadline.remaining(); result['delivery_completed_seconds'] = time.monotonic()-job['started_monotonic']
    except CandidateSaved as saved:
        verified = saved.delivery.get('status') == 'verified'
        result = {'model_status': 'completed' if verified else 'delivery_error',
            'stop_reason': 'candidate_saved_for_independent_acceptance' if verified else 'candidate_source_export_failed',
            'build_status': 'unverified', 'agent_delivery': saved.delivery,
            'delivery_completed_seconds': saved.seconds, 'controller_returned': False,
            'delivery_policy': 'candidate_first',
            'independent_acceptance_status': 'pending' if verified else 'not_ready'}
        client.events.append({'operational_event': 'candidate_delivery_stop',
            'source_delivery_status': saved.delivery.get('status'), 'build_status': 'unverified',
            'candidate_hash': tree_hash(context.repo)})
        save(out/'trajectory.json', client.events)
        save(out/'evidence-state.json', client.state.current(tree_hash(context.repo)))
        save(out/'candidate-delivery-status.json', result)
    except AgentExpired:
        result = {'model_status': 'timed_out', 'stop_reason': 'agent_deadline', 'build_status': 'unverified'}
    except BrokerUncertain:
        result = {'model_status': 'environment_error', 'stop_reason': 'broker_request_unknown_requires_recovery',
                  'build_status': 'unverified'}
    except Exception as exc:
        result = _execution_failure(exc, initializing=client is None)
    finally:
        if old_time is not None:
            provider_module.time = old_time
        _kill_owned(os.getpid())
        checkpoint()
    result.update(case_id=job['case']['case_id'], first_edit_seconds=first_edit,
        synchronous_build_feedback_seconds=build_seconds, model_rounds=requests,
        build_attempts=client.builds if client else 0)
    save(out/'controlled-agent-result.json', result)
    return result


def run_episode(workspace, agent_root, case, run, config, *, secret=None, cleanup=None):
    if sys.platform != 'linux':
        raise ValueError('controlled_runtime_requires_linux')
    ws, run = pathlib.Path(workspace), pathlib.Path(run)
    control = config['controlled_runtime']; seconds = control.get('agent_total_seconds', 1200)
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0 < seconds <= 1200:
        raise ValueError('invalid_agent_total_seconds')
    broker = None
    if 'vm_broker' in config:
        from .vm_broker_client import from_config
        broker = from_config(config, secret, _read(ws/'input/case.json') if (ws/'input/case.json').exists() else case, seconds)
        before_records = broker.snapshot()['records']
    else:
        authorization(config, run)
        before_records = _read(config['ledger_path'])['records']
    before_ids = {r['id'] for r in before_records}
    _provider_parameters(config)
    if control.get('delivery_policy', 'synchronous_feedback') not in ('synchronous_feedback', 'candidate_first','after_delivery'):
        raise ValueError('invalid_delivery_policy')
    if control.get('delivery_policy') == 'after_delivery':
        from .platform_rounds import require_smoke,require_log_audit,require_price_window
        if broker is None:
            require_smoke(config)
            require_log_audit(config)
        require_price_window(config,seconds)
        if config['max_build_attempts'] != 0 or config['max_tool_rounds_per_attempt'] != 30:
            raise ValueError('external_round_requires_zero_internal_builds_and_30_turns')
    if (ws/'agent-process-start.json').exists():
        raise ValueError('preserve_existing_agent_episode')
    if secret is None and broker is None:
        from .runner import credentials
        secret = credentials(config)
    job = {'workspace': str(ws), 'agent_root': str(agent_root), 'case': case, 'run': str(run),
           'config': config, 'seconds': seconds}
    save(ws/'controlled-job.json', job)
    env = {k: v for k, v in os.environ.items() if not k.startswith(
        ('BB_MODEL_', 'BB_DEV_MODEL_', 'BB_FULLFILE_', 'DEEPSEEK_', 'LONGCAT_', 'EVIDENT_'))}
    env['PYTHONPATH'] = str(REPO)
    started = time.monotonic(); known = {}; killed = []; watchdog = False
    save(ws/'agent-process-start.json', {'started_monotonic': started, 'total_seconds': seconds})
    with (ws/'agent-process.log').open('wb') as log:
        proc = subprocess.Popen([sys.executable, '-X', 'utf8', '-B', '-m', 'tools.evident_eval.controlled_runtime',
            str(ws/'controlled-job.json'), str(started)], cwd=REPO, env=env,
            stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        process_start_token = _processes().get(proc.pid, (None, None, None))[2]
        save(ws/'agent-process-start.json', {'started_monotonic': started, 'total_seconds': seconds,
            'pid': proc.pid, 'process_start_token': process_start_token})
        watchdog_event = threading.Event()
        def terminate():
            killed.extend(_kill_owned(proc.pid, known))
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        def enforce():
            if proc.poll() is None:
                watchdog_event.set(); terminate()
        timer = threading.Timer(max(0, started+seconds-time.monotonic()), enforce)
        timer.daemon = True; timer.start()
        try:
            proc.stdin.write(secret.encode()); proc.stdin.close(); secret = ''
            while proc.poll() is None:
                known = _owned(proc.pid, known)
                if time.monotonic() >= started+seconds:
                    watchdog = True; terminate(); break
                time.sleep(min(.01, max(0, started+seconds-time.monotonic())))
        finally:
            if proc.poll() is None:
                terminate()
            proc.wait(timeout=10); ended = time.monotonic()
            timer.cancel(); timer.join()
    killed += _kill_owned(proc.pid, known)
    clean_start = time.monotonic(); cleanup_error = None; containers = []
    try:
        containers = (cleanup or (lambda: cleanup_containers(ws)))()
    except Exception as exc:
        cleanup_error = type(exc).__name__
    receipt = {'started_monotonic': started, 'exited_monotonic': ended,
        'pid': proc.pid, 'process_start_token': process_start_token,
        'agent_wall_seconds': ended-started, 'total_seconds': seconds,
        'watchdog_timeout': watchdog or watchdog_event.is_set() or ended > started+seconds,
        'exit_code': proc.returncode, 'cancelled_processes': sorted(set(killed)),
        'owned_containers_removed': containers, 'cleanup_error': cleanup_error,
        'post_exit_cleanup_seconds': time.monotonic()-clean_start}
    save(ws/'agent-process-receipt.json', receipt)
    try:
        result = _read(ws/'output/controlled-agent-result.json')
    except (OSError, ValueError):
        result = {'case_id': case['case_id'], 'model_status': 'environment_error',
                  'stop_reason': 'child_result_missing', 'build_attempts': 0}
        checkpoint = ws/'output/controlled-checkpoint.json'
        if checkpoint.exists():
            result.update(_read(checkpoint))
            active = result.pop('active_build_started_monotonic', None)
            if active is not None:
                result['synchronous_build_feedback_seconds'] += ended-active
    if receipt['watchdog_timeout']:
        result.update(model_status='timed_out', stop_reason='agent_deadline')
    from .source import inventory
    from .validator import candidate_digest
    before = inventory(ws/'original-source'); after = inventory(ws/'work/repo')
    changed = sorted(p for p in before.keys() | after.keys() if before.get(p) != after.get(p))
    result.update(candidate_status='modified' if changed else 'unchanged', changed_paths=changed,
                  agent_process=receipt, agent_wall_seconds=receipt['agent_wall_seconds'],
                  initial_hash=candidate_digest(ws/'original-source'), candidate_hash=candidate_digest(ws/'work/repo'))
    result.setdefault('agent_delivery', {'status': 'not_delivered_by_agent'})
    trajectory = ws/'output/trajectory.json'; recovered = False
    try:
        if not isinstance(_read(trajectory), list):
            raise ValueError('invalid_trajectory')
    except (OSError, ValueError):
        if trajectory.exists():
            shutil.copy2(trajectory, ws/'output/trajectory-partial-original.bin')
        checkpoint = ws/'output/controlled-trajectory.json'
        save(trajectory, _read(checkpoint) if checkpoint.exists() else [])
        recovered = True
    result['trajectory_recovery'] = {'recovered_from_checkpoint': recovered,
        'complete_history': not recovered and not receipt['watchdog_timeout'] and result['model_status'] != 'timed_out'
                            and result.get('controller_returned', True),
        'scope': 'only observed completed outputs/tools; an interrupted in-flight tool result is not invented'}
    observations = ws/'output/transport-observations.jsonl'; events = []
    if observations.exists():
        for line in observations.read_text().splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                pass  # A killed final write is incomplete, never invent a received response.
    starts = [r for r in events if r.get('kind') == 'start']
    ends = [r for r in events if r.get('kind') == 'end']
    after_records = broker.snapshot()['records'] if broker is not None else _read(config['ledger_path'])['records']
    if after_records[:len(before_records)] != before_records:
        raise ValueError('episode_prior_ledger_prefix_changed')
    new_records = [r for r in after_records if r['id'] not in before_ids and r['stage'] == case['case_id']]
    spent, held = _totals(new_records)
    result.update(actual_transport_attempts=len(starts), transport_completed_attempts=len(ends),
        transport_error_count=sum(r.get('outcome') != 'received' for r in ends),
        transport_inflight_attempts=len(starts)-len(ends),
        transport_http_statuses=[r['http_status'] for r in ends if type(r.get('http_status')) is int],
        http_calls=len(new_records), cost_cny=str(spent), reserved_cny=str(held))
    save(ws/'output/case-result.json', result)
    return result


def verified_delivery(workspace, delivery):
    """Reuse the exact budget-time source package, never silently repackage it."""
    from .source import inventory, sha, source_filename
    ws = pathlib.Path(workspace); root = ws/'output/agent-delivery'
    dsc = pathlib.Path(delivery['dsc'])
    if (dsc.parent.resolve() != root.resolve() or dsc.is_symlink() or not dsc.is_file()
            or sha(dsc) != delivery['dsc_sha256']):
        raise ValueError('agent_delivered_dsc_changed')
    candidate = hashlib.sha256(json.dumps(inventory(ws/'work/repo'), sort_keys=True).encode()).hexdigest()
    if delivery['candidate_hash'] != candidate:
        raise ValueError('candidate_changed_after_agent_exit')
    for ref in delivery['source_files']:
        name = ref['name']
        try:
            source_filename(name)
        except ValueError:
            raise ValueError('agent_delivered_attachment_changed') from None
        p = root/name
        if (p.is_symlink() or not p.is_file()
                or p.stat().st_size != ref['bytes'] or sha(p) != ref['sha256']):
            raise ValueError('agent_delivered_attachment_changed')
    roundtrip = hashlib.sha256(json.dumps(inventory(root/'roundtrip'), sort_keys=True).encode()).hexdigest()
    if roundtrip != delivery['roundtrip_inventory_sha256']:
        raise ValueError('agent_delivered_roundtrip_changed')
    return {**delivery, 'source_origin': 'agent_budget_delivery'}


def run_cases(run, native, ids, pilot=False):
    """Actual development evaluation path; final acceptance has no Agent access."""
    from . import runner
    from .source import prepare_case, inventory, clean_replay, sha
    from .validator import candidate_digest
    run, native = pathlib.Path(run), pathlib.Path(native)
    config = _read(run/'run-config.json')
    if config.get('controlled_runtime',{}).get('delivery_policy') == 'after_delivery':
        if pilot:raise ValueError('platform_rounds_has_no_pilot')
        if config.get('validation_source') == 'local_development':
            from .local_rounds import run_cases as local_cases
            return local_cases(run, native, ids)
        from .platform_rounds import run_batch
        return run_batch(run, native, ids)
    if pilot:
        raise ValueError('controlled_episode_requires_frozen_evaluation')
    agent = runner.snapshot(run, native); cases = runner.evaluation_cases(config, run)
    marker = REPO/'.git'
    gitdir = str(marker) if marker.is_dir() else marker.read_text().strip().split(': ', 1)[1]
    if gitdir.startswith('D:'):
        gitdir = '/mnt/d'+gitdir[2:]
    commit = subprocess.check_output(['git', '--git-dir='+gitdir, '--work-tree='+str(REPO), 'rev-parse', 'HEAD'], text=True).strip()
    frozen = _read(run/'freeze.json')
    if config != frozen:
        raise ValueError('controlled_config_changed_after_freeze')
    runner.require_freeze(config, runner.package_path(run), list(cases), commit, frozen)
    if hashlib.sha256(json.dumps(config.get('build_profiles', {}), sort_keys=True).encode()).hexdigest() != config.get('build_profiles_sha256'):
        raise ValueError('controlled_build_profile_changed')
    authorization(config, run)
    scope = runner.evaluation_scope(config, False); result_file = run/(scope+'-results.json')
    rows = _read(result_file) if result_file.exists() else []
    for cid in ids:
        if any(r['case_id'] == cid for r in rows):
            continue
        case = cases[cid]; ws = native/scope/cid
        if ws.exists():
            raise ValueError('partial_controlled_episode_requires_audit')
        archive = pathlib.Path(config['source_archive'])
        if not archive.is_absolute():
            archive = run/archive
        if sha(archive) != config['source_archive_sha256']:
            raise ValueError('source_archive_identity_changed')
        prep = time.monotonic(); prepare_case(archive, case, ws)
        save(ws/'output/host-preparation.json', {'seconds': time.monotonic()-prep})
        result = run_episode(ws, agent, case, run, config)
        result.update(workspace=str(ws), code_commit=config['code_commit'],
            agent_zip_sha256=config['package_sha256'], build_profiles_sha256=config.get('build_profiles_sha256'),
            agent_source_commit=config.get('agent_source_commit', config['code_commit']),
            validation_scope='controlled_local', official_status='not_submitted', official_environment=False)
        result['clean_replay'] = clean_replay(ws, ws/'output/clean-replay')
        # Export/recovery never restarts the Agent. An original fallback is NOT a candidate pass.
        post_exit_source_start = time.monotonic()
        if result['agent_delivery'].get('status') == 'verified':
            result['source_export'] = verified_delivery(ws, result['agent_delivery'])
            result['source_validation'] = 'verified'; result['bundle_export'] = result['source_export']
            result['bundle_source_origin'] = 'candidate'
        else:
            runner.record_source_export(result, ws, native, scope, cid)
            result['source_export']['source_origin'] = 'post_Agent_salvage'
        result['post_agent_source_validation_seconds'] = time.monotonic()-post_exit_source_start
        started = time.monotonic(); export = result['source_export']
        save(ws/'output/independent-acceptance-start.json', {'started_monotonic': started,
            'agent_exited_monotonic': result['agent_process']['exited_monotonic'],
            'candidate_hash': result['candidate_hash'], 'source_origin': export.get('source_origin'),
            'dsc_sha256': export.get('dsc_sha256'), 'model_has_exited': True})
        if export['status'] == 'verified':
            roundtrip = pathlib.Path(export['dsc']).parent/'roundtrip'
            final = ws/'independent-final-workspace'; (final/'work').mkdir(parents=True)
            shutil.copytree(roundtrip, final/'work/repo', symlinks=True)
            shutil.copytree(roundtrip, final/'original-source', symlinks=True)
            shutil.copytree(ws/'input', final/'input', symlinks=True); (final/'output').mkdir()
            save(final/'input/delivered-source.json', export)
            receipt = _builder(final, case, run, config)(candidate_digest(final/'work/repo'))
            result['final_acceptance'] = receipt
            result['episode_build_status'] = result.get('build_status')
            result['build_status'] = receipt['status']
            result['package_build_status'] = 'succeeded' if receipt['status'] == 'success' else receipt['status']
            result['delivered_source_identity'] = {'dsc_sha256': export['dsc_sha256'],
                'original_candidate_hash': candidate_digest(ws/'work/repo'),
                'roundtrip_hash': candidate_digest(roundtrip), 'metadata_changes': export['metadata_changes']}
        else:
            result['package_build_status'] = 'source_export_failed'
        result['independent_final_acceptance_seconds'] = time.monotonic()-started
        result['independent_acceptance_after_agent_exit'] = started >= result['agent_process']['exited_monotonic']
        result['independent_acceptance_status'] = result.get('final_acceptance', {}).get('status', 'not_ready')
        save(ws/'output/independent-acceptance-result.json', {
            'status': result['independent_acceptance_status'],
            'seconds': result['independent_final_acceptance_seconds'],
            'after_agent_exit': result['independent_acceptance_after_agent_exit'],
            'dsc_sha256': export.get('dsc_sha256'), 'candidate_hash': result['candidate_hash']})
        result['timed_package_build_success'] = bool(result['model_status'] in ('completed', 'build_verified', 'build_failed')
            and result['agent_delivery'].get('status') == 'verified' and not result['agent_process']['watchdog_timeout']
            and not result['agent_process']['cleanup_error']
            and result['candidate_status'] == 'modified' and result['package_build_status'] == 'succeeded')
        final_feedback = result.get('final_acceptance', {})
        quality = final_feedback.get('quality', {})
        quality_approved = final_feedback.get('valid_repair', True) is True
        if isinstance(quality, dict) and 'status' in quality:
            quality_approved = quality_approved and quality['status'] == 'clean'
        result['timed_repair_success'] = result['timed_package_build_success'] and quality_approved
        save(ws/'output/case-result.json', result); rows.append(result); save(result_file, rows)
        if result['model_status'] in ('budget_exhausted', 'environment_error') or result['agent_process']['cleanup_error']:
            break
    return rows


if __name__ == '__main__':
    job = _read(sys.argv[1]); job['started_monotonic'] = float(sys.argv[2])
    execute(job, sys.stdin.read().strip())
