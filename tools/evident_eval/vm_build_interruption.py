"""Version-bound, explicit reboot interruption recovery; never launches a stage.

`prepare` freezes local original evidence. `recover` defaults to read-only.
Only --commit can reconcile a proven interruption of an unmodified build-only
acceptance input. A changed DHCP endpoint is a recorded transport overlay.
"""
import argparse
import base64
import copy
import dataclasses
import hashlib
import ipaddress
import json
from pathlib import Path
import shlex
import stat
import subprocess
import time

from . import case_catalog as c,case_batch as b,case_acceptance as acceptance,case_acceptance_vm as native,vm_bridge as bridge
from .vm_authority import HostSerialGuard,BuildInterruptionProbe,host_lock

SCHEMA='buildbench-build-interruption-plan-v1'
REPO=Path(__file__).resolve().parents[2]
GUEST=Path(__file__).with_name('vm_build_interruption_guest.py')


def git(repo,*args):return subprocess.check_output(['git','-C',str(repo),*args],encoding='utf-8').strip()


def original(plan):
    manager=acceptance.AcceptanceBatch(plan['source_batch']);config=c.read(plan['source_config']['path'])
    c.need(manager.freeze_sha256==plan['source_freeze_sha256']
        and manager.acceptance['Runner_commit']==plan['execution_Runner_commit'],'source_execution_version_or_freeze_mismatch')
    bridge.validate_config(config)
    expected=dict(schema='buildbench-build-only-authorization-v1',run_id=manager.identity['run_id'],
        freeze_sha256=manager.freeze_sha256,acceptance_sha256=c.digest(manager.acceptance),
        experiment_kind=acceptance.KIND,Agent_executed=False,model_permission=False,
        selected_case_ids=manager.acceptance['selected_case_ids'])
    c.need(config.get('build_only_authorization')==expected and not any(key in config for key in ('provider','ledger_path','vm_authority')),
        'original_build_only_authorization_changed')
    request=c.read(plan['vm_intent']['path']);cid=request['case_id'];candidate=manager.acceptance['inputs'][cid]
    manager.verify_candidate(candidate,cid,1);native.verified_preparation(Path(candidate['native_source_proof']['path']).parent,cid)
    state=manager.case(cid);rows=state['rounds']
    c.need(len(rows)==1 and len(rows[0]['builds'])==1 and not state.get('retry_authorization'),'original_single_build_required')
    task=rows[0]['builds'][0]['request'];directory=manager.folder(cid)/'tasks'/task['task_id']
    c.need(request==c.read(directory/'vm/request.json') and request['attempt_id']==task['task_id']==plan['identity']['attempt_id']
        and all(request[key]==plan['identity'][key] for key in ('case_id','round','candidate_hash'))
        and request['candidate_hash']==candidate['tree_sha256']==candidate['original_tree_sha256']
        and candidate['input_role']=='original' and candidate['net_modified'] is False
        and request['route']==config['vm_runner']['routes'][cid]
        and request['vm_runner_sha256']==c.digest(config['vm_runner'])
        and request['catalog_binding']==config['vm_runner']['catalog_bindings'][cid]
        and request['catalog_binding_sha256']==c.digest(request['catalog_binding'])
        and task['acceptance_sha256']==c.digest(manager.acceptance),'original_task_candidate_or_execution_binding_changed')
    roots=set()
    for item in config['runner_files']:
        c.check_ref(item,plan['allowed_roots']);roots.add(str(Path(item['path']).parents[2]))
    c.need(len(roots)==1,'source_Runner_directory_ambiguous')
    source_repo=Path(next(iter(roots)))
    c.need(git(source_repo,'rev-parse','HEAD')==plan['execution_Runner_commit']
        and not git(source_repo,'status','--porcelain=v1'),'source_execution_version_or_worktree_changed')
    return manager,config,request,candidate,directory


def validate_plan(plan):
    c.need(plan.get('schema')==SCHEMA,'unknown_build_interruption_plan')
    for item in plan['references']:c.check_ref(item,plan['allowed_roots'])
    c.need(git(REPO,'rev-parse','HEAD')==plan['recovery_Runner_commit'],'recovery_execution_version_mismatch')
    c.need(not git(REPO,'status','--porcelain=v1'),'recovery_Runner_worktree_not_clean')
    return original(plan)


