"""Two isolated workers under one durable scheduler; never own another ledger.

The caller supplies a reviewed worker and a factory for SHORT native authority
transactions. This module never loads credentials, sends models, or uploads.
"""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import multiprocessing
import os
from pathlib import Path
import signal
import sys
import threading
import time
import traceback
from types import ModuleType

from . import case_catalog as c, case_batch as b
from .source import save
from .shared_admission import SharedAdmissionPause, admission_failure
from .vm_authority import host_lock

PARALLEL_SCHEMA = 'buildbench-runner-parallel-admission-v1'
PARALLEL_SCOPE = 'two_case_same_native_authority'
CLAIM_SCHEMA = 'buildbench-runner-parallel-claim-v1'
_OWNERS = set()
_OWNER_GUARD = threading.Lock()


def process_identity(pid=None):
    """Linux process identity. PID reuse and wall-clock expiry grant no rights."""
    pid = os.getpid() if pid is None else pid
    c.need(type(pid) is int and pid > 0, 'parallel_process_pid_invalid')
    try:
        fields = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
        c.need(fields[0] not in ('Z', 'X'), 'parallel_process_not_alive')
        return dict(pid=pid, proc_start_ticks=int(fields[19]),
                    boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip())
    except (OSError, ValueError, IndexError):
        raise ValueError('parallel_process_identity_unavailable') from None


def _read(reference, roots):
    path = c.check_ref(reference, roots)
    value = c.read(path)
    c.need(b.ref(path) == reference, 'parallel_reference_changed_during_read')
    return value


def _collection(value):
    ids = value.get('fixed_case_ids')
    parts = value.get('partitions')
    c.need(value.get('fixed_denominator') == 200 and isinstance(ids, list)
           and len(ids) == len(set(ids)) == 200 and isinstance(parts, list) and len(parts) == 2,
           'parallel_fixed200_collection_required')
    combined = [cid for part in parts for cid in part['case_ids']]
    c.need(len(combined) == len(set(combined)) == 200 and set(combined) == set(ids),
           'parallel_partition_overlap_or_missing')
    return value


