"""One R1 per fixed Case, then archive for independent website acceptance.

The coordinator never invokes a local builder or a website client. Preparation
is free. Real execution requires a separate, hash-bound human authorization.
"""
import argparse
import copy
import json
from pathlib import Path
import shutil
import uuid

from . import case_catalog as c,case_batch as b
from .source import save
from .vm_authority import host_lock

SCHEMA='buildbench-website-r1-experiment-v1'
TERMINAL={'candidate_saved','unchanged','delivery_failed','timeout','agent_error','input_blocked','policy_rejected'}


def _revision_stable(config):
    """Only execution plumbing and same-tariff observation may be refreshed."""
    value=copy.deepcopy(config)
    for key in ('code_commit','website_execution_directory','vm_session_root','vm_runner_inventory',
            'vm_runner_inventory_sha256','pricing_valid_from_utc','pricing_valid_until_utc',
            'effective_funding_observed_cny','shared_remaining_observed_cny'):
        value.pop(key,None)
    value.get('pricing',{}).pop('valid_until',None)
    for key in ('authorization_baseline','authorization_baseline_sha256'):
        value.get('controlled_runtime',{}).pop(key,None)
    for key in ('refreeze_path','refreeze_sha256','account_evidence_path','account_evidence_sha256'):
        value.get('vm_authority',{}).pop(key,None)
    # A fresh read may observe a new disk timestamp while the configured key,
    # account hashes, profile, path, size and permission modes stay identical.
    value.get('vm_authority',{}).get('credential_metadata',{}).pop('vhdx_mtime_ns',None)
    return value


def _require_revision(old,new,authorization):
    require_start(new,authorization)
    c.need(authorization.get('scope')=='runner_or_price_admission_only'
        and isinstance(authorization.get('reason'),str) and authorization['reason'].strip(),
        'R1_configuration_revision_not_authorized')
    c.need(c.digest(_revision_stable(old))==c.digest(_revision_stable(new)),
        'R1_configuration_revision_changes_fixed_experiment')


def _carried_execution(row):
    return {key:row[key] for key in ('case_id','task','delivery_status','actual_Agent_executed',
        'receipt','model_request_states','candidate_archive') if key in row}


def require_start(config,authorization):
    from .vm_authority import _money
    c.need(config.get('schema')==SCHEMA and config.get('experiment_mode',config.get('mode'))=='website_r1'
        and config.get('execution_enabled') is True and isinstance(authorization,dict)
        and authorization.get('explicit_human_start') is True,'website_R1_not_authorized')
    c.need(authorization.get('config_sha256')==c.digest(config)
        and _money(authorization.get('budget_cny'))==_money(config.get('batch_budget_cny'))>0
        and _money(config['batch_budget_cny'])<=_money(config.get('budget_cap_cny',200))
        and _money(config['shared_remaining_observed_cny'])>0,'website_R1_budget_not_authorized')
    c.need(config.get('max_rounds')==1 and config.get('agent_total_seconds')==1200
        and config.get('automatic_feedback_rounds') is False and config.get('local_build_enabled') is False
        and config.get('website_upload_enabled') is False,'website_R1_contract_changed')
    c.need(len(config['case_ids'])==200 and len(set(config['case_ids']))==200,'website_R1_fixed_200_required')
    policy=config.get('website_submission_policy')
    if policy is not None:
        c.need(isinstance(policy,dict) and policy.get('schema')=='buildbench-r1-window-submission-v1'
            and policy.get('mode')=='offpeak_R1_peak_website_batches'
            and policy.get('requires_all_R1_complete') is False,'website_R1_window_policy_changed')
        c.need(authorization.get('website_development_validation_submission') is True,
            'website_R1_website_submission_not_authorized')
    blocked=config.get('input_blocked_case_ids',[])
    c.need(isinstance(blocked,list) and len(set(blocked))==len(blocked)
        and set(blocked)<=set(config['case_ids']),'website_R1_input_blocked_set_invalid')
    inputs=config.get('website_r1_frozen_inputs')
    if inputs is not None:
        c.need(isinstance(inputs,dict) and set(inputs)==set(config['case_ids'])
            and all(isinstance(item,dict) and type(item.get('ready')) is bool for item in inputs.values()),
            'website_R1_frozen_input_readiness_required')
        derived=[cid for cid in config['case_ids'] if inputs[cid]['ready'] is False]
        c.need('input_blocked_case_ids' not in config or set(blocked)==set(derived),'website_R1_input_blocked_set_mismatch')
        blocked=derived
    c.need(not blocked or authorization.get('allow_partial_inputs') is True,'website_R1_partial_input_scope_not_authorized')


