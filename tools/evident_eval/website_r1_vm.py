"""Source-only admission around the existing frozen VM Agent/broker driver."""
import copy
import ipaddress
import json
from pathlib import Path
import re

from . import case_catalog as c,case_batch as b,vm_bridge as bridge,vm_experiment as ex,vm_posix_rounds as posix
from .source import save,sha
from .website_r1 import require_start,SCHEMA


def disabled_template(case_ids,*,agent_identity=None):
    config=bridge.template_config();config.update(schema=SCHEMA,mode='development',experiment_mode='website_r1',external_max_rounds=1,
        case_ids=list(case_ids),website_fixed_case_ids_sha256=c.digest(case_ids),website_r1_frozen_inputs={},
        agent_source_commit='42b3326893e0652e641293b78d571880548af097',max_build_attempts=0,
        max_tool_rounds_per_attempt=30,max_output_tokens=16000,timeout_seconds=180,transport_retries=2,
        local_build_enabled=False,automatic_feedback_rounds=False,website_upload_enabled=False,
        execution_enabled=False,max_rounds=1,agent_total_seconds=1200,batch_budget_cny=None)
    config['vm_runner']['routes']={cid:dict(kind='website-r1-agent',source_return_mode='posix_archive_v1') for cid in case_ids}
    config['vm_runner']['paid_enabled']=False
    if agent_identity is not None:
        from .website_r1_agent import freeze_fields
        config.update(freeze_fields(agent_identity))
    config['vm_runner_sha256']=bridge.request_digest(config['vm_runner']);return config


def validate_config(config):
    ids=config.get('case_ids',[]);vm=config.get('vm_runner',{});control=config.get('controlled_runtime',{})
    c.need(config.get('experiment_mode')=='website_r1' and len(ids)==200 and len(set(ids))==200
        and all(isinstance(cid,str) and re.fullmatch('[a-z0-9][a-z0-9_-]*',cid) for cid in ids)
        and c.digest(ids)==config.get('website_fixed_case_ids_sha256')
        and config.get('external_max_rounds')==1 and config.get('max_build_attempts')==0
        and config.get('local_build_enabled') is False and config.get('automatic_feedback_rounds') is False
        and config.get('website_upload_enabled') is False,'website_R1_frozen_contract_changed')
    from .website_r1_agent import validate as validate_agent,validate_input_log,ORIGINAL_LOG_VERSIONS
    agent=validate_agent(config)
    c.need(vm.get('expected_vm_uuid')==bridge.VM_UUID and vm.get('expected_engine_id')==bridge.ENGINE
        and vm.get('remote_root')==bridge.REMOTE and vm.get('serial_root')==bridge.REMOTE+'-serial'
        and control.get('delivery_policy')=='after_delivery' and control.get('agent_total_seconds')==1200
        and control.get('feedback_factory')==bridge.FACTORY,'website_R1_environment_or_controls_changed')
    ssh=vm.get('ssh',{});address=ipaddress.IPv4Address(ssh.get('host',''))
    c.need(address.is_private and not address.is_loopback and ssh.get('port')==22 and ssh.get('user')=='bbvalidator'
        and ssh.get('host_key_sha256')==bridge.FINGERPRINT,'website_R1_SSH_identity_changed')
    c.need(vm.get('routes')=={cid:dict(kind='website-r1-agent',source_return_mode='posix_archive_v1') for cid in ids}
        and config.get('vm_runner_sha256')==bridge.request_digest(vm),'website_R1_source_only_routes_changed')
    if vm.get('execution_enabled') is True:
        inputs=config.get('website_r1_frozen_inputs',{})
        c.need(set(inputs)==set(ids) and config.get('provider')==dict(name='deepseek',model='deepseek-flash',protocol='responses',endpoint='https://api.deepseek.com/responses'),
            'website_R1_source_or_model_binding_missing')
        for cid,item in inputs.items():
            if agent['version'] in ORIGINAL_LOG_VERSIONS:validate_input_log(item,config)
            c.need(re.fullmatch('[0-9a-f]{64}',item.get('source_archive_sha256','')) and re.fullmatch('[0-9a-f]{64}',item.get('initial_log_sha256','')),
                'website_R1_input_identity_missing')
            c.need((item.get('ready') is False and item.get('blocking_reason')) or (
                item.get('ready') is True and item.get('tree_sha256')==config.get('vm_original_trees',{}).get(cid)
                and re.fullmatch('[0-9a-f]{64}',item.get('native_proof_sha256',''))),'website_R1_native_source_proof_required')
        if any(item.get('ready') for item in inputs.values()):
            environment=config.get('website_agent_environment',{})
            c.need(environment.get('kind')=='native_linux_VM' and environment.get('python_path','').startswith('/usr/bin/python')
                and re.fullmatch('[0-9a-f]{64}',environment.get('python_sha256',''))
                and environment.get('python_version') and environment.get('machine')=='x86_64','website_R1_Agent_environment_required')
    return vm