class ParallelAdmission:
    """Read-only proof and native claim verification for the Runner request gate."""
    def __init__(self, config, authorization, period, *, process_resolver=process_identity):
        self.roots = config['allowed_roots']
        self.reference = deepcopy(authorization.get('parallel_admission'))
        proof = _read(self.reference, self.roots)
        self.config_sha256 = c.digest(config)
        self.resolve = process_resolver
        self.config = deepcopy(config)
        expected = dict(schema=PARALLEL_SCHEMA, scope=PARALLEL_SCOPE, max_slots=2,
            effective_combined_cap_cny='200', budget_amendment=authorization.get('budget_amendment'),
            model=config['model'], agent_zip_sha256=config['agent']['zip']['sha256'],
            account_identity_sha256=period['account_identity_sha256'],
            native_authorization_sha256=config['hosted_rounds']['incremental_gateway']['authority_authorization']['sha256'],
            scheduler_module=b.ref(Path(__file__).resolve()),
            **{key:period[key] for key in ('authority_id','period_id','authority_lock','successor_grant_sha256')})
        c.need(proof.get('explicit_human_authorization') is True
               and all(proof.get(key) == value for key,value in expected.items()), 'parallel_authorization_changed')
        collection = _collection(_read(proof['collection'], self.roots))
        c.need(proof['freeze_set'] == [part['freeze'] for part in collection['partitions']],
               'parallel_freeze_set_changed')
        self.freeze_refs=deepcopy(proof['freeze_set'])
        for part in collection['partitions']:
            c.need(c.plain(part['freeze']['path']) == c.plain(part['root'])/'freeze.json',
                   'parallel_freeze_metadata_path_changed')
        self.evidence = [self.reference] + [proof[key] for key in
            ('collection','scheduler_module','gateway','native_writer','code_review','authorization_evidence')]
        if 'worker_module' in proof: self.evidence.append(proof['worker_module'])
        self.authorized_stages = set()
        own = False
        for part in collection['partitions']:
            freeze = self._check_freeze(part['freeze'])
            cfg = freeze['config']
            c.need(freeze.get('simulation') is False and cfg['model'] == proof['model']
                   and cfg['agent']['zip']['sha256'] == proof['agent_zip_sha256']
                   and [row['case_id'] for row in cfg['cases']] == part['case_ids']
                   and cfg['hosted_rounds']['batch_root'] == part['root']
                   and Path(part['freeze']['path']) == Path(part['root'])/'freeze.json', 'parallel_frozen_identity_changed')
            self.authorized_stages.update((cfg['experiment_id'],part['freeze']['sha256'],cid) for cid in part['case_ids'])
            if cfg == config:
                own = part['root'] == config['hosted_rounds']['batch_root']
        c.need(own, 'parallel_partition_not_authorized')
        for reference in self.evidence: c.check_ref(reference, self.roots)

    def _check_freeze(self,reference):
        # The parallel proof authorizes these exact freeze.json metadata bytes,
        # not inputs or arbitrary evidence under the other partition's root.
        c.need(reference in self.freeze_refs,'parallel_freeze_metadata_not_authorized')
        path=c.plain(reference['path'])
        c.need(path.name == 'freeze.json','parallel_freeze_metadata_name_changed')
        return _read(reference,[str(path.parent)])

    def check_snapshot(self, snapshot, stage_request, claim_ref):
        for reference in self.evidence: c.check_ref(reference, self.roots)
        for reference in self.freeze_refs:self._check_freeze(reference)
        c.need(snapshot.get('parallel_authorization') == self.reference, 'parallel_native_authorization_changed')
        if 'parallel_account_wait' in snapshot:
            wait=snapshot['parallel_account_wait']
            c.need(isinstance(wait,dict) and wait.get('schema') == 'buildbench-parallel-account-wait-v1'
                   and wait.get('status') == 'ready' and type(wait.get('epoch')) is int and wait['epoch'] >= 0,
                   'parallel_shared_account_not_ready')
        scheduler = snapshot.get('parallel_scheduler', {})
        original_scheduler = {key:scheduler.get(key) for key in ('pid','proc_start_ticks','boot_id')}
        c.need(self.resolve(scheduler.get('pid')) == original_scheduler
               and scheduler.get('scheduler_id') == c.digest(dict(authorization_sha256=self.reference['sha256'],
                                                                  **original_scheduler)),
               'parallel_scheduler_identity_changed')
        registry = snapshot.get('parallel_claims')
        c.need(isinstance(registry,dict), 'parallel_claim_registry_required')
        active = {}; slots = set(); cases = set(); tasks = set(); requests = set(); own = None
        for claim_id, entry in registry.items():
            claim = _read(entry['claim_ref'], self.roots)
            c.need(claim == entry.get('claim') and claim.get('schema') == CLAIM_SCHEMA
                   and claim.get('claim_id') == claim_id == c.digest({k:v for k,v in claim.items() if k != 'claim_id'})
                   and claim.get('authorization_sha256') == self.reference['sha256'], 'parallel_claim_identity_changed')
            request = entry['stage_request']
            c.need(claim['request_sha256'] == c.digest(request)
                   and all(claim[key] == request[key] for key in ('experiment_id','freeze_sha256','case_id','task_id'))
                   and (claim['experiment_id'],claim['freeze_sha256'],claim['case_id']) in self.authorized_stages
                   and request['task_id'] == c.digest({k:v for k,v in request.items() if k != 'task_id'})[:32],
                   'parallel_claim_stage_changed')
            c.need(entry.get('status') in ('active','closed'), 'parallel_claim_status_invalid')
            if entry['status'] != 'active': continue
            c.need(claim.get('scheduler_id') == scheduler['scheduler_id']
                   and type(claim['slot']) is int and claim['slot'] in (0,1) and claim['slot'] not in slots
                   and claim['case_id'] not in cases and claim['task_id'] not in tasks
                   and claim['request_sha256'] not in requests, 'parallel_claim_overlap')
            slots.add(claim['slot']); cases.add(claim['case_id']); tasks.add(claim['task_id']); requests.add(claim['request_sha256'])
            c.need(self.resolve(claim['worker']['pid']) == claim['worker'], 'parallel_worker_not_alive')
            active[claim['request_sha256']] = claim
            if entry['claim_ref'] == claim_ref: own = entry
        c.need(own is not None and own['stage_request'] == stage_request
               and self.resolve() == own['claim']['worker'], 'parallel_current_worker_claim_required')
        rows = snapshot['requests']
        allowed = {row['id'] for row in rows if row['scope'] == 'runner200'
                   and row['status'] in ('reserved','sending') and row.get('stage_sha256') in active}
        unowned = {row['id'] for row in rows if row['scope'] == 'runner200'
                   and row['status'] in ('reserved','sending') and row['id'] not in allowed}
        unknown = {row['id'] for row in rows if row['scope'] == 'runner200' and row['status'] == 'unknown'}
        unknown -= set(snapshot.get('quarantined_unknown_intent_ids',[]))
        c.need(set(snapshot.get('active_claimed_intent_ids',[])) == allowed
               and set(snapshot.get('unowned_open_intent_ids',[])) == unowned
               and set(snapshot.get('blocking_unknown_intent_ids',[])) == unknown,
               'parallel_native_intent_classification_changed')
        c.need(snapshot.get('parallel_dispatch_allowed') is True
               and snapshot.get('parallel_blocking_reasons') == [] and not unowned and not unknown,
               'parallel_authority_paused')
        return allowed


def _notify(connection,value):
    try:connection.send(value);return True
    except (OSError,EOFError):return False