def prepare(batch,config_path,attempt,destination,host,guest_audit):
    manager=acceptance.AcceptanceBatch(batch);config_path=c.plain(Path(config_path).absolute());config=c.read(config_path)
    address=ipaddress.IPv4Address(host);c.need(address.is_private and not address.is_loopback,'private_recovery_endpoint_required')
    audit_path=c.plain(Path(guest_audit).absolute());audit=c.read(audit_path)
    directory=next((manager.run_dir/'cases').glob('*/tasks/'+attempt));request=c.read(directory/'vm-intent.json')
    identity={key:request[key] for key in ('attempt_id','case_id','round','candidate_hash')}
    candidate=manager.acceptance['inputs'][request['case_id']]
    preparation=Path(candidate['native_source_proof']['path']).parent/'receipt.json';previous=c.read(preparation)
    proof_ref=candidate['native_source_proof'];native.verified_preparation(Path(proof_ref['path']).parent,request['case_id'])
    c.need(audit['probe']['vm_uuid']==request['expected_vm_uuid'] and audit['probe']['engine_id']==request['expected_engine_id']
        and audit['request_sha256']==c.sha(directory/'vm-intent.json')
        and audit['serial_claim']['attempt_id']==attempt and audit['serial_claim']['candidate_hash']==identity['candidate_hash']
        and audit['terminal_receipt_exists'] is False and audit['original_materials_scripts_and_inputs_verified'] is True,
        'saved_reboot_observation_not_bound_to_original_task')
    guard=HostSerialGuard()
    with host_lock(guard.lock_path):
        state=guard._state();c.need(state['active'] is not None and state['active']['identity']==identity,'original_host_claim_required_for_plan')
        c.need(any(row['identity']['case_id']==identity['case_id'] and row['terminal_evidence']['sha256']==c.sha(preparation)
            and Path(row['terminal_evidence']['path']).resolve()==preparation.resolve() for row in state['completed']),
            'original_preparation_not_in_canonical_history')
    recovery_files=[b.ref(Path(__file__).with_name(name)) for name in
        ('vm_build_interruption.py','vm_build_interruption_guest.py','vm_authority.py','vm_bridge.py','case_acceptance.py','case_catalog.py')]
    references=[b.ref(manager.run_dir/name) for name in ('freeze.json','identity.json','acceptance.json','acceptance-identity.json')]
    references += [b.ref(config_path),b.ref(directory/'vm-intent.json'),b.ref(directory/'request.json'),
        b.ref(directory/'vm/request.json'),b.ref(preparation),proof_ref,b.ref(audit_path),*config['runner_files'],*recovery_files]
    worker=next(item for item in config['runner_files'] if Path(item['path']).name=='vm_worker.py')
    spec=dict(job_dir=config['vm_runner']['remote_root']+'/'+attempt,request_sha256=c.sha(directory/'vm-intent.json'),
        worker_sha256=worker['sha256'],helper_sha256=request['catalog_helper_sha256'],
        old_boot_id=previous['final_probe']['boot_id'],expected_current_boot_id=audit['probe']['boot_id'],
        original_claim_sha256=audit['serial_claim_sha256'],evidence_records=audit['job_file_records'],
        recovery_helper_sha256=c.sha(GUEST))
    plan=dict(schema=SCHEMA,source_batch=str(manager.run_dir),source_config=b.ref(config_path),
        source_acceptance=b.ref(manager.run_dir/'acceptance.json'),source_freeze_sha256=manager.freeze_sha256,
        vm_intent=b.ref(directory/'vm-intent.json'),original_download_directory=str(directory/'vm'),
        preparation_receipt=b.ref(preparation),identity=identity,execution_Runner_commit=manager.acceptance['Runner_commit'],
        recovery_Runner_commit=git(REPO,'rev-parse','HEAD'),allowed_roots=manager.freeze['policy']['allowed_roots'],
        references=references,spec=spec,guest_module=b.ref(GUEST),
        endpoint_overlay=dict(old_host=config['vm_runner']['ssh']['host'],new_host=str(address),port=config['vm_runner']['ssh']['port'],
            source_config_modified=False,expected_SSH_fingerprint=config['vm_runner']['ssh']['host_key_sha256']),
        Agent_executed=False,model_permission=False,new_builds=0)
    validate_plan(plan);destination=c.plain(Path(destination).absolute());destination.mkdir(parents=True,exist_ok=False)
    b.once(destination/'plan.json',plan);return b.ref(destination/'plan.json')


