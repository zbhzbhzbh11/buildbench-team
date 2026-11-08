"""Read-only proof checks for unstarted old-route input preparation recovery.

No claim, reservation, subprocess, model or filesystem mutation is performed.
The original execution and all unknown Native rows remain untouched.
"""
from pathlib import Path
import os,re
from tools.evident_eval import case_batch as b,case_catalog as c

SCHEMA='buildbench-old-route-prepared-input-recoveries-v1'
PROOF_SCHEMA='buildbench-old-route-prepared-input-case-recovery-v1'
AGENT_FILES=('process-intent.json','process-start-v2.json','process-exit.json','agent-result.json','console.log')

def _checked(reference,roots):
    path=c.check_ref(reference,roots);value=c.read(path)
    c.need(b.ref(path)==reference,'input_recovery_reference_changed')
    return value

def _dead(identity):
    try:
        c.need(type(identity['pid']) is int and identity['pid']>0 and type(identity['proc_start_ticks']) is int
            and identity['proc_start_ticks']>0 and isinstance(identity['boot_id'],str) and identity['boot_id'],
            'input_recovery_worker_identity_invalid')
        path=Path('/proc')/str(identity['pid'])
        fields=(path/'stat').read_text().rsplit(')',1)[1].split()
        same=int(fields[19])==identity['proc_start_ticks'] and Path('/proc/sys/kernel/random/boot_id').read_text().strip()==identity['boot_id']
        return not same or fields[0] in ('Z','X')
    except FileNotFoundError:return True
    except (OSError,ValueError,KeyError,IndexError):return False

def _local_checked(reference):
    path=c.plain(Path(reference['path']))
    c.need(b.ref(path)==reference,'input_recovery_scope_reference_changed')
    return c.read(path)


def _scope_state(allowed,native_state=None):
    c.need(allowed and allowed[0] is not None,'input_recovery_scope_unconfirmed')
    policy=_local_checked(allowed[0])
    state=native_state if native_state is not None else c.read(c.plain(Path(policy['authority_lock']).with_name('authority.json')))
    return policy,state


def _live_scope_worker(directory,proof,allowed,native_state=None):
    """Read-only sibling observation needs a live exact claim or launch envelope."""
    process_path=directory/'worker-process.json'
    if not process_path.is_file():return False
    process=c.read(c.plain(process_path))
    if (process.get('schema')!='buildbench-old-route-worker-process-v1'
        or process.get('case_id')!=proof['case_id'] or _dead(process)):return False
    policy,state=_scope_state(allowed,native_state)
    request=_local_checked(proof['stage_request'])
    for registration in state.get('old_route_groups',{}).values():
        if registration.get('group_authorization') not in allowed:continue
        for entry in registration.get('claims',{}).values():
            claim=entry.get('claim',{})
            if (entry.get('status')=='active' and claim.get('stage_request')==request
                and claim.get('case_id')==proof['case_id']
                and all(claim.get('worker',{}).get(k)==process.get(k) for k in ('pid','proc_start_ticks','boot_id'))
                and _local_checked(entry['claim_ref'])==claim):return True
    # Before claim, bind the original parent's exact argv and scheduler receipt.
    intent_path=directory/'worker-process-intent.json'
    if not intent_path.is_file():return False
    intent=c.read(c.plain(intent_path));argv=intent.get('argv')
    if (intent.get('case_id')!=proof['case_id'] or intent.get('automatic_replay') is not False
        or not isinstance(argv,list)):return False
    def argument(name):return argv[argv.index(name)+1]
    try:
        actual=(Path('/proc')/str(process['pid'])/'cmdline').read_bytes().rstrip(b'\0').split(b'\0')
        if [x.decode('utf-8') for x in actual]!=argv or argument('--case')!=proof['case_id']:return False
        launch_path=c.plain(Path(argument('--launch')));launch_ref=b.ref(launch_path)
        if launch_ref['sha256']!=argument('--expected-launch-sha256'):return False
        launch=c.read(launch_path)
        if launch.get('group_authorization') not in allowed:return False
        admission_path=c.plain(Path(argument('--scheduler-admission')));admission_ref=b.ref(admission_path)
        if admission_ref['sha256']!=argument('--expected-scheduler-sha256'):return False
        admission=c.read(admission_path);scheduler=admission.get('scheduler',{})
        if admission.get('group_authorization')!=launch['group_authorization'] or _dead(scheduler):return False
        fields=(Path('/proc')/str(process['pid'])/'stat').read_text().rsplit(')',1)[1].split()
        return int(fields[1])==scheduler['pid']
    except (OSError,ValueError,IndexError,KeyError,UnicodeError):return False


