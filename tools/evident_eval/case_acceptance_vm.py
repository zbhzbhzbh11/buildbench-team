"""The generic VM worker's build-only input adapter; no paid components imported."""
import copy
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import time
import uuid

from . import case_catalog as c,case_batch as b,vm_bridge as bridge,vm_posix_archive as posix
from .case_acceptance import AcceptanceBatch,KIND
from .vm_authority import HostSerialGuard,HostProbe,SourcePrecheckProbe,host_lock
from .vm_resources import host_check

RUNNER_FILES=('case_acceptance','case_acceptance_vm','case_prepare_guest','case_batch','case_catalog',
    'build_diagnosis','vm_worker','vm_bridge','vm_authority','vm_posix_archive')


def implementation_files():
    return [b.ref(Path(__file__).with_name(name+'.py')) for name in RUNNER_FILES]


def configuration(batch,ssh):
    config=bridge.template_config();ids=list(batch.rows)
    value=dict(schema='buildbench-vm-catalog-freeze-v1',catalog=batch.freeze['catalog'],policy=batch.freeze['policy'])
    config.update(case_ids=ids,vm_case_catalog=value,vm_case_catalog_sha256=c.digest(value))
    vm=config['vm_runner'];vm.update(execution_enabled=True,ssh=copy.deepcopy(ssh),
        routes={cid:copy.deepcopy(batch.rows[cid]['build']['vm_route']) for cid in ids})
    vm['catalog_bindings']={cid:c.vm_binding(config,cid) for cid in ids}
    config['vm_runner_sha256']=c.digest(vm)
    config['build_only_authorization']=dict(schema='buildbench-build-only-authorization-v1',
        run_id=batch.identity['run_id'],freeze_sha256=batch.freeze_sha256,
        acceptance_sha256=c.digest(batch.acceptance),experiment_kind=KIND,Agent_executed=False,
        model_permission=False,selected_case_ids=batch.acceptance['selected_case_ids'])
    config['runner_files']=implementation_files()
    bridge.validate_config(config);return config


def verified_preparation(directory,cid):
    directory=c.plain(Path(directory).absolute());proof=c.read(directory/'source-proof.json')
    c.need(proof.get('schema')=='buildbench-native-source-proof-v1' and proof.get('case_id')==cid
        and proof.get('restored_index_matches') is True and proof.get('Agent_executed') is False
        and proof.get('model_calls')==0 and proof.get('Case_builds')==0,'native_source_proof_incomplete')
    index=posix.validate_archive(directory/'source.tar',expected=proof['source_index']['entries'],
        roots=proof['source_index']['roots'])
    inventory=posix.source_inventory(index,'source')
    c.need(index==proof['source_index'] and inventory==proof['source_inventory']
        and c.digest(inventory)==proof['tree_sha256'],'native_source_tree_identity_mismatch')
    return proof


class PreparationTransport(bridge.SshTransport):
    def prepare(self,request,directory):
        remote=self.vm['remote_root']+'/'+request['attempt_id'];client=self._connect()
        try:
            with client.open_sftp() as sftp:
                sftp.mkdir(remote)
                payloads={'request.json':c.encoded(request)}
                for name,source in (('worker.py','vm_worker.py'),('prepare.py','case_prepare_guest.py'),
                    ('vm_posix_archive.py','vm_posix_archive.py')):
                    payloads[name]=Path(__file__).with_name(source).read_bytes()
                c.need({name:hashlib.sha256(data).hexdigest()
                    for name,data in payloads.items() if name!='request.json'}==request['helper_bindings'],
                    'source_preparation_helpers_changed')
                for name,data in payloads.items():
                    with sftp.open(remote+'/'+name,'wx') as stream:stream.write(data)
                    with sftp.open(remote+'/'+name,'rb') as stream:
                        c.need(stream.read()==data,'source_preparation_upload_changed')
                command='nohup /usr/bin/sudo -n /usr/bin/python3 -I -B -u '+shlex.quote(remote+'/prepare.py')
                command+=' '+shlex.quote(remote+'/request.json')+' '+shlex.quote(remote)
                command+=' >'+shlex.quote(remote+'/transport.log')+' 2>&1 </dev/null &'
                _,stdout,stderr=client.exec_command(command,timeout=30)
                c.need(stdout.channel.recv_exit_status()==0,'source_preparation_start_unknown')
                end=time.monotonic()+420
                while True:
                    try:
                        with sftp.open(remote+'/receipt.json','rb') as stream:raw=json.loads(stream.read())
                        break
                    except FileNotFoundError:
                        if time.monotonic()>end:raise TimeoutError('source_preparation_unknown_no_replay')
                        time.sleep(1)
                self._collect(sftp,remote,raw,directory,request=request)
                return raw
        finally:client.close()


