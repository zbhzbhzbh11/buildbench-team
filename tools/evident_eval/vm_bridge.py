"""Pinned SSH post-delivery validation. Local evidence never becomes official.

The shipped template is deliberately NOT an execution freeze. No credentials,
Agent processes or model services are provided by this adapter.
"""
import copy
import hashlib
import json
import os
import pathlib
import re
import shlex
import shutil
import stat
import time
import tempfile
import uuid

from .source import save, sha

DIGEST = 'launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f'
CORE = 'launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280'
ECTRANS = 'launchpad-noble-amd64-arm64-ectrans-50e45e72102d'
PYBIGWIG = 'launchpad-resolute-arm64-amd64-pybigwig-56ac842288ce'
PILOT_CASES = [ECTRANS, PYBIGWIG]
PILOT_BATCH_ID = hashlib.sha256(b'evident-seven-pilot-20261025T065507Z').hexdigest()
VM_UUID = 'b301e837-8728-4be3-9da0-4c937104889c'
ENGINE = 'a753db3b-e459-4c71-83da-b10b1b552e16'
CORE_IMAGE = 'sha256:593013328b8b8bfb1a399da4b1b0b68ad979fd289fe3373575cc578e06c9b641'
DIGEST_IMAGE = 'sha256:5d7c27e0ee1e62d90d88e5170f3fa6e6448ad295ef3b87c9f23a15f6393e2967'
DIGEST_SCRIPT_SHA = '113c63563059568ea21ae68ec4d164ef1337592812dc7c642a2fec9601530f5c'
CORE_SCRIPT_SHA = 'ff3da6ef9afdd7b29fa1a448118567a2cc2f4373584790497e6241ebe5a0acc8'
OFFICIAL_SCRIPT_SHA = '218dbd8f1e567bc060a1ad95c8c7650e9ee77654a96331036fc9bee5d1618950'
BASE = '/opt/buildbench-results/source-build-validation-20261023T153915Z'
GLOBAL_LOCK = BASE+'/.serial-experiment.lock'
REMOTE = '/opt/buildbench-results/runner-vm-v1'
FINGERPRINT = 'SHA256:HY+AWSHZBDk31pvPiI/jsNE9Q2Siyqrd+Uw/+C7m75I'
PACKAGE_SHA = 'bc95ed4118513c4415fcbcc05d9e74934ba68dee5f04da151dfbf80f78a22769'
FACTORY = 'tools.evident_eval.vm_bridge:from_run'
VALIDATOR = 'new-vm-independent-v1'
HOST_SERIAL = pathlib.Path('D:/竞赛/build-bench/environment/official-validator-vm-20261023/runner-serial')


def request_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(',',':'), ensure_ascii=False).encode('utf-8')


def request_digest(value):
    return hashlib.sha256(request_bytes(value)).hexdigest()


def safe_relative(value):
    if (not isinstance(value,str) or not value or '\\' in value or ':' in value
            or pathlib.PurePosixPath(value).is_absolute()
            or any(p in ('','..','.') for p in value.split('/'))):
        raise ValueError('unsafe_VM_relative_path')
    return pathlib.PurePosixPath(value)


def template_config():
    common = {'jobs':2, 'official_timeout_seconds':3600, 'website_timeout_seconds':None,
              'global_lock':GLOBAL_LOCK, 'frozen_files':[], 'case_inventory':[]}
    routes = {
        DIGEST:{**common, 'kind':'digest','root':'/opt/buildbench-local/buildbench-local-rcran-v1',
            'case_relative':'case','script':'/opt/buildbench-local/buildbench-local-rcran-v1/run.sh',
            'script_sha256':DIGEST_SCRIPT_SHA,'image_id':DIGEST_IMAGE,'image_tag':None,
            'inner_timeout_seconds':3600},
        CORE:{**common, 'kind':'core','root':'/opt/buildbench-local/buildbench-local-development-v1',
            'case_relative':'cases/'+CORE,
            'script':BASE+'/followup-20261024T013159Z/scripts/run-native-amd64-composite-build-v1.sh',
            'script_sha256':CORE_SCRIPT_SHA,'image_id':CORE_IMAGE,
            'image_tag':'buildbench-validator-runtime:local-development-v1',
            'inner_timeout_seconds':14400,'native_proof':{}}}
    return {'case_ids':[DIGEST,CORE], 'package_sha256':PACKAGE_SHA,
        'controlled_runtime':{'feedback_factory':FACTORY,'delivery_policy':'after_delivery',
                              'agent_total_seconds':1200},
        'vm_runner':{'schema':'evident-vm-runner-v1','execution_enabled':False,
            'expected_vm_uuid':VM_UUID,'expected_engine_id':ENGINE,
            'remote_root':REMOTE,'serial_root':REMOTE+'-serial',
            'ssh':{'host':'172.18.165.211','port':22,'user':'bbvalidator',
                   'host_key_sha256':FINGERPRINT,'key_path':None},'routes':routes}}