def destination_state(directory,proof,group_ref=None,*,for_execute=False,native_state=None):
    """Permit the new parent's worker envelope, never replay a partial workspace."""
    directory=c.plain(Path(directory));output=directory/'workspace/output'
    if not directory.exists():return 'new'
    result=directory/'old-route-execution.json'
    if result.exists():
        allowed=group_ref if isinstance(group_ref,(list,tuple)) else [group_ref]
        try:value=c.read(result)
        except (OSError,ValueError):
            # A bound live sibling can be in its one-time fsync publication.
            # This is observation only; a worker cannot replay a partial result.
            c.need(not for_execute and _live_scope_worker(directory,proof,allowed,native_state),
                'input_recovery_partial_result_unconfirmed')
            return 'active_worker_observe_only'
        c.need(value.get('case_id')==proof['case_id'] and value.get('recovery_proof')==proof['_reference']
            and all(value.get(k)==proof[k] for k in ('config_sha256','freeze_sha256'))
            and (group_ref is None or value.get('group_ref') in allowed),'input_recovery_existing_result_identity_changed')
        if 'task_id' not in value and 'request_sha256' not in value:
            c.need(value.get('schema')=='buildbench-old-route-execution-v1' and value.get('status')==value.get('kind')=='inputblocked'
                and value.get('actual_Agent_executed') is False and value.get('failed_phase')=='prepare'
                and value.get('claim_ref') is None and not any((output/n).exists() for n in AGENT_FILES)
                and not (directory/'old-route-archive.json').exists(),'input_recovery_failed_preparation_unconfirmed')
            error_ref=value.get('error');c.need(error_ref is not None and Path(error_ref['path']).parent==directory,
                'input_recovery_failed_preparation_error_missing')
            error=_local_checked(error_ref)
            c.need(error.get('schema')=='buildbench-old-route-worker-error-v1' and error.get('phase')=='prepare'
                and all(error.get(k)==value.get(k) for k in ('case_id','config_sha256','freeze_sha256','group_ref','recovery_proof')),
                'input_recovery_failed_preparation_error_changed')
            policy,state=_scope_state(allowed,native_state)
            _native_zero(state,policy,_local_checked(proof['stage_request']))
            return 'failed_preparation_observe_only'
        c.need(all(value.get(k)==proof[k] for k in ('task_id','request_sha256')),'input_recovery_existing_result_identity_changed')
        return 'completed_observe_only'
    if any((output/name).exists() for name in AGENT_FILES):
        c.need(not for_execute,'input_recovery_existing_Agent_intent_no_replay')
        if not (output/'process-intent.json').is_file():
            allowed=group_ref if isinstance(group_ref,(list,tuple)) else [group_ref]
            c.need(_live_scope_worker(directory,proof,allowed,native_state),'input_recovery_partial_Agent_evidence_unconfirmed')
            return 'active_worker_observe_only'
        intent=c.read(c.plain(output/'process-intent.json'))
        c.need(intent.get('task_id')==proof['task_id'] and intent.get('request_sha256')==proof['request_sha256'],
            'input_recovery_existing_Agent_identity_changed')
        return 'started_observe_only'
    allowed={'worker-process-intent.json','worker-process.json','worker-exit.json','worker-console.log','worker.lock'}
    entries={p.name for p in directory.iterdir()}
    if 'workspace' in entries and not for_execute:
        # A sibling's live, fingerprint-bound new worker can be between prepare
        # and process intent. It is observable; execute still refuses a replay.
        groups=group_ref if isinstance(group_ref,(list,tuple)) else [group_ref]
        if _live_scope_worker(directory,proof,groups,native_state):return 'active_worker_observe_only'
    c.need(entries<=allowed,'input_recovery_partial_or_existing_directory_no_replay')
    for name in ('worker-process-intent.json','worker-process.json','worker-exit.json'):
        if name in entries:
            value=c.read(c.plain(directory/name));c.need(value.get('case_id')==proof['case_id'],
                'input_recovery_existing_worker_identity_changed')
    return 'worker_envelope'