def _worker_entry(worker_spec, job, connection):
    """Spawn entry: no user code runs until the native claim is durable."""
    try:
        if os.name == 'posix': os.setsid()
        if not _notify(connection,dict(kind='hello',pid=os.getpid())):return
        command = connection.recv()
        if command.get('action') != 'go': return
        job = {**job, **command['binding']}
        worker=_load_worker(worker_spec,job['allowed_roots'])
        result = worker(job)
        from .validation_rounds_vm import checked_agent_result
        result=checked_agent_result(job['request'],result,simulation=job['simulation'])
        if result['state'] == 'completed':
            terminal=_terminal(job['request'],job['claim_ref'],result)
            target=c.plain(job['terminal_result_path'])
            c.need(any(target.is_relative_to(c.plain(root)) for root in job['allowed_roots']),
                   'parallel_worker_terminal_outside_roots')
            b.once(target,terminal)
        if not _notify(connection,dict(kind='result',value=result)):return
        # Remain a live claim owner until the scheduler has verified the closed
        # native stage and collected its terminal receipt. Otherwise a peer's
        # next request would observe a dead active owner in this small gap.
        try: connection.recv()
        except EOFError: return
    except SharedAdmissionPause as error:
        _notify(connection,dict(kind='shared_wait',gate=error.record['gate']))
    except BaseException as error:
        original_traceback=traceback.format_exc()
        try:metadata = admission_failure(error)
        except Exception:metadata=None
        if metadata:
            _notify(connection,dict(kind='shared_wait',gate=metadata))
        else:
            message=dict(kind='unknown',reason=type(error).__name__+': '+str(error))
            try:message['error_ref']=_worker_error(job,worker_spec,type(error).__name__,original_traceback)
            except Exception:message['error_persistence_failed']=True
            _notify(connection,message)
    finally:
        connection.close()


def _worker_error(job,spec,error_type,formatted_traceback):
    """Content-addressed failure evidence; never serialize job, locals or env."""
    request=job['request']
    record=dict(schema='buildbench-central-worker-error-v1',error_type=error_type,
        traceback=formatted_traceback,observed_at=datetime.now(timezone.utc).isoformat(),observed_pid=os.getpid(),
        **{key:request[key] for key in ('experiment_id','freeze_sha256','case_id','task_id')},
        request_sha256=c.digest(request),claim_ref=deepcopy(job.get('claim_ref')),
        worker_module=deepcopy(spec['reference']),worker_callable=spec['callable'],
        scheduler_module=b.ref(Path(__file__).resolve()))
    root=c.plain(job['terminal_result_path']).parent.parent
    target=root/'worker-errors'/request['task_id']/(c.digest(record)+'.json')
    c.need(any(target.is_relative_to(c.plain(allowed)) for allowed in job['allowed_roots']),
           'parallel_worker_error_outside_roots')
    b.once(target,record)
    return b.ref(target)


def _verify_worker(worker, reference, name, roots):
    path=c.check_ref(reference,roots)
    module=sys.modules.get(getattr(worker,'__module__',''))
    c.need(callable(worker) and module is not None and getattr(worker,'__qualname__',None) == name
           and '<locals>' not in name and Path(module.__file__).resolve() == path.resolve(),
           'parallel_worker_source_not_bound')


def _load_worker(spec,roots):
    """Load exact source bytes after GO, without importing an unpinned alias."""
    path=c.check_ref(spec['reference'],roots);raw=path.read_bytes()
    c.need(len(raw) == spec['reference']['bytes'] and b.ref(path) == spec['reference']
           and hashlib.sha256(raw).hexdigest() == spec['reference']['sha256'],
           'parallel_child_worker_source_changed')
    name='_buildbench_parallel_worker_'+spec['reference']['sha256']
    module=ModuleType(name);module.__file__=str(path);module.__package__=spec['package']
    sys.modules[name]=module
    exec(compile(raw,str(path),'exec',dont_inherit=True),module.__dict__)
    worker=module
    for part in spec['callable'].split('.'):worker=getattr(worker,part)
    _verify_worker(worker,spec['reference'],spec['callable'],roots)
    return worker


def _terminal(request,claim_ref,result):
    return dict(schema='buildbench-central-worker-result-v1',claim_ref=claim_ref,
        request_sha256=c.digest(request),task_id=request['task_id'],case_id=request['case_id'],result=result)