def template_config_for(case_ids):
    """Only the historical pair or the explicitly authorized pilot pair."""
    if case_ids == [DIGEST, CORE]:
        return template_config()
    if case_ids != PILOT_CASES:
        raise ValueError('VM_case_freeze_changed')
    config = template_config()
    native = copy.deepcopy(config['vm_runner']['routes'][CORE])
    native.update(kind='pybigwig', case_relative='cases/'+PYBIGWIG,
                  inner_timeout_seconds=3600)
    arm = copy.deepcopy(native)
    arm.update(kind='ectrans', case_relative='cases/'+ECTRANS,
               script=arm['root']+'/run.sh', script_sha256=OFFICIAL_SCRIPT_SHA)
    arm.pop('native_proof', None)
    config.update(case_ids=list(PILOT_CASES), vm_batch_budget={
        'schema':'evident-model-batch-budget-v1','id':PILOT_BATCH_ID,'limit_cny':5})
    config['vm_runner']['routes'] = {ECTRANS:arm, PYBIGWIG:native}
    return config


def _inventory(items):
    if not isinstance(items,list) or not items: raise ValueError('VM_material_freeze_missing')
    names=[]
    for item in items:
        safe_relative(item['path']); names.append(item['path'])
        if (type(item.get('bytes')) is not int or item['bytes']<0
                or not re.fullmatch('[0-9a-f]{64}',item.get('sha256',''))):
            raise ValueError('VM_material_freeze_invalid')
    if len(names)!=len(set(names)): raise ValueError('VM_material_freeze_duplicate')
    return set(names)


def validate_config(config):
    if 'vm_case_catalog' in config:
        from .case_catalog import validate_vm_config
        return validate_vm_config(config)
    vm=config.get('vm_runner',{}); expected=template_config_for(config.get('case_ids')); control=config.get('controlled_runtime',{})
    if (vm.get('schema')!='evident-vm-runner-v1'
            or vm.get('expected_vm_uuid')!=VM_UUID or vm.get('expected_engine_id')!=ENGINE
            or vm.get('remote_root')!=REMOTE or vm.get('serial_root')!=REMOTE+'-serial'
            or config.get('case_ids')!=expected['case_ids'] or config.get('package_sha256')!=PACKAGE_SHA
            or control.get('feedback_factory')!=FACTORY or control.get('delivery_policy')!='after_delivery'
            or control.get('agent_total_seconds')!=1200):
        raise ValueError('VM_runner_freeze_contract_changed')
    ssh=vm.get('ssh',{})
    if (ssh.get('host_key_sha256')!=FINGERPRINT or ssh.get('user')!='bbvalidator'
            or ssh.get('port')!=22 or not re.fullmatch(r'[0-9.]+',ssh.get('host',''))):
        raise ValueError('VM_SSH_freeze_changed')
    if set(vm.get('routes',{}))!=set(expected['case_ids']): raise ValueError('VM_case_freeze_changed')
    if config['case_ids']==PILOT_CASES and config.get('vm_batch_budget')!=expected['vm_batch_budget']:
        raise ValueError('VM_pilot_batch_budget_freeze_changed')
    for cid,route in vm['routes'].items():
        for key,want in expected['vm_runner']['routes'][cid].items():
            if key not in ('frozen_files','case_inventory','native_proof','website_timeout_seconds') and route.get(key)!=want:
                raise ValueError('VM_route_freeze_changed:'+key)
        files=_inventory(route.get('frozen_files'))
        case_files=_inventory(route.get('case_inventory'))
        if 'run.sh' not in files or 'manifest.json' not in case_files:
            raise ValueError('VM_original_script_and_case_manifest_freeze_required')
        if cid in (CORE,PYBIGWIG):
            proof=route.get('native_proof',{})
            if (proof.get('status')!='local_native_x86_probe_qualification_accepted'
                    or proof.get('vm_uuid')!=VM_UUID or proof.get('engine_id')!=ENGINE
                    or proof.get('runtime_id')!=CORE_IMAGE or not proof.get('boot_id')
                    or not re.fullmatch('[0-9a-f]{64}',proof.get('sha256',''))
                    or not proof.get('path','').startswith(BASE+'/')):
                raise ValueError('VM_native_x86_proof_freeze_required')
    if config.get('vm_runner_sha256')!=request_digest(vm):
        raise ValueError('VM_config_freeze_digest_changed')
    return vm


