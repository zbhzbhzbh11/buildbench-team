"""Native host driver for one frozen, serial Digest/Core VM experiment.

Only the guest runs the immutable Agent. Durable launch intents prohibit model
replay after any uncertain outcome. Final website submission remains separate.
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import datetime
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import hashlib
import subprocess
import threading
import time
import uuid

from . import local_rounds as local, platform_rounds as platform
from . import vm_authority as authority
from .source import save, sha
from .vm_bridge import CORE, DIGEST, ECTRANS, PYBIGWIG, ENGINE, GLOBAL_LOCK, VM_UUID, template_config_for
from .vm_link import VMLink, digest, rebase, remote_child, verify_agent_receipt


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def require_consumed_rounds(config, book, *, authorized_source=None):
    """A new execution freeze cannot reset already consumed Agent rounds."""
    binding = config.get('vm_resume')
    if binding is None:
        return
    if authorized_source is None:
        from .vm_resume import authorized_source
    consumed = binding.get('rounds_consumed')
    need(isinstance(consumed, dict) and set(consumed) == set(config.get('case_ids',[DIGEST,CORE])),
         'VM_resume_consumed_rounds_required')
    for cid, count in consumed.items():
        need(type(count) is int and 0 <= count <= 3, 'VM_resume_round_limit_invalid')
        rows = book['cases'][cid]
        need(len(rows) >= count and [r.get('round') for r in rows[:count]] == list(range(1,count+1)),
             'VM_resume_inherited_round_missing_no_model_replay')
        for row in rows[:count]:
            need(row.get('imported_agent_from') == binding and authorized_source(config,row) is not None,
                 'VM_resume_inherited_round_unverified_no_model_replay')


def validate_staging(run, config, stage, *, repo=None):
    """Bind the current clean committed runner and all public guest inputs.

    This admission is deliberately read-only and runs before credential lookup.
    The optional repository is an explicit offline fixture boundary.
    """
    from .vm_bridge import safe_relative
    run = Path(run).resolve()
    repo = Path(repo).resolve() if repo is not None else Path(__file__).resolve().parents[2]
    need(platform.read(run/'run-config.json') == config and platform.read(run/'freeze.json') == config,
         'VM_driver_config_or_freeze_changed')
    full_sha = sha(run/'run-config.json')
    need(full_sha == sha(run/'freeze.json'), 'VM_driver_frozen_config_bytes_changed')
    need(stage.get('config_sha256', full_sha) == full_sha, 'VM_driver_staged_config_SHA_changed')
    root = config.get('vm_session_root')
    need(isinstance(root, str) and stage.get('remote_root') == root,
         'VM_driver_staged_session_changed')
    remote_child(root, 'scope-check')
    need(stage.get('runner_root') == root+'/staged/runner', 'VM_driver_staged_runner_root_changed')

    def scoped_data(path):
        prefix = root+'/staged/data/'
        need(isinstance(path, str) and path.startswith(prefix), 'VM_driver_staged_data_scope_changed')
        safe_relative(path[len(prefix):])

    scoped_data(stage.get('config_path'))
    inventory = config.get('vm_runner_inventory')
    need(isinstance(inventory, list) and inventory
         and all(isinstance(item, dict) for item in inventory)
         and digest(inventory) == config.get('vm_runner_inventory_sha256')
         and stage.get('runner_files') == inventory, 'VM_driver_runner_inventory_changed')
    for name, field in (('agent_package', 'package_sha256'), ('source_archive', 'source_archive_sha256'),
                        ('case_manifest', 'case_manifest_sha256')):
        item = stage.get(name, {})
        scoped_data(item.get('path'))
        host = Path(config[name]); host = host if host.is_absolute() else run/host
        need(item.get('sha256') == config[field] and host.is_file() and not host.is_symlink()
             and sha(host) == config[field], 'VM_driver_staged_input_identity_changed')

    def git(*args):
        try:
            return subprocess.check_output(['git', '-C', str(repo), *args], stderr=subprocess.PIPE)
        except subprocess.CalledProcessError:
            raise ValueError('VM_driver_committed_runner_unavailable') from None

    commit = git('rev-parse', 'HEAD').decode('ascii').strip()
    need(commit == config.get('code_commit') and re.fullmatch('[0-9a-f]{40}', commit),
         'VM_driver_runner_HEAD_changed')
    need(not git('status', '--porcelain=v1', '--untracked-files=all').strip(),
         'VM_driver_clean_committed_runner_required')
    names = set()
    for item in inventory:
        name = item.get('path'); safe_relative(name)
        need(name not in names and name.endswith('.py') and type(item.get('bytes')) is int
             and item['bytes'] >= 0 and re.fullmatch('[0-9a-f]{64}', str(item.get('sha256', ''))),
             'VM_driver_runner_inventory_invalid')
        names.add(name); path = repo/name
        need(path.is_file() and not path.is_symlink()
             and all(not parent.is_symlink() for parent in path.parents if parent.is_relative_to(repo)),
             'VM_driver_runner_file_missing_or_symlink')
        committed = git('cat-file', 'blob', commit+':'+name)
        need(len(committed) == item['bytes'] and hashlib.sha256(committed).hexdigest() == item['sha256']
             and path.stat().st_size == item['bytes'] and sha(path) == item['sha256'],
             'VM_driver_committed_or_local_runner_bytes_changed')
    actual = {path.relative_to(repo).as_posix() for path in (repo/'tools/evident_eval').glob('*.py')}
    actual.add('agents/evident-buildbench/src/architecture.py')
    need(names == actual, 'VM_driver_unfrozen_runner_module')
    return full_sha


def request_for(config, stage, case, number, binding, broker_url, previous, attempt_id):
    """Build the public request; neither credential nor bearer token is a field."""
    need(case['case_id'] in config.get('case_ids',[DIGEST,CORE]) and number in (1, 2, 3), 'VM_driver_case_or_round_invalid')
    mappings = []
    for name, field in (('agent_package', 'package_sha256'), ('source_archive', 'source_archive_sha256'),
                        ('case_manifest', 'case_manifest_sha256')):
        item = stage[name]
        need(item['sha256'] == config[field], 'VM_driver_staged_input_identity_changed')
        mappings.append({'host': config[name], 'guest': item['path'], 'sha256': item['sha256']})
    need(len(previous.get('rows', [])) == number-1, 'VM_driver_previous_round_history_required')
    config_sha = stage.get('config_sha256')
    need(isinstance(config_sha, str) and re.fullmatch('[0-9a-f]{64}', config_sha),
         'VM_driver_full_config_SHA_required')
    return {'schema': 'evident-vm-agent-request-v1', 'attempt_id': attempt_id,
            'case_id': case['case_id'], 'round': number, 'config_path': stage['config_path'],
            'config_sha256': config_sha, 'config_binding_sha256': authority.bound_config_sha256(config),
            'broker': {'url': broker_url, 'binding': binding}, 'path_mapping': mappings,
            'agent_package': copy.deepcopy(stage['agent_package']), 'runner_root': stage['runner_root'],
            'runner_files': copy.deepcopy(stage['runner_files']),
            'source_archive': copy.deepcopy(stage['source_archive']), 'case': copy.deepcopy(case),
            'serial_root': config['vm_runner']['serial_root'], 'global_lock': GLOBAL_LOCK,
            'previous': copy.deepcopy(previous)}


def _allowed_feedback(name):
    return (name in ('output/local-quality.json', 'output/local-build-intent.json',
                     'output/local-build-feedback.json', 'independent-final-workspace/input/delivered-source.json')
            or name.startswith('independent-final-workspace/output/'))


def guest_feedback_bundle(row, stage_dir):
    """Derive guest-path feedback copies while preserving every raw VM byte.

    References form a dependency graph. Write dependencies first and refresh
    their hashes before writing a referring JSON file or the previous row.
    Existing guest source trees and immutable Agent evidence are never copied.
    """
    ws = Path(row['workspace']).resolve(); guest = row['vm_guest_workspace'].rstrip('/')
    destination = Path(stage_dir)
    need(not destination.exists(), 'VM_feedback_stage_must_be_new')
    destination.mkdir(parents=True)
    source = {}
    for path in ws.rglob('*'):
        name = path.relative_to(ws).as_posix()
        if not _allowed_feedback(name):
            continue
        need(not path.is_symlink(), 'VM_feedback_symlink_refused')
        if path.is_file():
            source[name] = path
    need('output/local-quality.json' in source and 'output/local-build-feedback.json' in source,
         'VM_feedback_completed_local_evidence_required')
    raw_schemas = {'evident-vm-request-v1', 'evident-vm-receipt-v1',
                   'evident-vm-agent-request-v1', 'evident-vm-agent-receipt-v1',
                   'evident-archived-original-negative-evidence-v1'}
    raw_names = set()
    # A receipt protects all of its enumerated bytes, including JSON files
    # without a schema. Re-serializing such a file would destroy its proof.
    for name, path in source.items():
        if path.suffix.lower() != '.json':
            continue
        value = platform.read(path)
        if isinstance(value, dict) and value.get('schema') in raw_schemas:
            raw_names.add(name)
            if value.get('schema') in ('evident-vm-receipt-v1',
                                       'evident-archived-original-negative-evidence-v1'):
                from .vm_bridge import safe_relative
                for item in value.get('files', []):
                    safe_relative(item['path'])
                    protected = path.parent/item['path']
                    need(protected.resolve().is_relative_to(ws), 'VM_feedback_raw_evidence_outside_workspace')
                    relative = protected.relative_to(ws).as_posix()
                    need(relative in source and not protected.is_symlink()
                         and protected.stat().st_size == item['bytes'] and sha(protected) == item['sha256'],
                         'VM_feedback_raw_evidence_changed')
                    raw_names.add(relative)
    done = {}; busy = set()

    def relative_host(value):
        if not isinstance(value, str):
            return None
        mapped = rebase(value, str(ws), '')
        return mapped.lstrip('/') if mapped != value else None

    def file_hash(value, expected, expected_bytes=None):
        name = relative_host(value)
        if name is not None:
            path = ws/name
            need(not path.is_symlink() and path.is_file(), 'VM_feedback_reference_missing')
            need(sha(path) == expected and (expected_bytes is None or path.stat().st_size == expected_bytes),
                 'VM_feedback_original_evidence_changed')
        if name in source:
            write_file(name)
            return sha(destination/name)
        if name is not None:
            return sha(path)
        return None

    def rewrite(value):
        if isinstance(value, list):
            return [rewrite(item) for item in value]
        if not isinstance(value, dict):
            return rebase(value, str(ws), guest)
        result = {key: rewrite(item) for key, item in value.items()}
        if isinstance(value.get('path'), str) and 'sha256' in value:
            computed = file_hash(value['path'], value['sha256'], value.get('bytes'))
            if computed is not None:
                result['sha256'] = computed
                if 'bytes' in result:
                    name = relative_host(value['path'])
                    result['bytes'] = (destination/name if name in source else ws/name).stat().st_size
        # These paired fields occur in complete build and quality evidence.
        for key, path in value.items():
            if key.endswith('_path') and isinstance(path, str):
                hash_key = key[:-5]+'_sha256'
                if hash_key in value:
                    computed = file_hash(path, value[hash_key])
                    if computed is not None:
                        result[hash_key] = computed
        return result

    def write_file(name):
        if name in done:
            return
        need(name not in busy, 'VM_feedback_reference_cycle')
        busy.add(name); path = source[name]; target = destination/name
        target.parent.mkdir(parents=True, exist_ok=True)
        if name in raw_names:
            shutil.copyfile(path, target)
        elif path.suffix.lower() == '.json':
            value = platform.read(path)
            save(target, rewrite(value))
        else:
            shutil.copyfile(path, target)
        done[name] = True; busy.remove(name)

    for name in sorted(source):
        write_file(name)
    mapped = rewrite(copy.deepcopy(row))
    # These public references already exist at the immutable guest job root.
    guest_job = guest.rsplit('/workspace', 1)[0]
    if isinstance(mapped.get('vm_agent_evidence'), dict):
        mapped['vm_agent_evidence']['path'] = guest_job+'/receipt.json'
    if isinstance(mapped.get('vm_request'), dict):
        mapped['vm_request']['path'] = guest_job+'/request.json'
    mapped['vm_job'] = guest_job
    # These host bookkeeping records have no guest counterpart and are not
    # inputs to round preparation or feedback validation.
    mapped.pop('vm_intent', None)
    mapped.pop('vm_host_import', None)
    # Native guest owns the actual trees; do not dispatch its validation to host archive refs.
    mapped.pop('posix_archive', None)
    if mapped.get('imported_agent_from',{}).get('manifest_schema')=='buildbench-catalog-resume-manifest-v1':
        mapped.pop('imported_agent_from')
    return {'schema': 'evident-VM-feedback-bundle-v1', 'workspace': guest,
            'stage_dir': str(destination), 'files': [{'path': name, 'sha256': sha(destination/name),
            'bytes': (destination/name).stat().st_size} for name in sorted(done)], 'row': mapped}


class Runtime:
    """Explicit trusted boundaries; fixture runtimes never contact real services."""
    monotonic = staticmethod(time.monotonic)
    sleep = staticmethod(time.sleep)

    def credentials(self, config):
        need(os.name == 'nt', 'VM_experiment_requires_native_Windows')
        from .vm_credential import load_configured
        value = load_configured()
        need(value.profile == config['provider']
             and all(value.metadata.get(key) == config['vm_authority'].get(key) for key in
                     ('account_identity_sha256', 'credential_identity_sha256')),
             'VM_driver_configured_account_changed')
        return value.secret

    def live_account(self, config, credential, run):
        from .vm_account import observe_account
        def observe():
            return observe_account(config['provider'], credential, Path(run)/'account-observations',
                account_identity_sha256=config['vm_authority']['account_identity_sha256'],
                ledger_path=authority.CANONICAL_LEDGER)
        return observe

    def broker(self, config, binding, **kwargs):
        from .vm_broker import HostBroker
        return HostBroker(config, binding, **kwargs)

    def link(self, config, stage):
        return VMLink(config['vm_runner'], stage['remote_root'])

    def guard(self):
        from .vm_bridge import HOST_SERIAL
        return authority.HostSerialGuard(HOST_SERIAL.with_suffix('.lock'), HOST_SERIAL.with_suffix('.json'))

    def probe(self, link, request, identity):
        code = '''import json,sys
sys.path.insert(0,sys.argv[1])
from tools.evident_eval.vm_worker import Executor
print(json.dumps(Executor().probe()))'''
        raw = json.loads(link.python(code, request['runner_root'], timeout=45))
        need(raw.get('vm_uuid') == VM_UUID and raw.get('engine_id') == ENGINE
             and raw.get('complete') is True and raw.get('processes') == [] and raw.get('containers') == [],
             'VM_driver_fresh_host_probe_not_quiescent')
        return authority.HostProbe(identity=identity, processes=(), containers=(), complete=True)

    def recover_guest(self, link, request, job):
        code = '''import json,sys
sys.path.insert(0,sys.argv[1])
from tools.evident_eval.vm_agent import recover
request=json.load(open(sys.argv[2],encoding='utf-8'))
value=recover(request,sys.argv[3])
print(json.dumps({'schema':value['schema'],'attempt_id':value['attempt_id']}))'''
        value = json.loads(link.python(code, request['runner_root'], job+'/request.json', job, timeout=60))
        need(value.get('schema') == 'evident-vm-agent-receipt-v1'
             and value.get('attempt_id') == request['attempt_id'], 'VM_driver_guest_recovery_changed')


@contextlib.contextmanager
def serving(broker):
    server = broker.server(); thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown(); server.server_close(); thread.join(timeout=5)


class Experiment:
    def __init__(self, run, runtime=None):
        self.run_dir = Path(run).resolve(); self.runtime = runtime or Runtime()
        self.config, self.cases = local.frozen(self.run_dir)
        if 'vm_case_catalog' not in self.config:
            template_config_for(self.config.get('case_ids'))
        platform.require_smoke(self.config); platform.require_log_audit(self.config)
        self.stage = platform.read(self.run_dir/'vm-staging.json')
        self.stage['config_sha256'] = sha(self.run_dir/'run-config.json')
        need(set(self.config.get('vm_original_trees', {})) == set(self.config['case_ids'])
             and all(re.fullmatch('[0-9a-f]{64}', str(value))
                     for value in self.config['vm_original_trees'].values()),
             'VM_driver_frozen_original_inventory_hash_required')
        self.public_admission()

    def public_admission(self):
        stage = platform.read(self.run_dir/'vm-staging.json')
        full_sha = validate_staging(self.run_dir, self.config, stage)
        stage['config_sha256'] = full_sha
        self.stage = stage
        if self.config.get('vm_resume') is not None:
            from .vm_resume import validate_manifest
            binding = self.config['vm_resume']
            validate_manifest(binding['path'], binding['sha256'], new_config=self.config)
            require_consumed_rounds(self.config, self.book())

    def status(self, phase, **fields):
        save(self.run_dir/'driver-status.json', {'schema': 'evident-vm-driver-status-v1',
            'phase': phase, 'observed_at': datetime.datetime.now(datetime.timezone.utc).isoformat(), **fields})

    def book(self):
        return local.state(self.run_dir, self.config)

    def persist_row(self, row):
        with local.writer(self.run_dir):
            book = self.book(); rows = book['cases'][row['case_id']]
            old = next((item for item in rows if item['round'] == row['round']), None)
            if old is None:
                need(not rows or rows[-1]['round']+1 == row['round'], 'VM_driver_round_sequence_changed')
                rows.append(row)
            else:
                rows[rows.index(old)] = row
            save(self.run_dir/'local-rounds.json', book)

    def paths(self, case_id, number):
        # Keep native Windows result paths below MAX_PATH. Case identity stays
        # in the frozen manifest and every request/receipt, not in a directory.
        alias = ('c-'+digest(case_id)[:16] if 'vm_case_catalog' in getattr(self,'config',{}) else
            {DIGEST:'digest', CORE:'core', ECTRANS:'ectrans', PYBIGWIG:'pybigwig'}.get(case_id, case_id))
        root = self.run_dir/'vm-agent'/alias/('round-%d'%number)
        return root, root/'intent.json', root/'download'

    def previous(self, rows, link):
        result = []
        for row in rows:
            root, _, _ = self.paths(row['case_id'], row['round'])
            stage = root/'guest-feedback'
            if stage.exists():
                manifest = root/'guest-feedback-bundle.json'
                need(manifest.is_file(), 'VM_feedback_partial_stage_requires_audit')
                bundle = platform.read(manifest)
                need(bundle.get('source_row_sha256') == platform.digest(row), 'VM_feedback_source_row_changed')
                for item in bundle['files']:
                    path = stage/item['path']
                    need(path.is_file() and not path.is_symlink() and sha(path) == item['sha256']
                         and path.stat().st_size == item['bytes'], 'VM_feedback_staged_bytes_changed')
            else:
                bundle = guest_feedback_bundle(row, stage)
                bundle['source_row_sha256'] = platform.digest(row)
                local.once(root/'guest-feedback-bundle.json', bundle)
            if self.config.get('vm_resume') is not None:
                from .vm_resume import authorized_source
                source_root = authorized_source(self.config, row)
            else:
                source_root = None
            if source_root is None:
                link.install_feedback(bundle)
            else:
                # The manifest authorizes one exact old workspace. Keep the
                # new session's transport boundary strict and open a separately
                # scoped link solely for that previous episode's derived files.
                with self.runtime.link(self.config, {**self.stage, 'remote_root':source_root}) as prior_link:
                    prior_link.install_feedback(bundle)
            result.append(bundle['row'])
        return {'rows': result, **({'workspace': result[-1]['workspace']} if result else {})}

    def _broker(self, credential, binding, token, path, expires, candidate_hash):
        live = self.runtime.live_account(self.config, credential, self.run_dir)
        return self.runtime.broker(self.config, binding, token=token, credential=credential,
            journal_path=path, expires_at=expires, candidate_hash=candidate_hash, live_account=live)

    def launch(self, case_id, number, prior):
        platform.require_price_window(self.config, 1200)
        root, intent_path, host_job = self.paths(case_id, number)
        from .vm_posix_rounds import enabled as posix_enabled
        archive_mode=posix_enabled(self.config,case_id)
        need(not intent_path.exists() and not root.exists(), 'VM_Agent_intent_exists_no_model_replay')
        # Credential loading happens only after all public frozen admission gates.
        self.public_admission()
        credential = self.runtime.credentials(self.config)
        attempt = uuid.uuid4().hex; token = secrets.token_hex(32).encode('ascii')
        binding = {'session_id': uuid.uuid4().hex,
            'config_sha256': authority.bound_config_sha256(self.config),
            'package_sha256': self.config['package_sha256'], 'case_id': case_id, 'round': number}
        candidate = (prior[-1]['delivery']['roundtrip_inventory_sha256'] if prior
                     else self.config['vm_original_trees'][case_id])
        expires = (datetime.datetime.now(datetime.timezone.utc)+datetime.timedelta(minutes=45)).isoformat()
        root.mkdir(parents=True)
        broker = self._broker(credential, binding, token, root/'broker-journal.json', expires, candidate)
        with self.runtime.link(self.config, self.stage) as link, serving(broker) as port, link.reverse(port) as remote_port:
            previous = self.previous(prior, link)
            request = request_for(self.config, self.stage, self.cases[case_id], number, binding,
                                  'http://127.0.0.1:'+str(remote_port), previous, attempt)
            job = remote_child(self.stage['remote_root'], 'jobs/'+attempt)
            request_path = root/'request.json'; local.once(request_path, request)
            identity = {'attempt_id': attempt, 'case_id': case_id, 'round': number, 'candidate_hash': digest(request)}
            intent = {'schema': 'evident-vm-agent-intent-v1', 'identity': identity,
                'request': {'path': str(request_path), 'sha256': sha(request_path)}, 'job': job,
                'host_job': str(host_job), 'journal_path': str(root/'broker-journal.json'),
                'expires_at': expires, 'round_start_hash': candidate,
                'automatic_model_replay': False}
            local.once(intent_path, intent)
            row = {'case_id': case_id, 'round': number, 'workspace': str(host_job/'workspace'),
                'original_hash': self.config['vm_original_trees'][case_id], 'round_start_hash': candidate,
                'status': 'running', 'vm_job': job, 'vm_guest_workspace': job+'/workspace',
                'vm_request': intent['request'], 'vm_intent': {'path': str(intent_path), 'sha256': sha(intent_path)}}
            self.persist_row(row)
            with self.runtime.guard().claim(identity) as lease:
                self.status('agent_launch_intent', case_id=case_id, round=number, attempt_id=attempt)
                started_job, launcher = (link.start_agent(request, token, claim=identity) if archive_mode
                                        else link.start_agent(request, token))
                need(started_job == job, 'VM_Agent_launcher_job_changed')
                local.once(root/'launcher.json', launcher)
                end = self.runtime.monotonic()+1500; update = 0
                while link.receipt(job) is None:
                    current = self.runtime.monotonic()
                    if current >= end:
                        self.status('blocked', case_id=case_id, round=number,
                                    diagnostic='VM_Agent_terminal_unknown_no_model_replay')
                        raise TimeoutError('VM_Agent_terminal_unknown_recover_old_intent_no_model_replay')
                    if current >= update:
                        self.status('agent_running', case_id=case_id, round=number, attempt_id=attempt)
                        update = current+30
                    self.runtime.sleep(min(2, end-current))
                if archive_mode:
                    imported=link.fetch_new_archive(job,host_job,request,claim=identity)
                    raw=platform.read(imported['receipt']['path']);workspace=host_job/'workspace'
                    terminal_evidence=Path(imported['receipt']['path'])
                else:
                    raw, workspace, imported = link.fetch_job(job, host_job, request)
                    terminal_evidence=host_job/'receipt.json'
                verify_agent_receipt(request, raw)
                lease.complete(probe=lambda claim: self.runtime.probe(link, request, claim),
                               terminal_evidence=terminal_evidence)
                local.once(root/'accounting.json', broker.summary())
            token = b''; credential = b''
        if archive_mode:return self.finalize(row,workspace,raw,imported,prior,request=request)
        return self.finalize(row, workspace, raw, imported, prior)

    def finalize(self, row, workspace, raw, imported, prior, *, request=None):
        need(str(Path(workspace).resolve()) == str(Path(row['workspace']).resolve()), 'VM_import_workspace_changed')
        from . import vm_posix_rounds
        if vm_posix_rounds.enabled(self.config,row['case_id']):
            need(request is not None,'POSIX_archive_new_request_required')
            vm_posix_rounds.finalize_round(row,imported,request,prior,self.config)
            self.persist_row(row)
            self.status('agent_terminal',case_id=row['case_id'],round=row['round'],status=row['status'])
            return row
        row['vm_agent_evidence'] = {'path': str(Path(workspace).parent/'receipt.json'),
                                    'sha256': sha(Path(workspace).parent/'receipt.json')}
        row['vm_host_import'] = imported
        local.finalize_row(workspace, row, prior)
        if row['status'] == 'delivered':
            if not row['quality'].get('net_modified'):
                row.update(status='unchanged', reason='original_candidate_reuses_prior_calibration_no_build')
            elif local.quality_status(row) == 'rejected':
                row.update(status='quality_rejected', reason='explicit_quality_rejection_no_build')
        self.persist_row(row)
        self.status('agent_terminal', case_id=row['case_id'], round=row['round'], status=row['status'])
        return row

    def existing_import(self, link, host_job, request):
        """Recheck a complete old mirror without rewriting guest receipt bytes."""
        from .vm_bridge import safe_relative
        from .vm_mirror import receipt_evidence
        receipt_path = host_job/'receipt.json'
        raw = receipt_evidence({'path': str(receipt_path), 'sha256': sha(receipt_path)})
        verify_agent_receipt(request, raw)
        need(link.receipt(remote_child(self.stage['remote_root'], 'jobs/'+request['attempt_id'])) == raw,
             'VM_recovery_guest_terminal_changed')
        for item in raw['files']:
            safe_relative(item['path']); path = host_job/item['path']
            if item['path'] == 'workspace/output/case-result.json':
                path = host_job/'workspace/output/guest-original-case-result.json'
            need(all(not parent.is_symlink() for parent in path.parents if parent.is_relative_to(host_job)),
                 'VM_recovery_mirror_symlink_parent')
            if 'link' in item:
                need(path.is_symlink() and os.readlink(path) == item['link'], 'VM_recovery_mirror_link_changed')
            else:
                need(not path.is_symlink() and path.is_file() and path.stat().st_size == item['bytes']
                     and sha(path) == item['sha256'], 'VM_recovery_mirror_bytes_changed')
        workspace = host_job/'workspace'
        original = platform.read(workspace/'output/guest-original-case-result.json')
        need(platform.read(workspace/'output/case-result.json') ==
             rebase(original, raw['workspace'], str(workspace).replace('\\', '/')),
             'VM_recovery_derived_result_changed')
        imported = platform.read(host_job/'host-import.json')
        need(imported['raw_receipt'] == {'path': str(receipt_path), 'sha256': sha(receipt_path)}
             and imported['derived_case_result_sha256'] == sha(workspace/'output/case-result.json'),
             'VM_recovery_host_import_changed')
        return raw, workspace, imported

    def preserve_partial(self, host_job, request, job):
        """Preserve one owned interrupted transfer before fetching its old job.

        Both absolute rename endpoints are checked inside this run's vm-agent
        directory. An unmarked directory never grants ownership or recovery.
        """
        host_job = Path(host_job).absolute(); anchor = (self.run_dir/'vm-agent').resolve()
        source = host_job.resolve(); expected = self.paths(request['case_id'], request['round'])[2].resolve()
        need(source == expected and source.is_relative_to(anchor) and source != anchor
             and host_job.is_dir(), 'VM_partial_transfer_outside_owned_round')
        for path in (host_job, *host_job.parents):
            if not path.resolve().is_relative_to(anchor):
                continue
            info = path.lstat()
            need(not path.is_symlink() and not getattr(info, 'st_file_attributes', 0) & 0x400,
                 'VM_partial_transfer_symlink_or_reparse_refused')
        need(not (host_job/'host-import.json').exists(), 'VM_partial_transfer_already_imported')
        marker = host_job/'transfer-intent.json'
        need(marker.is_file() and not marker.is_symlink(), 'VM_partial_transfer_ownership_marker_required')
        value = platform.read(marker)
        need(value == {'schema': 'evident-VM-transfer-intent-v1', 'request_sha256': digest(request),
                       'guest_job': job, 'attempt_id': request['attempt_id']},
             'VM_partial_transfer_ownership_marker_changed')
        suffix = uuid.uuid4().hex
        preserved = host_job.with_name(host_job.name+'.partial-'+suffix)
        target = preserved.resolve()
        need(target.parent == source.parent and target.is_relative_to(anchor)
             and target != source and not preserved.exists(), 'VM_partial_transfer_preservation_target_invalid')
        audit_path = host_job.parent/('partial-transfer-preserved-'+suffix+'.json')
        audit = {'schema': 'evident-VM-partial-transfer-preservation-v1',
            'request_sha256': digest(request), 'guest_job': job, 'attempt_id': request['attempt_id'],
            'source': str(source), 'preserved': str(target), 'marker_sha256': sha(marker),
            'state': 'preservation_intent', 'Agent_restarted': False, 'model_replay': False}
        local.once(audit_path, audit)
        # Never delete or merge the old tree: preserve all partial bytes intact.
        host_job.rename(preserved)
        audit['state'] = 'preserved'; save(audit_path, audit)
        return preserved

    def run(self):
        need(not (self.run_dir/'STOP').exists(), 'VM_experiment_STOP_preserved')
        for case_id in self.config['case_ids']:
            while True:
                rows = self.book()['cases'][case_id]
                if rows and rows[-1]['status'] == 'running':
                    raise ValueError('VM_Agent_intent_unresolved_use_recover_no_model_replay:'+case_id)
                if rows and rows[-1]['status'] == 'delivered' and not rows[-1].get('validation'):
                    row = rows[-1]
                    if not row.get('quality', {}).get('net_modified'):
                        row.update(status='unchanged', reason='original_candidate_reuses_prior_calibration_no_build')
                        self.persist_row(row); break
                    if local.quality_status(row) == 'rejected':
                        row.update(status='quality_rejected', reason='explicit_quality_rejection_no_build')
                        self.persist_row(row); break
                    self.status('independent_final_build', case_id=case_id, round=row['round'])
                    row = local.validate_case(self.run_dir, case_id, row['round'])
                    self.status('independent_final_terminal', case_id=case_id, round=row['round'],
                                status=row.get('validation', {}).get('status'),
                                seconds=row.get('validation', {}).get('independent_final_acceptance_seconds'))
                    rows = self.book()['cases'][case_id]
                number = local.next_round(rows)
                if number is None:
                    break
                if (self.run_dir/'STOP').exists():
                    raise ValueError('VM_experiment_STOP_preserved')
                self.launch(case_id, number, rows)
        # Both cases have reached terminal policy states before selection/bundling.
        selection = local.select_final(self.run_dir)
        bundle = local.prepare_final_upload(self.run_dir)
        paused = [cid for cid, rows in self.book()['cases'].items()
                  if rows and rows[-1].get('validation', {}).get('status') in ('environment_error', 'timeout')]
        self.status('local_experiment_terminal', paused_cases=paused, website_submission='separate_user_flow')
        return {'selection': selection, 'bundle': bundle, 'paused_cases': paused,
                'website_submission': 'not_started'}

    def recover(self, case_id, number):
        need(case_id in self.config['case_ids'] and number in (1, 2, 3), 'VM_recovery_case_and_round_required')
        from .vm_posix_rounds import enabled as posix_enabled
        need(not posix_enabled(self.config,case_id),'POSIX_archive_recovery_not_supported')
        root, intent_path, host_job = self.paths(case_id, number)
        intent = platform.read(intent_path); request = platform.read(intent['request']['path'])
        need(sha(intent['request']['path']) == intent['request']['sha256']
             and request['config_sha256'] == self.stage['config_sha256']
             and request['config_binding_sha256'] == authority.bound_config_sha256(self.config)
             and request['case_id'] == case_id and request['round'] == number,
             'VM_recovery_intent_or_freeze_changed')
        rows = self.book()['cases'][case_id]
        row = next((item for item in rows if item['round'] == number), None)
        need(row is not None and intent['identity'] == {
                 'attempt_id': request['attempt_id'], 'case_id': case_id, 'round': number,
                 'candidate_hash': digest(request)}
             and intent['job'] == remote_child(self.stage['remote_root'], 'jobs/'+request['attempt_id']),
             'VM_recovery_row_or_request_changed')
        self.public_admission()
        credential = self.runtime.credentials(self.config)
        # Constructor reconciles received/sending journal entries; no HTTP server
        # is started and no model request can be sent on this recovery path.
        broker = self._broker(credential, request['broker']['binding'], secrets.token_hex(32).encode(),
            intent['journal_path'], intent['expires_at'], intent['round_start_hash'])
        with self.runtime.link(self.config, self.stage) as link:
            self.runtime.recover_guest(link, request, intent['job'])
            if host_job.exists():
                if (host_job/'host-import.json').is_file():
                    raw, workspace, imported = self.existing_import(link, host_job, request)
                else:
                    self.preserve_partial(host_job, request, intent['job'])
                    raw, workspace, imported = link.fetch_job(intent['job'], host_job, request)
            else:
                raw, workspace, imported = link.fetch_job(intent['job'], host_job, request)
            self.runtime.guard().recover(intent['identity'],
                probe=lambda claim: self.runtime.probe(link, request, claim),
                terminal_evidence=host_job/'receipt.json')
            local.once(root/'accounting.json', broker.summary())
        if row['status'] == 'running':
            row = self.finalize(row, workspace, raw, imported, [item for item in rows if item['round'] < number])
        self.status('old_agent_terminal_reconciled', case_id=case_id, round=number, model_replay=False)
        return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('run', 'recover')); parser.add_argument('run', type=Path)
    parser.add_argument('--case'); parser.add_argument('--round', type=int, choices=(1, 2, 3))
    args = parser.parse_args(); driver = Experiment(args.run)
    result = driver.run() if args.action == 'run' else driver.recover(args.case, args.round)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
