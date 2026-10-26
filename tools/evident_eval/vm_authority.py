"""Host-only serial and budget authority for the independent VM runner.

An OS lock is only mutual exclusion, never evidence that a crashed build stopped.
The durable active claim survives a manager crash. Only a host-owned, freshly
invoked transport probe plus an identity-bound terminal receipt can close it.
Probe callbacks are executable trusted host code, never config/receipt fields.

Paid execution remains closed until a *new* pinned freeze binds the entire
config, runner revision, original shared ledger prefix and fresh authenticated
account/model/balance evidence. This module performs no HTTP, credential lookup,
VM operation or Agent execution. HostLedger implements the existing Ledger
protocol on the host; it must never be copied into a VM as a second authority.
"""
import contextlib
import copy
import dataclasses
import datetime
import decimal
import errno
import hashlib
import json
import os
import pathlib
import re
import tempfile
import threading
import time
import uuid
from urllib.parse import urlsplit


D = decimal.Decimal
CANONICAL_LEDGER = pathlib.Path(
    'D:/竞赛/build-bench/测试结果/evident-buildbench-20261014T075107Z/model-ledger.json')
SERIAL_ROOT = pathlib.Path(
    'D:/竞赛/build-bench/environment/official-validator-vm-20261023')
CANONICAL_SERIAL_LOCK = SERIAL_ROOT / 'runner-serial.lock'
CANONICAL_SERIAL_STATE = SERIAL_ROOT / 'runner-serial.json'
ORIGINAL_TRIAL = 'evident-core-digest-vm-3round-20261024T151824Z'
ORIGINAL_STOP = datetime.datetime(2026, 10, 24, 15, 25, 54, tzinfo=datetime.timezone.utc)
HISTORICAL_PREFIX_COUNT = 5350
# Read-only verified against original raw ledger SHA 542ecc1e6cc955...59d6f6.
# Canonical JSON binds every historical field, including all 76 unknown IDs and
# their reservation amounts; a later freeze cannot invent replacement history.
HISTORICAL_PREFIX_SHA256 = '5a859ad34f87b067c2091a51fed91cef4faf7ea57aca83441284b068a18c9323'
TERMINAL_STATUSES = frozenset(('passed', 'source_failure', 'unknown_failure',
    'environment_failure', 'timed_out', 'success', 'build_failed',
    'environment_error', 'timeout'))
IDENTITY_FIELDS = ('attempt_id', 'case_id', 'round', 'candidate_hash')
_HELD_LOCKS = threading.local()


def _utcnow():
    return datetime.datetime.now(datetime.timezone.utc)


def _snapshot(path, label):
    path = pathlib.Path(path)
    try:
        if path.is_symlink() or not path.is_file():
            raise ValueError(label + '_file_required')
        raw = path.read_bytes()
        value = json.loads(raw.decode('utf-8-sig'))
        if not isinstance(value, dict):
            raise ValueError(label + '_invalid')
        return value, hashlib.sha256(raw).hexdigest()
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(label + '_unreadable') from exc


def _read(path, label):
    return _snapshot(path, label)[0]


def _atomic(path, value):
    path = pathlib.Path(path)
    if path.is_symlink():
        raise ValueError('authority_symlink_forbidden')
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        if os.name != 'nt':
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        if os.path.exists(name):
            os.unlink(name)