def execution_template(draft,case_manifest,source_archive,source_tree_proof):
    """Explicit NEW paid freeze only; missing local build recipes are irrelevant."""
    from .vm_freeze import SOURCE_ARCHIVE_SHA256
    config=copy.deepcopy(draft);validate_config(config)
    c.need(config.get('execution_enabled') is False and config['vm_runner']['execution_enabled'] is False
        and config['vm_runner']['paid_enabled'] is False,'website_R1_disabled_draft_required')
    c.need(sha(source_archive)==SOURCE_ARCHIVE_SHA256,'website_R1_official_source_ZIP_changed')
    import zipfile
    with zipfile.ZipFile(source_archive) as archive:
        official=json.loads(archive.read('buildbench-development-cases-v0.1/manifest.json'))
        c.need([row['case_id'] for row in official['cases']]==config['case_ids'],'website_R1_exact_official_200_required')
    proof=c.read(source_tree_proof);cases=c.read(case_manifest)['cases'];ids=config['case_ids']
    c.need(proof.get('schema')=='buildbench-website-r1-originals-v1' and proof.get('Agent_executed') is False
        and proof.get('model_calls')==0 and [row['case_id'] for row in proof['cases']]==ids
        and [row['case_id'] for row in cases]==ids,'website_R1_original_200_identity_changed')
    bindings=config['website_r1_frozen_inputs'];c.need(set(bindings)==set(ids),'website_R1_all_input_bindings_required')
    for metadata,row in zip(cases,proof['cases']):
        cid=row['case_id'];item=bindings[cid]
        c.need(c.digest(metadata)==item['case_metadata_sha256'] and row['source_archive_sha256']==item['source_archive_sha256']
            and row['initial_log_sha256']==item['initial_log_sha256'],'website_R1_original_input_binding_changed')
        if item['ready']:
            source=c.read(c.plain(item['native_proof']['path']));c.need(sha(item['native_proof']['path'])==item['native_proof_sha256']
                and source['case_id']==cid and source['input_archive_sha256']==item['source_archive_sha256']
                and source['tree_sha256']==c.digest(source['source_inventory'])==item['tree_sha256']
                and source['type_link_mode_roundtrip_verified'] is True and source['Agent_executed'] is False
                and source['Case_builds']==0,'website_R1_native_proof_changed')
    config['vm_original_trees']={cid:bindings[cid].get('tree_sha256','0'*64) for cid in ids}
    return config


def stage_execution(directory):
    """Free staging of a NEW freeze; does not launch the Agent or a broker."""
    from .vm_authority import HostSerialGuard,host_lock
    from .vm_freeze import REPO
    directory=Path(directory).absolute();config=c.read(directory/'run-config.json');validate_config(config)
    stage=dict(remote_root=config['vm_session_root'],runner_root=config['vm_session_root']+'/staged/runner',
        config_sha256=sha(directory/'run-config.json'),runner_files=config['vm_runner_inventory'])
    guard=HostSerialGuard()
    with host_lock(guard.lock_path),ex.VMLink(config['vm_runner'],stage['remote_root']) as link:
        c.need(guard._state()['active'] is None,'shared_VM_claim_active_no_staging')
        link.prepare()
        for item in stage['runner_files']:link.put(REPO/item['path'],'staged/runner/'+item['path'],item['sha256'])
        for name,field in (('agent_package','package_sha256'),('source_archive','source_archive_sha256'),('case_manifest','case_manifest_sha256')):
            path=link.put(config[name],'staged/data/'+name+Path(config[name]).suffix,config[field])
            stage[name]=dict(path=path,sha256=config[field])
        stage['config_path']=link.put(directory/'run-config.json','staged/data/config.json',stage['config_sha256'])
        b.once(directory/'vm-staging.json',stage)
    return stage