def _native_zero(state,policy,request,*,allowed_group_refs=(),destination=None):
    # Native75 ReleaseBudget.__init__ selects STATE_V2 for the incremental
    # authority; STATE_V1 is the separate legacy-project-gate mode. Old-route
    # recovery must not infer compatibility with that legacy mode or an unknown
    # future schema. Retain exact authorization/owner/handoff identities.
    c.need(state.get('schema')=='evidence-release-budget-state-v2'
        and state.get('authority_id')==policy['authority_id']
        and isinstance(policy.get('native_authorization_sha256'),str)
        and re.fullmatch('[0-9a-f]{64}',policy['native_authorization_sha256']) is not None
        and state.get('authorization_sha256')==policy['native_authorization_sha256']
        and state.get('owner')=='runner200' and state.get('legacy_project_policy')=='frozen_opening_no_active_cap'
        and isinstance(state.get('handoff'),dict) and isinstance(policy.get('successor_grant_sha256'),str)
        and re.fullmatch('[0-9a-f]{64}',policy['successor_grant_sha256']) is not None
        and state['handoff'].get('successor_authorization_sha256')==policy['successor_grant_sha256']
        and isinstance(state.get('runner_intents'),dict)
        and isinstance(state.get('old_route_groups'),dict),'input_recovery_native_snapshot_identity')
    claimmap={}
    for reg in state['old_route_groups'].values():
        for entry in reg.get('claims',{}).values():
            claim=entry['claim'];stage=claim.get('stage_request',{})
            same=claim.get('case_id')==request['case_id'] and stage.get('experiment_id')==request['experiment_id']
            current=reg.get('group_authorization') in allowed_group_refs
            if current and same:
                p=Path(destination)/'worker-process.json'
                c.need(p.is_file(),'input_recovery_current_claim_worker_unconfirmed')
                process=c.read(c.plain(p))
                c.need(all(process.get(k)==claim.get('worker',{}).get(k) for k in ('pid','proc_start_ticks','boot_id')),
                    'input_recovery_current_claim_worker_changed')
                c.need(stage==request,'input_recovery_current_claim_stage_changed')
            if same and entry.get('status')=='active':c.need(current,'input_recovery_active_claim')
            ref=entry.get('claim_ref',{}).get('sha256')
            if ref:claimmap[ref]=(same,current)
    sha=c.digest(request)
    for row in state['runner_intents'].values():
        intent=row.get('intent') or {};same,current=claimmap.get((row.get('old_route_claim') or {}).get('sha256'),(False,False))
        match=same or intent.get('stage_sha256')==sha or intent.get('task_id')==request['task_id'] or row.get('task_id')==request['task_id']
        if match:
            c.need(current and row.get('old_route_group') in allowed_group_refs,
                'input_recovery_Native_history_no_replay')