@contextlib.contextmanager
def host_lock(path, *, blocking=False, timeout=30):
    """Same lock domain as Agent budget.Ledger: .lock byte 0 / POSIX flock."""
    path = pathlib.Path(path)
    if path.is_symlink():
        raise ValueError('authority_lock_symlink_forbidden')
    key = os.path.normcase(str(path.resolve()))
    held = getattr(_HELD_LOCKS, 'paths', None)
    if held is None:
        held = {}; _HELD_LOCKS.paths = held
    # Reuse only this thread/process's already acquired original OS lock. This
    # lets authenticated observations capture a checkpoint inside ledger.save.
    if held.get(key, (None,))[0] == os.getpid():
        yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as stream:
        deadline = time.monotonic() + timeout
        while True:
            try:
                if os.name == 'nt':
                    import msvcrt
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if not blocking or time.monotonic() >= deadline:
                    raise ValueError('host_writer_active') from None
                time.sleep(0.01)
        held[key] = (os.getpid(), stream.fileno())
        try:
            # Windows can lock byte zero beyond EOF; prime only under that lock.
            if os.fstat(stream.fileno()).st_size == 0:
                stream.write(b'0'); stream.flush()
            yield
        finally:
            del held[key]
            if os.name == 'nt':
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _identity(identity):
    if (not isinstance(identity, dict)
            or not re.fullmatch('[0-9a-f]{32}', str(identity.get('attempt_id', '')))
            or not isinstance(identity.get('case_id'), str) or not identity['case_id'].strip()
            or type(identity.get('round')) is not int or not 1 <= identity['round'] <= 3
            or not re.fullmatch('[0-9a-f]{64}', str(identity.get('candidate_hash', '')))):
        raise ValueError('host_attempt_identity_invalid')
    # No non-JSON transient objects can accidentally become a persistent claim.
    try:
        return json.loads(json.dumps(identity, allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise ValueError('host_attempt_identity_invalid') from exc


@dataclasses.dataclass(frozen=True)
class HostProbe:
    identity: dict
    processes: tuple
    containers: tuple
    complete: bool
    source: str = 'host_transport'


@dataclasses.dataclass(frozen=True)
class PrecheckProbe(HostProbe):
    """Trusted transport facts for a job rejected before any check/build."""
    vm_uuid: str = ''
    engine_id: str = ''
    request_sha256: str = ''
    receipt_sha256: str = ''
    case_exists: bool = True
    output_exists: bool = True
    job_files: tuple = ()


@dataclasses.dataclass(frozen=True)
class SourcePrecheckProbe(PrecheckProbe):
    source_tree_exists: bool = True
    preparation_claim_exists: bool = True
    job_file_records: tuple = ()


@dataclasses.dataclass(frozen=True)
class BuildInterruptionProbe(HostProbe):
    vm_uuid: str = ''
    engine_id: str = ''
    boot_id: str = ''
    request_sha256: str = ''
    interruption_sha256: str = ''
    guest_claim_completed: bool = False
    source_verified: bool = False
    terminal_receipt_exists: bool = True


class _Lease:
    def __init__(self, guard, identity):
        self.guard, self.identity, self.open = guard, identity, True

    def complete(self, *, probe, terminal_evidence):
        if not self.open:
            raise ValueError('host_lease_closed')
        return self.guard._complete(self.identity, probe, terminal_evidence)


class HostSerialGuard:
    def __init__(self, lock_path=CANONICAL_SERIAL_LOCK, state_path=CANONICAL_SERIAL_STATE):
        self.lock_path, self.state_path = pathlib.Path(lock_path), pathlib.Path(state_path)
        if self.lock_path.resolve() == self.state_path.resolve():
            raise ValueError('serial_lock_and_state_must_differ')

    def _state(self):
        if not self.state_path.exists():
            return {'schema': 'evident-host-serial-v1', 'active': None, 'completed': []}
        value = _read(self.state_path, 'serial_state')
        if (value.get('schema') != 'evident-host-serial-v1' or 'active' not in value
                or not isinstance(value.get('completed'), list)):
            raise ValueError('serial_state_invalid')
        active = value['active']
        if active is not None:
            if not isinstance(active, dict):
                raise ValueError('serial_state_invalid')
            _identity(active.get('identity'))
        for row in value['completed']:
            if not isinstance(row, dict):
                raise ValueError('serial_state_invalid')
            _identity(row.get('identity'))
        return value

    @contextlib.contextmanager
    def claim(self, identity):
        identity = _identity(identity)
        with host_lock(self.lock_path):
            state = self._state()
            if state['active'] is not None:
                raise ValueError('host_active_claim_requires_recovery')
            if any(row['identity']['attempt_id'] == identity['attempt_id']
                   for row in state['completed']):
                raise ValueError('host_attempt_already_terminal')
            state['active'] = {'identity': identity, 'claimed_at': _utcnow().isoformat(),
                               'manager_pid': os.getpid()}
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            _atomic(self.state_path, state)
            lease = _Lease(self, identity)
            try:
                yield lease
            finally:
                # Even an ordinary exit without verified completion leaves active.
                lease.open = False

    def _complete(self, identity, probe, terminal_evidence):
        state = self._state()
        prior = next((r for r in state['completed'] if r['identity'] == identity), None)
        if (state['active'] is None and prior is None) or (
                state['active'] is not None and state['active']['identity'] != identity):
            raise ValueError('host_active_identity_mismatch')
        terminal_path = pathlib.Path(terminal_evidence)
        receipt, initial_sha = _snapshot(terminal_path, 'terminal_evidence')
        if state['active'] is None and (prior['terminal_evidence']['sha256'] != initial_sha
                or pathlib.Path(prior['terminal_evidence']['path']).resolve() != terminal_path.resolve()):
            raise ValueError('completed_terminal_evidence_changed')
        agent=receipt.get('schema')=='evident-vm-agent-receipt-v1'
        process=receipt.get('agent_process',{})
        returncode=process.get('exit_code') if agent else receipt.get('returncode')
        terminal_status=('agent_timeout' if process.get('watchdog_timeout') else
                         'agent_completed' if returncode==0 else 'agent_failed') if agent else receipt.get('status')
        if (receipt.get('schema') not in ('evident-vm-receipt-v1','evident-vm-agent-receipt-v1')
                or any(receipt.get(k) != identity[k] for k in ('attempt_id','case_id','round'))
                or (receipt.get('request_sha256') if agent else receipt.get('candidate_hash'))!=identity['candidate_hash']
                or (not agent and terminal_status not in TERMINAL_STATUSES)
                or (agent and process.get('cleanup_error') is not None)
                or type(returncode) is not int):
            raise ValueError('terminal_identity_or_status_invalid')
        if not callable(probe):
            raise ValueError('trusted_live_host_probe_required')
        try:
            observed = probe(copy.deepcopy(identity))
        except Exception as exc:
            raise ValueError('trusted_live_host_probe_failed') from exc
        if (not isinstance(observed, HostProbe) or observed.identity != identity
                or observed.source != 'host_transport' or observed.complete is not True
                or not isinstance(observed.processes, (tuple, list))
                or not isinstance(observed.containers, (tuple, list))
                or observed.processes or observed.containers):
            raise ValueError('trusted_live_host_probe_not_quiescent')
        if (terminal_path.is_symlink() or not terminal_path.is_file()
                or hashlib.sha256(terminal_path.read_bytes()).hexdigest() != initial_sha):
            raise ValueError('terminal_evidence_changed_during_probe')
        if state['active'] is None:
            return receipt
        state['completed'].append({'identity': identity, 'completed_at': _utcnow().isoformat(),
            'terminal_evidence': {'path': str(terminal_path.resolve()),
                'sha256': initial_sha,
                'schema':receipt['schema'],'status':terminal_status,'returncode':returncode},
            'probe': {'source': observed.source, 'complete': True,
                      'processes': [], 'containers': []}})
        state['active'] = None
        _atomic(self.state_path, state)
        return receipt

    def recover(self, identity, *, probe, terminal_evidence):
        """Reconcile one completed attempt; never launch/retry an interrupted job."""
        identity = _identity(identity)
        with host_lock(self.lock_path):
            return self._complete(identity, probe, terminal_evidence)

    def recover_interrupted_build(self,identity,*,evidence,probe):
        """Close a proved reboot-interrupted original build, never invent exit.

        The old boot must be attested by an already completed native prepare in
        this same canonical serial history. Agent and paid requests are refused.
        """
        from .vm_bridge import VM_UUID,ENGINE
        identity=_identity(identity)
        with host_lock(self.lock_path):
            state=self._state();prior=next((row for row in state['completed'] if row['identity']==identity),None)
            if ((state['active'] is None and prior is None) or
                (state['active'] is not None and state['active']['identity']!=identity)):
                raise ValueError('host_active_identity_mismatch')
            record,record_sha=_snapshot(evidence,'build_interruption_evidence')
            checked=[]
            def pinned(ref,label):
                value,digest=_snapshot(ref['path'],label)
                if digest!=ref.get('sha256'):raise ValueError('interruption_pinned_evidence_changed:'+label)
                checked.append((ref['path'],digest))
                return value,digest
            request,request_sha=pinned(record['request'],'interruption_request')
            source,_=pinned(record['source_acceptance'],'interruption_source_acceptance')
            prepare,prepare_sha=pinned(record['preparation_receipt'],'interruption_original_prepare')
            guest,guest_sha=pinned(record['guest_audit'],'interruption_guest_audit')
            original_guest,original_guest_sha=pinned(record['original_guest_claim'],'interruption_original_guest_claim')
            candidate=source.get('inputs',{}).get(identity['case_id'],{})
            proof,proof_sha=pinned(candidate['native_source_proof'],'interruption_native_tree')
            completed_prepare=next((row for row in state['completed'] if
                row['identity']['case_id']==identity['case_id'] and row.get('terminal_evidence',{}).get('sha256')==prepare_sha
                and pathlib.Path(row['terminal_evidence']['path']).resolve()==pathlib.Path(record['preparation_receipt']['path']).resolve()),None)
            if (record.get('schema')!='buildbench-build-interruption-evidence-v1' or record.get('identity')!=identity
                or record.get('returncode') is not None or record.get('guest')!=guest
                or request.get('schema')!='evident-vm-request-v1' or any(request.get(k)!=identity[k] for k in IDENTITY_FIELDS)
                or request.get('experiment_kind')!='environment_runner_acceptance' or request.get('Agent_executed') is not False
                or request.get('input_role')!='original' or request.get('expected_vm_uuid')!=VM_UUID or request.get('expected_engine_id')!=ENGINE
                or request.get('candidate_hash')!=request.get('catalog_binding',{}).get('case',{}).get('original_tree_sha256')
                or source.get('schema')!='buildbench-build-acceptance-v1' or source.get('agent_executed') is not False
                or source.get('model_permission') is not False or source.get('Runner_commit')!=record.get('execution_Runner_commit')
                or candidate.get('input_role')!='original' or candidate.get('net_modified') is not False
                or candidate.get('tree_sha256')!=identity['candidate_hash'] or candidate.get('original_tree_sha256')!=identity['candidate_hash']
                or proof.get('schema')!='buildbench-native-source-proof-v1' or proof.get('case_id')!=identity['case_id']
                or proof.get('tree_sha256')!=identity['candidate_hash'] or proof.get('Agent_executed') is not False
                or proof.get('model_calls')!=0 or proof.get('Case_builds')!=0
                or completed_prepare is None or prepare.get('source_preparation_only') is not True
                or prepare.get('Agent_executed') is not False or prepare.get('Case_builds')!=0
                or prepare.get('status')!='passed' or prepare.get('returncode')!=0
                or prepare.get('vm_uuid')!=VM_UUID or prepare.get('engine_id')!=ENGINE
                or not any(row.get('path')=='source-proof.json' and row.get('sha256')==proof_sha for row in prepare.get('files',[]))
                or guest.get('schema')!='buildbench-build-interruption-guest-v1' or guest.get('identity')!=identity
                or original_guest_sha!=guest.get('original_claim_sha256') or original_guest.get('state')!='running'
                or any(original_guest.get(k)!=identity[k] for k in ('attempt_id','case_id','candidate_hash'))
                or original_guest.get('request_sha256')!=request_sha or original_guest.get('pid')!=guest.get('original_pid')
                or original_guest.get('process_start_token')!=guest.get('original_start_token')
                or guest.get('request_sha256')!=request_sha or guest.get('old_boot_id')!=prepare.get('final_probe',{}).get('boot_id')
                or not guest.get('old_boot_id') or not guest.get('current_boot_id') or guest['old_boot_id']==guest['current_boot_id']
                or guest.get('vm_uuid')!=VM_UUID or guest.get('engine_id')!=ENGINE
                or guest.get('status')!='infrastructure_interrupted' or guest.get('returncode') is not None
                or type(guest.get('original_started_at')) not in (int,float) or type(guest.get('current_boot_started_at')) not in (int,float)
                or not 0<guest['original_started_at']<guest['current_boot_started_at']
                or guest.get('terminal_receipt_exists') is not False or guest.get('source_verified') is not True
                or any(guest.get(key)!=0 for key in ('new_Agent_runs','new_builds','model_calls'))):
                raise ValueError('reboot_interruption_lineage_or_execution_version_not_proven')
            observed=probe(copy.deepcopy(identity)) if callable(probe) else None
            if (not isinstance(observed,BuildInterruptionProbe) or observed.identity!=identity
                or observed.source!='host_transport' or observed.complete is not True
                or not isinstance(observed.processes,(tuple,list)) or not isinstance(observed.containers,(tuple,list))
                or observed.processes or observed.containers
                or observed.vm_uuid!=VM_UUID or observed.engine_id!=ENGINE or observed.boot_id!=guest['current_boot_id']
                or observed.request_sha256!=request_sha or observed.interruption_sha256!=guest_sha
                or observed.guest_claim_completed is not True or observed.source_verified is not True
                or observed.terminal_receipt_exists is not False):
                raise ValueError('fresh_completed_guest_interruption_proof_required')
            if _snapshot(evidence,'build_interruption_evidence')[1]!=record_sha:
                raise ValueError('interruption_evidence_changed_during_probe')
            if any(_snapshot(path,'interruption_pinned_input')[1]!=digest for path,digest in checked):
                raise ValueError('interruption_pinned_input_changed_during_probe')
            terminal=dict(path=str(pathlib.Path(evidence).resolve()),sha256=record_sha,schema=record['schema'],
                status='infrastructure_interrupted',returncode=None,request_sha256=request_sha)
            if state['active'] is None:
                if prior['terminal_evidence']!=terminal:raise ValueError('completed_interruption_evidence_changed')
                return record
            original=copy.deepcopy(state['active'])
            state['completed'].append(dict(identity=identity,completed_at=_utcnow().isoformat(),terminal_evidence=terminal,
                probe=dataclasses.asdict(observed),original_active_claim=original,Agent_restarted=False,Case_build_started=False))
            state['active']=None;_atomic(self.state_path,state)
            return record

    def recover_source_precheck(self,identity,*,probe,request_evidence,audit_evidence):
        """Close a proved old source-preparation refusal, with unknown exit.

        This does not accept ordinary build requests, partial extraction, an
        Agent report, or a reset flag. No process or original file is modified.
        """
        from .vm_bridge import VM_UUID,ENGINE,request_digest
        identity=_identity(identity)
        with host_lock(self.lock_path):
            state=self._state();prior=next((r for r in state['completed'] if r['identity']==identity),None)
            if ((state['active'] is None and prior is None) or
                (state['active'] is not None and state['active']['identity']!=identity)):
                raise ValueError('host_active_identity_mismatch')
            request,request_sha=_snapshot(request_evidence,'source_precheck_request')
            audit,audit_sha=_snapshot(audit_evidence,'source_precheck_audit')
            names={'request.json','worker.py','prepare.py','vm_posix_archive.py','transport.log'}
            files={r['path']:r for r in audit.get('job_files',[])}
            log=audit.get('transport_log','')
            if (request.get('schema')!='buildbench-native-source-request-v1'
                or request.get('source_preparation_only') is not True or request.get('Agent_executed') is not False
                or request.get('model_permission') is not False
                or any(request.get(k)!=identity[k] for k in IDENTITY_FIELDS)
                or request_digest(request.get('source_spec'))!=identity['candidate_hash']
                or request.get('expected_vm_uuid')!=VM_UUID or request.get('expected_engine_id')!=ENGINE
                or audit.get('schema')!='buildbench-source-precheck-audit-v1' or audit.get('identity')!=identity
                or audit.get('request_sha256')!=request_sha or audit.get('exit_code') is not None
                or audit.get('source_tree_exists') is not False or audit.get('preparation_claim_exists') is not False
                or audit.get('Agent_executed') is not False or audit.get('Case_builds')!=0
                or audit.get('phase')!='before_native_extraction' or audit.get('reason')!='strict_DSC_attachment_set_refused'
                or set(files)!=names or len(audit['job_files'])!=len(names)
                or not log.rstrip().endswith('worker.Refused: DSC declared attachments differ from complete upload')
                or files['request.json']['sha256']!=request_sha
                or files['transport.log']['sha256']!=hashlib.sha256(log.encode()).hexdigest()
                or request.get('helper_bindings')!={name:files[name]['sha256'] for name in names-{'request.json','transport.log'}}):
                raise ValueError('source_precheck_proof_required_no_reset')
            observed=probe(copy.deepcopy(identity))
            if (not isinstance(observed,SourcePrecheckProbe) or observed.identity!=identity
                or observed.source!='host_transport' or observed.complete is not True
                or not isinstance(observed.processes,(tuple,list)) or not isinstance(observed.containers,(tuple,list))
                or observed.processes or observed.containers or observed.vm_uuid!=VM_UUID or observed.engine_id!=ENGINE
                or observed.request_sha256!=request_sha or observed.source_tree_exists is not False
                or observed.preparation_claim_exists is not False
                or {r['path']:r for r in observed.job_file_records}!=files
                or len(observed.job_file_records)!=len(files)):
                raise ValueError('source_precheck_fresh_idle_evidence_required')
            if (_snapshot(request_evidence,'source_precheck_request')[1]!=request_sha
                or _snapshot(audit_evidence,'source_precheck_audit')[1]!=audit_sha):
                raise ValueError('source_precheck_evidence_changed')
            terminal=dict(path=str(pathlib.Path(audit_evidence).resolve()),sha256=audit_sha,
                schema=audit['schema'],status='source_precheck_refused_no_execution',returncode=None,request_sha256=request_sha)
            if state['active'] is None:
                if prior['terminal_evidence']!=terminal:raise ValueError('completed_source_precheck_changed')
                return audit
            state['completed'].append(dict(identity=identity,completed_at=_utcnow().isoformat(),
                terminal_evidence=terminal,probe=dataclasses.asdict(observed),native_preparation_started=False,
                Agent_restarted=False,Case_build_started=False))
            state['active']=None;_atomic(self.state_path,state)
            return audit

    def recover_precheck(self, identity, *, probe, terminal_evidence, request_evidence):
        """Close only a proved not-started attempt; never invent a process exit.

        Ordinary failed/partial builds still require the existing recovery path.
        The fresh trusted transport must independently read the original guest
        receipt/request bytes and prove that no Case/output tree was created.
        """
        from .vm_bridge import VM_UUID, ENGINE, safe_relative
        identity = _identity(identity)
        with host_lock(self.lock_path):
            state = self._state()
            prior = next((r for r in state['completed'] if r['identity'] == identity), None)
            if ((state['active'] is None and prior is None) or
                    (state['active'] is not None and state['active']['identity'] != identity)):
                raise ValueError('host_active_identity_mismatch')
            path = pathlib.Path(terminal_evidence); request_path = pathlib.Path(request_evidence)
            receipt, receipt_sha = _snapshot(path, 'precheck_terminal')
            request, request_sha = _snapshot(request_path, 'precheck_request')
            expected_files = {'request.json', 'request-frozen.json', 'worker.py'}
            if (receipt.get('schema') != 'evident-vm-receipt-v1'
                    or request.get('schema') != 'evident-vm-request-v1'
                    or any(receipt.get(k) != identity[k] or request.get(k) != identity[k]
                           for k in IDENTITY_FIELDS)
                    or receipt.get('request_sha256') != request_sha
                    or request.get('expected_vm_uuid') != VM_UUID
                    or request.get('expected_engine_id') != ENGINE
                    or receipt.get('status') != 'environment_failure'
                    or receipt.get('phase') != 'unknown' or receipt.get('actionable') is not False
                    or receipt.get('input_verified') is not False
                    or receipt.get('immutable_case_verified') is not False
                    or receipt.get('artifacts') != []
                    or any(receipt.get(k) is not None for k in
                           ('returncode', 'check_returncode', 'check_exit_code', 'build_exit_code'))
                    or any(k in receipt for k in ('check_argv', 'build_argv', 'log', 'check_log'))
                    or not isinstance(receipt.get('files'), list)
                    or {r.get('path') for r in receipt['files']} != expected_files
                    or len(receipt['files']) != len(expected_files)):
                raise ValueError('precheck_not_started_raw_evidence_required')
            for row in receipt['files']:
                safe_relative(row['path']); item = path.parent/row['path']
                if (item.is_symlink() or not item.is_file()
                        or item.stat().st_size != row.get('bytes')
                        or hashlib.sha256(item.read_bytes()).hexdigest() != row.get('sha256')):
                    raise ValueError('precheck_raw_file_changed')
            if not callable(probe):
                raise ValueError('trusted_precheck_probe_required')
            observed = probe(copy.deepcopy(identity))
            if (not isinstance(observed, PrecheckProbe) or observed.identity != identity
                    or observed.source != 'host_transport' or observed.complete is not True
                    or not isinstance(observed.processes, (tuple, list)) or observed.processes
                    or not isinstance(observed.containers, (tuple, list)) or observed.containers
                    or observed.vm_uuid != VM_UUID or observed.engine_id != ENGINE
                    or observed.request_sha256 != request_sha or observed.receipt_sha256 != receipt_sha
                    or observed.case_exists is not False or observed.output_exists is not False
                    or not isinstance(observed.job_files, (tuple, list))
                    or not expected_files.union({'receipt.json'}).issubset(observed.job_files)):
                raise ValueError('trusted_precheck_probe_not_idle_or_not_started')
            for name in observed.job_files:
                safe_relative(name)
                if name not in expected_files.union({'receipt.json', 'transport.log'}) and (
                        not name.startswith('input/') or len(name.split('/')) != 2):
                    raise ValueError('precheck_guest_execution_files_exist')
            if (_snapshot(path, 'precheck_terminal')[1] != receipt_sha
                    or _snapshot(request_path, 'precheck_request')[1] != request_sha):
                raise ValueError('precheck_evidence_changed_during_probe')
            terminal = {'path': str(path.resolve()), 'sha256': receipt_sha,
                'schema': receipt['schema'], 'status': 'precheck_refused_no_execution',
                'returncode': None, 'request_sha256': request_sha}
            if state['active'] is None:
                if prior.get('terminal_evidence') != terminal:
                    raise ValueError('completed_precheck_evidence_changed')
                return receipt
            state['completed'].append({'identity': identity, 'completed_at': _utcnow().isoformat(),
                'terminal_evidence': terminal, 'probe': dataclasses.asdict(observed),
                'Agent_restarted': False, 'Case_check_started': False, 'Case_build_started': False})
            state['active'] = None
            _atomic(self.state_path, state)
            return receipt


def bound_config_sha256(config):
    """Exact config binding, excluding only its circular freeze-file references."""
    value = copy.deepcopy(config)
    authority = value.get('vm_authority')
    if isinstance(authority, dict):
        authority.pop('refreeze_path', None)
        authority.pop('refreeze_sha256', None)
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
        ensure_ascii=False, allow_nan=False).encode('utf-8')).hexdigest()