def delivery_files(delivery):
    dsc=pathlib.Path(delivery['dsc']); entries=[{'name':dsc.name,'bytes':dsc.stat().st_size,
                                             'sha256':delivery['dsc_sha256']},*delivery['source_files']]
    names=[]
    for item in entries:
        name=item['name']; safe_relative(name)
        path=dsc.parent/name; names.append(name)
        if ('/' in name or path.is_symlink() or not path.is_file()
                or path.stat().st_size!=item['bytes'] or sha(path)!=item['sha256']):
            raise ValueError('VM_delivery_attachment_changed')
    if len(names)!=len(set(names)): raise ValueError('VM_duplicate_attachment')
    return sorted(entries,key=lambda item:item['name'])


def classify(raw):
    status=raw.get('status'); phase=raw.get('phase','unknown'); rc=raw.get('returncode')
    if status in ('passed','success') and rc==0: return 'success','build',False
    if status in ('source_failure','build_failed') and phase=='build' and type(rc) is int and rc not in (0,124,137,143):
        return 'build_failed','build',True
    if status in ('timeout','timed_out'): return 'timeout',phase,False
    return 'environment_error',phase,False


def verify_receipt(request,raw,directory):
    directory=pathlib.Path(directory)
    expected={DIGEST:(DIGEST_IMAGE,DIGEST_SCRIPT_SHA),CORE:(CORE_IMAGE,CORE_SCRIPT_SHA),
              ECTRANS:(CORE_IMAGE,OFFICIAL_SCRIPT_SHA),PYBIGWIG:(CORE_IMAGE,CORE_SCRIPT_SHA)}
    if 'catalog_binding' in request:
        from .case_catalog import vm_contract
        vm_contract(request)
        if (not re.fullmatch('[0-9a-f]{64}',str(request.get('catalog_helper_sha256','')))
                or raw.get('catalog_helper_sha256')!=request.get('catalog_helper_sha256')):
            raise ValueError('VM_catalog_helper_receipt_changed')
    elif (request.get('case_id') not in expected or
            (request['route'].get('image_id'),request['route'].get('script_sha256'))!=expected[request['case_id']]):
        raise ValueError('VM_request_route_not_qualified')
    if (raw.get('schema')!='evident-vm-receipt-v1' or raw.get('feedback_source')!='local_development'
            or raw.get('request_sha256')!=request_digest(request)
            or any(raw.get(k)!=request[k] for k in ('attempt_id','case_id','round','candidate_hash','dsc_sha256','source_files'))
            or raw.get('vm_uuid')!=request['expected_vm_uuid'] or raw.get('engine_id')!=request['expected_engine_id']
            or raw.get('image_id')!=request['route']['image_id']
            or raw.get('script_sha256')!=request['route']['script_sha256']
            or raw.get('immutable_case_verified') is not True or raw.get('input_verified') is not True
            or raw.get('log_complete') is not True or type(raw.get('returncode')) is not int):
        raise ValueError('VM_receipt_identity_mismatch')
    evidence={}
    for item in raw.get('files',[]):
        name=item['path']; safe_relative(name); path=directory/name
        if (name in evidence or path.is_symlink() or not path.is_file()
                or not path.resolve().is_relative_to(directory.resolve())
                or any(p.is_symlink() for p in path.parents if p.is_relative_to(directory))
                or path.stat().st_size!=item['bytes'] or sha(path)!=item['sha256']):
            raise ValueError('VM_evidence_changed')
        evidence[name]=item
    for name in (raw.get('log'),raw.get('check_log')):
        if name not in evidence or evidence[name]['bytes']==0: raise ValueError('VM_complete_logs_required')
    status,_,_=classify(raw)
    if raw.get('status') in ('success','passed'):
        if status!='success' or raw.get('check_returncode')!=0 or not raw.get('artifacts'):
            raise ValueError('VM_success_exit_or_artifacts_missing')
    for item in raw.get('artifacts',[]):
        if evidence.get(item['path'])!=item: raise ValueError('VM_artifact_binding_changed')
    probe=raw.get('final_probe',{})
    if probe.get('complete') is not True or probe.get('processes')!=[] or probe.get('containers')!=[]:
        raise ValueError('VM_terminal_idle_probe_required')
    return raw