def prepare_source(spec,vm,directory):
    """Persist before native preparation; existing intents only recover, never relaunch."""
    directory=c.plain(Path(directory).absolute());directory.mkdir(parents=True,exist_ok=True)
    c.need(spec.get('schema')=='buildbench-native-source-input-v1' and spec.get('Agent_executed') is False
        and spec.get('model_permission') is False,'source_preparation_authority_required')
    host_check();intent=directory/'request.json'
    transport=PreparationTransport(vm);guard=HostSerialGuard()
    if intent.exists():
        request=c.read(intent);c.need(request['source_spec']==spec,'native_source_freeze_changed')
        raw=transport.recover(request,directory)
    else:
        helpers={name:hashlib.sha256(Path(__file__).with_name(source).read_bytes()).hexdigest()
            for name,source in (('worker.py','vm_worker.py'),('prepare.py','case_prepare_guest.py'),('vm_posix_archive.py','vm_posix_archive.py'))}
        request=dict(schema='buildbench-native-source-request-v1',attempt_id=uuid.uuid4().hex,
            case_id=spec['case_id'],round=1,candidate_hash=c.digest(spec),source_spec=spec,
            source_preparation_only=True,Agent_executed=False,model_permission=False,
            expected_vm_uuid=vm['expected_vm_uuid'],expected_engine_id=vm['expected_engine_id'],
            serial_root=vm['serial_root'],route=spec['route'],case_inventory=spec['case_inventory'],
            source_files=spec['source_files'],input_archive_sha256=spec['input_archive_sha256'],helper_bindings=helpers)
        b.once(intent,request)
        identity={k:request[k] for k in ('attempt_id','case_id','round','candidate_hash')}
        with guard.claim(identity) as lease:
            raw=transport.prepare(request,directory)
            c.need(raw.get('request_sha256')==c.digest(request) and raw.get('source_preparation_only') is True,
                'source_preparation_receipt_changed')
            lease.complete(probe=lambda _:transport.probe(request),terminal_evidence=directory/'receipt.json')
    identity={k:request[k] for k in ('attempt_id','case_id','round','candidate_hash')}
    c.need(raw.get('request_sha256')==c.digest(request) and raw.get('source_preparation_only') is True
        and raw.get('Case_builds')==0 and raw.get('Agent_executed') is False,'native_source_receipt_identity_mismatch')
    guard.recover(identity,probe=lambda _:transport.probe(request),terminal_evidence=directory/'receipt.json')
    c.need(raw['status']=='passed' and raw['returncode']==0,'native_source_preparation_failed_no_build')
    return verified_preparation(directory,spec['case_id'])


def candidate_from_preparation(directory,cid,files):
    directory=Path(directory);proof=verified_preparation(directory,cid)
    refs=[dict(path=item['path'],bytes=item['bytes'],sha256=item['sha256']) for item in files]
    supplied=sorted((Path(item['path']).name,item['bytes'],item['sha256']) for item in refs)
    expected=sorted((item['name'],item['bytes'],item['sha256']) for item in proof['source_files'])
    c.need(supplied==expected,'preparation_source_files_identity_mismatch')
    dscs=[item for item in refs if item['path'].endswith('.dsc')]
    c.need(len(dscs)==1,'original_DSC_required')
    value=dict(case_id=cid,round=1,original_tree_sha256=proof['tree_sha256'],tree_sha256=proof['tree_sha256'],
        modified_paths=[],net_modified=False,replay_verified=True,policy_status='clean',input_role='original',
        dsc=dscs[0],source_files=[item for item in refs if item not in dscs],
        source_archive=b.ref(directory/'source.tar'),native_source_proof=b.ref(directory/'source-proof.json'))
    path=directory/'input-admission.json';b.once(path,dict(schema=b.ADMISSION,candidate=value))
    return {**value,'admission':b.ref(path)}