def _pinned(path, digest, label):
    value, observed_sha = _snapshot(path, label)
    if (not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest)
            or observed_sha != digest):
        raise ValueError(label + '_changed')
    return value


def _same_path(left, right):
    try:
        return (isinstance(left, (str, pathlib.Path)) and bool(str(left))
                and pathlib.Path(left).resolve() == pathlib.Path(right).resolve())
    except (OSError, ValueError):
        return False


def _date(value, label):
    try:
        stamp = datetime.datetime.fromisoformat(value.replace('Z', '+00:00'))
        if stamp.tzinfo is None:
            raise ValueError('missing_timezone')
        return stamp.astimezone(datetime.timezone.utc)
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError(label + '_timestamp_invalid') from exc


def _money(value):
    try:
        amount = D(str(value))
        if not amount.is_finite() or amount < 0:
            raise ValueError('invalid_money')
        return amount
    except decimal.InvalidOperation as exc:
        raise ValueError('invalid_money') from exc


def _totals(rows):
    try:
        spent = sum((_money(row['cost_cny']) for row in rows if row['status'] == 'settled'), D(0))
        held = sum((_money(row['reservation_cny']) for row in rows if row['status'] != 'settled'), D(0))
        return spent, held
    except (KeyError, TypeError) as exc:
        raise ValueError('ledger_records_invalid') from exc