def delivery_status(raw):
    process=raw.get('agent_process',{});result=raw.get('result',{})
    if process.get('watchdog_timeout'):return 'timeout'
    if (process.get('exit_code')!=0 or process.get('cleanup_error') is not None
            or result.get('model_status')!='completed' or result.get('stop_reason')!='model_finish'):return 'agent_error'
    if raw.get('original_inventory')==raw.get('candidate_inventory'):return 'unchanged'
    return 'candidate_saved' if raw.get('delivery',{}).get('status')=='verified' else 'delivery_failed'


class WebsiteLink(ex.VMLink):
    def fetch_new_archive(self,job,destination,request,*,claim):
        raw=self.receipt(job)
        if raw and delivery_status(raw) in ('candidate_saved','unchanged') and raw.get('delivery',{}).get('status')=='verified':
            return super().fetch_new_archive(job,destination,request,claim=claim)
        authorization=getattr(self,'_new_episode_claims',{}).pop(job,None)
        c.need(authorization==(ex.digest(request),claim),'website_R1_started_claim_required')
        ex.verify_agent_receipt(request,raw);self._export_job_archive(job,raw,read_only=False)
        return self.fetch_archive(job,destination,request)


class Driver(ex.Experiment):
    def __init__(self,directory):
        self.run_dir=Path(directory).absolute();self.config=c.read(self.run_dir/'run-config.json');self.runtime=ex.Runtime()
        self.cases={row['case_id']:row for row in c.read(self.config['case_manifest'])['cases']}
        self.stage=c.read(self.run_dir/'vm-staging.json');self.public_admission()
        if not (self.run_dir/'local-rounds.json').exists():
            b.once(self.run_dir/'local-rounds.json',dict(cases={cid:[] for cid in self.config['case_ids']}))
    def public_admission(self):
        validate_config(self.config)
        c.need(list(self.cases)==self.config['case_ids'],'website_R1_Case_manifest_changed')
        for item in self.config['website_r1_frozen_inputs'].values():
            if item['ready']:c.check_ref(item['native_proof'],self.config['website_allowed_roots'])
        self.stage=c.read(self.run_dir/'vm-staging.json')
        self.stage['config_sha256']=ex.validate_staging(self.run_dir,self.config,self.stage)
        ex.platform.require_smoke(self.config);ex.platform.require_log_audit(self.config)
    def book(self):return c.read(self.run_dir/'local-rounds.json')
    def paths(self,cid,number):
        c.need(cid in self.config['case_ids'] and number==1,'website_R1_no_second_round')
        root=self.run_dir/'vm-agent'/c.digest(cid)[:16]/'r1';return root,root/'intent.json',root/'download'
    def launch(self,cid,number,prior):
        c.need(number==1 and prior==[] and not self.book()['cases'][cid],'website_R1_already_consumed')
        return super().launch(cid,number,prior)
    def finalize(self,row,workspace,raw,imported,prior,*,request=None):
        process=raw['agent_process'];result=raw['result']
        status=delivery_status(raw)
        if status=='candidate_saved':
            posix.finalize_round(row,imported,request,prior,self.config)
            self.persist_row(row);return row
        row.update(status=status,result=result,vm_agent_evidence=imported['receipt'])
        row['vm_host_import']=imported;self.persist_row(row);return row


class VMRuntime(ex.Runtime):
    def link(self,config,stage):return WebsiteLink(config['vm_runner'],stage['remote_root'])