class RecoveryTransport:
    def __init__(self,plan,config,directory):
        self.plan,self.directory=plan,Path(directory);self.vm=copy.deepcopy(config['vm_runner'])
        self.vm['ssh']['host']=plan['endpoint_overlay']['new_host'];self.transport=bridge.SshTransport(self.vm)
        self.remote=self.vm['remote_root']+'/reboot-recovery-'+c.digest(plan)[:24]
    def helper(self,commit=False):
        client=self.transport._connect()
        try:
            with client.open_sftp() as sftp:
                try:
                    info=sftp.lstat(self.remote);c.need(stat.S_ISDIR(info.st_mode),'recovery_directory_changed')
                except FileNotFoundError:sftp.mkdir(self.remote)
                for name,data in (('guest.py',Path(self.plan['guest_module']['path']).read_bytes()),('plan.json',c.encoded(self.plan['spec']))):
                    path=self.remote+'/'+name
                    try:
                        info=sftp.lstat(path);c.need(stat.S_ISREG(info.st_mode),'recovery_helper_not_regular')
                        with sftp.open(path,'rb') as stream:c.need(stream.read()==data,'recovery_helper_or_plan_changed')
                    except FileNotFoundError:
                        with sftp.open(path,'wx') as stream:stream.write(data)
                        with sftp.open(path,'rb') as stream:c.need(stream.read()==data,'recovery_upload_changed')
            command='/usr/bin/sudo -n /usr/bin/python3 -I -B '+shlex.quote(self.remote+'/guest.py')+' '+shlex.quote(self.remote+'/plan.json')
            if commit:command+=' --commit'
            _,stdout,stderr=client.exec_command(command,timeout=120)
            data=stdout.read(8*1024*1024+1);errors=stderr.read();exit_code=stdout.channel.recv_exit_status()
            if exit_code:
                b.once(self.directory/'errors'/('guest-'+str(time.time_ns())+'.json'),dict(exit_code=exit_code,
                    stderr=errors.decode(errors='replace'),commit_requested=commit))
                raise ValueError('guest_interruption_recovery_refused:'+errors.decode(errors='replace')[-1800:])
            c.need(len(data)<=8*1024*1024,'interruption_observation_truncated')
            return json.loads(data)
        finally:client.close()
    def fetch(self,name,expected_sha=None):
        target=c.plain(self.directory/'evidence'/name);target.parent.mkdir(parents=True,exist_ok=True)
        client=self.transport._connect()
        try:
            with client.open_sftp() as sftp:
                source=self.plan['spec']['job_dir']+'/'+name;info=sftp.lstat(source)
                c.need(stat.S_ISREG(info.st_mode),'recovery_evidence_symlink_refused')
                with sftp.open(source,'rb') as stream:data=stream.read()
            digest=hashlib.sha256(data).hexdigest();c.need(expected_sha is None or digest==expected_sha,'recovery_evidence_identity_changed')
            if target.exists():c.need(target.read_bytes()==data,'saved_recovery_evidence_changed')
            else:
                with target.open('xb') as stream:stream.write(data)
            return b.ref(target)
        finally:client.close()
    def save_returned(self,name,payload,expected_sha):
        # These two helper-created files intentionally remain root-owned 0600.
        # Return their exact bytes through the same authenticated helper protocol;
        # never widen permissions merely to make SFTP succeed.
        c.need(name in ('interruption-recovery.json','interruption-original-claim.json')
            and isinstance(payload,str) and len(payload)<=2*1024*1024,'invalid_returned_interruption_evidence')
        try:data=base64.b64decode(payload,validate=True)
        except (ValueError,TypeError):raise ValueError('invalid_returned_interruption_encoding') from None
        c.need(hashlib.sha256(data).hexdigest()==expected_sha,'returned_interruption_evidence_identity_changed')
        target=c.plain(self.directory/'evidence'/name);target.parent.mkdir(parents=True,exist_ok=True)
        if target.exists():c.need(target.read_bytes()==data,'saved_recovery_evidence_changed')
        else:
            with target.open('xb') as stream:stream.write(data)
        return b.ref(target)
    def probe(self,identity):
        value=self.helper();guest=value['audit'];probe=value['probe']
        return BuildInterruptionProbe(identity=guest['identity'],processes=tuple(probe['processes']),containers=tuple(probe['containers']),
            complete=probe['complete'],vm_uuid=probe['vm_uuid'],engine_id=probe['engine_id'],boot_id=probe['boot_id'],
            request_sha256=guest['request_sha256'],interruption_sha256=value['interruption_sha256'],
            guest_claim_completed=value['guest_claim_completed'],source_verified=value['source_verified'],
            terminal_receipt_exists=value['terminal_receipt_exists'])