def _validate_book(book, prefix):
    if (book.get('schema') != 'evident.budget.v1' or _money(book.get('limit_cny')) != D(200)
            or not isinstance(book.get('records'), list)
            or book['records'][:len(prefix)] != prefix):
        raise ValueError('shared_ledger_prefix_or_limit_changed')
    ids = [row.get('id') for row in book['records'] if isinstance(row, dict)]
    if len(ids) != len(book['records']) or any(not x for x in ids) or len(set(ids)) != len(ids):
        raise ValueError('ledger_records_invalid')
    _totals(book['records'])


@dataclasses.dataclass(frozen=True)
class LiveAccountObservation:
    evidence_path: str
    evidence_sha256: str
    source: str = 'trusted_live_account_api'


def _account_available(evidence, provider, authority):
    if (not isinstance(provider, dict) or not provider.get('model')
            or evidence.get('schema') != 'evident-account-model-balance-v1'
            or evidence.get('source') != 'authenticated_read_only_provider_api'
            or evidence.get('provider') != provider
            or evidence.get('account_identity_sha256') != authority['account_identity_sha256']
            or evidence.get('credential_identity_sha256') != authority['credential_identity_sha256']
            or evidence.get('model_id') != provider['model']):
        raise ValueError('account_model_identity_evidence_invalid')
    responses = evidence.get('responses', [])
    if (not isinstance(responses, list) or len(responses) != 2
            or {row.get('kind') for row in responses if isinstance(row, dict)} != {'balance', 'models'}):
        raise ValueError('account_response_evidence_required')
    raw = {}
    endpoint = urlsplit(provider.get('endpoint', ''))
    if (endpoint.scheme != 'https' or not endpoint.netloc or endpoint.username
            or endpoint.password or endpoint.query or endpoint.fragment):
        raise ValueError('account_response_provider_endpoint_invalid')
    origin = endpoint.scheme + '://' + endpoint.netloc
    for row in responses:
        if (row.get('status') != 200 or type(row.get('status')) is not int
                or row.get('redirects') != 0 or type(row.get('redirects')) is not int
                or row.get('retries') != 0 or type(row.get('retries')) is not int
                or row.get('method') != 'GET'
                or row.get('url') != origin + ('/user/balance' if row['kind'] == 'balance' else '/models')):
            raise ValueError('account_response_no_redirect_retry_required')
        raw[row['kind']] = _pinned(row.get('path', ''), row.get('sha256'), 'account_response')
    balance = raw['balance']
    infos = balance.get('balance_infos', [])
    cny = [row for row in infos if isinstance(row, dict) and row.get('currency') == 'CNY']
    available = _money(evidence.get('balance_cny'))
    if (balance.get('is_available') is not True or len(cny) != 1 or available <= 0
            or _money(cny[0].get('total_balance')) != available
            or not any(isinstance(row, dict) and row.get('id') == provider['model']
                       for row in raw['models'].get('data', []))):
        raise ValueError('actual_account_balance_or_model_unavailable')
    return available