class R1Batch:
    def __init__(self,directory):
        self.root=c.plain(Path(directory).absolute());self.freeze=c.read(self.root/'freeze.json');self.sha=c.sha(self.root/'freeze.json')
        self.configuration_revision=None;self.resolved_batch_pause_sha256=None
        paths=sorted((self.root/'config-revisions').glob('*.json'))
        for number,path in enumerate(paths,1):
            c.need(path.name==f'{number:06d}.json','R1_configuration_revision_chain_invalid')
            value=c.read(c.plain(path))
            c.need(value.get('schema')=='buildbench-R1-config-revision-v1'
                and value.get('original_freeze_sha256')==self.sha
                and value.get('parent_config_sha256')==c.digest(self.freeze['config'])
                and value.get('previous_revision_sha256')==self.configuration_revision,
                'R1_configuration_revision_chain_changed')
            _require_revision(self.freeze['config'],value['config'],value['authorization'])
            for cid,state in value['carried_executions'].items():
                c.need(_carried_execution(self.state(cid))==state,'R1_carried_execution_changed')
            self.freeze['config']=value['config'];self.configuration_revision=c.sha(path)
            self.resolved_batch_pause_sha256=value['authorization'].get('resolved_batch_pause_sha256',
                self.resolved_batch_pause_sha256)
    def amend_configuration(self,config,authorization):
        """Append an explicit continuation; never rewrite freeze or replay work."""
        _require_revision(self.freeze['config'],config,authorization)
        with host_lock(self.root/'writer.lock'):
            current=type(self)(self.root)
            c.need(current.configuration_revision==self.configuration_revision,'R1_stale_configuration_revision')
            c.need((self.root/'STOP').is_file(),'R1_configuration_revision_requires_paused_batch')
            pause=self.root/'batch-pause.json'
            if pause.is_file() and c.read(pause).get('reason')=='Agent_environment_error':
                c.need(authorization.get('resolved_batch_pause_sha256')==c.sha(pause),
                    'R1_environment_pause_resolution_required')
            carried={}
            for cid in self.freeze['case_ids']:
                row=self.state(cid)
                if row.get('task'):
                    c.need(row['delivery_status'] in TERMINAL and row.get('receipt')
                        and all(s in ('settled','not_sent') for s in row.get('model_request_states',[])),
                        'R1_configuration_revision_unresolved_intent')
                    c.check_ref(row['receipt'],[str(self.root)])
                    carried[cid]=_carried_execution(row)
                else:
                    c.need(not (self.path(cid)/'intent.json').exists(),
                        'R1_configuration_revision_unresolved_orphan_intent')
            paths=sorted((self.root/'config-revisions').glob('*.json'))
            value=dict(schema='buildbench-R1-config-revision-v1',original_freeze_sha256=self.sha,
                parent_config_sha256=c.digest(self.freeze['config']),previous_revision_sha256=self.configuration_revision,
                config=copy.deepcopy(config),authorization=copy.deepcopy(authorization),carried_executions=carried,
                semantics='same batch and fixed cases; completed executions cannot be replayed')
            b.once(self.root/'config-revisions'/f'{len(paths)+1:06d}.json',value)
        return type(self)(self.root)
    @classmethod
    def create(cls,directory,case_ids,*,simulation=False,config=None):
        directory=c.plain(Path(directory).absolute());c.need(not directory.exists(),'preserve_existing_R1_batch')
        c.need(case_ids and len(set(case_ids))==len(case_ids),'unique_case_ids_required')
        c.need(simulation or (config is not None and case_ids==config['case_ids'] and len(case_ids)==200),'fixed_200_config_required')
        freeze=dict(schema=SCHEMA,mode='website_r1',case_ids=case_ids,simulation=simulation,
            max_rounds=1,config=copy.deepcopy(config),run_id=uuid.uuid4().hex)
        directory.mkdir(parents=True);b.once(directory/'freeze.json',freeze)
        result=cls(directory)
        for cid in case_ids:
            save(result.path(cid)/'state.json',dict(case_id=cid,delivery_status='not_started',task=None,
                local_result='not_run',website_status='not_submitted',actual_Agent_executed=False))
        return result
    def path(self,cid):
        c.need(cid in self.freeze['case_ids'],'case_not_in_frozen_R1_set')
        return self.root/'cases'/c.digest(cid)[:16]
    def state(self,cid):return c.read(self.path(cid)/'state.json')
    def accept(self,row,request,result):
        cid=row['case_id'];folder=self.path(cid)
        c.need(result.get('task_id')==request['task_id'] and result.get('case_id')==cid and result.get('round')==1
            and result.get('binding')==c.digest(request) and result.get('state')=='completed','R1_receipt_identity_mismatch')
        c.need(result.get('delivery_status') in TERMINAL,'unknown_R1_delivery_status')
        c.need(all(state in ('settled','simulated_settled','not_sent') for state in result.get('model_request_states',[])),
            'R1_model_request_state_unknown_preserve_reservations')
        if result.get('batch_pause_reason'):
            # Persist the denied amount before terminal state; a disk fault
            # must not lose the funding pause or consume later Case intents.
            save(self.root/'batch-pause.json',dict(case_id=cid,reason=result['batch_pause_reason'],
                required_reservation_cny=result.get('required_reservation_cny','0'),
                task_id=request['task_id'],scope='pause_unstarted_cases; never replay completed R1'))
        b.once(folder/'receipt.json',result)
        if result['delivery_status']=='candidate_saved':
            candidate=result.get('candidate',{})
            c.need(candidate.get('origin')=='this_R1' and candidate.get('net_modified') is True
                and candidate.get('task_id')==request['task_id'] and candidate.get('case_id')==cid,'R1_candidate_origin_mismatch')
            files=[];names=set()
            for ref in candidate['files']:
                source=c.plain(ref['path']);c.need(source.is_file() and c.sha(source)==ref['sha256'],'R1_candidate_artifact_changed')
                name=source.name;c.need(':' not in name and name!='manifest.json' and name not in names,'portable_archive_name_required')
                names.add(name);files.append(dict(relative=name,bytes=source.stat().st_size,sha256=ref['sha256']))
            c.need(bool(files),'R1_candidate_files_required')
            manifest=dict(schema='buildbench-r1-candidate-archive-v1',candidate=candidate,
                request_sha256=c.digest(request),files=files)
            final=folder/'archive'
            if not final.exists():
                stage=folder/'archive.staging';stage.mkdir(exist_ok=True)
                for ref,item in zip(candidate['files'],files):
                    target=stage/item['relative']
                    if target.exists():c.need(c.sha(target)==item['sha256'],'partial_R1_archive_changed')
                    else:shutil.copyfile(ref['path'],target)
                b.once(stage/'manifest.json',manifest);stage.rename(final)
            c.need(c.read(final/'manifest.json')==manifest,'R1_final_archive_binding_changed')
            for item in files:c.need(c.sha(final/item['relative'])==item['sha256'],'R1_final_archive_bytes_changed')
            row['candidate_archive']=b.ref(final/'manifest.json')
        row.update(delivery_status=result['delivery_status'],actual_Agent_executed=False if self.freeze['simulation'] else result.get('actual_Agent_executed'),
            receipt=b.ref(folder/'receipt.json'),model_request_states=result.get('model_request_states',[]))
        save(folder/'state.json',row)
    def run(self,runtime,*,authorization=None):
        c.need(c.sha(self.root/'freeze.json')==self.sha,'R1_freeze_changed')
        c.need(bool(getattr(runtime,'simulation',False))==self.freeze['simulation'],'simulation_runtime_mismatch')
        if not self.freeze['simulation']:require_start(self.freeze['config'],authorization)
        with host_lock(self.root/'writer.lock'):
            current=type(self)(self.root)
            c.need(current.configuration_revision==self.configuration_revision
                and current.freeze['config']==self.freeze['config'],'R1_stale_configuration_revision')
            for cid in self.freeze['case_ids']:
                row=self.state(cid);folder=self.path(cid)
                if row['delivery_status'] in TERMINAL:continue
                stop_paths=[self.root/'STOP']
                execution=(self.freeze.get('config') or {}).get('website_execution_directory')
                if execution:stop_paths.append(Path(execution)/'STOP')
                if any(path.exists() for path in stop_paths):
                    if not self.freeze['simulation'] and not row.get('task'):
                        row.update(delivery_status='manual_stop',actual_Agent_executed=False)
                        save(folder/'state.json',row)
                    break
                if row.get('task'):
                    request=c.read(folder/'intent.json')
                    try:observed=runtime.observe(request,folder)
                    except Exception as error:
                        row.update(delivery_status='unknown',reason='recovery_observation_failed:'+str(error))
                        save(folder/'state.json',row);break
                    if observed.get('state') in ('running','unknown'):
                        row.update(delivery_status=observed['state'],observation=observed);save(folder/'state.json',row);break
                    c.need(observed.get('state')=='completed','saved_intent_must_not_be_restarted')
                    result=observed['result']
                else:
                    pause=self.root/'batch-pause.json'
                    if (pause.is_file() and c.read(pause).get('reason')=='Agent_environment_error'
                            and self.resolved_batch_pause_sha256!=c.sha(pause)):
                        row.update(delivery_status='pre_start_blocked',reason='unresolved_Agent_environment_error',
                            actual_Agent_executed=False)
                        save(folder/'state.json',row);break
                    if not self.freeze['simulation']:
                        from .model_time_gate import require_case_start,ModelTimeWait
                        try:
                            require_case_start(self.freeze['config'])
                            before=getattr(runtime,'before_start',None)
                            if before is not None:before(cid)
                        except ModelTimeWait as error:
                            row.update(delivery_status='waiting_offpeak',time_gate=error.decision,actual_Agent_executed=False)
                            save(folder/'state.json',row);break
                        except ValueError as error:
                            row.update(delivery_status='pre_start_blocked',reason=str(error),actual_Agent_executed=False)
                            save(folder/'state.json',row);break
                    request=dict(schema='buildbench-website-r1-task-v1',task_id=uuid.uuid4().hex,case_id=cid,round=1,
                        freeze_sha256=self.sha,agent_total_seconds=1200,local_build_enabled=False,
                        config_sha256=c.digest(self.freeze.get('config')),
                        configuration_revision_sha256=self.configuration_revision,
                        historical_fallback_allowed=False,simulation=self.freeze['simulation'])
                    b.once(folder/'intent.json',request);row.update(task=request['task_id'],delivery_status='running')
                    row['actual_Agent_executed']=False if self.freeze['simulation'] else None
                    save(folder/'state.json',row)
                    try:result=runtime.perform(request,folder)
                    except Exception as error:
                        row.update(delivery_status='unknown',reason=str(error));save(folder/'state.json',row);break
                try:self.accept(row,request,result)
                except ValueError as error:
                    row.update(delivery_status='runner_blocked',reason=str(error));save(folder/'state.json',row)
                    break
                except OSError as error:
                    row.update(delivery_status='runner_blocked',reason=str(error));save(folder/'state.json',row)
                    if result.get('batch_pause_reason'):break
                    continue
                if result.get('batch_pause_reason'):
                    break
        return self.export()
    def export(self):
        executed=[self.state(cid)['actual_Agent_executed'] for cid in self.freeze['case_ids']]
        actual=True if any(item is True for item in executed) else None if any(item is None for item in executed) else False
        return dict(schema='buildbench-website-r1-export-v1',experiment_kind='simulation' if self.freeze['simulation'] else 'website_r1',
            run_id=self.freeze['run_id'],freeze_sha256=self.sha,fixed_case_ids=self.freeze['case_ids'],
            configuration_revision_sha256=self.configuration_revision,
            fixed_denominator=len(self.freeze['case_ids']),max_rounds=1,actual_Agent_executed=actual,
            cases=[self.state(cid) for cid in self.freeze['case_ids']],semantics='execution_facts_only_no_scores')

    def compat_export(self):
        value=self.export();cases=[]
        statuses=dict(candidate_saved='ready',not_started='ready',delivery_failed='no_legal_delivery',
            waiting_offpeak='ready',manual_stop='ready',pre_start_blocked='runner_blocked',
            timeout='agent_error',input_blocked='runner_blocked',unknown='undetermined',policy_rejected='policy_rejected',
            unchanged='unchanged',agent_error='agent_error',runner_blocked='runner_blocked',running='running')
        for row in value['cases']:
            rounds=[]
            if row['task'] is not None:
                request=c.read(self.path(row['case_id'])/'intent.json')
                receipt=c.read(row['receipt']['path']) if row.get('receipt') else {}
                rounds=[dict(round=1,agent=dict(request=request,receipt=row.get('receipt')),
                    candidate=receipt.get('candidate',dict(available=False)),builds=[])]
            cases.append(dict(schema='buildbench-case-state-v1',case_id=row['case_id'],freeze_sha256=self.sha,
                state=statuses[row['delivery_status']],configuration_status='configuration_checked',
                rounds=rounds,
                delivery_status=row['delivery_status'],local_result=row['local_result'],website_status=row['website_status'],
                actual_Agent_executed=row['actual_Agent_executed'],candidate_archive=row.get('candidate_archive')))
        return dict(schema='buildbench-runner-export-v1',run_id=value['run_id'],freeze_sha256=self.sha,
            fixed_case_ids=value['fixed_case_ids'],experiment_kind=value['experiment_kind'],agent_executed=value['actual_Agent_executed'],
            cases=cases,semantics='execution_facts_and_diagnostics_only',website_submission='not_started',
            source_protocol='buildbench-website-r1-export-v1',max_rounds=1)


