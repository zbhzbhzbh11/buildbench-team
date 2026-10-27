"""Explicit adapter to the existing paid-gated VM Experiment and build worker.

Construction and admission are read-only. Only `perform` launches a stage.
Old experiments cannot be attached: a new committed freeze must bind the Batch.
"""
from __future__ import annotations

import copy
import hashlib
import re
from pathlib import Path
import shutil
import time

from . import case_catalog as c, case_batch as batch, build_diagnosis as diagnosis
from . import local_rounds as local, vm_bridge as bridge, vm_experiment as experiment
from . import vm_posix_rounds as posix
from .source import save


def execution_template(batch_run,case_manifest,source_archive,source_tree_proof,selected_case_ids=None):
    """Build a disabled template for a NEW paid freeze, without account/VM IO.

    vm_freeze.create_run performs the existing typed account, price, budget and
    canonical-ledger gates before enabling it. This function cannot enable pay.
    """
    manager=batch.Batch(batch_run);rows=manager.freeze['catalog']['cases'];policy=manager.freeze['policy']
    selected=list(selected_case_ids) if selected_case_ids is not None else [row['case_id'] for row in rows]
    c.need(selected and selected==[row['case_id'] for row in rows if row['case_id'] in selected],
           'catalog_execution_fixed_subset_invalid')
    rows=[row for row in rows if row['case_id'] in selected]
    manifests=c.read(c.plain(case_manifest)).get('cases',[])
    c.need([row.get('case',row).get('case_id') for row in manifests]==selected,'catalog_execution_manifest_identity_mismatch')
    proof=c.read(c.plain(source_tree_proof))
    c.need(proof.get('schema')=='buildbench-original-source-proof-v1' and proof.get('Agent_started') is False
         and proof.get('model_calls')==0 and proof.get('Case_builds')==0
         and [row.get('case_id') for row in proof.get('cases',[])]==selected,'catalog_original_source_proof_required')
    for row,original in zip(rows,proof['cases']):
        c.validate_case(row,policy)
        c.need(c.plain(row['source']['path']).resolve()==c.plain(source_archive).resolve()
             and c.sha(source_archive)==row['source']['sha256'],'catalog_source_archive_scope_mismatch')
        c.need(original.get('original_tree_hash')==row['original_tree_sha256']==c.digest(original.get('source_inventory'))
             and original.get('source_only_extracted') is True and original.get('original_package_built') is False,
               'catalog_original_source_inventory_mismatch')
    config=bridge.template_config();config['case_ids']=selected
    config['vm_runner'].update(execution_enabled=False,paid_enabled=False,
        routes={row['case_id']:copy.deepcopy(row['build']['vm_route']) for row in rows})
    catalog=dict(schema=c.SCHEMA,catalog_id=manager.freeze['catalog']['catalog_id'],cases=copy.deepcopy(rows))
    config['vm_case_catalog']=dict(schema='buildbench-vm-catalog-freeze-v1',catalog=catalog,policy=copy.deepcopy(policy))
    config['vm_case_catalog_sha256']=c.digest(config['vm_case_catalog'])
    config['vm_runner']['catalog_bindings']={cid:c.vm_binding(config,cid) for cid in selected}
    config['vm_runner_sha256']=c.digest(config['vm_runner'])
    config['vm_original_trees']={row['case_id']:row['original_tree_sha256'] for row in rows}
    config['batch_binding']=dict(schema='buildbench-vm-batch-binding-v1',run_id=manager.identity['run_id'],
                                 freeze_sha256=manager.freeze_sha256)
    c.validate_vm_config(config)
    return config