class SshTransport:
    """No redirects/retries, pinned ED25519 identity; no model credential access."""
    def __init__(self,vm): self.vm=vm

    def _connect(self):
        import base64
        import paramiko
        ssh=self.vm['ssh']; client=paramiko.SSHClient()
        class Pinned(paramiko.MissingHostKeyPolicy):
            def missing_host_key(self,_client,_hostname,key):
                fp='SHA256:'+base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip('=')
                if key.get_name()!='ssh-ed25519' or fp!=ssh['host_key_sha256']:
                    raise ValueError('VM_SSH_host_key_changed')
        client.set_missing_host_key_policy(Pinned())
        client.connect(ssh['host'],port=ssh['port'],username=ssh['user'],key_filename=ssh['key_path'],
                       look_for_keys=False,allow_agent=False,timeout=15,banner_timeout=15,auth_timeout=15)
        return client

    def live_observation(self,sftp,remote,request,destination):
        """Bounded progress through the same leased connection; never a receipt."""
        try:
            folder=sftp.lstat(remote+'/output');info=sftp.lstat(remote+'/output/build.log')
            if not stat.S_ISDIR(folder.st_mode) or not stat.S_ISREG(info.st_mode):return
            with sftp.open(remote+'/output/build.log','rb') as stream:
                offset=max(0,info.st_size-4096);stream.seek(offset);tail=stream.read(4096)
            save(pathlib.Path(destination)/'live-observation.json',dict(schema='buildbench-live-build-observation-v1',
                observed_at=time.time(),attempt_id=request['attempt_id'],case_id=request['case_id'],
                candidate_hash=request['candidate_hash'],state='awaiting_terminal_receipt',terminal_evidence=False,
                log_bytes=info.st_size,tail_offset=offset,tail=tail.decode('utf-8',errors='replace')))
        except (OSError,EOFError):return

    def execute(self,request,files,destination):
        if request['route']['kind'] in ('ectrans','pybigwig'):
            from .vm_resources import host_check, host_snapshot
            resources=host_snapshot()
            with (pathlib.Path(destination)/'host-resources.json').open('xb') as stream:
                stream.write(request_bytes(resources))
            host_check(resources)
        remote=self.vm['remote_root']+'/'+request['attempt_id']; client=self._connect()
        try:
            with client.open_sftp() as sftp:
                # remote_root is prepared in the future execution freeze. mkdir is exclusive.
                sftp.mkdir(remote); sftp.mkdir(remote+'/input')
                def put(name,data):
                    with sftp.open(remote+'/'+name,'wx') as stream: stream.write(data)
                    with sftp.open(remote+'/'+name,'rb') as stream:
                        if hashlib.sha256(stream.read()).digest()!=hashlib.sha256(data).digest():
                            raise ValueError('VM_upload_readback_changed')
                put('request.json',request_bytes(request))
                worker=pathlib.Path(__file__).with_name('vm_worker.py').read_bytes(); put('worker.py',worker)
                if 'catalog_binding' in request:
                    helper=pathlib.Path(__file__).with_name('case_catalog.py').read_bytes()
                    if hashlib.sha256(helper).hexdigest()!=request.get('catalog_helper_sha256'):
                        raise ValueError('VM_catalog_helper_changed_before_transfer')
                    put('case_catalog.py',helper)
                for item,path in files: put('input/'+item['name'],pathlib.Path(path).read_bytes())
                command='nohup /usr/bin/sudo -n /usr/bin/python3 -I -B -u '+shlex.quote(remote+'/worker.py')+' '+shlex.quote(remote+'/request.json')+' '+shlex.quote(remote)+' >'+shlex.quote(remote+'/transport.log')+' 2>&1 </dev/null &'
                _,stdout,stderr=client.exec_command(command,timeout=30)
                if stdout.channel.recv_exit_status()!=0: raise ValueError('VM_worker_start_uncertain')
                end=time.monotonic()+(request['route']['outer_timeout_seconds']+300 if 'catalog_binding' in request
                                      else request['route']['inner_timeout_seconds']+900)
                next_observation=0
                while True:
                    try:
                        with sftp.open(remote+'/receipt.json','rb') as stream: raw=json.loads(stream.read())
                        break
                    except FileNotFoundError:
                        if request.get('experiment_kind')=='environment_runner_acceptance' and time.monotonic()>=next_observation:
                            self.live_observation(sftp,remote,request,destination)
                            next_observation=time.monotonic()+30
                        if time.monotonic()>end: raise TimeoutError('VM_execution_unknown_requires_recovery_no_retry')
                        time.sleep(1)
                self._collect(sftp,remote,raw,destination,request=request)
                return raw
        finally: client.close()

    def _collect(self,sftp,remote,raw,destination,*,request=None):
        destination=pathlib.Path(destination).absolute()
        if (not destination.is_dir() or destination.is_symlink()
                or getattr(destination.lstat(),'st_file_attributes',0)&0x400):
            raise ValueError('VM_recovery_download_directory_invalid')
        if request is not None and (raw.get('schema')!='evident-vm-receipt-v1'
                or raw.get('request_sha256')!=request_digest(request)
                or any(raw.get(key)!=request[key] for key in ('attempt_id','case_id','round','candidate_hash'))):
            raise ValueError('VM_recovery_request_binding_changed')

        def regular(path):
            return (not path.is_symlink() and path.is_file()
                    and not getattr(path.lstat(),'st_file_attributes',0)&0x400)

        def scoped(path):
            if not path.resolve().is_relative_to(destination.resolve()):
                raise ValueError('VM_recovery_evidence_outside_download')
            for parent in path.parents:
                if parent==destination.parent: break
                if (parent.exists() or parent.is_symlink()) and (parent.is_symlink()
                        or getattr(parent.lstat(),'st_file_attributes',0)&0x400):
                    raise ValueError('VM_recovery_evidence_symlink_parent')

        # Validate all prior evidence before preserving the one recognized
        # prelaunch formatting mismatch. Other differences never grant repair.
        rows=[]; seen=set(); legacy=None
        for item in raw['files']:
            safe_relative(item['path']); path=destination/item['path']; scoped(path)
            if (item['path'] in seen or type(item.get('bytes')) is not int or item['bytes']<0
                    or not re.fullmatch('[0-9a-f]{64}',str(item.get('sha256','')))):
                raise ValueError('VM_recovery_evidence_inventory_invalid')
            seen.add(item['path']); rows.append((item,path))
            if not (path.exists() or path.is_symlink()): continue
            if regular(path) and path.stat().st_size==item['bytes'] and sha(path)==item['sha256']: continue
            if item['path']!='request.json' or request is None or not regular(path):
                raise ValueError('VM_recovery_existing_evidence_changed')
            original=path.read_bytes()
            try:
                parsed=json.loads(original.decode('utf-8'))
                exact_prelaunch=(json.dumps(parsed,ensure_ascii=False,indent=2)+'\n').encode('utf-8')
            except (UnicodeError,ValueError,TypeError):
                raise ValueError('VM_recovery_existing_evidence_changed') from None
            canonical=request_bytes(request)
            if (request_bytes(parsed)!=canonical or original!=exact_prelaunch or item['bytes']!=len(canonical)
                    or item['sha256']!=request_digest(request)):
                raise ValueError('VM_recovery_existing_evidence_changed')
            legacy=(path,original,canonical)
        receipt_path=destination/'receipt.json'
        if receipt_path.exists() or receipt_path.is_symlink():
            if not regular(receipt_path) or json.loads(receipt_path.read_text(encoding='utf-8'))!=raw:
                raise ValueError('VM_recovery_terminal_changed')

        if legacy is not None:
            path,original,canonical=legacy
            with sftp.open(remote+'/request.json','rb') as stream: guest=stream.read(len(canonical)+1)
            if guest!=canonical or hashlib.sha256(guest).hexdigest()!=raw['request_sha256']:
                raise ValueError('VM_recovery_raw_guest_request_changed')
            original_sha=hashlib.sha256(original).hexdigest()
            # These workspaces are already deep on native Windows. Keep the
            # full identity in the audit rather than extending MAX_PATH names.
            preserved=path.with_name('host-request.json')
            audit_path=path.with_name('request-audit.json')
            for sibling in (preserved,audit_path):
                scoped(sibling)
                if (sibling.resolve().parent!=path.resolve().parent or sibling.exists() or sibling.is_symlink()):
                    raise ValueError('VM_prelaunch_preservation_sibling_unavailable')
            audit={'schema':'evident-VM-prelaunch-request-preservation-v1',
                'attempt_id':request['attempt_id'],'case_id':request['case_id'],'round':request['round'],
                'path':str(path),'preserved':str(preserved),'prelaunch_sha256':original_sha,
                'request_sha256':raw['request_sha256'],'state':'preservation_intent',
                'Agent_restarted':False,'model_replay':False}
            with audit_path.open('x',encoding='utf-8',newline='\n') as output:
                output.write(json.dumps(audit,ensure_ascii=False,indent=2)+'\n');output.flush();os.fsync(output.fileno())
            with preserved.open('xb') as output:
                output.write(original);output.flush();os.fsync(output.fileno())
            if sha(preserved)!=original_sha:
                raise ValueError('VM_prelaunch_preserved_bytes_changed')
            fd,temporary=tempfile.mkstemp(dir=path.parent,prefix='request.guest-',suffix='.tmp')
            try:
                with os.fdopen(fd,'wb') as output:
                    output.write(guest);output.flush();os.fsync(output.fileno())
                if not regular(path) or path.read_bytes()!=original:
                    raise ValueError('VM_prelaunch_request_changed_during_preservation')
                os.replace(temporary,path)
            finally:
                if os.path.exists(temporary):os.unlink(temporary)
            audit['state']='preserved';save(audit_path,audit)

        for item,path in rows:
            path.parent.mkdir(parents=True,exist_ok=True)
            if path.exists() or path.is_symlink():
                if not regular(path) or path.stat().st_size!=item['bytes'] or sha(path)!=item['sha256']:
                    raise ValueError('VM_recovery_existing_evidence_changed')
                continue
            with path.open('xb') as target, sftp.open(remote+'/'+item['path'],'rb') as stream:
                shutil.copyfileobj(stream,target)
            if not regular(path) or path.stat().st_size!=item['bytes'] or sha(path)!=item['sha256']:
                raise ValueError('VM_downloaded_evidence_changed')
        if not receipt_path.exists(): save(receipt_path,raw)

    def recover(self,request,destination):
        client=self._connect(); remote=self.vm['remote_root']+'/'+request['attempt_id']
        try:
            with client.open_sftp() as sftp:
                with sftp.open(remote+'/receipt.json','rb') as stream: raw=json.loads(stream.read())
                self._collect(sftp,remote,raw,destination,request=request)
                return raw
        finally: client.close()

    def recover_guest(self,request):
        """Close only the matching guest claim after its own live audit."""
        remote=self.vm['remote_root']+'/'+request['attempt_id']; client=self._connect()
        try:
            command='/usr/bin/sudo -n /usr/bin/python3 -I -B '+shlex.quote(remote+'/worker.py')+' --recover '+shlex.quote(remote+'/request.json')
            _,stdout,stderr=client.exec_command(command,timeout=45)
            raw=json.loads(stdout.read(1024*1024))
            if stdout.channel.recv_exit_status()!=0 or raw.get('state')!='completed' or raw.get('attempt_id')!=request['attempt_id']:
                raise ValueError('VM_guest_claim_recovery_failed')
            return raw
        finally: client.close()

    def probe(self,request):
        from .vm_authority import HostProbe
        remote=self.vm['remote_root']+'/'+request['attempt_id']; client=self._connect()
        try:
            command='/usr/bin/sudo -n /usr/bin/python3 -I -B '+shlex.quote(remote+'/worker.py')+' --probe '+shlex.quote(remote+'/request.json')
            _,stdout,stderr=client.exec_command(command,timeout=45)
            data=stdout.read(2*1024*1024)
            if stdout.channel.recv_exit_status()!=0: raise ValueError('VM_recovery_probe_failed')
            raw=json.loads(data)
            if raw.get('vm_uuid')!=VM_UUID or raw.get('engine_id')!=ENGINE or raw.get('complete') is not True:
                raise ValueError('VM_recovery_probe_identity_changed')
            identity={k:request[k] for k in ('attempt_id','case_id','round','candidate_hash')}
            return HostProbe(identity=identity,processes=tuple(raw['processes']),containers=tuple(raw['containers']),
                             complete=True,source='host_transport')
        finally: client.close()


