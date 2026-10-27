"""Explicit reboot-interrupted build reconciliation, separate from old workers.

No build/Agent launcher exists here. A missing receipt alone never authorizes
release. The host must attest the old boot through a completed native prepare.
"""
import argparse
import base64
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path,PurePosixPath
import stat
import tempfile
import time

SCHEMA='buildbench-build-interruption-guest-v1'
KEYS=('attempt_id','case_id','round','candidate_hash')


def need(ok,reason):
    if not ok:raise ValueError(reason)


def plain(path):
    path=Path(path);need(path.is_absolute() and '..' not in path.parts,'interruption_absolute_path_required')
    for item in (path,*path.parents):
        if item.exists() or item.is_symlink():need(not item.is_symlink(),'interruption_symlink_refused')
    return path


def sha(path):
    with plain(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def encoded(value):return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()


def atomic(path,raw):
    path=plain(path);fd,name=tempfile.mkstemp(dir=path.parent,prefix='.interruption-')
    try:
        with os.fdopen(fd,'wb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
        os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)


def once(path,raw):
    path=plain(path)
    if path.exists():need(path.read_bytes()==raw,'interruption_immutable_evidence_changed')
    else:atomic(path,raw)


def verify_records(job,records):
    need(isinstance(records,list) and any(row.get('path')=='output/build.log' and row.get('bytes',0)>0 for row in records),
        'original_partial_build_log_required')
    seen=set()
    for row in records:
        relative=row['path'];parts=PurePosixPath(relative).parts
        need(relative and not PurePosixPath(relative).is_absolute() and '\\' not in relative and ':' not in relative
            and all(part not in ('.','..') for part in parts) and relative not in seen,'interruption_evidence_path_invalid')
        seen.add(relative);path=plain(job/relative)
        need(path.is_file() and path.stat().st_size==row['bytes'] and sha(path)==row['sha256'],
            'original_interrupted_evidence_changed')


def recover(spec,executor,*,commit=False):
    job=plain(spec['job_dir']);raw=(job/'request.json').read_bytes();request=json.loads(raw)
    need(hashlib.sha256(raw).hexdigest()==spec['request_sha256'] and sha(job/'worker.py')==spec['worker_sha256']
        and sha(job/'case_catalog.py')==spec['helper_sha256'],'interruption_request_or_execution_helper_changed')
    need(request.get('schema')=='evident-vm-request-v1' and request.get('experiment_kind')=='environment_runner_acceptance'
        and request.get('Agent_executed') is False and request.get('input_role')=='original'
        and request.get('route',{}).get('kind')=='catalog-case'
        and request.get('candidate_hash')==request.get('catalog_binding',{}).get('case',{}).get('original_tree_sha256'),
        'reboot_recovery_requires_unmodified_build_only_acceptance')
    identity={key:request[key] for key in KEYS};serial=plain(request['serial_root'])
    need(job.name==identity['attempt_id'],'interruption_job_attempt_mismatch')
    with executor.locks(request):
        need(not (job/'receipt.json').exists(),'terminal_exists_use_original_terminal_recovery')
        claim_path=plain(serial/'active.json');history=plain(serial/'completed'/(identity['attempt_id']+'.json'))
        source_claim=claim_path if claim_path.exists() else history
        need(source_claim.is_file(),'original_guest_claim_or_interrupted_history_missing')
        claim_raw=source_claim.read_bytes();claim=json.loads(claim_raw)
        if claim.get('state')=='running':
            need(hashlib.sha256(claim_raw).hexdigest()==spec['original_claim_sha256'],'original_running_claim_changed')
        need(all(claim.get(key)==request[key] for key in ('attempt_id','case_id','candidate_hash'))
            and claim.get('job_dir')==str(job) and claim.get('request_sha256')==spec['request_sha256']
            and claim.get('vm_uuid')==request['expected_vm_uuid'] and claim.get('engine_id')==request['expected_engine_id'],
            'interruption_guest_claim_identity_mismatch')
        probe=executor.probe(request)
        need(probe.get('complete') is True and probe.get('vm_uuid')==request['expected_vm_uuid']
            and probe.get('engine_id')==request['expected_engine_id'] and probe.get('processes')==[] and probe.get('containers')==[],
            'interruption_requires_fresh_idle_original_VM')
        need(isinstance(spec.get('old_boot_id'),str) and bool(spec['old_boot_id']) and bool(probe.get('boot_id'))
            and probe['boot_id']!=spec['old_boot_id'] and probe['boot_id']==spec.get('expected_current_boot_id'),
            'guest_reboot_not_proven_or_unexpected_boot')
        need(type(claim.get('started_at')) in (int,float) and type(probe.get('boot_started_at')) in (int,float)
            and 0<claim['started_at']<probe['boot_started_at'],'original_claim_does_not_predate_current_boot')
        need(type(claim.get('pid')) is int and claim['pid']>0 and claim.get('process_start_token')
            and executor.process_state(claim['pid'])!=claim['process_start_token'],'original_worker_still_alive')
        verify_records(job,spec['evidence_records'])
        need(executor.verify_environment(request,job) is True,'interruption_frozen_environment_not_verified')
        original_path=job/'interruption-original-claim.json';audit_path=job/'interruption-recovery.json'
        if audit_path.exists():
            original=original_path.read_bytes();audit=json.loads(audit_path.read_bytes())
            need(hashlib.sha256(original).hexdigest()==spec['original_claim_sha256']
                and audit.get('schema')==SCHEMA and audit.get('identity')==identity
                and audit.get('request_sha256')==spec['request_sha256'] and audit.get('old_boot_id')==spec['old_boot_id']
                and audit.get('current_boot_id')==probe['boot_id'] and audit.get('original_claim_sha256')==spec['original_claim_sha256']
                and audit.get('original_pid')==claim['pid'] and audit.get('original_start_token')==claim['process_start_token']
                and audit.get('vm_uuid')==probe['vm_uuid'] and audit.get('engine_id')==probe['engine_id']
                and audit.get('evidence_records')==spec['evidence_records'] and audit.get('worker_sha256')==spec['worker_sha256']
                and audit.get('returncode') is None and audit.get('status')=='infrastructure_interrupted',
                'saved_interruption_audit_changed')
            need(claim['state']=='running' or (claim['state']=='completed' and claim.get('status')=='infrastructure_interrupted'
                and claim.get('interruption_sha256')==sha(audit_path)),'completed_interruption_claim_changed')
        else:
            need(claim.get('state')=='running' and hashlib.sha256(claim_raw).hexdigest()==spec['original_claim_sha256'],
                'original_running_claim_changed')
            audit=dict(schema=SCHEMA,identity=identity,status='infrastructure_interrupted',returncode=None,
                request_sha256=spec['request_sha256'],old_boot_id=spec['old_boot_id'],current_boot_id=probe['boot_id'],
                vm_uuid=probe['vm_uuid'],engine_id=probe['engine_id'],original_claim_sha256=spec['original_claim_sha256'],
                worker_sha256=spec['worker_sha256'],original_pid=claim['pid'],original_start_token=claim['process_start_token'],
                original_started_at=claim['started_at'],current_boot_started_at=probe['boot_started_at'],
                evidence_records=spec['evidence_records'],terminal_receipt_exists=False,source_verified=True,
                observed_at=time.time(),new_Agent_runs=0,new_builds=0,model_calls=0,
                interpretation='Verified guest reboot interrupted the execution chain; no real build exit code is available.')
            if commit:
                once(original_path,claim_raw);once(audit_path,encoded(audit))
        if commit and claim_path.exists():
            need(not history.exists(),'duplicate_interrupted_guest_history')
            claim.update(state='completed',status='infrastructure_interrupted',returncode=None,
                interruption_sha256=sha(audit_path),reconciled_at=audit['observed_at'])
            atomic(claim_path,encoded(claim))
            history.parent.mkdir(exist_ok=True);claim_path.rename(history)
        archived=history.exists() and not claim_path.exists() and claim['state']=='completed'
        return dict(audit=audit,probe=probe,guest_claim_completed=archived,source_verified=True,
            guest_claim_archived=archived,guest_claim_archive=str(history) if archived else None,
            audit_bytes_base64=base64.b64encode(audit_path.read_bytes()).decode() if audit_path.exists() else None,
            original_claim_bytes_base64=base64.b64encode(original_path.read_bytes()).decode() if audit_path.exists() else None,
            terminal_receipt_exists=False,interruption_sha256=sha(audit_path) if audit_path.exists() else None)


class RealExecutor:
    def __init__(self,worker):self.worker=worker;self.executor=worker.Executor()
    def probe(self,request):
        value=self.worker.probe_request(request,executor=self.executor)
        value['boot_started_at']=int(next(line.split()[1] for line in Path('/proc/stat').read_text().splitlines() if line.startswith('btime ')))
        return value
    def process_state(self,pid):return self.executor.process_state(pid)
    @contextlib.contextmanager
    def locks(self,request):
        with self.worker.held_lock(Path(request['serial_root'])/'.worker.lock'),self.worker.held_lock(request['route']['global_lock']):yield
    def verify_environment(self,request,job):
        w=self.worker;route=request['route'];contract=w.catalog_contract(request)
        w.frozen_files(Path(route['root']),route['frozen_files'])
        w.frozen_files(Path(route['root'])/route['case_relative'],route['case_inventory'])
        for item in request['source_files']:
            path=plain(job/'input'/item['name'])
            need(path.is_file() and path.stat().st_size==item['bytes'] and sha(path)==item['sha256'],'interrupted_source_input_changed')
        need(sha(Path(route['script']))==route['script_sha256'],'interrupted_script_changed')
        self.executor.image(route['image_id'],route.get('image_tag'),expected_platform=route['image_platform'])
        w.verify_catalog_emulator(contract['cpu'],route)
        return True


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('plan');parser.add_argument('--commit',action='store_true')
    args=parser.parse_args();spec=json.loads(plain(args.plan).read_bytes());job=plain(spec['job_dir'])
    need(sha(Path(__file__))==spec['recovery_helper_sha256'],'recovery_helper_changed')
    need(sha(job/'worker.py')==spec['worker_sha256'] and sha(job/'case_catalog.py')==spec['helper_sha256'],'original_worker_changed')
    loader=importlib.util.spec_from_file_location('original_build_worker',job/'worker.py');module=importlib.util.module_from_spec(loader);loader.loader.exec_module(module)
    print(json.dumps(recover(spec,RealExecutor(module),commit=args.commit),sort_keys=True))


if __name__=='__main__':main()