def validate(policy,config,manifest_ref,*,current_group_ref=None):
    """Return the existing worker's directory/time/proof maps after pure checks."""
    roots=config['allowed_roots'];manifest=_checked(manifest_ref,roots)
    c.need(policy.get('explicit_human_authorization') is True and manifest.get('explicit_human_authorization') is True
        and manifest.get('authorization_evidence')==policy.get('authorization_evidence')
        and policy.get('authorization_evidence') is not None,'input_recovery_explicit_authorization_required')
    c.check_ref(policy['authorization_evidence'],roots)
    c.need(manifest.get('schema')==SCHEMA and manifest.get('experiment_id')==config['experiment_id']
        and manifest.get('config')==policy['config'] and manifest.get('freeze')==policy['freeze']
        and manifest.get('predecessor_group_authorization')==policy.get('continuation_of')
        and manifest.get('preparation_overlay')==policy.get('preparation_overlay'),
        'input_recovery_manifest_identity_changed')
    rows=manifest.get('cases');c.need(isinstance(rows,list) and 0<len(rows)<=200,'input_recovery_case_scope')
    ancestors=[];reference=policy.get('continuation_of')
    while reference:
        c.need(reference not in ancestors and len(ancestors)<64,'input_recovery_ancestor_cycle')
        ancestors.append(reference);reference=_checked(reference,roots).get('continuation_of')
    allowed_groups=[];reference=current_group_ref
    while reference:
        c.need(reference not in allowed_groups and len(allowed_groups)<64,'input_recovery_observation_ancestor_cycle')
        current=_checked(reference,roots)
        c.need(all(current.get(k)==policy.get(k) for k in ('experiment_id','config','freeze','authority_id','authority_lock')),
            'input_recovery_observation_group_changed')
        allowed_groups.append(reference)
        if current==policy:break
        reference=current.get('continuation_of')
    if current_group_ref is not None:c.need(reference is not None,'input_recovery_declaring_epoch_not_ancestor')
    root=c.plain(Path(config['hosted_rounds']['batch_root']));specs={x['case_id']:x for x in config['cases']}
    live_path=c.plain(Path(policy['authority_lock']).with_name('authority.json'));live=c.read(live_path)
    directories={};seconds={};proofs={}
    for item in rows:
        proof=_checked(item['record'],roots);cid=proof.get('case_id');rid=proof.get('recovery_id')
        c.need(cid in specs and cid not in directories and item.get('case_id')==cid and isinstance(rid,str)
            and re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}',rid) is not None,'input_recovery_case_scope_changed')
        old=root/'cases'/cid;directory=old/'zero-dispatch-recovery'/rid
        original_sha=specs[cid]['original_sha256']
        request=dict(schema='buildbench-validation-stage-request-v1',experiment_id=config['experiment_id'],
            freeze_sha256=policy['freeze']['sha256'],case_id=cid,round=1,stage='agent',original_sha256=original_sha,
            input_candidate_sha256=original_sha,previous_candidate=None,feedback=None,history=[],agent_total_seconds=1200)
        request['task_id']=c.digest(request)[:32]
        c.need(proof.get('schema')==PROOF_SCHEMA and proof.get('experiment_id')==config['experiment_id']
            and proof.get('config_sha256')==c.digest(config) and proof.get('freeze_sha256')==policy['freeze']['sha256']
            and proof.get('task_id')==request['task_id'] and proof.get('request_sha256')==c.digest(request)
            and _checked(proof['stage_request'],roots)==request and proof.get('original_group_authorization') in ancestors
            and proof.get('old_case_directory')==str(old) and proof.get('recovery_directory')==str(directory)
            and proof.get('actual_Agent_started') is False and type(proof.get('model_requests')) is int and proof['model_requests']==0
            and type(proof.get('agent_seconds_used')) is int and proof['agent_seconds_used']==0
            and type(proof.get('remaining_seconds')) is int and proof['remaining_seconds']==1200,
            'input_recovery_proof_identity_changed')
        original=_checked(proof['original_group_authorization'],roots)
        c.need(all(original.get(k)==policy.get(k) for k in ('experiment_id','config','freeze','authority_id','authority_lock')),
            'input_recovery_original_group_changed')
        paths=dict(original_execution=old/'old-route-execution.json',worker_intent=old/'worker-process-intent.json',
            worker_process=old/'worker-process.json',worker_exit=old/'worker-exit.json')
        docs={}
        for key,path in paths.items():
            c.need(Path(proof[key]['path'])==path,'input_recovery_original_path_changed')
            docs[key]=_checked(proof[key],roots);c.need(docs[key].get('case_id')==cid,'input_recovery_original_Case_changed')
        execution=docs['original_execution'];error=_checked(proof['original_error'],roots)
        c.need(execution.get('schema')=='buildbench-old-route-execution-v1' and execution.get('status')=='inputblocked'
            and execution.get('actual_Agent_executed') is False and execution.get('group_ref')==proof['original_group_authorization']
            and execution.get('freeze_sha256')==policy['freeze']['sha256'] and execution.get('config_sha256')==c.digest(config)
            and execution.get('error')==proof['original_error'] and error.get('case_id')==cid,
            'input_recovery_original_failure_changed')
        c.need(docs['worker_intent'].get('automatic_replay') is False and type(docs['worker_exit'].get('exit_code')) is int
            and _dead(docs['worker_process']),'input_recovery_original_worker_not_proven_dead')
        c.need(not any((old/'workspace/output'/n).exists() for n in AGENT_FILES)
            and not (old/'old-route-archive.json').exists(),'input_recovery_original_Agent_evidence_no_replay')
        for material in specs[cid]['input_materials'].values():c.check_ref(material,roots)
        prepared=old/'old-route-preparation.json';baseline=old/'workspace/output/native-baseline.json'
        c.need(prepared.exists()==(proof.get('original_preparation') is not None)
            and baseline.exists()==(proof.get('baseline') is not None),'input_recovery_original_preparation_evidence_missing')
        if prepared.exists():
            c.need(Path(proof['original_preparation']['path'])==prepared and Path(proof['baseline']['path'])==baseline,
                'input_recovery_original_preparation_path_changed')
            prep=_checked(proof['original_preparation'],roots);base=_checked(proof['baseline'],roots)
            c.need(prep.get('request')==request and prep.get('config_sha256')==c.digest(config)
                and base.get('preparation',{}).get('request_sha256')==c.digest(request),'input_recovery_original_preparation_changed')
            from tools.evident_eval import hosted_round_native
            native=hosted_round_native.load_archived_native(config['hosted_rounds']['native_module'],roots)
            c.need(native.tree_state(old/'workspace/work/repo/input')==base['source'],'input_recovery_original_tree_changed')
        snapshot=_checked(proof['native_snapshot'],roots);_native_zero(snapshot,policy,request)
        if execution.get('claim_ref') is not None:
            claimref=execution['claim_ref'];claim=_checked(claimref,roots)
            entries=[entry for reg in snapshot['old_route_groups'].values()
                if reg.get('group_authorization')==proof['original_group_authorization']
                for entry in reg.get('claims',{}).values() if entry.get('claim_ref')==claimref]
            c.need(len(entries)==1 and entries[0].get('claim')==claim and entries[0].get('status')=='closed'
                and claim.get('stage_request')==request,'input_recovery_original_claim_not_closed')
            terminal_ref=execution.get('terminal');receipt=execution.get('native_terminal') or {}
            c.need(terminal_ref is not None and receipt.get('status')=='closed' and receipt.get('claim_ref')==claimref
                and receipt.get('terminal')==terminal_ref,'input_recovery_original_terminal_not_closed')
            terminal=_checked(terminal_ref,roots)
            c.need(terminal.get('execution_state')=='not_started' and terminal.get('process_exit') is None
                and terminal.get('claim_ref')==claimref
                and all(terminal.get(k)==request[k] for k in ('case_id','task_id'))
                and terminal.get('request_sha256')==c.digest(request),'input_recovery_original_terminal_changed')
            stage=terminal.get('stage');closed=terminal.get('closed_stage')
            if stage is not None or closed is not None:
                c.need(stage is not None and closed is not None and stage['path']!=closed['path']
                    and _checked(stage,roots)==_checked(closed,roots),'input_recovery_original_stage_not_closed')
        marked=dict(proof,_reference=item['record']);destination_state(directory,marked,allowed_groups or None,native_state=live)
        _native_zero(live,policy,request,allowed_group_refs=allowed_groups,destination=directory)
        directories[cid]=directory;seconds[cid]=1200;proofs[cid]=item['record']
    return directories,seconds,proofs