def _account_checkpoint(evidence, book):
    checkpoint = evidence.get('ledger_checkpoint')
    if checkpoint is None:
        return None
    if (not isinstance(checkpoint, dict)
            or checkpoint.get('schema') != 'evident-account-ledger-checkpoint-v1'
            or not _same_path(checkpoint.get('ledger_path'), CANONICAL_LEDGER)
            or checkpoint.get('historical_prefix_count') != HISTORICAL_PREFIX_COUNT
            or type(checkpoint.get('records_count')) is not int
            or not HISTORICAL_PREFIX_COUNT <= checkpoint['records_count'] <= len(book['records'])
            or not re.fullmatch('[0-9a-f]{64}', str(checkpoint.get('records_prefix_sha256', '')))
            or not isinstance(checkpoint.get('settled'), dict)):
        raise ValueError('account_ledger_checkpoint_invalid')
    rows = {r['id']: r for r in book['records'][HISTORICAL_PREFIX_COUNT:checkpoint['records_count']]}
    for ticket, cost in checkpoint['settled'].items():
        row = rows.get(ticket)
        if row is None or row['status'] != 'settled' or _money(row.get('cost_cny')) != _money(cost):
            raise ValueError('account_ledger_checkpoint_settlement_changed')
    return copy.deepcopy(checkpoint)