def make_website_bundle(batch,case_ids,target,*,suite_id):
    """Offline packaging only. No upload or substitute-original path exists."""
    from .source import make_bundle
    c.need(batch.freeze['simulation'] is False,'simulation_is_not_a_submission_candidate')
    c.need(case_ids and len(set(case_ids))==len(case_ids),'unique_submission_subset_required')
    c.need(set(case_ids)<=set(batch.freeze['case_ids']),'submission_outside_frozen_R1_set')
    exports=[]
    for cid in case_ids:
        row=batch.state(cid);c.need(row['delivery_status']=='candidate_saved','this_R1_candidate_required')
        c.need(row.get('website_status','not_submitted')=='not_submitted',
            'R1_candidate_submission_requires_reconciliation')
        for key in ('candidate_archive','receipt'):
            c.need(c.sha(c.plain(row[key]['path']))==row[key]['sha256'],'R1_saved_'+key+'_changed')
        manifest=c.read(c.plain(row['candidate_archive']['path']));candidate=manifest['candidate']
        c.need(candidate['origin']=='this_R1' and candidate['net_modified'] is True and candidate['case_id']==cid,
            'original_or_historical_fallback_forbidden')
        receipt=c.read(row['receipt']['path']);c.need(receipt['candidate']==candidate,'R1_candidate_receipt_changed')
        audit=candidate['delivery'];c.need(audit['status']=='verified' and audit.get('source_origin')!='original','verified_R1_source_delivery_required')
        dsc=Path(audit['dsc']);c.need(c.sha(dsc)==audit['dsc_sha256'],'R1_DSC_changed_before_packaging')
        for item in audit['source_files']:
            path=c.plain(dsc.parent/item['name']);c.need(path.stat().st_size==item['bytes'] and c.sha(path)==item['sha256'],'R1_DSC_attachment_changed')
        exports.append((cid,audit))
    return make_bundle(exports,target,suite_id=suite_id)