class CentralCoordinator:
    def __init__(self, directory, collection_ref, parallel_authorization, allowed_roots,
                 native_transaction, worker, *, journal, process_resolver=process_identity,
                 multiprocessing_context=None, monotonic=time.monotonic, clock=None, cleanup=None):
        self.root = c.plain(Path(directory).absolute())
        self.roots = allowed_roots
        c.need(any(self.root.is_relative_to(c.plain(root)) for root in allowed_roots), 'parallel_coordinator_outside_roots')
        self.collection_ref = deepcopy(collection_ref)
        self.collection = _collection(_read(collection_ref, allowed_roots))
        c.need(all(any(c.plain(part['root']).is_relative_to(c.plain(root)) for root in allowed_roots)
                   for part in self.collection['partitions']), 'parallel_partition_outside_roots')
        self.owner_lock = c.plain(self.collection['single_dispatcher_lock'])
        c.need(any(self.owner_lock.is_relative_to(c.plain(root)) for root in allowed_roots),
               'parallel_coordinator_lock_outside_roots')
        self.authorization = deepcopy(parallel_authorization)
        proof = _read(parallel_authorization,allowed_roots)
        self.policy=deepcopy(proof)
        c.need(proof.get('schema') == PARALLEL_SCHEMA and proof.get('scope') == PARALLEL_SCOPE
               and proof.get('explicit_human_authorization') is True and type(proof.get('max_slots')) is int
               and proof['max_slots'] == 2 and proof.get('collection') == collection_ref
               and proof.get('scheduler_module') == b.ref(Path(__file__).resolve()), 'parallel_coordinator_proof_changed')
        self.worker_module=deepcopy(proof['worker_module']);self.worker_callable=proof['worker_callable']
        self.account_identity_sha256=proof.get('account_identity_sha256')
        self.model=deepcopy(proof.get('model'))
        _verify_worker(worker,self.worker_module,self.worker_callable,allowed_roots)
        self.worker_spec=dict(reference=self.worker_module,callable=self.worker_callable,
                              package=worker.__module__.rpartition('.')[0])
        self.cleanup=cleanup;self.cleanup_callable=proof.get('cleanup_callable')
        if cleanup is not None:
            _verify_worker(cleanup,self.worker_module,self.cleanup_callable,allowed_roots)
        # This is a last-resort supervisor bound, not the Agent's 1200 seconds.
        # Source preparation/account admission/terminal collection get separate
        # headroom; the original executor and gateway retain the Agent limit.
        self.worker_timeout_seconds=proof.get('worker_timeout_seconds',2400)
        c.need(type(self.worker_timeout_seconds) is int and 1200 < self.worker_timeout_seconds <= 3600,
               'parallel_worker_outer_timeout_invalid')
        self.native_transaction, self.worker, self.journal = native_transaction, worker, journal
        self.resolve, self.monotonic = process_resolver, monotonic
        self.clock=clock or (lambda:datetime.now(timezone.utc))
        self.context = multiprocessing_context or multiprocessing.get_context('spawn')
        self.children = {}; self.scheduler = None;self.mode=None

    def _observe(self,native):
        report=native.observe_parallel_registration(self.authorization)
        return report.get('snapshot',report)

    @contextmanager
    def owner(self):
        key = str(self.owner_lock.resolve())
        with _OWNER_GUARD:
            c.need(key not in _OWNERS, 'coordinator_owner_active')
            _OWNERS.add(key)
        try:
            with host_lock(self.owner_lock,blocking=False):
                identity = self.resolve()
                self.scheduler = dict(scheduler_id=c.digest(dict(authorization_sha256=self.authorization['sha256'],
                                                                  **identity)), **identity)
                with self.native_transaction() as native:
                    snapshot=self._observe(native)
                    if snapshot.get('parallel_scheduler') in (None,self.scheduler):
                        native.bind_parallel_claims(self.authorization,self.scheduler)
                        self.mode='dispatch'
                    else:
                        self.mode='observe_only'
                yield self
        finally:
            self.scheduler = None;self.mode=None
            with _OWNER_GUARD: _OWNERS.discard(key)

    def _save(self, record):
        path = self.root/'events'/(c.digest(record)+'.json')
        b.once(path,record)
        save(self.root/'jobs'/(record['task_id']+'.json'),record)
        return record

    def _records(self):
        return [c.read(c.plain(path)) for path in (self.root/'jobs').glob('*.json')]

    def refresh_account_projection(self):
        """Mirror only an explicit fresh native resume; never probe or resume it."""
        c.need(self.scheduler is not None,'coordinator_owner_required')
        with self.native_transaction() as native:snapshot=native.snapshot()
        return self._project_account(snapshot)

    def _account_binding(self,current):
        reference=(current or {}).get('context',{}).get('native_account_wait')
        if not isinstance(reference,dict):return None
        binding=_read(reference,self.roots)
        if not (binding.get('schema') == 'buildbench-central-native-account-wait-v1'
                and binding.get('authorization') == self.authorization and binding.get('scheduler') == self.scheduler
                and (current or {}).get('gate',{}).get('code') == binding['code']):return None
        return reference,binding

    def _project_account(self,snapshot,context=None):
        c.need(snapshot.get('parallel_authorization') == self.authorization
               and snapshot.get('parallel_scheduler') == self.scheduler,'parallel_projection_registration_changed')
        wait=snapshot.get('parallel_account_wait')
        if wait is None:return None
        c.need(isinstance(wait,dict) and wait.get('schema') == 'buildbench-parallel-account-wait-v1'
               and type(wait.get('epoch')) is int and wait['epoch'] >= 0
               and wait.get('status') in ('ready','waiting','probing','blocked'), 'parallel_account_projection_invalid')
        current=self.journal.current();binding=self._account_binding(current)
        if wait['status'] != 'ready':
            code=wait.get('code') or 'runner_parallel_account_probe_pending'
            record=dict(schema='buildbench-central-native-account-wait-v1',authorization=self.authorization,
                scheduler=self.scheduler,parallel_account_wait=wait,code=code,native_snapshot_sha256=c.digest(snapshot))
            path=self.root/'account-projections'/(c.digest(record)+'.json');b.once(path,record);reference=b.ref(path)
            # Budget, STOP, unknown and unbound local denials own their original
            # gate. An account observation cannot replace or clear that gate.
            if current and current['status'] != 'ready' and binding is None:return reference
            if binding and wait['epoch'] < binding[1]['parallel_account_wait']['epoch']:return reference
            if binding and binding[1]['parallel_account_wait'] == wait:return binding[0]
            seconds=0
            if wait.get('next_probe_after'):
                seconds=max(0,(datetime.fromisoformat(wait['next_probe_after'])-self.clock()).total_seconds())
            gate=dict(allowed=False,code=code,reason=code,wait_scope='shared_account',
                retryable=wait.get('retryable') is not False and wait['status'] != 'blocked',
                retry_after_seconds=seconds,diagnostic_ref=wait.get('diagnostic_ref'),operation='native_account_wait')
            self.journal.pause(gate,context=dict(context or {},native_account_wait=reference,native_account_epoch=wait['epoch']))
            return reference
        observation=(wait or {}).get('resume_observation')
        if not (binding is not None and wait['epoch'] >= binding[1]['parallel_account_wait']['epoch']
                and wait['epoch'] >= 1
                and isinstance(observation,dict) and observation.get('epoch') == wait['epoch']
                and self.account_identity_sha256 is not None
                and observation.get('account_identity_sha256') == self.account_identity_sha256
                and observation.get('model') == self.model
                and snapshot.get('parallel_dispatch_allowed') is True
                and snapshot.get('parallel_blocking_reasons') == []):
            return None
        record=dict(schema='buildbench-central-account-projection-v1',authorization=self.authorization,
            scheduler=self.scheduler,parallel_account_wait=wait,native_snapshot_sha256=c.digest(snapshot),resumes=binding[0])
        path=self.root/'account-projections'/(c.digest(record)+'.json');b.once(path,record)
        self.journal.admitted()
        return b.ref(path)

    def start(self, batch, case_id, *, options=None):
        c.need(self.scheduler is not None, 'coordinator_owner_required')
        if self.mode != 'dispatch':return dict(state='observe_only',case_id=case_id)
        if not batch.freeze['simulation']:
            c.need(self.cleanup is not None,'parallel_production_cleanup_required')
            _verify_worker(self.cleanup,self.worker_module,self.cleanup_callable,self.roots)
        if any(item.get('message') is not None or item['connection'].poll()
               or not item['process'].is_alive() for item in self.children.values()):
            return dict(state='results_pending',case_id=case_id)
        # Native account state is checked even before the parent has received a
        # worker's IPC denial. No plan, round or intent exists at this point.
        with self.native_transaction() as native:account_snapshot=native.snapshot()
        self._project_account(account_snapshot,dict(case_id=case_id))
        native_wait=account_snapshot.get('parallel_account_wait')
        c.need(batch.freeze['simulation'] or isinstance(native_wait,dict),'parallel_native_account_state_required')
        if isinstance(native_wait,dict) and native_wait['status'] != 'ready':
            raise SharedAdmissionPause(self.journal.current())
        self.journal.require_due()
        c.check_ref(self.authorization,self.roots);c.check_ref(self.collection_ref,self.roots)
        part = next((p for p in self.collection['partitions'] if p['root'] == str(batch.root)),None)
        c.need(part is not None and case_id in part['case_ids'] and part['freeze'] == b.ref(batch.root/'freeze.json')
               and c.sha(batch.root/'freeze.json') == batch.sha, 'parallel_batch_freeze_changed')
        with host_lock(batch.root/'writer.lock',blocking=False):
            row = batch.case(case_id)
            records = self._records()
            if row['rounds'] or any((batch.folder(case_id)/'tasks').glob('*/intent.json')) or any(
                    r['case_id'] == case_id for r in records):
                return dict(state='observe_only',case_id=case_id)
            c.need(not any(os.path.lexists(Path(part['root'])/'STOP') for part in self.collection['partitions'])
                   and row['state'] in ('ready','waiting'), 'parallel_case_not_ready')
            occupied = {r['slot'] for r in records if r['status'] != 'completed'}
            if len(occupied) >= 2: return dict(state='slots_full',case_id=case_id)
            slot = next(i for i in (0,1) if i not in occupied)
            original_sha256 = c.digest(row)
            row = deepcopy(row)
            row['rounds'].append(dict(round=1,candidate=None,feedback=None,validations=[],agent_request=None,agent_receipt=None))
            request = batch.request(row,'agent');row['rounds'][0]['agent_request'] = request
            row.update(state='agent')
            record = dict(schema='buildbench-central-job-v1',status='claimed_pending_worker',slot=slot,
                task_id=request['task_id'],case_id=case_id,batch_root=str(batch.root),request=request,
                original_case_sha256=original_sha256,scheduler=self.scheduler,
                collection=self.collection_ref,authorization=self.authorization,
                terminal_result_path=str(self.root/'results'/(request['task_id']+'.json')))
            if not batch.freeze['simulation']:
                c.encoded(options or {})
                record['worker_options']=deepcopy(options or {})
        parent, child = self.context.Pipe()
        job = dict(request=request,task_directory=str(batch.task_directory(request)),batch_root=str(batch.root),
            worker_module=self.worker_module,worker_callable=self.worker_callable,allowed_roots=self.roots,
            simulation=batch.freeze['simulation'],terminal_result_path=record['terminal_result_path'],options=options or {})
        process = self.context.Process(target=_worker_entry,args=(self.worker_spec,job,child))
        process.start();child.close()
        item = dict(process=process,connection=parent,record=record,started=self.monotonic(),job=job)
        self.children[request['task_id']] = item
        try:
            c.need(parent.poll(10), 'parallel_worker_handshake_timeout')
            hello = parent.recv()
            c.need(hello == dict(kind='hello',pid=process.pid), 'parallel_worker_handshake_changed')
            worker = self.resolve(process.pid)
            record['worker']=worker
            with self.native_transaction() as native:
                claim_ref = native.claim_runner_stage(slot,request,worker,scheduler_id=self.scheduler['scheduler_id'])
            claim = _read(claim_ref,self.roots)
            c.need(claim.get('schema') == CLAIM_SCHEMA and claim.get('slot') == slot
                   and claim.get('scheduler_id') == self.scheduler['scheduler_id']
                   and claim.get('authorization_sha256') == self.authorization['sha256'] and claim.get('worker') == worker
                   and claim.get('request_sha256') == c.digest(request)
                   and all(claim.get(key) == request[key] for key in ('experiment_id','freeze_sha256','case_id','task_id'))
                   and claim.get('claim_id') == c.digest({k:v for k,v in claim.items() if k != 'claim_id'}),
                   'parallel_native_claim_changed')
            with host_lock(batch.root/'writer.lock',blocking=False):
                c.need(c.digest(batch.case(case_id)) == original_sha256 and c.sha(batch.root/'freeze.json') == batch.sha
                       and not any(os.path.lexists(Path(p['root'])/'STOP') for p in self.collection['partitions']),
                       'parallel_case_changed_before_claim_commit')
                batch.persist(row)
                b.once(batch.task_directory(request)/'intent.json',request)
            record.update(status='running',claim_ref=claim_ref,claim_id=claim['claim_id'],worker=worker)
            item['job'].update(claim_ref=claim_ref,scheduler=self.scheduler)
            self._save(record)
            item['started']=self.monotonic()
            parent.send(dict(action='go',binding=dict(claim_ref=claim_ref,scheduler=self.scheduler)))
        except BaseException:
            parent.close()
            if process.is_alive(): process.terminate()
            process.join(5)
            snapshot=None;zero=False
            if 'claim_ref' not in record and not process.is_alive():
                try:
                    with self.native_transaction() as native:
                        snapshot=self._observe(native)
                        model_rows=native.runner_records()
                    zero=(not any(entry['stage_request'] == request for entry in snapshot.get('parallel_claims',{}).values())
                        and not any(value.get('intent',{}).get('stage_sha256') == c.digest(request) for value in model_rows.values())
                        and not batch.case(case_id)['rounds']
                        and not (batch.task_directory(request)/'intent.json').exists())
                except (ValueError,OSError,KeyError,TypeError,RuntimeError):pass
            if zero:
                record.update(status='verified_not_started',native_snapshot_sha256=c.digest(snapshot),
                              worker_terminated=True,go_sent=False)
                b.once(self.root/'unstarted-attempts'/(c.digest(record)+'.json'),record)
            else:
                record['status']='unknown';self._save(record)
            del self.children[request['task_id']]
            if zero and snapshot.get('parallel_account_wait',{}).get('status') in ('waiting','probing','blocked'):
                self._project_account(snapshot,dict(case_id=case_id))
                raise SharedAdmissionPause(self.journal.current()) from None
            raise
        return dict(state='started',case_id=case_id,task_id=request['task_id'],claim_id=record['claim_id'])

    def _collect_closed(self,snapshot,batches,runtimes=None):
        outcomes=[]
        for record in self._records():
            if record['status'] == 'completed' or record['task_id'] in self.children:continue
            entry=snapshot.get('parallel_claims',{}).get(record.get('claim_id'),{})
            if entry.get('status') != 'closed':continue
            reference=entry['terminal_evidence'];terminal=_read(reference,self.roots)
            request=record['request']
            c.need(terminal == _terminal(request,record['claim_ref'],terminal['result']),
                   'parallel_recovered_terminal_binding_changed')
            from .validation_rounds_vm import checked_agent_result
            batch=batches[record['batch_root']]
            result=checked_agent_result(request,terminal['result'],simulation=batch.freeze['simulation'])
            c.need(result['state'] == 'completed','parallel_recovered_terminal_not_completed')
            with host_lock(batch.root/'writer.lock',blocking=False):
                c.need(c.sha(batch.root/'freeze.json') == batch.sha,'parallel_recovered_freeze_changed')
                row=batch.case(record['case_id'])
                c.need(len(row['rounds']) == 1 and row['rounds'][0]['agent_request'] == request,
                       'parallel_recovered_request_changed')
                b.once(batch.task_directory(request)/'receipt.json',dict(binding=c.digest(request),result=result))
                if runtimes is not None and row['rounds'][0].get('agent_receipt') is None:
                    batch._step(row,runtimes[record['batch_root']],allow_new_agent=False);batch.persist(row)
            outcome=dict(state='completed',task_id=request['task_id'],case_id=request['case_id'],
                         source='native_closed_terminal_recovery',terminal_evidence=reference)
            record.update(status='completed',outcome=outcome);self._save(record);outcomes.append(outcome)
        return outcomes

    def recover_owner(self,batches,*,runtimes=None,response_receipts=None):
        """Explicit proof-driven terminal reconciliation, with no execution retry."""
        c.need(self.scheduler is not None and self.policy.get('owner_recovery_allowed') is True,
               'parallel_owner_recovery_not_authorized')
        c.check_ref(self.authorization,self.roots)
        with self.native_transaction() as native:snapshot=self._observe(native)
        c.need(snapshot.get('parallel_authorization') == self.authorization,'parallel_recovery_authorization_changed')
        if snapshot.get('parallel_scheduler') == self.scheduler:
            self.mode='dispatch'
            return dict(state='owned',collected=self._collect_closed(snapshot,batches,runtimes))
        evidence={}
        for record in self._records():
            entry=snapshot.get('parallel_claims',{}).get(record.get('claim_id'),{})
            if entry.get('status') != 'active':continue
            path=c.plain(record['terminal_result_path'])
            if not path.exists():continue
            reference=b.ref(path);terminal=_read(reference,self.roots)
            c.need(entry['claim_ref'] == record['claim_ref']
                   and terminal == _terminal(record['request'],record['claim_ref'],terminal['result']),
                   'parallel_recovery_terminal_changed')
            evidence[record['claim_id']]=reference
        proof=dict(schema='buildbench-runner-parallel-owner-recovery-v1',authorization=self.authorization,
            prior_registration_sha256=snapshot['parallel_registration_sha256'],
            old_scheduler=snapshot['parallel_scheduler'],new_scheduler=self.scheduler,
            global_lock=str(self.owner_lock),terminal_evidence=evidence,issued_at=self.clock().isoformat(),
            **{key:self.policy[key] for key in ('native_writer','scheduler_module','code_review')})
        if response_receipts is not None:
            for reference in response_receipts.values():c.check_ref(reference,self.roots)
            proof['response_receipts']=deepcopy(response_receipts)
        path=self.root/'owner-recoveries'/(c.digest(proof)+'.json');b.once(path,proof)
        with self.native_transaction() as native:
            report=native.reconcile_parallel_owner(b.ref(path),self.scheduler)
            snapshot=self._observe(native)
        self.mode='dispatch' if snapshot.get('parallel_scheduler') == self.scheduler else 'observe_only'
        return dict(state='recovered' if self.mode == 'dispatch' else 'observe_only',
            native_report=report,recovery=b.ref(path),collected=self._collect_closed(snapshot,batches,runtimes))

    def _timeout(self,item):
        self._cleanup_case(item)
        process = item['process']
        if process.is_alive():
            c.need(self.resolve(process.pid) == item['record']['worker'], 'parallel_timeout_process_changed')
            if os.name == 'posix': os.killpg(process.pid,signal.SIGKILL)
            else: process.terminate()
            process.join(5)

    def _cleanup_case(self,item):
        if self.cleanup is None:return
        try:
            _verify_worker(self.cleanup,self.worker_module,self.cleanup_callable,self.roots)
            job=deepcopy({key:value for key,value in item['job'].items() if key != 'options'})
            job['options']=dict(item['job']['options'])
            result=self.cleanup(job,deepcopy(item['record']['worker']))
            c.encoded(result)
            item['record']['cleanup']=result
        except Exception as error:
            item['record']['cleanup']=dict(state='unknown',reason='cleanup_unconfirmed:'+type(error).__name__)

    def collect(self, batches, *, runtimes=None):
        c.need(self.scheduler is not None,'coordinator_owner_required')
        outcomes = []
        for task_id,item in list(self.children.items()):
            process,connection,record = item['process'],item['connection'],item['record']
            message = item.pop('message',None)
            if message is not None: pass
            elif connection.poll():
                try: message = connection.recv()
                except EOFError: message = dict(kind='unknown',reason='worker_closed_without_result')
            elif self.monotonic()-item['started'] >= self.worker_timeout_seconds:
                self._timeout(item);message=dict(kind='unknown',reason='runner_worker_outer_timeout')
            elif not process.is_alive(): message=dict(kind='unknown',reason='worker_exited_without_result')
            if message is None: continue
            if message['kind'] != 'result' and 'cleanup' not in record:self._cleanup_case(item)
            # Retain a consumed pipe message if a short writer lock is busy or
            # collection is interrupted. A retry only collects, never dispatches.
            item['message']=message
            batch = batches[record['batch_root']];request=record['request']
            outcome = dict(state='unknown',case_id=record['case_id'],task_id=task_id,reason=message.get('reason'))
            if message.get('error_ref') is not None:
                reference=message['error_ref']
                try:
                    error=_read(reference,self.roots)
                    path=Path(reference['path'])
                    c.need(path.parent == self.root/'worker-errors'/task_id and path.stem == c.digest(error)
                           and error.get('schema') == 'buildbench-central-worker-error-v1'
                           and error.get('request_sha256') == c.digest(request) and error.get('task_id') == task_id
                           and error.get('claim_ref') == record.get('claim_ref')
                           and error.get('worker_module') == self.worker_module,
                           'parallel_worker_error_binding_changed')
                    outcome['error_ref']=deepcopy(reference)
                except (ValueError,OSError,KeyError,TypeError):
                    outcome['unverified_error_ref']=deepcopy(reference)
            if message.get('error_persistence_failed') is True:outcome['error_persistence_failed']=True
            if message['kind'] == 'shared_wait':
                context=dict(case_id=record['case_id'],task_id=task_id,request_sha256=c.digest(request))
                with self.native_transaction() as native:account_snapshot=native.snapshot()
                self._project_account(account_snapshot,context)
                current=self.journal.current()
                wait=(current if current and current['status'] != 'ready'
                      else self.journal.pause(message['gate'],context=context))
                outcome.update(state='shared_wait',wait=wait)
                pointer=c.read(self.journal.root/'active.json')
                with host_lock(batch.root/'writer.lock',blocking=False):
                    row=batch.case(record['case_id'])
                    c.need(len(row['rounds']) == 1 and row['rounds'][0]['agent_request'] == request,
                           'parallel_wait_request_changed')
                    row.update(state='waiting',reason='shared_admission_wait',shared_admission_wait=pointer['record'])
                    batch.persist(row)
            elif message['kind'] == 'result':
                from .validation_rounds_vm import checked_agent_result
                try:
                    result=checked_agent_result(request,message['value'],simulation=batch.freeze['simulation'])
                except (ValueError,KeyError,TypeError) as error:
                    result=None;outcome['reason']='worker_result_unverified:'+str(error)
                if result is not None and result['state'] == 'completed':
                    terminal=_terminal(request,record['claim_ref'],result)
                    path=self.root/'results'/(task_id+'.json');b.once(path,terminal)
                    with host_lock(batch.root/'writer.lock',blocking=False):
                        c.need(c.sha(batch.root/'freeze.json') == batch.sha,'parallel_collect_freeze_changed')
                        row=batch.case(record['case_id'])
                        c.need(len(row['rounds']) == 1 and row['rounds'][0]['agent_request'] == request,'parallel_collect_request_changed')
                        b.once(batch.task_directory(request)/'receipt.json',dict(binding=c.digest(request),result=result))
                        if runtimes is not None and row['rounds'][0].get('agent_receipt') is None:
                            batch._step(row,runtimes[record['batch_root']],allow_new_agent=False);batch.persist(row)
                    try:
                        with self.native_transaction() as native:
                            native.close_runner_stage(record['claim_id'],b.ref(path))
                    except (ValueError,OSError,RuntimeError) as error:
                        # The receipt survives, but an unconfirmed native close
                        # never frees capacity or prevents the other worker's
                        # independent terminal receipt from being collected.
                        outcome['reason']='native_close_unconfirmed:'+str(error)
                    else:
                        record['status']='completed';outcome['state']='completed'
            if record['status'] != 'completed': record['status']='unknown'
            record['outcome']=outcome;self._save(record)
            if message['kind'] == 'result' and process.is_alive():
                connection.send(dict(action='finish'))
            connection.close();process.join(.1)
            del self.children[task_id];outcomes.append(outcome)
        with self.native_transaction() as native:snapshot=self._observe(native)
        outcomes.extend(self._collect_closed(snapshot,batches,runtimes))
        return outcomes