def paid_gate(config, *, now=None, live_account=None):
    """Fail-closed admission. Only a trusted callback can refresh stale evidence."""
    if config.get('vm_runner', {}).get('paid_enabled') is not True:
        raise ValueError('paid_disabled_until_new_refreeze')
    if os.name != 'nt':
        raise ValueError('VM_paid_authority_requires_native_Windows_broker')
    authority = config.get('vm_authority', {})
    if authority.get('schema') != 'evident-host-authority-v1':
        raise ValueError('paid_authority_refreeze_required')
    if not _same_path(config.get('ledger_path'), CANONICAL_LEDGER):
        raise ValueError('canonical_shared_ledger_required')
    freeze = _pinned(authority.get('refreeze_path', ''),
                     authority.get('refreeze_sha256'), 'paid_refreeze')
    current = now or _utcnow()
    if current.tzinfo is None:
        raise ValueError('paid_gate_timezone_required')
    frozen_at = _date(freeze.get('frozen_at'), 'paid_refreeze')
    if (freeze.get('schema') != 'evident-vm-paid-freeze-v1'
            or freeze.get('paid_enabled') is not True
            or freeze.get('scope') != 'new-paid-vm-experiment'
            or freeze.get('supersedes') != ORIGINAL_TRIAL
            or not ORIGINAL_STOP < frozen_at <= current + datetime.timedelta(seconds=5)
            or freeze.get('config_sha256') != bound_config_sha256(config)
            or not re.fullmatch('[0-9a-f]{40}', str(config.get('code_commit', '')))
            or freeze.get('runner_git_sha') != config.get('code_commit')
            or not _same_path(freeze.get('shared_ledger'), CANONICAL_LEDGER)
            or _money(freeze.get('limit_cny')) != D(200)):
        raise ValueError('paid_refreeze_binding_invalid')
    prefix = freeze.get('ledger_records_prefix')
    if (not isinstance(prefix, list) or freeze.get('historical_unknown_count') != 76
            or sum(1 for row in prefix if isinstance(row, dict)
                   and row.get('status') != 'settled') != 76):
        raise ValueError('historical_unknown_prefix_required')
    original_prefix = prefix[:HISTORICAL_PREFIX_COUNT]
    prefix_digest = hashlib.sha256(json.dumps(original_prefix, sort_keys=True,
        separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')).hexdigest()
    if len(original_prefix) != HISTORICAL_PREFIX_COUNT or prefix_digest != HISTORICAL_PREFIX_SHA256:
        raise ValueError('historical_ledger_prefix_changed')
    _validate_book(_read(CANONICAL_LEDGER, 'shared_ledger'), prefix)
    for field in ('account_evidence_sha256', 'account_identity_sha256', 'credential_identity_sha256'):
        if (not re.fullmatch('[0-9a-f]{64}', str(authority.get(field, '')))
                or freeze.get(field) != authority[field]):
            raise ValueError('paid_account_binding_invalid')
    evidence = _pinned(authority.get('account_evidence_path', ''),
                       authority['account_evidence_sha256'], 'account_evidence')
    available = _account_available(evidence, config.get('provider'), authority)
    observed = _date(evidence.get('observed_at'), 'account_evidence')
    if not -5 <= (current - observed).total_seconds() <= 300:
        if not callable(live_account):
            raise ValueError('fresh_account_model_balance_evidence_required')
        try:
            observation = live_account()
        except Exception:
            raise ValueError('trusted_live_account_observation_failed') from None
        if (not isinstance(observation, LiveAccountObservation)
                or observation.source != 'trusted_live_account_api'):
            raise ValueError('trusted_live_account_observation_required')
        evidence = _pinned(observation.evidence_path, observation.evidence_sha256,
                           'live_account_evidence')
        observed = _date(evidence.get('observed_at'), 'live_account_evidence')
        if now is None:
            current = _utcnow()
        # Never advance a supplied clock or mutate the frozen configuration.
        if not -5 <= (current - observed).total_seconds() <= 300:
            raise ValueError('fresh_account_model_balance_evidence_required')
        available = _account_available(evidence, config.get('provider'), authority)
    return {'ledger_path': str(CANONICAL_LEDGER), 'limit_cny': 200,
            'ledger_records_prefix': copy.deepcopy(prefix), 'available_balance_cny': str(available),
            'account_checkpoint': _account_checkpoint(evidence, _read(CANONICAL_LEDGER, 'shared_ledger')),
            'refreeze_sha256': authority['refreeze_sha256']}


class HostLedger:
    """Host-side Ledger protocol; reserve AND settle share the original lock.

    GroupLedger may use lock/load/save directly without nested locking. Historical
    prefix rows, including all 76 unknown reservations, are immutable. A missing
    ledger is never initialized. This is an adapter for a later host HTTP broker;
    it does not inject or change any of the frozen Agent production files.
    """
    def __init__(self, config, *, live_account=None):
        self.config = copy.deepcopy(config)
        self.live_account = live_account
        grant = paid_gate(self.config, live_account=self.live_account)
        self.path = pathlib.Path(grant['ledger_path'])
        self.limit = D(200)
        self.prefix = grant['ledger_records_prefix']
        self.available = D(grant['available_balance_cny'])
        self.account_checkpoint = grant.get('account_checkpoint')
        self.batch = copy.deepcopy(config.get('vm_batch_budget'))
        if self.batch is not None:
            if (self.batch.get('schema') != 'evident-model-batch-budget-v1'
                    or not re.fullmatch('[0-9a-f]{64}',str(self.batch.get('id','')))
                    or (_money(self.batch.get('limit_cny')) != D(5) if config.get('experiment_mode')!='website_r1' else
                        not (D(0)<_money(self.batch.get('limit_cny'))==_money(config.get('batch_budget_cny'))<=D(200)))):
                raise ValueError('batch_budget_freeze_invalid')

    def _refresh(self):
        grant = paid_gate(self.config, live_account=self.live_account)
        self.available = D(grant['available_balance_cny'])
        self.account_checkpoint = grant.get('account_checkpoint')
        return grant

    def _account_consumed(self, rows):
        observed = (self.account_checkpoint or {}).get('settled', {})
        spent = sum((_money(r['cost_cny']) for r in rows if r['status'] == 'settled'
                     and (r['id'] not in observed or _money(observed[r['id']]) != _money(r['cost_cny']))), D(0))
        held = sum((_money(r['reservation_cny']) for r in rows if r['status'] != 'settled'), D(0))
        return spent+held

    def _check_batch(self, book):
        if self.batch is None:
            return
        rows=[r for r in book['records'] if r.get('budget_batch_id')==self.batch['id']]
        spent,held=_totals(rows)
        if spent+held > _money(self.batch['limit_cny']):
            raise ValueError('batch_model_budget_insufficient')

    def funding_headroom(self):
        """Fresh read-only admission; actual reservations still repeat all gates."""
        self._refresh()
        with self.lock():
            book=self.load();self._check_batch(book)
            spent,held=_totals(book['records'])
            shared=self.limit-spent-held
            account=self.available-self._account_consumed(book['records'][len(self.prefix):])
            batch=self.limit
            if self.batch is not None:
                rows=[r for r in book['records'] if r.get('budget_batch_id')==self.batch['id']]
                used,reserved=_totals(rows);batch=_money(self.batch['limit_cny'])-used-reserved
            return dict(available_cny=str(min(shared,account,batch)),shared_remaining_cny=str(shared),
                account_remaining_cny=str(account),batch_remaining_cny=str(batch))

    @contextlib.contextmanager
    def lock(self):
        with host_lock(str(self.path) + '.lock', blocking=True):
            yield

    def load(self):
        book = _read(self.path, 'shared_ledger')
        _validate_book(book, self.prefix)
        return book

    def save(self, book):
        _validate_book(book, self.prefix)
        if not self.path.is_file():
            raise ValueError('existing_shared_ledger_required')
        old = self.load()
        if len(book['records']) < len(old['records']):
            raise ValueError('shared_ledger_history_cannot_be_removed')
        for prior, revised in zip(old['records'], book['records']):
            if prior == revised:
                continue
            settled = copy.deepcopy(prior)
            settled.update(status='settled', cost_cny=revised.get('cost_cny'), usage=revised.get('usage'))
            if (prior['status'] == 'settled' or revised != settled
                    or not isinstance(revised.get('usage'), dict)
                    or _money(revised.get('cost_cny')) > _money(prior['reservation_cny'])):
                raise ValueError('shared_ledger_history_mutation_forbidden')
        appending = len(book['records']) > len(old['records'])
        if appending:
            if self.batch is not None:
                for row in book['records'][len(old['records']):]:
                    if row.get('budget_batch_id',self.batch['id'])!=self.batch['id']:
                        raise ValueError('batch_budget_identity_changed')
                    row['budget_batch_id']=self.batch['id']
            self._refresh()
        self._check_batch(book)
        spent, held = _totals(book['records'])
        new_spent, new_held = _totals(book['records'][len(self.prefix):])
        if spent+held > self.limit or (appending and self._account_consumed(book['records'][len(self.prefix):]) > self.available):
            raise ValueError('model_budget_insufficient')
        _atomic(self.path, book)

    def summary(self):
        book = self.load()
        spent, held = _totals(book['records'])
        return {'spent_cny': float(spent), 'reserved_cny': float(held),
                'remaining_cny': float(self.limit-spent-held),
                'http_calls': len(book['records'])}

    def reserve(self, amount, stage, *, ticket=None):
        amount = _money(amount)
        if amount <= 0:
            raise ValueError('invalid_reservation')
        # Freshness/authorization is checked again before each HTTP reservation.
        self._refresh()
        with self.lock():
            book = self.load()
            if ticket is not None:
                if not re.fullmatch('[0-9a-f]{32}', str(ticket)):
                    raise ValueError('reservation_ticket_invalid')
                prior = next((row for row in book['records'] if row['id'] == ticket), None)
                if prior is not None:
                    if (ticket in {row['id'] for row in self.prefix}
                            or _money(prior['reservation_cny']) != amount or prior.get('stage') != stage
                            or (self.batch is not None and prior.get('budget_batch_id')!=self.batch['id'])):
                        raise ValueError('reservation_ticket_identity_changed')
                    return ticket
            spent, held = _totals(book['records'])
            new_spent, new_held = _totals(book['records'][len(self.prefix):])
            if amount > self.limit-spent-held or amount > self.available-self._account_consumed(book['records'][len(self.prefix):]):
                raise ValueError('model_budget_insufficient')
            ticket = ticket or uuid.uuid4().hex
            book['records'].append({'id': ticket, 'stage': stage,
                'reservation_cny': float(amount), 'status': 'unsettled'})
            self.save(book)
            return ticket

    def authorize_reserved(self, ticket):
        """Before send, revalidate an existing hold under the original byte lock."""
        with self.lock():
            self._refresh()
            book = self.load()
            row = next((row for row in book['records'][len(self.prefix):]
                        if row['id'] == ticket), None)
            if row is None or row['status'] != 'unsettled':
                raise ValueError('live_unsettled_ticket_required')
            spent, held = _totals(book['records'])
            new_spent, new_held = _totals(book['records'][len(self.prefix):])
            self._check_batch(book)
            if spent+held > self.limit or self._account_consumed(book['records'][len(self.prefix):]) > self.available:
                raise ValueError('model_budget_insufficient')

    def settle(self, ticket, cost, usage, *, idempotent=False):
        cost = _money(cost)
        with self.lock():
            book = self.load()
            if any(row['id'] == ticket for row in self.prefix):
                raise ValueError('historical_unknown_reservation_immutable')
            row = next((row for row in book['records'] if row['id'] == ticket), None)
            if row is None:
                raise ValueError('reservation_ticket_missing')
            if row['status'] == 'settled':
                if idempotent and _money(row.get('cost_cny')) == cost and row.get('usage') == usage:
                    return
                raise ValueError('already_settled')
            if cost > _money(row['reservation_cny']):
                raise ValueError('usage_exceeds_reservation')
            row.update(status='settled', cost_cny=float(cost), usage=usage)
            self.save(book)