class SimulatedRuntime:
    simulation=True
    def __init__(self,directory,outcomes=None):
        self.root=Path(directory);self.root.mkdir(parents=True,exist_ok=True);self.calls=[];self.outcomes=outcomes or {};self.records={}
        path=self.root/'temporary-ledger.json'
        if path.exists():c.need(c.read(path).get('schema')=='isolated-simulation-ledger-v1','simulation_ledger_schema_changed')
        else:save(path,dict(schema='isolated-simulation-ledger-v1',records=[],production=False))
    def observe(self,request,directory):
        path=self.root/request['task_id']/'result.json'
        return dict(state='completed',result=c.read(path)) if path.exists() else dict(state='unknown')
    def perform(self,request,directory):
        self.calls.append(request['case_id']);folder=self.root/request['task_id'];folder.mkdir()
        status=self.outcomes.get(request['case_id'],'candidate_saved')
        path=self.root/'temporary-ledger.json';ledger=c.read(path)
        c.need(not any(row['id']==request['task_id'] for row in ledger['records']),'simulated_model_request_already_exists')
        ledger['records'].append(dict(id=request['task_id'],case_id=request['case_id'],status='simulated_settled',
            model='isolated_deterministic_fixture',actual_paid_requests=0,actual_cost_cny=0))
        save(path,ledger)
        result=dict(schema='buildbench-r1-simulated-receipt-v1',task_id=request['task_id'],case_id=request['case_id'],round=1,
            binding=c.digest(request),state='completed',delivery_status=status,model_request_states=['simulated_settled'])
        if status=='candidate_saved':
            payload=folder/'source-trees.tar';payload.write_bytes(b'ISOLATED SYNTHETIC FIXTURE '+request['case_id'].encode())
            result['candidate']=dict(origin='this_R1',net_modified=True,case_id=request['case_id'],task_id=request['task_id'],files=[b.ref(payload)])
        b.once(folder/'result.json',result);return result


def main():
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest='action',required=True)
    item=sub.add_parser('status');item.add_argument('directory')
    item=sub.add_parser('run');item.add_argument('directory');item.add_argument('--authorization',required=True)
    args=parser.parse_args();batch=R1Batch(args.directory)
    if args.action=='run':
        authorization=c.read(args.authorization);require_start(batch.freeze['config'],authorization)
        from .website_r1_vm import Runtime
        value=batch.run(Runtime(args.directory,batch.freeze['config']),authorization=authorization)
    else:value=batch.export()
    print(json.dumps(value,ensure_ascii=False))

if __name__=='__main__':main()