def bindings(policy,config,*,current_group_ref=None):
    """Inherit unchanged manifests at their original declaring epoch."""
    roots=config['allowed_roots'];cursor=policy;seen=[];manifests=[];directories={};seconds={};proofs={}
    while cursor:
        mref=cursor.get('prepared_input_recoveries')
        if mref is not None and mref not in manifests:
            manifest=_checked(mref,roots)
            # A successor may retain the immutable pointer. Only the declaring
            # epoch matches its predecessor; never rewrite the published proof.
            if manifest.get('predecessor_group_authorization')==cursor.get('continuation_of'):
                new,times,refs=validate(cursor,config,mref,current_group_ref=current_group_ref)
                c.need(not set(new)&set(directories),'input_recovery_inherited_case_collision')
                directories.update(new);seconds.update(times);proofs.update(refs);manifests.append(mref)
        ref=cursor.get('continuation_of')
        if ref is None:break
        c.need(ref not in seen and len(seen)<64,'input_recovery_bindings_ancestor_cycle')
        seen.append(ref);cursor=_checked(ref,roots)
    if policy.get('prepared_input_recoveries') is not None:
        c.need(policy['prepared_input_recoveries'] in manifests,'input_recovery_undeclared_inherited_manifest')
    return directories,seconds,proofs