def _feedback(ws,original,request,raw,out):
    status,phase,actionable=classify(raw)
    artifact_dir=out/'artifacts'; artifact_dir.mkdir(exist_ok=True); artifacts=[]
    for item in raw['artifacts']:
        name=pathlib.PurePosixPath(item['path']).name; target=artifact_dir/name
        if target.exists():
            if target.is_symlink() or target.stat().st_size!=item['bytes'] or sha(target)!=item['sha256']:
                raise ValueError('VM_duplicate_or_changed_artifact')
        else: shutil.copyfile(out/item['path'],target)
        artifacts.append({'name':name,'bytes':item['bytes'],'sha256':item['sha256']})
    if len({a['name'] for a in artifacts})!=len(artifacts): raise ValueError('VM_duplicate_artifact_basename')
    exit_path=original/'agent-process-receipt.json'
    value={'validator':VALIDATOR,'candidate_hash':request['candidate_hash'],'status':status,'phase':phase,
        'actionable':actionable,'official_environment':False,'artifacts':artifacts,
        'artifact_dir':str(artifact_dir),'log_path':str(out/raw['log']),'log_complete':True,
        'vm_request_evidence':{'path':str(out/'request.json'),'sha256':sha(out/'request.json')},
        'vm_receipt_evidence':{'path':str(out/'receipt.json'),'sha256':sha(out/'receipt.json')},
        'agent_exit_evidence':{'path':str(exit_path),'sha256':sha(exit_path)}}
    if request['case_id'] in PILOT_CASES:
        value['failure_attribution']=raw.get('failure_attribution',
            'source' if status=='build_failed' else 'none' if status=='success' else 'unclassified')
        value['pause_reason']=('unclassified_failure_not_confirmed_environment_error'
            if raw.get('status')=='unknown_failure' else None)
    (out/'phase').write_text(phase,encoding='utf-8')
    save(out/'launch.json',{'candidate_hash':request['candidate_hash'],'official_environment':False,'attempt_id':request['attempt_id']})
    save(out/'feedback.json',value)
    return value