def preparation_precheck_probe(vm,request):
    """Fresh host-owned observation for the narrowly scoped old refusal audit."""
    remote=vm['remote_root']+'/'+request['attempt_id']
    code=r'''import pathlib,sys,json,hashlib,fcntl,os,importlib.util
p=pathlib.Path;root=p(sys.argv[1]);expected=sys.argv[2];lock=sys.argv[3]
fd=os.open(lock,os.O_RDWR);fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
def sha(path):
 with open(path,'rb') as s:return hashlib.file_digest(s,'sha256').hexdigest()
assert sha(root/'request.json')==expected
request=json.loads((root/'request.json').read_bytes())
for name,digest in request['helper_bindings'].items():assert sha(root/name)==digest
spec=importlib.util.spec_from_file_location('worker',root/'worker.py');w=importlib.util.module_from_spec(spec);spec.loader.exec_module(w)
probe=w.probe_idle(w.Executor(),request)
for item in p('/proc').iterdir():
 if not item.name.isdecimal():continue
 try:argv=[os.fsdecode(v) for v in (item/'cmdline').read_bytes().split(b'\0') if v]
 except FileNotFoundError:continue
 assert not any(str(root)+'/prepare.py'==arg or p(arg).name=='dpkg-source' for arg in argv)
names=sorted(x.name for x in root.iterdir())
assert names==['prepare.py','request.json','transport.log','vm_posix_archive.py','worker.py']
assert all((root/name).is_file() and not (root/name).is_symlink() for name in names)
rows=[dict(path=name,bytes=(root/name).stat().st_size,sha256=sha(root/name)) for name in names]
assert sha(root/'request.json')==expected
print(json.dumps(dict(probe=probe,request_sha256=expected,files=rows,source_tree_exists=(root/'source').exists(),preparation_claim_exists=(root/'preparation-claim.json').exists())))
'''
    client=PreparationTransport(vm)._connect()
    try:
        command='/usr/bin/sudo -n /usr/bin/python3 -I -B -c '+shlex.quote(code)
        command+=' '+shlex.quote(remote)+' '+shlex.quote(c.digest(request))+' '+shlex.quote(bridge.GLOBAL_LOCK)
        _,stdout,stderr=client.exec_command(command,timeout=45)
        data=stdout.read();error=stderr.read()
        c.need(stdout.channel.recv_exit_status()==0,'source_precheck_fresh_probe_failed:'+error.decode(errors='replace')[-1000:])
        value=json.loads(data);probe=value['probe']
        return SourcePrecheckProbe(identity={k:request[k] for k in ('attempt_id','case_id','round','candidate_hash')},
            processes=tuple(probe['processes']),containers=tuple(probe['containers']),complete=probe['complete'],
            vm_uuid=probe['vm_uuid'],engine_id=probe['engine_id'],request_sha256=value['request_sha256'],
            source_tree_exists=value['source_tree_exists'],preparation_claim_exists=value['preparation_claim_exists'],
            job_file_records=tuple(value['files']))
    finally:client.close()


def recover_preparation_precheck(directory,audit,vm):
    """Explicit reconciliation only; no upload, extraction, Agent or retry."""
    directory=c.plain(Path(directory).absolute());request=c.read(directory/'request.json')
    identity={k:request[k] for k in ('attempt_id','case_id','round','candidate_hash')}
    return HostSerialGuard().recover_source_precheck(identity,request_evidence=directory/'request.json',
        audit_evidence=audit,probe=lambda _:preparation_precheck_probe(vm,request))


