"""Standalone Linux supervisor for one frozen Agent episode.

The host stages public inputs and runner code, then passes only a short-lived
broker token on stdin. An unresolved durable claim always blocks a new task.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import signal
import stat
import sys
import tempfile
import time
import zipfile


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def save(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2)
            stream.write('\n'); stream.flush(); os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def normal(path):
    path = Path(path)
    need(path.is_absolute() and '..' not in path.parts, 'guest_absolute_path_required')
    for item in (path, *path.parents):
        if item.exists() or item.is_symlink():
            info = item.lstat()
            need(not stat.S_ISLNK(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & 0x400,
                 'guest_path_symlink_refused')
    return path


def relative(value):
    need(isinstance(value, str) and value and ':' not in value and '\\' not in value and '\x00' not in value,
         'guest_relative_path_invalid')
    path = PurePosixPath(value)
    need(not path.is_absolute() and all(p not in ('', '.', '..') for p in value.split('/')),
         'guest_path_traversal')
    return value


def verified_file(ref):
    path = normal(ref['path'])
    need(path.is_file() and sha(path) == ref['sha256'], 'guest_staged_file_changed')
    return path


def stage_package(package, destination):
    need(not destination.exists(), 'preserve_existing_agent_snapshot')
    with zipfile.ZipFile(package) as archive:
        names = set()
        for member in archive.infolist():
            name = member.filename.rstrip('/')
            relative(name)
            mode = member.external_attr >> 16
            need(name not in names and not stat.S_ISLNK(mode)
                 and stat.S_IFMT(mode) in (0, stat.S_IFREG, stat.S_IFDIR), 'unsafe_agent_zip_member')
            names.add(name)
        need('src/provider.py' in names and 'src/controller.py' in names,
             'frozen_agent_entrypoints_missing')
        destination.mkdir()
        for member in archive.infolist():
            target = destination/member.filename
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, target.open('xb') as output:
                    shutil.copyfileobj(source, output)
                mode = (member.external_attr >> 16) & 0o777
                if mode:
                    target.chmod(mode)
                need(target.read_bytes() == archive.read(member), 'agent_snapshot_readback_changed')


def runner_identity(request):
    root = normal(request['runner_root']); expected = request['runner_files']
    need(isinstance(expected, list) and expected, 'frozen_runner_inventory_required')
    names = set()
    for row in expected:
        name = relative(row['path']); path = normal(root/name)
        need(name not in names and path.is_file() and path.stat().st_size == row['bytes']
             and sha(path) == row['sha256'], 'guest_runner_file_changed')
        names.add(name)
    need('tools/evident_eval/controlled_runtime.py' in names, 'controlled_runner_missing')
    actual = {p.relative_to(root).as_posix() for p in root.rglob('*.py')}
    need(actual == {n for n in names if n.endswith('.py')}, 'guest_unfrozen_runner_module')
    return root


def operational_config(request):
    frozen_path = normal(request['config_path'])
    need(sha(frozen_path) == request['config_sha256'], 'guest_frozen_config_changed')
    config = read(frozen_path); binding = request['broker']['binding']
    # Same pure binding algorithm as the host. Do not import a host ledger
    # authority into the guest merely to remove the two circular references.
    bound = json.loads(json.dumps(config, allow_nan=False))
    if isinstance(bound.get('vm_authority'), dict):
        bound['vm_authority'].pop('refreeze_path', None)
        bound['vm_authority'].pop('refreeze_sha256', None)
    bound_sha = hashlib.sha256(encoded(bound)).hexdigest()
    need(binding.get('config_sha256') == request.get('config_binding_sha256') == bound_sha
         and binding.get('package_sha256') == config.get('package_sha256')
         and binding.get('package_sha256') == request['agent_package']['sha256']
         and binding.get('case_id') == request['case_id'] and binding.get('round') == request['round'],
         'guest_request_binding_changed')
    need(config.get('source_archive_sha256') == request['source_archive']['sha256'],
         'guest_frozen_source_archive_changed')
    mapping = {}
    for row in request.get('path_mapping', []):
        need(isinstance(row.get('host'), str) and row['host'] and row['host'] not in mapping,
             'guest_path_mapping_invalid')
        target = normal(row['guest'])
        if row.get('sha256'):
            need(target.is_file() and sha(target) == row['sha256'], 'guest_mapped_file_changed')
        mapping[row['host']] = str(target)
    def remap(value):
        if isinstance(value, str): return mapping.get(value, value)
        if isinstance(value, list): return [remap(x) for x in value]
        if isinstance(value, dict): return {k: remap(v) for k, v in value.items()}
        return value
    result = remap(config)
    need(result.get('agent_package') == request['agent_package']['path']
         and result.get('source_archive') == request['source_archive']['path'],
         'guest_input_paths_must_be_explicitly_mapped')
    if config.get('case_manifest'):
        manifest = normal(result['case_manifest'])
        need(sha(manifest) == config.get('case_manifest_sha256'), 'guest_case_manifest_changed')
        cases = read(manifest).get('cases', [])
        matching = [row.get('case', row) for row in cases if isinstance(row, dict)]
        matching = [row for row in matching if row.get('case_id') == request['case_id']]
        need(matching == [request['case']], 'guest_case_not_frozen_manifest_entry')
    control = result['controlled_runtime']
    need(control.get('delivery_policy') == 'after_delivery' and control.get('agent_total_seconds') == 1200
         and result.get('max_build_attempts') == 0, 'guest_after_delivery_1200_required')
    result['vm_broker'] = {**request['broker'], 'frozen_config_sha256': request['config_sha256'],
                           'config_binding_sha256': bound_sha}
    return result


@contextlib.contextmanager
def held_lock(path):
    path = normal(path); path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        need(stat.S_ISREG(os.fstat(fd).st_mode), 'guest_nonregular_lock_refused')
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


class Executor:
    """External Linux boundary; offline tests supply an inert executor."""
    lock = staticmethod(held_lock)

    def process_token(self, pid):
        text = (Path('/proc')/str(pid)/'stat').read_text()
        return text[text.rfind(')')+2:].split()[19]

    def process_state(self, pid):
        try:
            return self.process_token(pid)
        except FileNotFoundError:
            return None

    def probe(self, request, config):
        need(sys.platform.startswith('linux'), 'guest_agent_requires_linux')
        from tools.evident_eval.vm_worker import Executor as Probe
        value = Probe().probe()
        need(value.get('complete') is True and value.get('processes') == [] and value.get('containers') == [],
             'guest_idle_probe_required')
        vm = config['vm_runner']
        need(value['vm_uuid'] == vm['expected_vm_uuid'] and value['engine_id'] == vm['expected_engine_id'],
             'guest_vm_identity_changed')
        if config.get('experiment_mode')=='website_r1':
            import platform
            environment=config['website_agent_environment'];python=Path(sys.executable).resolve()
            need(str(python)==environment['python_path'] and sha(python)==environment['python_sha256']
                and sys.version==environment['python_version'] and platform.machine()==environment['machine'],
                'website_R1_frozen_Agent_environment_changed')
        return value

    def broker(self, config, token, case, seconds):
        from tools.evident_eval.vm_broker_client import from_config
        return from_config(config, token, case, seconds).health

    def prepare(self, request, job, config):
        if config.get('experiment_mode')=='validation_rounds':
            from tools.evident_eval.validation_rounds_guest import prepare_agent_workspace
            return prepare_agent_workspace(request,job,config)
        if config.get('experiment_mode')=='website_r1':
            from tools.evident_eval.website_r1_guest import prepare_agent_workspace
            return prepare_agent_workspace(request,job,config)
        from tools.evident_eval import platform_rounds as platform, local_rounds as local
        previous = request.get('previous', {})
        rows = previous.get('rows', [])
        need(len(rows) == request['round']-1, 'guest_previous_round_history_required')
        external = platform.prepare_round(request['source_archive']['path'], request['case'], job/'workspace',
            previous.get('workspace'), rows, feedback_source=local.SOURCE,
            feedback_validator=lambda row, value: local.validate_feedback(row, value, config),
            round_selector=local.next_round)
        local.prepare_quality_feedback(job/'workspace', external, rows)
        return external

    def episode(self, workspace, agent, case, job, config, token):
        from tools.evident_eval.controlled_runtime import run_episode
        return run_episode(workspace, agent, case, job, config, secret=token)


def evidence(job):
    rows = []
    for path in sorted(job.rglob('*')):
        name = path.relative_to(job).as_posix()
        if name in ('receipt.json', 'transport.log') or name.startswith('agent/'):
            continue
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            continue
        if stat.S_ISLNK(info.st_mode):
            rows.append({'path': name, 'link': os.readlink(path), 'mode': stat.S_IMODE(info.st_mode)})
        else:
            need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'guest_evidence_special_file')
            rows.append({'path': name, 'bytes': info.st_size, 'sha256': sha(path),
                         'mode': stat.S_IMODE(info.st_mode)})
    return rows


def _prior_claim(serial, request):
    active_path = serial/'active.json'
    if active_path.exists():
        active = read(active_path)
        need(active.get('state') == 'completed', 'unresolved_guest_claim_requires_audit')
        receipt_path = normal(Path(active['job_dir'])/'receipt.json')
        need(receipt_path.is_file() and sha(receipt_path) == active.get('receipt_sha256'),
             'guest_completed_receipt_changed')
        completed = serial/'completed'; completed.mkdir(exist_ok=True)
        target = completed/(active['attempt_id']+'.json')
        need(not target.exists(), 'guest_duplicate_completed_attempt')
        active_path.rename(target)
    for path in (serial/'completed').glob('*.json'):
        past = read(path)
        need(past.get('attempt_id') != request['attempt_id'], 'guest_duplicate_attempt')
        if past.get('workload') == 'agent':
            same_freeze = past.get('config_binding_sha256') == request['config_binding_sha256']
            same_session = past.get('session_id') == request['broker']['binding']['session_id']
            need(not ((same_freeze or same_session) and past.get('case_id') == request['case_id']
                      and past.get('round') == request['round']),
                 'guest_completed_round_must_not_replay')


def execute(request, job_dir, token, *, executor=None):
    executor = executor or Executor(); job = normal(job_dir)
    need(job.is_dir() and not (job/'receipt.json').exists() and not (job/'request-frozen.json').exists(),
         'preserve_existing_guest_agent_episode')
    need(request.get('schema') == 'evident-vm-agent-request-v1'
         and re.fullmatch('[0-9a-f]{32}', request.get('attempt_id', ''))
         and type(request.get('round')) is int and request['round'] in (1, 2, 3)
         and request.get('case_id') == request.get('case', {}).get('case_id'), 'guest_agent_request_invalid')
    config = operational_config(request)
    package = verified_file(request['agent_package']); verified_file(request['source_archive'])
    runner = runner_identity(request)
    sys.path.insert(0, str(runner))
    case = {**request['case'], 'external_round': {'number': request['round']}}
    health = executor.broker(config, token, case, 1200)
    need(health.get('status') == 'ready' and health.get('binding') == request['broker']['binding'],
         'guest_broker_health_changed')
    serial = normal(request['serial_root']); serial.mkdir(parents=True, exist_ok=True)
    raw = encoded(request); request_sha = hashlib.sha256(raw).hexdigest()
    with executor.lock(serial/'.worker.lock'), executor.lock(request['global_lock']):
        initial_probe = executor.probe(request, config)
        _prior_claim(serial, request)
        active = {'schema': 'evident-vm-active-v1', 'workload': 'agent', 'state': 'running',
                  'attempt_id': request['attempt_id'], 'candidate_hash': request_sha,
                  'case_id': request['case_id'], 'round': request['round'],
                  'session_id': request['broker']['binding']['session_id'], 'job_dir': str(job),
                  'config_binding_sha256': request['config_binding_sha256'],
                  'pid': os.getpid(), 'process_start_token': executor.process_token(os.getpid()),
                  'request_sha256': request_sha, 'started_at': time.time(),
                  'vm_uuid': initial_probe['vm_uuid'], 'engine_id': initial_probe['engine_id']}
        save(serial/'active.json', active)
        save(job/'request-frozen.json', request)
        save(job/'operational-config.json', config)
        save(job/'initial-probe.json', initial_probe)
        stage_package(package, job/'agent')
        external = executor.prepare(request, job, config)
        need(external['number'] == request['round'], 'guest_prepared_round_changed')
        ws = job/'workspace'; save(job/'external-round.json', external)
        result = executor.episode(ws, job/'agent', read(ws/'input/case.json'), job, config, token)
        token = ''
        process = read(ws/'agent-process-receipt.json')
        need(type(process.get('exit_code')) is int and process.get('cleanup_error') is None,
             'guest_agent_process_terminal_required')
        final_probe = executor.probe(request, config)
        from tools.evident_eval.source import inventory
        delivery = result.get('agent_delivery', {'status': 'not_delivered_by_agent'})
        if delivery.get('status') == 'verified':
            from tools.evident_eval.controlled_runtime import verified_delivery
            delivery = verified_delivery(ws, delivery)
        receipt = {'schema': 'evident-vm-agent-receipt-v1', 'workload': 'agent',
                   'attempt_id': request['attempt_id'], 'case_id': request['case_id'], 'round': request['round'],
                   'request_sha256': request_sha, 'binding': request['broker']['binding'],
                   'config_sha256': request['config_sha256'],
                   'config_binding_sha256': request['config_binding_sha256'],
                   'vm_uuid': initial_probe['vm_uuid'], 'engine_id': initial_probe['engine_id'],
                   'workspace': str(ws), 'result': result, 'delivery': delivery, 'agent_process': process,
                   'final_probe': final_probe,
                   'original_inventory': inventory(ws/'original-source'),
                   'candidate_inventory': inventory(ws/'work/repo'),
                   'ended_at': time.time(), 'files': evidence(job)}
        if delivery.get('status') == 'verified':
            receipt['roundtrip_inventory'] = inventory(ws/'output/agent-delivery/roundtrip')
        save(job/'receipt.json', receipt)
        active.update(state='completed', ended_at=time.time(), receipt_sha256=sha(job/'receipt.json'))
        save(serial/'active.json', active)
        return receipt


def status(request, job_dir):
    job = normal(job_dir); path = job/'receipt.json'
    if not path.is_file():
        return {'schema': 'evident-vm-agent-status-v1', 'attempt_id': request['attempt_id'],
                'status': 'unresolved', 'model_replay_permitted': False}
    receipt = read(path)
    need(receipt.get('request_sha256') == hashlib.sha256(encoded(request)).hexdigest(),
         'guest_terminal_request_changed')
    evidence_relative = relative
    if os.name == 'posix':
        from .vm_posix_archive import name as evidence_relative
    for row in receipt['files']:
        path = job/evidence_relative(row['path'])
        if 'link' in row:
            need(path.is_symlink() and os.readlink(path) == row['link'], 'guest_terminal_link_changed')
        else:
            normal(path)
            need(path.is_file() and path.stat().st_size == row['bytes'] and sha(path) == row['sha256'],
                 'guest_terminal_evidence_changed')
        need(stat.S_IMODE(path.lstat().st_mode) == row['mode'], 'guest_terminal_mode_changed')
    return receipt


def recover(request, job_dir, *, executor=None):
    """Return only the old terminal; an incomplete episode requires an audit."""
    executor = executor or Executor(); serial = normal(request['serial_root']); job = normal(job_dir)
    sys.path.insert(0, str(runner_identity(request)))
    with executor.lock(serial/'.worker.lock'), executor.lock(request['global_lock']):
        receipt = status(request, job)
        need(receipt.get('schema') == 'evident-vm-agent-receipt-v1', 'guest_no_terminal_no_replay')
        active = read(serial/'active.json')
        need(active.get('attempt_id') == request['attempt_id'] and active.get('job_dir') == str(job)
             and active.get('request_sha256') == receipt['request_sha256'], 'guest_recovery_claim_changed')
        need(executor.process_state(active['pid']) != active['process_start_token'],
             'guest_original_supervisor_still_alive')
        if active['state'] == 'completed':
            need(active.get('receipt_sha256') == sha(job/'receipt.json'), 'guest_completed_receipt_changed')
        else:
            config = operational_config(request)
            executor.probe(request, config)
            active.update(state='completed', receipt_sha256=sha(job/'receipt.json'),
                          recovered_at=time.time(), no_model_replay=True)
            save(serial/'active.json', active)
        return receipt


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('request'); parser.add_argument('job')
    parser.add_argument('--status', action='store_true'); parser.add_argument('--recover', action='store_true')
    args = parser.parse_args()
    if hasattr(signal, 'SIGHUP'):
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
    request = read(args.request)
    if args.status: result = status(request, args.job)
    elif args.recover: result = recover(request, args.job)
    else: result = execute(request, args.job, sys.stdin.read().strip())
    print(json.dumps({'schema': result['schema'], 'attempt_id': request['attempt_id'],
                      'receipt': str(Path(args.job)/'receipt.json')}, ensure_ascii=False))


if __name__ == '__main__':
    main()