class Runtime:
    simulation=False
    def __init__(self,directory,config):
        self.batch_directory=Path(directory)
        self.config=config;self.driver=Driver(config['website_execution_directory']);self.driver.runtime=VMRuntime()
        c.need(self.driver.config==config,'website_R1_execution_config_changed')
    def convert(self,request,row):
        from .case_batch_vm import VMRuntime as BatchVM
        helper=object.__new__(BatchVM);helper.driver=self.driver
        ledger=helper._ledger(row);status=row['status']
        mapped={'delivered':'candidate_saved','unchanged':'unchanged','timeout':'timeout','delivery_failed':'delivery_failed',
            'quality_rejected':'policy_rejected','quality_failed':'policy_rejected'}
        value=dict(schema='buildbench-r1-VM-delivery-receipt-v1',task_id=request['task_id'],case_id=request['case_id'],round=1,
            binding=c.digest(request),state='completed',delivery_status=mapped.get(status,'agent_error'),actual_Agent_executed=True,
            model_request_states=[item['status'] for item in ledger],raw_Agent_receipt=row.get('vm_agent_evidence'))
        denied=[item for item in ledger if item['status']=='not_sent']
        if row.get('result',{}).get('model_status')=='environment_error':
            value['batch_pause_reason']='Agent_environment_error'
        if denied:
            from .vm_authority import _money
            value.update(batch_pause_reason='model_budget_insufficient',
                required_reservation_cny=str(max(_money(item['required_reservation_cny']) for item in denied)))
        if value['delivery_status']=='candidate_saved':
            posix.verified_delivery(row,self.config)
            returned=row['posix_archive']['returned'];archive=Path(returned['native_audit']['directory'])/'source-trees.tar'
            value['candidate']=dict(origin='this_R1',net_modified=True,task_id=request['task_id'],case_id=request['case_id'],
                tree_sha256=row['delivery']['roundtrip_inventory_sha256'],files=[b.ref(archive)],
                admission=row['posix_archive'],delivery=row['delivery'])
        return value
    def perform(self,request,directory):
        cid=request['case_id'];item=self.config['website_r1_frozen_inputs'][cid]
        try:self.before_start(cid)
        except ValueError as error:
            return dict(task_id=request['task_id'],case_id=cid,round=1,binding=c.digest(request),state='completed',
                delivery_status='input_blocked',actual_Agent_executed=False,model_request_states=[],reason='pre_Agent_price_gate:'+str(error))
        if not item['ready']:
            return dict(task_id=request['task_id'],case_id=cid,round=1,binding=c.digest(request),state='completed',
                delivery_status='input_blocked',actual_Agent_executed=False,model_request_states=[],reason=item['blocking_reason'])
        return self.convert(request,self.driver.launch(cid,1,[]))
    def before_start(self,cid):
        ex.platform.require_price_window(self.config,1200)
        from . import vm_authority as authority
        credential=self.driver.runtime.credentials(self.config)
        try:
            live=self.driver.runtime.live_account(self.config,credential,self.driver.run_dir)
            headroom=authority.HostLedger(self.config,live_account=live).funding_headroom()
        finally:credential=b''
        pricing=self.config['pricing']
        minimum=(authority.D(8192)*authority._money(pricing['uncached_input_cny_per_m'])
            +authority.D(self.config['max_output_tokens'])*authority._money(pricing['output_cny_per_m']))/1000000
        pause=self.batch_directory/'batch-pause.json'
        if pause.is_file():minimum=max(minimum,authority._money(c.read(pause).get('required_reservation_cny','0')))
        c.need(authority._money(headroom['available_cny'])>=minimum>0,'website_R1_funding_wait:'+str(headroom))
    def observe(self,request,directory):
        cid=request['case_id'];rows=self.driver.book()['cases'][cid]
        if not rows:return dict(state='unknown',reason='no_VM_row_for_saved_intent_do_not_replay')
        row=rows[0]
        if row['status']!='running':return dict(state='completed',result=self.convert(request,row))
        root,intent_path,download=self.driver.paths(cid,1);intent=c.read(intent_path);vm_request=c.read(intent['request']['path'])
        with self.driver.runtime.link(self.config,self.driver.stage) as link:
            raw=link.receipt(intent['job'])
            if raw is None:return dict(state='unknown',reason='guest_terminal_not_proven_no_replay')
            ex.verify_agent_receipt(vm_request,raw);self.driver.runtime.recover_guest(link,vm_request,intent['job'])
            if delivery_status(raw) in ('candidate_saved','unchanged') and raw.get('delivery',{}).get('status')=='verified':
                returned=link.fetch_recovered_archive(intent['job'],download,vm_request,intent=intent)
            else:
                link._export_job_archive(intent['job'],raw,read_only=False);returned=link.fetch_archive(intent['job'],download,vm_request)
            self.driver.runtime.guard().recover(intent['identity'],probe=lambda i:self.driver.runtime.probe(link,vm_request,i),
                terminal_evidence=Path(returned['receipt']['path']))
            row=self.driver.finalize(row,download/'workspace',raw,returned,[],request=vm_request)
        return dict(state='completed',result=self.convert(request,row))