def candidate_from_row(row,config,directory):
    """Reuse production admission, including native POSIX audit; never extract trees."""
    if row.get('posix_archive'):
        delivery=posix.verified_delivery(row,config)
    else:
        from .controlled_runtime import verified_delivery
        delivery=verified_delivery(Path(row['workspace']),row['delivery'])
    quality=row['quality']
    value=dict(case_id=row['case_id'],round=row['round'],original_tree_sha256=row['original_hash'],
        tree_sha256=delivery['roundtrip_inventory_sha256'],modified_paths=quality['changed_paths'],
        net_modified=quality['net_modified'],replay_verified=row['replay'].get('verified') is True,
        policy_status=quality['status'],dsc=batch.ref(Path(delivery['dsc'])),
        source_files=[batch.ref(Path(delivery['dsc']).parent/item['name']) for item in delivery['source_files']])
    if row.get('posix_archive'):
        value['source_archive']=batch.ref(Path(row['posix_archive']['returned']['native_audit']['directory'])/'source-trees.tar')
    proof=Path(directory)/'admission.json'
    batch.once(proof,dict(schema=batch.ADMISSION,candidate=value))
    return {**value,'admission':batch.ref(proof)}


class VMRuntime:
    def __init__(self,vm_run,batch_run):
        self.vm_run=c.plain(Path(vm_run).absolute());self.batch_run=c.plain(Path(batch_run).absolute())
        self.driver=None

    def admit(self,freeze):
        config_path=self.vm_run/'run-config.json'
        c.need(config_path.is_file(),'new_batch_bound_experiment_required')
        config=c.read(c.plain(config_path));identity=c.read(self.batch_run/'identity.json')
        binding=config.get('batch_binding',{})
        c.need(binding==dict(schema='buildbench-vm-batch-binding-v1',run_id=identity['run_id'],
                            freeze_sha256=identity['freeze_sha256']),
               'new_batch_bound_experiment_required')
        c.need('vm_case_catalog' in config,'new_VM_catalog_execution_freeze_required')
        frozen_ids=[row['case_id'] for row in freeze['catalog']['cases']]
        selected=config.get('case_ids',[])
        c.need(selected and selected==[cid for cid in frozen_ids if cid in selected],
               'VM_batch_fixed_case_set_mismatch')
        for row in freeze['catalog']['cases']:
            if row['case_id'] not in selected:continue
            c.need(row['build'].get('vm_route')==config['vm_runner']['routes'].get(row['case_id']),
                   'VM_batch_route_mismatch')
            c.need(row['original_tree_sha256']==config['vm_original_trees'].get(row['case_id']),
                   'VM_batch_original_identity_mismatch')
            c.need(row['source']['sha256']==config.get('source_archive_sha256')
                 and Path(row['source']['path']).resolve()==Path(config['source_archive']).resolve(),
                   'VM_batch_source_archive_requires_its_own_execution_freeze')
        # Full public admission verifies clean committed Runner, Agent/ZIP,
        # frozen inputs, native proof, script/image policy and staging.
        self.driver=experiment.Experiment(self.vm_run)
        c.need(not (self.vm_run/'STOP').exists(),'VM_experiment_STOP_preserved')
        return dict(blocked={cid:'Case_not_in_new_frozen_VM_execution_subset' for cid in frozen_ids if cid not in selected})

    def _rows(self,cid):return self.driver.book()['cases'][cid]

    def _row(self,request):
        return next((row for row in self._rows(request['case_id']) if row['round']==request['round']),None)

    def _ledger(self,row):
        """Observe requests only. Never settle, release or remove reservations."""
        root,intent_path,_=self.driver.paths(row['case_id'],row['round'])
        path=root/'broker-journal.json'
        c.need(path.is_file(),'Agent_broker_journal_missing')
        intent=c.read(c.plain(intent_path));request_path=c.plain(intent['request']['path'])
        c.need(c.sha(request_path)==intent['request']['sha256'],'Agent_journal_request_identity_changed')
        request=c.read(request_path);binding=request['broker']['binding'];config=self.driver.config
        full_binding=dict(binding=binding,runner_git_sha=config['code_commit'],candidate_hash=row['round_start_hash'],
            provider=config['provider'],pricing=config['pricing'],max_output_tokens=config['max_output_tokens'],
            expires_at=intent['expires_at'],refreeze_sha256=config['vm_authority']['refreeze_sha256'])
        journal=c.read(c.plain(path));ledger_path=Path(config['ledger_path'])
        c.need(journal.get('schema')=='evident-vm-broker-journal-v1' and journal.get('binding')==full_binding
             and isinstance(journal.get('requests'),dict),'Agent_journal_binding_mismatch')
        from .vm_authority import host_lock
        with host_lock(str(ledger_path)+'.lock',blocking=True):ledger=c.read(c.plain(ledger_path))
        c.need(ledger.get('schema')=='evident.budget.v1' and isinstance(ledger.get('records'),list),
               'shared_ledger_unknown_format')
        records={record['id']:record for record in ledger['records']}
        c.need(len(records)==len(ledger['records']),'shared_ledger_duplicate_request_identity')
        result=[]
        for request_id,value in journal.get('requests',{}).items():
            c.need(re.fullmatch('[1-9][0-9]{0,18}',request_id) and value.get('request_id')==request_id
                 and value.get('ticket')==hashlib.sha256((binding['session_id']+':'+request_id).encode()).hexdigest()[:32]
                 and value.get('stage')==row['case_id'] and value.get('status') in
                    ('preparing','reserved','sending','received','complete','unknown'),
                   'Agent_journal_request_identity_mismatch')
            record=records.get(value.get('ticket'),{})
            if record:c.need(record.get('stage')==row['case_id'],'Agent_journal_ledger_case_mismatch')
            not_sent=(value.get('status')=='preparing' and value.get('known_not_sent') is True and not record
                and value.get('admission_error') in ('model_budget_insufficient','batch_model_budget_insufficient'))
            result.append(dict(request_id=request_id,ticket=value.get('ticket'),
                journal_status=value.get('status'),ledger_status=record.get('status'),
                status='not_sent' if not_sent else 'settled' if value.get('status')=='complete' and record.get('status')=='settled' else 'unknown',
                admission_error=value.get('admission_error') if not_sent else None,
                required_reservation_cny=value.get('amount_cny') if not_sent else None,
                reservation_cny=record.get('reservation_cny'),cost_cny=record.get('cost_cny')))
        return result

    def _agent_result(self,request,row,directory):
        result=row.get('result',{});process=result.get('agent_process',{})
        completed=(result.get('model_status')=='completed' and result.get('stop_reason')=='model_finish'
                   and process.get('exit_code')==0 and not process.get('watchdog_timeout') and not process.get('cleanup_error'))
        value=dict(schema=batch.RECEIPT,task_id=request['task_id'],binding=c.digest(request),
            stage='agent',state='completed',processes=[],ledger_requests=self._ledger(row),
            exit_code=process.get('exit_code'),agent_status='completed' if completed else 'agent_error',
            original_agent_result=result,original_agent_receipt=row.get('vm_agent_evidence'))
        if completed and row.get('delivery'):
            value['candidate']=candidate_from_row(row,self.driver.config,Path(directory)/'candidate-proof')
        return value

    def _copy_metadata(self,request,row,directory):
        """An acceptance attempt owns a new metadata workspace; old bytes stay put."""
        target=Path(directory)/'acceptance/workspace';source=Path(row['workspace'])
        names=('input/case.json','input/initial-build.log','input/external-history.json',
               'output/trajectory.json','output/local-quality.json','agent-process-receipt.json')
        for name in names:
            src=c.plain(source/name);dst=c.plain(target/name);dst.parent.mkdir(parents=True,exist_ok=True)
            if dst.exists():c.need(dst.read_bytes()==src.read_bytes(),'acceptance_metadata_changed')
            else:shutil.copyfile(src,dst)
        old=row['delivery'];delivery=copy.deepcopy(old)
        dest=target/'output/agent-delivery';dest.mkdir(parents=True,exist_ok=True)
        for item,path in [(None,Path(old['dsc'])),*[(item,Path(old['dsc']).parent/item['name']) for item in old['source_files']]]:
            out=dest/path.name
            if out.exists():c.need(c.sha(out)==c.sha(path),'acceptance_source_changed')
            else:shutil.copyfile(path,out)
        from .vm_link import rebase
        delivery=rebase(delivery,str(source).replace('\\','/'),str(target).replace('\\','/'))
        clone=copy.deepcopy(row);clone.update(workspace=str(target),delivery=delivery,status='delivered')
        clone.pop('validation',None);clone.pop('build_diagnosis',None)
        clone['quality_evidence']=batch.ref(target/'output/local-quality.json')
        final=target/'independent-final-workspace';(final/'input').mkdir(parents=True,exist_ok=True);(final/'output').mkdir(exist_ok=True)
        for name in ('case.json','initial-build.log','external-history.json'):
            out=final/'input'/name;src=target/'input'/name
            if out.exists():c.need(out.read_bytes()==src.read_bytes(),'acceptance_input_changed')
            else:shutil.copyfile(src,out)
        batch.once(final/'input/delivered-source.json',delivery)
        batch.once(Path(directory)/'acceptance-row.json',clone)
        return clone,final

    def _build_result(self,request,directory,clone,feedback):
        config=self.driver.config;ws=Path(clone['workspace']);raw_ref=feedback['vm_receipt_evidence']
        raw=c.read(c.plain(raw_ref['path']));vm_request=c.read(c.plain(feedback['vm_request_evidence']['path']))
        bridge.verify_receipt(vm_request,raw,Path(raw_ref['path']).parent)
        if 'catalog_binding' in vm_request:
            build=vm_request['catalog_binding']['case']['build']
            expected=dict(image_id=build['image_id'],image_platform=build['image_platform'],route=vm_request['route']['kind'],cpu=build['cpu'],
                parameters=build['parameters'],jobs=build['jobs'],timeout_seconds=build['timeout_seconds'],
                script_sha256=build['script']['sha256'],
                dependency_identity=vm_request['catalog_binding']['case']['dependencies']['sha256'],
                candidate_hash=vm_request['candidate_hash'])
            c.need(raw.get('execution_environment')==expected,'build_configuration_mismatch')
        c.need(vm_request['candidate_hash']==request['input_candidate_sha256']
             and vm_request['case_id']==request['case_id'] and vm_request['round']==request['round'],
               'VM_batch_build_identity_mismatch')
        log_path=Path(feedback['log_path']);log=log_path.read_text(encoding='utf-8',errors='replace')
        diagnostic=diagnosis.adapt_legacy(raw,log=log,evidence=[batch.ref(raw_ref['path']),batch.ref(log_path)],identity_matches=True)
        # Preserve all original feedback fields. The additional diagnosis alone
        # controls the new Batch continuation decision.
        value={**feedback,'schema':'evident-local-feedback-v1','feedback_source':local.SOURCE,
            'case_id':clone['case_id'],'round':clone['round'],'dsc_sha256':clone['delivery']['dsc_sha256'],
            'validation_scope':'controlled_local','log_sha256':c.sha(log_path),
            'quality':clone['quality'],'quality_evidence':clone['quality_evidence'],
            'independent_acceptance_after_agent_exit':True,
            'build_evidence':batch.ref(Path(raw_ref['path']).parent/'feedback.json'),
            'launch_evidence':batch.ref(Path(raw_ref['path']).parent/'launch.json')}
        local.validate_feedback(clone,value,config)
        batch.once(ws/'output/local-build-feedback.json',value)
        clone.update(validation=value,build_diagnosis=diagnostic)
        # A new experiment may point its compatibility row to this new attempt.
        # The original delivery/attempt receipts remain independently archived.
        self.driver.persist_row(clone)
        batch.once(Path(directory)/'accepted-row.json',clone)
        execution=raw.get('validator_diagnostics',{}).get('execution',{})
        facts=dict(status=raw.get('status'),returncode=raw.get('returncode'),
            phase=execution.get('stage',raw.get('phase','unknown')),
            launched=execution.get('launched'),reached_real_build=execution.get('reached_real_build'),
            dependency_preflight_passed=raw.get('validator_diagnostics',{}).get('dependency_preflight',{}).get('passed'),
            log_complete=raw.get('log_complete'),receipt_complete=True,identity_matches=True,log=log,
            artifacts_verified=raw.get('validator_result',{}).get('artifact_validation_passed'),
            necessary_checks_passed=(raw.get('check_returncode')==0 and bool(raw.get('artifacts'))
                and raw.get('immutable_case_verified') is True and raw.get('input_verified') is True))
        for key in ('failure_code','command_origin'):
            if key in raw:facts[key]=raw[key]
        artifacts=[batch.ref(Path(feedback['artifact_dir'])/item['name']) for item in feedback['artifacts']]
        return dict(schema=batch.RECEIPT,task_id=request['task_id'],binding=c.digest(request),stage='build',
            state='completed',processes=[],ledger_requests=self._ledger(clone),exit_code=raw['returncode'],
            raw_receipt=batch.ref(raw_ref['path']),log=batch.ref(log_path),facts=facts,artifacts=artifacts,
            environment=copy.deepcopy(request['environment']),observed_environment=raw.get('execution_environment'),
            vm_request=feedback['vm_request_evidence'])

    def perform(self,request,directory):
        c.need(self.driver is not None,'VM_batch_admission_required')
        if request['stage']=='agent':
            prior=[row for row in self._rows(request['case_id']) if row['round']<request['round']]
            row=self.driver.launch(request['case_id'],request['round'],prior)
            return self._agent_result(request,row,directory)
        self.driver.public_admission()
        row=self._row(request);c.need(row is not None,'VM_batch_saved_Agent_round_required')
        clone,final=self._copy_metadata(request,row,directory)
        fields={}
        if request['attempt']>1:
            state=batch.Batch(self.batch_run).case(request['case_id'])
            attempts=state['rounds'][-1]['builds'][:-1]
            previous=[]
            for attempt in attempts:
                receipt=c.read(attempt['receipt']['path']);old=c.read(receipt['vm_request']['path'])
                previous.append(dict(attempt_id=old['attempt_id'],receipt_sha256=receipt['raw_receipt']['sha256']))
            fields['revalidation']=dict(previous_attempts=previous,infrastructure_restored=True)
        builder=bridge.VMBridge(final,self.driver.cases[request['case_id']],self.driver.config['vm_runner'],request_fields=fields)
        feedback=builder(request['input_candidate_sha256'])
        return self._build_result(request,directory,clone,feedback)

    def pending_agent(self,link,agent_request,intent,row,task_request):
        """Read PID/start token, exact task identity and request holds; never launch."""
        code='''import json,pathlib,sys
sys.path.insert(0,sys.argv[1])
from tools.evident_eval.vm_agent import operational_config,Executor,normal,read
from tools.evident_eval.vm_link import digest
from tools.evident_eval.vm_worker import Executor as Probe
request=read(normal(sys.argv[2]));job=normal(sys.argv[3]);config=operational_config(request)
probe=Probe().probe();active_path=normal(request['serial_root'])/'active.json'
active=read(active_path) if active_path.is_file() else {}
bound=(active.get('attempt_id')==request['attempt_id'] and active.get('job_dir')==str(job)
       and active.get('request_sha256')==digest(request))
live=bound and type(active.get('pid')) is int and Executor().process_state(active['pid'])==active.get('process_start_token')
value=dict(schema='buildbench-VM-stage-observation-v1',request_sha256=digest(request),attempt_id=request['attempt_id'],
 vm_uuid=probe.get('vm_uuid'),engine_id=probe.get('engine_id'),processes=probe.get('processes',[]),containers=probe.get('containers',[]),
 state='running' if live else 'unknown',reason='matching_supervisor_alive' if live else 'no_matching_live_supervisor_or_terminal')
if live:value['processes'].append(dict(pid=active['pid'],start_token=active['process_start_token']))
print(json.dumps(value))'''
        import json
        observed=json.loads(link.python(code,agent_request['runner_root'],intent['job']+'/request.json',intent['job'],timeout=60))
        vm=self.driver.config['vm_runner']
        c.need(observed.get('schema')=='buildbench-VM-stage-observation-v1'
             and observed.get('request_sha256')==c.digest(agent_request) and observed.get('attempt_id')==agent_request['attempt_id']
             and observed.get('vm_uuid')==vm['expected_vm_uuid'] and observed.get('engine_id')==vm['expected_engine_id'],
               'VM_pending_observation_binding_mismatch')
        return {**observed,'task_id':task_request['task_id'],'ledger_requests':self._ledger(row)}

    def observe(self,request,directory):
        c.need(self.driver is not None,'VM_batch_admission_required')
        saved=Path(directory)/'receipt.json'
        if saved.is_file():
            value=c.read(c.plain(saved));row=self._row(request)
            c.need(row is not None,'VM_batch_missing_compatibility_round')
            value['ledger_requests']=self._ledger(row)
            # Terminal snapshots alone cannot clear a persistent shared claim.
            if request['stage']=='build':
                vm_request=c.read(value['vm_request']['path']);transport=bridge.SshTransport(self.driver.config['vm_runner'])
                probe=transport.probe(vm_request)
                if probe.processes or probe.containers:return dict(state='running',task_id=request['task_id'],reason='shared_VM_busy')
            else:
                _,intent_path,_=self.driver.paths(request['case_id'],request['round'])
                intent=c.read(intent_path);agent_request=c.read(intent['request']['path'])
                with self.driver.runtime.link(self.driver.config,self.driver.stage) as link:
                    self.driver.runtime.probe(link,agent_request,intent['identity'])
            return value
        if request['stage']=='agent':
            row=self._row(request);root,intent_path,host_job=self.driver.paths(request['case_id'],request['round'])
            if not intent_path.exists():
                if not root.exists() and row is None:
                    return dict(state='not_started',task_id=request['task_id'],verified_not_started=True,processes=[],ledger_requests=[])
                return dict(state='unknown',task_id=request['task_id'],reason='Agent_setup_intent_not_proven')
            intent=c.read(intent_path);agent_request=c.read(intent['request']['path'])
            c.need(c.sha(intent['request']['path'])==intent['request']['sha256'],'VM_batch_Agent_request_changed')
            with self.driver.runtime.link(self.driver.config,self.driver.stage) as link:
                raw=link.receipt(intent['job'])
                if raw is None:
                    return self.pending_agent(link,agent_request,intent,row,request)
                from .vm_link import verify_agent_receipt
                verify_agent_receipt(agent_request,raw)
                self.driver.runtime.recover_guest(link,agent_request,intent['job'])
                self.driver.runtime.probe(link,agent_request,intent['identity'])
                if row and row.get('posix_archive'):
                    posix.verified_delivery(row,self.driver.config)
                elif posix.enabled(self.driver.config,request['case_id']):
                    destination=Path(directory)/('recovered-'+str(time.time_ns()))
                    returned=link.fetch_recovered_archive(intent['job'],destination,agent_request,intent=intent)
                    # Rebind the new metadata workspace only in this new book.
                    row['workspace']=str(destination/'workspace')
                    posix.finalize_round(row,returned,agent_request,
                        [old for old in self._rows(request['case_id']) if old['round']<request['round']],self.driver.config)
                    self.driver.persist_row(row)
                else:
                    # The legacy non-POSIX recovery remains separately qualified.
                    return self._agent_result(request,self.driver.recover(request['case_id'],request['round']),directory)
                self.driver.runtime.guard().recover(intent['identity'],
                    probe=lambda _:self.driver.runtime.probe(link,agent_request,intent['identity']),
                    terminal_evidence=row['vm_agent_evidence']['path'])
            return self._agent_result(request,row,directory)
        clone_path=Path(directory)/'acceptance-row.json'
        if not clone_path.exists():
            return dict(state='not_started',task_id=request['task_id'],verified_not_started=True,processes=[],ledger_requests=[])
        clone=c.read(clone_path);final=Path(clone['workspace'])/'independent-final-workspace'
        if not (final/'output/vm-intent.json').exists():
            return dict(state='not_started',task_id=request['task_id'],verified_not_started=True,processes=[],ledger_requests=[])
        try:
            feedback=bridge.recover_from_run(final,self.driver.cases[request['case_id']],self.vm_run,self.driver.config)
        except (ValueError,OSError,TimeoutError) as error:
            return dict(state='unknown',task_id=request['task_id'],reason=str(error))
        return self._build_result(request,directory,clone,feedback)