def prepare_manifest(policy,config,case_ids,*,native_snapshot_ref,recovery_id,output_directory):
    """Publish immutable proof files in a new review-output directory only.

    This prepares metadata, never the recovery workspace or an Agent. A failed
    validation leaves an unpublished output fragment; it must use a new output
    directory. A complete repeat validates and returns the same manifest ref.
    The caller alone may bind that ref into a new authorized group policy.
    """
    roots=config['allowed_roots'];out=c.plain(Path(output_directory).absolute())
    c.need(any(out.is_relative_to(Path(p).absolute()) for p in roots),'input_recovery_output_outside_roots')
    protected=[Path(config['hosted_rounds']['batch_root']),Path(policy['authority_lock']).parent]
    if config['hosted_rounds'].get('agent_root'):protected.append(Path(config['hosted_rounds']['agent_root']))
    c.need(not any(out.is_relative_to(p) or p.is_relative_to(out) for p in protected),'input_recovery_output_overlaps_production')
    c.need(case_ids and len(case_ids)==len(set(case_ids)) and isinstance(recovery_id,str)
        and re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}',recovery_id) is not None,'input_recovery_publication_scope')
    published=out/'manifest.json'
    if out.exists():
        c.need(published.is_file(),'input_recovery_partial_output_preserved')
        reference=b.ref(published);saved=_checked(reference,roots)
        c.need([r['case_id'] for r in saved['cases']]==case_ids,'input_recovery_existing_publication_scope_changed')
        for item in saved['cases']:
            c.need(_checked(item['record'],roots).get('recovery_id')==recovery_id,'input_recovery_existing_recovery_id_changed')
        validate(policy,config,reference)
        return reference
    snapshot=_checked(native_snapshot_ref,roots);known={r['case_id']:r for r in config['cases']}
    c.need(set(case_ids)<=set(known),'input_recovery_unknown_publication_case')
    from types import SimpleNamespace
    # Construct canonical requests without importing another worker module.
    requests={}
    for cid in case_ids:
        c.need(Path(cid).name==cid and cid not in ('.','..'),'input_recovery_publication_Case_unsafe')
        original=known[cid]['original_sha256']
        request=dict(schema='buildbench-validation-stage-request-v1',experiment_id=config['experiment_id'],
            freeze_sha256=policy['freeze']['sha256'],case_id=cid,round=1,stage='agent',original_sha256=original,
            input_candidate_sha256=original,previous_candidate=None,feedback=None,history=[],agent_total_seconds=1200)
        request['task_id']=c.digest(request)[:32];_native_zero(snapshot,policy,request);requests[cid]=request
    out.mkdir(parents=True,exist_ok=False);cases=[];root=Path(config['hosted_rounds']['batch_root'])
    for cid in case_ids:
        old=root/'cases'/cid;execution_ref=b.ref(old/'old-route-execution.json');execution=_checked(execution_ref,roots)
        request_path=out/(cid+'.stage-request.json');b.once(request_path,requests[cid])
        proof=dict(schema=PROOF_SCHEMA,case_id=cid,experiment_id=config['experiment_id'],config_sha256=c.digest(config),
            freeze_sha256=policy['freeze']['sha256'],original_group_authorization=execution['group_ref'],
            old_case_directory=str(old),recovery_id=recovery_id,recovery_directory=str(old/'zero-dispatch-recovery'/recovery_id),
            stage_request=b.ref(request_path),task_id=requests[cid]['task_id'],request_sha256=c.digest(requests[cid]),
            original_execution=execution_ref,original_error=execution['error'],worker_intent=b.ref(old/'worker-process-intent.json'),
            worker_process=b.ref(old/'worker-process.json'),worker_exit=b.ref(old/'worker-exit.json'),
            original_preparation=b.ref(old/'old-route-preparation.json') if (old/'old-route-preparation.json').is_file() else None,
            baseline=b.ref(old/'workspace/output/native-baseline.json') if (old/'workspace/output/native-baseline.json').is_file() else None,
            native_snapshot=native_snapshot_ref,actual_Agent_started=False,model_requests=0,agent_seconds_used=0,remaining_seconds=1200)
        proofpath=out/(cid+'.proof.json');b.once(proofpath,proof);cases.append(dict(case_id=cid,record=b.ref(proofpath)))
    manifest=dict(schema=SCHEMA,experiment_id=config['experiment_id'],config=policy['config'],freeze=policy['freeze'],
        predecessor_group_authorization=policy['continuation_of'],preparation_overlay=policy.get('preparation_overlay'),
        authorization_evidence=policy['authorization_evidence'],explicit_human_authorization=True,cases=cases)
    # Publish only after validating all case proofs; the staging file cannot be
    # a consumed final manifest because its name is not the final publication.
    staging=out/'manifest.staged.json';b.once(staging,manifest);validate(policy,config,b.ref(staging))
    b.once(published,manifest)
    return b.ref(published)