def recover(directory,*,commit=False):
    directory=c.plain(Path(directory).absolute());plan=c.read(directory/'plan.json');_,config,_,_,_=validate_plan(plan)
    guard=HostSerialGuard();transport=RecoveryTransport(plan,config,directory)
    with host_lock(guard.lock_path):
        state=guard._state();identity=plan['identity']
        c.need((state['active'] is not None and state['active']['identity']==identity) or
            (state['active'] is None and any(row['identity']==identity for row in state['completed'])),'different_shared_claim_no_recovery')
        value=transport.helper(commit=commit)
        if not commit:return dict(schema='buildbench-build-interruption-preview-v1',read_only=True,observation=value)
        guest_ref=transport.save_returned('interruption-recovery.json',value['audit_bytes_base64'],value['interruption_sha256'])
        c.need(c.read(guest_ref['path'])==value['audit'],'guest_interruption_return_changed')
        original_claim=transport.save_returned('interruption-original-claim.json',value['original_claim_bytes_base64'],plan['spec']['original_claim_sha256'])
        logs=[transport.fetch(row['path'],row['sha256']) for row in plan['spec']['evidence_records']]
        record=dict(schema='buildbench-build-interruption-evidence-v1',identity=identity,
            execution_Runner_commit=plan['execution_Runner_commit'],recovery_Runner_commit=plan['recovery_Runner_commit'],
            source_acceptance=plan['source_acceptance'],source_config=plan['source_config'],preparation_receipt=plan['preparation_receipt'],
            request=plan['vm_intent'],guest_audit=guest_ref,guest=value['audit'],original_guest_claim=original_claim,
            preserved_original_files=logs,diagnosis='environment_blocked',returncode=None,
            complete_build_log=False,Agent_executed=False,model_calls=0,new_builds=0)
        path=directory/'interruption-evidence.json';b.once(path,record)
        guard.recover_interrupted_build(identity,evidence=path,probe=transport.probe)
        result=dict(schema='buildbench-build-interruption-result-v1',identity=identity,status='infrastructure_interrupted',
            returncode=None,shared_host_claim_released=True,shared_guest_claim_reconciled=True,
            evidence=b.ref(path),source_execution_Runner=plan['execution_Runner_commit'],recovery_Runner=plan['recovery_Runner_commit'],
            original_raw_receipt='absent_not_fabricated',new_builds=0,new_Agent_runs=0,model_calls=0)
        b.once(directory/'result.json',result)
        b.once(directory/'observations'/('fresh-'+str(time.time_ns())+'.json'),dataclasses.asdict(transport.probe(identity)))
        return result


def main():
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest='action',required=True)
    item=sub.add_parser('prepare');item.add_argument('batch');item.add_argument('--vm-config',required=True)
    item.add_argument('--attempt',required=True);item.add_argument('--out',required=True);item.add_argument('--host',required=True);item.add_argument('--guest-audit',required=True)
    item=sub.add_parser('recover');item.add_argument('directory');item.add_argument('--commit',action='store_true')
    args=parser.parse_args()
    value=prepare(args.batch,args.vm_config,args.attempt,args.out,args.host,args.guest_audit) if args.action=='prepare' else recover(args.directory,commit=args.commit)
    print(json.dumps(value,ensure_ascii=False))


if __name__=='__main__':main()