def recover_from_run(workspace,case,run,config):
    """Fetch the one old terminal and probe real VM state; never execute again."""
    from .platform_rounds import read
    from .vm_authority import HostSerialGuard
    vm=validate_config(config); ws=pathlib.Path(workspace); request=read(ws/'output/vm-intent.json')
    if (request['route']!=vm['routes'][case['case_id']] or request['case_id']!=case['case_id']
            or request.get('vm_runner_sha256')!=config['vm_runner_sha256']):
        raise ValueError('VM_recovery_freeze_changed')
    out=ws/'output'/('vm-'+request['attempt_id']); transport=SshTransport(vm)
    raw=transport.recover(request,out); verify_receipt(request,raw,out)
    transport.recover_guest(request)
    identity={k:request[k] for k in ('attempt_id','case_id','round','candidate_hash')}
    guard=HostSerialGuard(HOST_SERIAL.with_suffix('.lock'),HOST_SERIAL.with_suffix('.json'))
    guard.recover(identity,probe=lambda _identity:transport.probe(request),terminal_evidence=out/'receipt.json')
    return _feedback(ws,ws.parent,request,raw,out)


def from_run(workspace,case,run,config):
    vm=validate_config(config)
    return VMBridge(workspace,case,vm)


class VMBridge:
    def __init__(self,workspace,case,vm,*,request_fields=None):
        self.workspace,self.case,self.vm=pathlib.Path(workspace),case,vm
        self.request_fields=copy.deepcopy(request_fields or {})
        if set(self.request_fields)-{'revalidation'}:
            raise ValueError('VM_unrecognized_request_extension')

    def __call__(self,candidate_hash):
        from .platform_rounds import read
        if self.vm.get('execution_enabled') is not True: raise ValueError('VM_execution_requires_new_freeze')
        ws=self.workspace; original=ws.parent; exit_path=original/'agent-process-receipt.json'
        exit_value=read(exit_path)
        if exit_value.get('exit_code')!=0 or exit_value.get('watchdog_timeout') or exit_value.get('cleanup_error'):
            raise ValueError('VM_requires_completed_Agent_exit')
        delivery=read(ws/'input/delivered-source.json'); files=delivery_files(delivery)
        if candidate_hash!=delivery['roundtrip_inventory_sha256']: raise ValueError('VM_candidate_tree_changed')
        case_data=read(ws/'input/case.json'); number=case_data['external_round']['number']
        if type(number) is not int or number not in (1,2,3): raise ValueError('VM_round_invalid')
        cid=self.case['case_id']; attempt=uuid.uuid4().hex
        request={'schema':'evident-vm-request-v1','attempt_id':attempt,'case_id':cid,'round':number,
            'candidate_hash':candidate_hash,'dsc_sha256':delivery['dsc_sha256'],'source_files':files,
            'route':copy.deepcopy(self.vm['routes'][cid]),'serial_root':self.vm['serial_root'],
            'expected_vm_uuid':self.vm['expected_vm_uuid'],'expected_engine_id':self.vm['expected_engine_id'],
            'vm_runner_sha256':request_digest(self.vm)}
        if cid in self.vm.get('catalog_bindings',{}):
            binding=self.vm['catalog_bindings'][cid]
            request.update(catalog_binding=binding,catalog_binding_sha256=request_digest(binding),
                catalog_helper_sha256=sha(pathlib.Path(__file__).with_name('case_catalog.py')))
        if self.request_fields:
            if 'catalog_binding' not in request:raise ValueError('VM_revalidation_requires_new_catalog_freeze')
            request.update(self.request_fields)
        intent=ws/'output/vm-intent.json'
        with intent.open('xb') as stream: stream.write(request_bytes(request))
        out=ws/'output'/('vm-'+attempt); out.mkdir()
        with (out/'request.json').open('xb') as stream: stream.write(request_bytes(request))
        # A persistent global claim also survives host-manager death. An exception
        # deliberately leaves it active and requires explicit audited recovery.
        from .vm_authority import HostSerialGuard
        guard=HostSerialGuard(HOST_SERIAL.with_suffix('.lock'),HOST_SERIAL.with_suffix('.json'))
        identity={k:request[k] for k in ('attempt_id','case_id','round','candidate_hash')}
        transport=SshTransport(self.vm)
        if request['route']['kind'] in ('ectrans','pybigwig'):
            from .vm_resources import host_check, host_snapshot
            resources=host_snapshot()
            with (out/'preclaim-host-resources.json').open('xb') as stream:
                stream.write(request_bytes(resources))
            host_check(resources)
        with guard.claim(identity) as lease:
            raw=transport.execute(request,[(x,pathlib.Path(delivery['dsc']).parent/x['name']) for x in files],out)
            verify_receipt(request,raw,out)
            # Fresh SSH probe is separate from the downloaded terminal snapshot.
            lease.complete(probe=lambda _identity:transport.probe(request),terminal_evidence=out/'receipt.json')
        return _feedback(ws,original,request,raw,out)