class AcceptanceVM:
    def __init__(self,batch,config):
        self.batch,self.config=batch,copy.deepcopy(config)
        expected=dict(schema='buildbench-build-only-authorization-v1',run_id=batch.identity['run_id'],
            freeze_sha256=batch.freeze_sha256,acceptance_sha256=c.digest(batch.acceptance),experiment_kind=KIND,
            Agent_executed=False,model_permission=False,selected_case_ids=batch.acceptance['selected_case_ids'])
        c.need(config.get('build_only_authorization')==expected
            and not any(key in config for key in ('provider','ledger_path','vm_authority')),'acceptance_authority_changed')
        self.vm=bridge.validate_config(config);self.transport=bridge.SshTransport(self.vm);self.guard=HostSerialGuard()

    def admit(self,freeze):
        c.need(freeze==self.batch.freeze,'acceptance_batch_freeze_changed');host_check()
        for item in self.config['runner_files']:c.check_ref(item,self.batch.freeze['policy']['allowed_roots'])
        c.need(self.config['runner_files']==implementation_files(),'running_implementation_binding_mismatch')
        root=Path(__file__).resolve().parents[2]
        revision=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,encoding='utf-8').strip()
        c.need(revision==self.batch.acceptance['Runner_commit'],'Runner_revision_mismatch')
        status=subprocess.check_output(['git','status','--porcelain=v1'],cwd=root,encoding='utf-8').strip()
        c.need(not status,'Runner_worktree_changed_since_freeze')
        for cid in self.batch.acceptance['selected_case_ids']:
            candidate=self.batch.verify_candidate(self.batch.acceptance['inputs'][cid],cid,1)
            c.need(candidate.get('native_source_proof') is not None,'native_source_preparation_proof_required')
            proof=verified_preparation(Path(candidate['native_source_proof']['path']).parent,cid)
            files=[candidate['dsc'],*candidate['source_files']]
            c.need(proof['tree_sha256']==candidate['tree_sha256']
                and proof['input_archive_sha256']==self.batch.rows[cid]['source']['sha256']
                and sorted((Path(item['path']).name,item['bytes'],item['sha256']) for item in files)==
                    sorted((item['name'],item['bytes'],item['sha256']) for item in proof['source_files']),
                'acceptance_native_input_changed')

    def vm_request(self,request,directory):
        cid=request['case_id'];candidate=self.batch.acceptance['inputs'][cid]
        c.need(request['stage']=='build' and request.get('experiment_kind')==KIND
            and request.get('agent_executed') is False and cid in self.batch.acceptance['selected_case_ids'],
            'acceptance_forbids_Agent_or_unselected_stage')
        c.need(request['input_candidate_sha256']==candidate['tree_sha256'],'acceptance_candidate_changed')
        route=copy.deepcopy(self.vm['routes'][cid]);binding=self.vm['catalog_bindings'][cid]
        files=[dict(name=Path(item['path']).name,bytes=item['bytes'],sha256=item['sha256'])
            for item in (candidate['dsc'],*candidate['source_files'])]
        result=dict(schema='evident-vm-request-v1',attempt_id=request['task_id'],case_id=cid,round=1,
            candidate_hash=candidate['tree_sha256'],dsc_sha256=candidate['dsc']['sha256'],source_files=files,
            route=route,serial_root=self.vm['serial_root'],expected_vm_uuid=self.vm['expected_vm_uuid'],
            expected_engine_id=self.vm['expected_engine_id'],vm_runner_sha256=c.digest(self.vm),
            catalog_binding=binding,catalog_binding_sha256=c.digest(binding),
            catalog_helper_sha256=c.sha(Path(__file__).with_name('case_catalog.py')),
            experiment_kind=KIND,Agent_executed=False,input_role=candidate['input_role'])
        repairs=self.batch.case(cid).get('rounds',[{}])[0].get('builds',[])
        if request['attempt']>1:
            prior=repairs[-2];raw=c.read(c.check_ref(prior['raw_receipt'],self.batch.freeze['policy']['allowed_roots']))
            previous=c.read(Path(prior['raw_receipt']['path']).parent/'request.json')
            result['revalidation']=dict(infrastructure_restored=True,
                previous_attempts=[dict(attempt_id=previous['attempt_id'],receipt_sha256=c.sha(prior['raw_receipt']['path']))],
                repair_evidence=repairs[-1]['repair'])
        b.once(directory/'vm-intent.json',result);return result

    def result(self,request,vmrequest,raw,directory):
        bridge.verify_receipt(vmrequest,raw,directory)
        spec=vmrequest['catalog_binding']['case']['build']
        expected=dict(image_id=spec['image_id'],image_platform=spec['image_platform'],route=vmrequest['route']['kind'],
            cpu=spec['cpu'],parameters=spec['parameters'],jobs=spec['jobs'],timeout_seconds=spec['timeout_seconds'],
            script_sha256=spec['script']['sha256'],dependency_identity=vmrequest['catalog_binding']['case']['dependencies']['sha256'],
            candidate_hash=vmrequest['candidate_hash'])
        c.need(raw.get('execution_environment')==expected,'build_configuration_mismatch')
        c.need(request['input_candidate_sha256']==vmrequest['candidate_hash']
            and request['case_id']==vmrequest['case_id'],'acceptance_receipt_candidate_mismatch')
        log=b.ref(directory/raw['log']);text=Path(log['path']).read_text(encoding='utf-8',errors='replace')
        diagnostic=raw.get('validator_diagnostics',{});execution=diagnostic.get('execution',{});validator=raw.get('validator_result',{})
        facts=dict(status=raw['status'],returncode=raw['returncode'],phase=execution.get('stage',raw['phase']),
            launched=execution.get('launched'),reached_real_build=execution.get('reached_real_build'),
            dependency_preflight_passed=diagnostic.get('dependency_preflight',{}).get('passed'),
            receipt_complete=True,log_complete=raw['log_complete'],identity_matches=True,
            artifacts_verified=validator.get('artifact_validation_passed'),necessary_checks_passed=(raw['check_returncode']==0
                and bool(raw['artifacts']) and raw['immutable_case_verified'] and raw['input_verified']),log=text)
        return dict(schema=b.RECEIPT,task_id=request['task_id'],binding=c.digest(request),stage='build',state='completed',
            processes=[],ledger_requests=[],exit_code=raw['returncode'],Agent_executed=False,model_calls=0,
            environment=copy.deepcopy(request['environment']),raw_receipt=b.ref(directory/'receipt.json'),log=log,facts=facts,
            artifacts=[b.ref(directory/item['path']) for item in raw.get('artifacts',[])])

    def perform(self,request,directory):
        c.need(request.get('stage')=='build','acceptance_forbids_Agent_stage')
        directory=Path(directory);host_check();vmrequest=self.vm_request(request,directory)
        out=directory/'vm';out.mkdir(exist_ok=False);b.once(out/'request.json',vmrequest)
        candidate=self.batch.acceptance['inputs'][request['case_id']]
        files=[(dict(name=Path(item['path']).name,bytes=item['bytes'],sha256=item['sha256']),Path(item['path']))
            for item in (candidate['dsc'],*candidate['source_files'])]
        identity={k:vmrequest[k] for k in ('attempt_id','case_id','round','candidate_hash')}
        with self.guard.claim(identity) as lease:
            raw=self.transport.execute(vmrequest,files,out)
            result=self.result(request,vmrequest,raw,out)
            lease.complete(probe=lambda _:self.transport.probe(vmrequest),terminal_evidence=out/'receipt.json')
        return result

    def observe(self,request,directory):
        directory=Path(directory);intent=directory/'vm-intent.json'
        if not intent.exists():return dict(task_id=request['task_id'],state='unknown',reason='saved_task_intent_without_VM_start_proof')
        vmrequest=c.read(intent);out=directory/'vm'
        identity={k:vmrequest[k] for k in ('attempt_id','case_id','round','candidate_hash')}
        with host_lock(self.guard.lock_path):
            active=self.guard._state()['active']
            if active is not None and active['identity']!=identity:
                return dict(task_id=request['task_id'],state='unknown',ledger_requests=[],
                    reason='different_active_serial_task_requires_its_own_reconciliation')
            try:
                try:
                    raw=self.transport.recover(vmrequest,out)
                except FileNotFoundError:
                    probe=self.transport.probe(vmrequest)
                    c.need(isinstance(probe,HostProbe) and probe.identity==identity and probe.complete is True
                        and probe.source=='host_transport' and isinstance(probe.processes,(tuple,list))
                        and isinstance(probe.containers,(tuple,list)),'recovery_probe_identity_mismatch')
                    prefix=self.vm['remote_root']+'/'+vmrequest['attempt_id']+'/'
                    own=[p for p in probe.processes if p.get('start_token') and any(
                        isinstance(arg,str) and arg.startswith(prefix) for arg in p.get('argv',[]))]
                    return dict(task_id=request['task_id'],state='running' if own else 'unknown',
                        processes=list(probe.processes),containers=list(probe.containers),ledger_requests=[],
                        reason='bound_build_worker_running' if own else 'no_terminal_receipt_no_proven_start_or_exit')
                result=self.result(request,vmrequest,raw,out)
                self.guard.recover(identity,probe=lambda _:self.transport.probe(vmrequest),terminal_evidence=out/'receipt.json')
                return result
            except OSError as error:
                return dict(task_id=request['task_id'],state='unknown',processes=None,containers=None,
                    ledger_requests=[],failure_code='transfer_failed',reason='transport_recovery_unavailable',
                    error=type(error).__name__+': '+str(error),evidence=[b.ref(intent)])