def validate_feedback(value,row,config):
    from .platform_rounds import read, evidence_files
    vm=validate_config(config or {})
    ws=pathlib.Path(row['workspace']); final=ws/'independent-final-workspace/output'
    refs=[value['vm_request_evidence'],value['vm_receipt_evidence'],value['agent_exit_evidence']]
    evidence_files(refs)
    if pathlib.Path(refs[2]['path']).resolve()!=(ws/'agent-process-receipt.json').resolve():
        raise ValueError('VM_Agent_exit_binding_changed')
    for ref in refs[:2]:
        if not pathlib.Path(ref['path']).resolve().is_relative_to(final.resolve()):
            raise ValueError('VM_evidence_outside_candidate')
    request=read(refs[0]['path']); raw=read(refs[1]['path']); directory=pathlib.Path(refs[1]['path']).parent
    historical=None
    if config.get('vm_resume',{}).get('manifest_schema')=='buildbench-catalog-resume-manifest-v1':
        historical=config['vm_resume'].get('feedback_contracts',{}).get(row['case_id']+':'+str(row['round']))
    if historical is not None:
        fields=('case_id','round','candidate_hash','dsc_sha256','vm_runner_sha256','route',
                'serial_root','expected_vm_uuid','expected_engine_id')
        if (sha(refs[0]['path'])!=historical.get('request_sha256')
                or any(request.get(k)!=historical.get(k) for k in fields)):
            raise ValueError('VM_historical_feedback_contract_changed')
        expected_vm_sha=historical['vm_runner_sha256'];expected_route=historical['route']
    else:
        expected_vm_sha=config['vm_runner_sha256'];expected_route=vm['routes'][row['case_id']]
    if historical is None and (cid_binding := vm.get('catalog_bindings',{}).get(row['case_id'])):
        if request.get('catalog_binding')!=cid_binding:
            raise ValueError('VM_feedback_catalog_binding_changed')
    if (request.get('vm_runner_sha256')!=expected_vm_sha
            or request.get('route')!=expected_route
            or request.get('serial_root')!=vm['serial_root']
            or request.get('expected_vm_uuid')!=vm['expected_vm_uuid']
            or request.get('expected_engine_id')!=vm['expected_engine_id']
            or request!=read(ws/'independent-final-workspace/output/vm-intent.json')):
        raise ValueError('VM_feedback_freeze_or_intent_changed')
    verify_receipt(request,raw,directory)
    if (request['case_id']!=row['case_id'] or request['round']!=row['round']
            or request['candidate_hash']!=row['delivery']['roundtrip_inventory_sha256']
            or request['dsc_sha256']!=row['delivery']['dsc_sha256']
            or request['source_files']!=delivery_files(row['delivery'])
            or tuple((value['status'],value['phase'],value['actionable']))!=classify(raw)
            or pathlib.Path(value['log_path']).resolve()!=(directory/raw['log']).resolve()):
        raise ValueError('VM_local_feedback_binding_changed')
