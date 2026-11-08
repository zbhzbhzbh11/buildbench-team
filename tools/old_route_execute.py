"""Explicit production bootstrap for the old queue and current formal Agent.

The default preflight loads only hash-bound code and input metadata. The run
action alone acquires the original dispatcher/authority and launches workers.
"""
import argparse,hashlib,json,math,os,re,signal,sys,time
from contextlib import ExitStack
from datetime import datetime,timezone,timedelta
from pathlib import Path
from types import ModuleType,SimpleNamespace

def raw_checked(reference):
    path=Path(reference['path'])
    if not path.is_absolute() or path.is_symlink():raise ValueError('plain absolute reference required')
    raw=path.read_bytes()
    if len(raw)!=reference['bytes'] or hashlib.sha256(raw).hexdigest()!=reference['sha256']:raise ValueError('source reference changed')
    return raw
def checked(reference):return json.loads(raw_checked(reference))
def digest(value):return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
def module(reference,name):
    value=ModuleType(name);value.__file__=reference['path'];sys.modules[name]=value
    exec(compile(raw_checked(reference),reference['path'],'exec',dont_inherit=True),value.__dict__)
    return value


def get_only(call,error_type):
    """At most three idempotent GETs; a long provider hint becomes shared wait."""
    for attempt in range(3):
        try:return call()
        except error_type as error:
            delay=error.retry_after_seconds
            if not error.retryable or attempt==2 or delay>5:raise
            time.sleep(max(1,delay))


def validate_continuation(policy):
    reference=policy.get('continuation_of')
    if reference is None:return None
    previous=checked(reference)
    fields=('experiment_id','config','freeze','collection','agent_zip','model','authority_id','period_id',
        'authority_lock','native_authorization_sha256','successor_grant_sha256','budget_amendment',
        'effective_combined_cap_cny','account_identity_sha256','fixed_denominator','max_workers','agent_total_seconds')
    if (policy.get('explicit_human_authorization') is not True
        or policy.get('group_id')!=previous['group_id']+('-maintenance' if policy.get('maintenance_continuation') is True else
            '-source-v3' if policy.get('zero_dispatch_recoveries') is not None else '-source-v2')
        or any(key not in previous or policy.get(key)!=previous[key] for key in fields)):
        raise ValueError('source continuation changed original experiment inputs or authority')
    return previous


def prior_executed_cases(policy,config):
    if policy.get('continuation_of') is None:
        if policy.get('prior_executed_cases') is not None:raise ValueError('prior cases need explicit continuation')
        return frozenset()
    previous=validate_continuation(policy)
    if policy.get('maintenance_continuation') is True:
        if policy.get('prior_executed_cases')!=previous.get('prior_executed_cases'):
            raise ValueError('maintenance changed original executed cases')
        return prior_executed_cases(previous,config)
    if policy.get('zero_dispatch_recoveries') is not None:
        if policy.get('prior_executed_cases')!=previous.get('prior_executed_cases'):
            raise ValueError('zero dispatch recovery changed original executed cases')
        return prior_executed_cases(previous,config)
    manifest=checked(policy['prior_executed_cases']);rows=manifest.get('cases')
    if (manifest.get('schema')!='buildbench-old-route-prior-executed-cases-v1'
        or manifest.get('experiment_id')!=policy['experiment_id']
        or manifest.get('group_authorization')!=policy['continuation_of']
        or not isinstance(rows,list) or len(rows)!=4):raise ValueError('prior executed cases manifest changed')
    known={row['case_id'] for row in config['cases']};seen=set();root=Path(config['hosted_rounds']['batch_root'])
    old_context=SimpleNamespace(group_root=root,group_ref=policy['continuation_of'],freeze_sha256=policy['freeze']['sha256'])
    for row in rows:
        cid=row['case_id']
        if cid not in known or cid in seen:raise ValueError('prior executed cases roster changed')
        seen.add(cid);directory=root/'cases'/cid
        expected=dict(execution=directory/'old-route-execution.json',worker_intent=directory/'worker-process-intent.json',
            process_start=directory/'workspace/output/process-start-v2.json',process_exit=directory/'workspace/output/process-exit.json')
        for key,path in expected.items():
            if Path(row[key]['path'])!=path:raise ValueError('prior executed evidence path changed')
            raw_checked(row[key])
        execution=checked(row['execution']);intent=checked(row['worker_intent']);start=checked(row['process_start']);exit=checked(row['process_exit'])
        if (intent.get('case_id')!=cid or execution.get('actual_Agent_executed') is not True
            or execution.get('group_ref')!=policy['continuation_of'] or execution.get('freeze_sha256')!=policy['freeze']['sha256']
            or execution.get('process_exit')!=row['process_exit'] or exit.get('process_start')!=row['process_start']
            or any(doc.get(k)!=execution.get(k) for doc in (start,exit) for k in ('task_id','request_sha256'))
            or not worker_closed(old_context,cid)):raise ValueError('prior executed Case closure not proved')
    return frozenset(seen)


def group_stopped(context):
    control=Path(getattr(context,'control_root',context.group_root))
    return (control/'STOP_NEW_CLAIMS').exists() or Path(context.policy['authority_lock']).with_name('STOP').exists()


def require_unexecuted(context,case_id):
    if case_id in getattr(context,'prior_executed_cases',frozenset()) and case_id not in getattr(context,'recovery_directories',{}):
        raise ValueError('prior executed Case is observation only; no new claim or Agent')


def stage_storage(group,case_id):
    return Path(group['authority_lock']).parent/'old-route-stages'/group['group_id']/case_id


def old_processes_finished(identities):
    if os.name!='posix':return False
    for identity in identities:
        try:
            path=Path('/proc')/str(identity['pid'])
            fields=(path/'stat').read_text().rsplit(')',1)[1].split()
            same=(int(fields[19])==identity['proc_start_ticks'] and
                Path('/proc/sys/kernel/random/boot_id').read_text().strip()==identity['boot_id'])
            if same and fields[0] not in ('Z','X'):return False
        except FileNotFoundError:continue
        except (OSError,KeyError,ValueError,IndexError):return False
    return True


def additional_zero_dispatch_bindings(policy,config):
    manifest=checked(policy['additional_zero_dispatch_recoveries']);rows=manifest.get('cases')
    if (manifest.get('schema')!='buildbench-old-route-zero-dispatch-recovery-v2'
        or manifest.get('experiment_id')!=policy['experiment_id'] or manifest.get('freeze_sha256')!=policy['freeze']['sha256']
        or manifest.get('predecessor_group_authorization')!=policy['continuation_of']
        or manifest.get('authorization_evidence')!=policy['authorization_evidence']
        or not isinstance(rows,list) or not 0<len(rows)<=200):raise ValueError('additional zero dispatch manifest changed')
    raw_checked(manifest['authorization_evidence']);ancestors=[];ref=policy['continuation_of']
    while ref is not None:
        if ref in ancestors or len(ancestors)>=8:raise ValueError('recovery source chain invalid')
        ancestors.append(ref);ref=checked(ref).get('continuation_of')
    root=Path(config['hosted_rounds']['batch_root']);known={r['case_id'] for r in config['cases']}
    directories={};remaining={};proofs={}
    for item in rows:
        proof=checked(item['record']);cid=proof['case_id'];rid=proof['recovery_id']
        if (proof!={k:v for k,v in item.items() if k!='record'}
            or proof.get('schema')!='buildbench-old-route-zero-dispatch-case-recovery-v2'
            or cid not in known or cid in directories or re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}',rid) is None
            or proof.get('original_source_unchanged') is not True or proof.get('entered_transport') is not False
            or proof.get('explicit_reentry_authorized') is not True or type(proof.get('native_model_requests')) is not int or proof['native_model_requests']!=0
            or proof['original_group_authorization'] not in ancestors):raise ValueError('additional zero dispatch identity changed')
        original=proof['original_group_authorization'];group=checked(original);old=root/'cases'/cid
        if (Path(proof['old_case_directory'])!=old or Path(proof['recovery_directory'])!=old/'zero-dispatch-recovery'/rid
            or any(group[k]!=policy[k] for k in ('experiment_id','config','freeze','authority_lock','model'))):
            raise ValueError('additional zero dispatch source or directory changed')
        request=checked(proof['stage_request']);sha=digest(request);prep=checked(proof['stage_request_extracted_from'])
        execution=checked(proof['original_execution']);claim=checked(proof['claim_ref'])
        if (Path(proof['stage_request_extracted_from']['path'])!=old/'old-route-preparation.json' or prep.get('request')!=request
            or Path(proof['original_execution']['path'])!=old/'old-route-execution.json'
            or request.get('case_id')!=cid or request.get('experiment_id')!=policy['experiment_id']
            or request.get('freeze_sha256')!=policy['freeze']['sha256'] or proof['request_sha256']!=sha
            or execution.get('claim_ref')!=proof['claim_ref'] or execution.get('group_ref')!=original
            or execution.get('request_sha256')!=sha or claim.get('stage_request')!=request or claim.get('group_sha256')!=original['sha256']
            or claim.get('claim_id')!=digest({k:v for k,v in claim.items() if k!='claim_id'})
            or not worker_closed(SimpleNamespace(group_root=root,group_ref=original,freeze_sha256=policy['freeze']['sha256']),cid)):
            raise ValueError('additional zero dispatch original closure not proved')
        snapshot=checked(proof['native_snapshot'])
        if any(row.get('old_route_claim')==proof['claim_ref'] or row.get('intent',{}).get('stage_sha256')==sha
               for row in snapshot['runner_intents'].values()):raise ValueError('additional recovery has native request history')
        registration=snapshot['old_route_groups'][group['group_id']];entry=registration['claims'][claim['claim_id']]
        if (registration.get('group_authorization')!=original or entry.get('claim_ref')!=proof['claim_ref']
            or entry.get('claim')!=claim or entry.get('status')!='closed'):raise ValueError('additional recovery native claim not closed')
        storage=stage_storage(group,cid)
        if (Path(proof['stage']['path'])!=storage/'stage.json' or Path(proof['closed_stage']['path'])!=storage/'closed.json'
            or raw_checked(proof['stage'])!=raw_checked(proof['closed_stage'])
            or checked(proof['stage'])!=dict(schema='buildbench-old-route-stage-v1',group=original,claim=proof['claim_ref'],request=request,request_sha256=sha)
            or list(storage.glob('**/transport-entry.json'))):raise ValueError('additional recovery transport evidence changed')
        failures=proof.get('gateway_failures',[])
        actual=sorted(str(p) for p in storage.glob('**/failure-*.json'))
        if actual!=sorted(r['path'] for r in failures):raise ValueError('additional recovery failure inventory changed')
        for failure_ref in failures:
            failure=checked(failure_ref)
            if (failure.get('entered_transport') is not False or failure.get('group')!=original
                or failure.get('claim')!=proof['claim_ref'] or failure.get('request_sha256')!=sha):
                raise ValueError('additional recovery transport outcome unknown')
        identities=[claim.get('worker',{})];used=0.;output=old/'workspace/output'
        if proof.get('actual_Agent_started') is True:
            start=checked(proof['process_start']);exit=checked(proof['process_exit']);cleanup=checked(proof['process_cleanup'])
            if (Path(proof['process_start']['path'])!=output/'process-start-v2.json'
                or Path(proof['process_exit']['path'])!=output/'process-exit.json'
                or Path(proof['process_cleanup']['path'])!=output/'process-cleanup-v1.json'
                or execution.get('actual_Agent_executed') is not True
                or execution.get('process_exit')!=proof['process_exit'] or exit.get('process_start')!=proof['process_start']
                or exit.get('cleanup')!=proof['process_cleanup'] or cleanup.get('state')!='closed'
                or any(doc.get('request_sha256')!=sha for doc in (start,exit,cleanup))):raise ValueError('additional recovery process proof changed')
            begun=datetime.fromisoformat(start['started_at']);ended=datetime.fromisoformat(exit['finished_at'])
            if begun.utcoffset() is None or ended.utcoffset() is None:raise ValueError('additional recovery process time unknown')
            used=(ended-begun).total_seconds();identities.append(start)
        elif (proof.get('actual_Agent_started') is not False or execution.get('actual_Agent_executed') is not False
              or any((output/name).exists() for name in ('process-intent.json','process-start-v2.json','process-exit.json'))):
            raise ValueError('additional recovery Agent entry is unknown')
        if not old_processes_finished(identities):raise ValueError('additional recovery old process still live or unknown')
        if (not math.isfinite(used) or not 0<=used<1198
            or any(type(proof[k]) not in (int,float) or not math.isfinite(proof[k]) for k in ('agent_seconds_used','remaining_seconds'))
            or abs(proof['agent_seconds_used']-used)>.000001
            or abs(proof['remaining_seconds']-(1200-used))>.000001):raise ValueError('additional recovery cumulative Agent time changed')
        source=proof['source_identity'];baseline=checked(source['baseline_ref']);tree=checked(source['tree_ref'])
        preparation=baseline.get('preparation',{})
        if (Path(source['baseline_ref']['path'])!=output/'native-baseline.json'
            or preparation.get('case_id')!=cid or preparation.get('workspace')!=str(old/'workspace')
            or preparation.get('request_sha256')!=sha
            or preparation.get('input_candidate_sha256')!=request.get('input_candidate_sha256')
            or baseline.get('schema')!='generic-hosted-native-baseline-v1' or baseline.get('source')!=tree
            or digest(tree)!=source['source_tree_sha256']):raise ValueError('additional recovery original source changed')
        if source.get('archive_ref') is not None:
            archive=checked(source['archive_ref'])
            if (execution.get('source',{}).get('record')!=source['archive_ref']
                or archive.get('request')!=request or archive.get('source_state')!='unchanged'
                or archive.get('process_exit')!=checked(proof['process_exit'])
                or archive.get('source_tree_sha256')!=digest(tree) or archive.get('candidate') is not None):
                raise ValueError('additional recovery source archive changed')
        directories[cid]=Path(proof['recovery_directory']);remaining[cid]=1200-used;proofs[cid]=item['record']
    return directories,remaining,proofs


def recovery_bindings(policy,config,prior):
    if policy.get('maintenance_continuation') is True:
        previous=validate_continuation(policy)
        directories,remaining,proofs=recovery_bindings(previous,config,prior)
        if policy.get('additional_zero_dispatch_recoveries') is not None:
            extra=additional_zero_dispatch_bindings(policy,config)
            if set(directories)&set(extra[0]):raise ValueError('maintenance recovery overlaps an older attempt')
            for original,added in zip((directories,remaining,proofs),extra):original.update(added)
        return directories,remaining,proofs
    reference=policy.get('zero_dispatch_recoveries')
    if reference is None:return {},{},{}
    predecessor=validate_continuation(policy);manifest=checked(reference)
    original=predecessor['continuation_of'];rows=manifest.get('cases')
    if (manifest.get('schema')!='buildbench-old-route-zero-dispatch-recovery-v1'
        or manifest.get('experiment_id')!=policy['experiment_id'] or manifest.get('freeze_sha256')!=policy['freeze']['sha256']
        or manifest.get('original_group_authorization')!=original
        or manifest.get('predecessor_group_authorization')!=policy['continuation_of']
        or manifest.get('authorization_evidence')!=policy['authorization_evidence']
        or not isinstance(rows,list) or len(rows)!=4 or {row.get('case_id') for row in rows}!=set(prior)):
        raise ValueError('zero dispatch recovery manifest changed')
    raw_checked(manifest['authorization_evidence']);root=Path(config['hosted_rounds']['batch_root'])
    original_policy=checked(original);directories={};remaining={};proofs={};snapshots={}
    for row in rows:
        proof=checked(row['record'])
        if (proof.get('schema')!='buildbench-old-route-zero-dispatch-case-recovery-v1'
            or proof!={k:v for k,v in row.items() if k!='record'}):raise ValueError('zero dispatch Case proof changed')
        cid=proof['case_id'];old=root/'cases'/cid;rid=proof['recovery_id'];request=checked(proof['stage_request'])
        for key,value in dict(original_group_authorization=original,predecessor_group_authorization=policy['continuation_of'],
            authorization_evidence=manifest['authorization_evidence']).items():
            if key in proof and proof[key]!=value:raise ValueError('zero dispatch Case source authorization changed')
        if (not isinstance(rid,str) or re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}',rid) is None
            or Path(proof['old_case_directory'])!=old or Path(proof['recovery_directory'])!=old/'zero-dispatch-recovery'/rid
            or proof.get('original_source_unchanged') is not True or proof.get('entered_transport') is not False
            or proof.get('explicit_reentry_authorized') is not True or type(proof.get('native_model_requests')) is not int
            or proof['native_model_requests']!=0 or proof['request_sha256']!=digest(request)
            or request.get('case_id')!=cid or request.get('experiment_id')!=policy['experiment_id']
            or request.get('freeze_sha256')!=policy['freeze']['sha256']):raise ValueError('zero dispatch Case identity changed')
        for key,path in dict(original_execution=old/'old-route-execution.json',process_start=old/'workspace/output/process-start-v2.json',
            process_exit=old/'workspace/output/process-exit.json',process_cleanup=old/'workspace/output/process-cleanup-v1.json').items():
            if Path(proof[key]['path'])!=path:raise ValueError('zero dispatch original evidence path changed')
        extracted=proof['stage_request_extracted_from']
        if Path(extracted['path'])!=old/'old-route-preparation.json' or checked(extracted).get('request')!=request:
            raise ValueError('zero dispatch full stage request extraction changed')
        execution=checked(proof['original_execution']);start=checked(proof['process_start']);exit=checked(proof['process_exit'])
        cleanup=checked(proof['process_cleanup']);claim=checked(proof['claim_ref']);failure=checked(proof['gateway_failure'])
        binding=dict(case_id=cid,task_id=request['task_id'],request_sha256=digest(request))
        if (execution.get('group_ref')!=original or execution.get('actual_Agent_executed') is not True
            or execution.get('freeze_sha256')!=policy['freeze']['sha256'] or execution.get('process_exit')!=proof['process_exit']
            or execution.get('claim_ref')!=proof['claim_ref'] or exit.get('process_start')!=proof['process_start']
            or exit.get('cleanup')!=proof['process_cleanup'] or cleanup.get('state')!='closed'
            or any(doc.get(k)!=v for doc in (execution,start,exit,cleanup,claim) for k,v in binding.items() if k in ('task_id','request_sha256'))
            or claim.get('case_id')!=cid or claim.get('stage_request')!=request or claim.get('group_sha256')!=original['sha256']
            or execution.get('gateway_failure',{}).get('diagnostic_ref')!=proof['gateway_failure']
            or {k:v for k,v in execution.get('gateway_failure',{}).items() if k!='diagnostic_ref'}!=failure
            or failure.get('entered_transport') is not False or failure.get('intent_id') is not None
            or failure.get('billing')!='no_native_intent_confirmed' or failure.get('phase')!='account_GET'
            or failure.get('group')!=original or failure.get('claim')!=proof['claim_ref']
            or failure.get('task_id')!=request['task_id'] or failure.get('request_sha256')!=digest(request)
            or failure.get('exception',{}).get('code')!='old_route_credential_identity_changed'):
            raise ValueError('zero dispatch original failure or process identity not proved')
        failures=proof.get('gateway_failures',[proof['gateway_failure']])
        if not isinstance(failures,list) or proof['gateway_failure'] not in failures:
            raise ValueError('zero dispatch transport history missing')
        for failure_ref in failures:
            fact=checked(failure_ref)
            if (fact.get('entered_transport') is not False or fact.get('intent_id') is not None
                or fact.get('group')!=original or fact.get('claim')!=proof['claim_ref']
                or fact.get('task_id')!=request['task_id'] or fact.get('request_sha256')!=digest(request)):
                raise ValueError('zero dispatch transport history not proved')
        expected_stage=dict(schema='buildbench-old-route-stage-v1',group=original,claim=proof['claim_ref'],request=request,request_sha256=digest(request))
        if (checked(proof['stage'])!=expected_stage or raw_checked(proof['closed_stage'])!=raw_checked(proof['stage'])
            or execution.get('stage')!=proof['stage'] or execution.get('closed_stage')!=proof['closed_stage']
            or not worker_closed(SimpleNamespace(group_root=root,group_ref=original,freeze_sha256=policy['freeze']['sha256']),cid)):
            raise ValueError('zero dispatch original Case is not durably closed')
        snapshot_ref=proof['native_snapshot'];key=json.dumps(snapshot_ref,sort_keys=True)
        if key not in snapshots:snapshots[key]=checked(snapshot_ref)
        state=snapshots[key];intents=state['runner_intents']
        if not isinstance(intents,dict) or any(row.get('old_route_claim')==proof['claim_ref']
            or row.get('intent',{}).get('stage_sha256')==proof['request_sha256'] for row in intents.values()):
            raise ValueError('zero dispatch recovery has native request history')
        registration=state['old_route_groups'][original_policy['group_id']]
        entry=registration['claims'][claim['claim_id']]
        if (registration.get('group_authorization')!=original or entry.get('claim_ref')!=proof['claim_ref']
            or entry.get('claim')!=claim or claim.get('claim_id')!=digest({k:v for k,v in claim.items() if k!='claim_id'})
            or entry.get('status')!='closed'):
            raise ValueError('zero dispatch original claim is not closed in native snapshot')
        source=proof['source_identity'];archive=checked(source['archive_ref']);baseline=checked(source['baseline_ref']);tree=checked(source['tree_ref'])
        if (archive.get('schema')!='buildbench-old-route-source-result-v1' or archive.get('source_state')!='unchanged'
            or archive.get('delivery_status')!='agent_error' or archive.get('candidate') is not None
            or archive.get('request')!=request or archive.get('process_exit')!=exit
            or execution.get('source',{}).get('record')!=source['archive_ref']
            or baseline.get('schema')!='generic-hosted-native-baseline-v1' or baseline.get('source')!=tree
            or digest(tree)!=source['source_tree_sha256'] or archive.get('source_tree_sha256')!=digest(tree)):
            raise ValueError('zero dispatch original source unchanged proof invalid')
        begun=datetime.fromisoformat(start['started_at']);ended=datetime.fromisoformat(exit['finished_at'])
        if begun.utcoffset() is None or ended.utcoffset() is None:raise ValueError('zero dispatch process time must be aware')
        used=(ended-begun).total_seconds();available=1200-used
        if (not math.isfinite(used) or not 0<=used<1200 or not 2<available<=1200
            or type(proof['agent_seconds_used']) not in (int,float) or type(proof['remaining_seconds']) not in (int,float)
            or not math.isfinite(proof['agent_seconds_used']) or not math.isfinite(proof['remaining_seconds'])
            or abs(proof['agent_seconds_used']-used)>.000001 or abs(proof['remaining_seconds']-available)>.000001):
            raise ValueError('zero dispatch cumulative Agent time changed')
        directories[cid]=Path(proof['recovery_directory']);remaining[cid]=min(available,float(proof['remaining_seconds']));proofs[cid]=row['record']
    return directories,remaining,proofs

def load_context(launch_ref):
    launch=checked(launch_ref)
    if launch.get('schema')!='buildbench-old-route-launch-v1':raise ValueError('new group launch contract required')
    policy=checked(launch['group_authorization']);config=checked(policy['config']);freeze=checked(policy['freeze'])
    validate_continuation(policy)
    if (Path(launch['operator']['path'])!=Path(__file__).resolve() or raw_checked(launch['operator'])!=Path(__file__).read_bytes()
        or policy['runner_module']!=launch['operator']):raise ValueError('actual Runner entrypoint changed')
    expected_sources={name:policy[key] for name,key in dict(queue='queue_module',authority='authority_module',
        gateway='gateway_module',worker='worker_module',execute_worker='execute_worker_module').items()}
    if launch['source_modules']!=expected_sources:raise ValueError('worker or gateway source not authorized')
    if (freeze['config']!=config or freeze['simulation'] is not False or len(config['cases'])!=200
        or len({r['case_id'] for r in config['cases']})!=200 or policy['max_workers']!=4
        or policy['agent_total_seconds']!=1200 or policy['allow_new_group_repeat_R1'] is not True):
        raise ValueError('fixed200 current Agent group changed')
    review_ref=launch['dependency_review'];review=checked(review_ref)
    loader=module(review['operator'],'_old_route_bound_dependency_loader')
    loader.load_bound_runner(Path(review_ref['path']),review_ref['sha256'])
    helpers=module(launch['account_module'],'_old_route_account_helpers')
    section=config['hosted_rounds']['incremental_gateway']
    path,raw=helpers._checked_ref(section['trial_proxy'],config['allowed_roots'])
    trial=helpers._load_code('tools.evidence_trial_proxy',path,raw)
    native=helpers._load_code('tools.evidence_release_budget',Path(policy['native_writer']['path']),raw_checked(policy['native_writer']))
    legacy_root=Path(section['legacy_root'])/'generic_hosted'
    for name in ('__init__','money_gate','native','proxy','guest'):
        path=legacy_root/(name+'.py');raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=section['legacy_modules'][path.name]:raise ValueError('legacy bridge changed')
        helpers._load_code('generic_hosted' if name=='__init__' else 'generic_hosted.'+name,path,raw,package=name=='__init__')
    legacy=sys.modules['generic_hosted.proxy'];guest=sys.modules['generic_hosted.guest']
    modules={name:module(reference,'_old_route_'+name) for name,reference in launch['source_modules'].items()}
    preparation_policy=policy;overlay_chain=[]
    while preparation_policy:
        if preparation_policy.get('preparation_overlay') is not None:
            raw_checked(preparation_policy['preparation_overlay'])
            modules['worker'].configure_preparation_overlay(preparation_policy['preparation_overlay'])
            break
        reference=preparation_policy.get('continuation_of')
        if reference is None:break
        if reference in overlay_chain or len(overlay_chain)>=64:raise ValueError('preparation overlay source chain cycle')
        overlay_chain.append(reference);preparation_policy=checked(reference)
    queue=modules['queue'];period=checked(config['budget']['period_authorization'])
    if (policy['native_authorization_sha256']!=section['authority_authorization']['sha256']
        or policy['period_id']!=period['period_id'] or policy['successor_grant_sha256']!=period['successor_grant_sha256']):
        raise ValueError('original shared authority changed')
    native_auth=checked(section['authority_authorization'])
    def authority_factory():
        budget=native.ReleaseBudget(Path(policy['authority_lock']).parent,native_auth['release_runtime'],Path(section['authority_authorization']['path']))
        return modules['authority'].Authority(budget,launch['group_authorization'])
    def credential_provider():
        try:key=guest._credential_loader()
        except Exception:
            raise helpers.BalanceAdmissionError('runner_account_credential_unavailable') from None
        if helpers.account_identity(key)!=policy['account_identity_sha256']:
            raise helpers.BalanceAdmissionError('runner_account_identity_changed')
        return key
    def account_getter(key):
        if helpers.account_identity(key)!=policy['account_identity_sha256']:
            raise helpers.BalanceAdmissionError('runner_account_identity_changed')
        metadata=get_only(lambda:helpers.official_model_metadata(legacy,key),helpers.BalanceAdmissionError)
        cash=get_only(lambda:helpers.official_balance(None,key),helpers.BalanceAdmissionError)
        return dict(source='authenticated_read_only_provider_api',currency='CNY',cash_cny=str(cash),
            observed_at=datetime.now(timezone.utc).isoformat(),account_identity_sha256=policy['account_identity_sha256'],
            model=policy['model'],model_metadata=metadata)
    def tariff():
        value=checked(policy['pricing'])
        if value['model']!=policy['model'] or value['rates_cny_per_m']!={'cache_hit':'0.02','cache_miss':'1','output':'4'}:
            raise ValueError('frozen tariff changed')
        return {k:value[k] for k in ('valid_until','rates_cny_per_m')}
    root=Path(config['hosted_rounds']['batch_root'])
    group_id=policy['group_id']
    if not isinstance(group_id,str) or not group_id or Path(group_id).name!=group_id or group_id in ('.','..'):
        raise ValueError('source group control namespace invalid')
    prior=prior_executed_cases(policy,config)
    recoveries,recovery_seconds,recovery_proofs=recovery_bindings(policy,config,prior)
    input_recovery=None;cursor=policy;seen_input=[]
    while cursor:
        if cursor.get('input_recovery_module') is not None:
            input_recovery=module(cursor['input_recovery_module'],'_old_route_input_recovery')
            extra,times,refs=input_recovery.bindings(policy,config,current_group_ref=launch['group_authorization'])
            if set(extra)&set(recoveries):raise ValueError('input recovery overlaps prior authorized recovery')
            recoveries.update(extra);recovery_seconds.update(times);recovery_proofs.update(refs)
            break
        reference=cursor.get('continuation_of')
        if reference is None:break
        if reference in seen_input or len(seen_input)>=64:raise ValueError('input recovery source chain cycle')
        seen_input.append(reference);cursor=checked(reference)
    if policy.get('prepared_input_recoveries') is not None and input_recovery is None:
        raise ValueError('input recovery helper binding required')
    return SimpleNamespace(launch=launch,launch_ref=launch_ref,policy=policy,config=config,freeze_sha256=policy['freeze']['sha256'],
        group_ref=launch['group_authorization'],authority_factory=authority_factory,legacy_proxy=legacy,
        credential_provider=credential_provider,account_getter=account_getter,tariff=tariff,trial=trial,
        period_id=policy['period_id'],model=policy['model'],account_identity_sha256=policy['account_identity_sha256'],
        group_root=root,control_root=root/'control'/group_id,prior_executed_cases=prior,
        recovery_directories=recoveries,recovery_remaining_seconds=recovery_seconds,recovery_proofs=recovery_proofs,
        input_recovery_module=input_recovery,
        case_root=root/'cases',storage_root=Path(policy['authority_lock']).parent/'old-route-stages'/policy['group_id'],
        worker_module=modules['worker'],gateway_module=modules['gateway'],execute_worker_module=modules['execute_worker'],
        queue=queue,native=native,modules=modules,shared_stop_codes={
            'runner_account_authentication_failed','runner_account_identity_changed','runner_account_model_identity_changed',
            'runner_account_credential_unavailable','old_route_credential_identity_changed','old_route_account_identity_changed',
            'old_route_tariff_expired_or_changed','old_route_request_requires_valley',
            'old_route_insufficient_cash','old_route_shared_cap_exhausted','old_route_shared_stop'})

def require_case_window(context):
    context.native.require(context.native.offpeak_interval(datetime.now(timezone.utc),1320),'new Case requires full valley window')
    if datetime.now(timezone.utc)+timedelta(seconds=1320)>=datetime.fromisoformat(context.tariff()['valid_until']):
        raise ValueError('new Case tariff admission cutoff reached')


def startup_cash_headroom(context,account,snapshot):
    """Use the same explicitly anchored basis as request admission, or legacy semantics."""
    from decimal import Decimal
    if context.policy.get('cash_opening') is not None:
        if snapshot.get('cash_admission_known') is not True or snapshot.get('cash_effective_cny') is None:
            raise ValueError('startup cash admission unknown')
        cash=Decimal(snapshot['cash_effective_cny'])
    else:cash=Decimal(account['cash_cny'])
    return min(Decimal(snapshot['combined_remaining_cny']),cash-Decimal(snapshot['cash_commitments_cny']))


def worker_closed(context,case_id):
    """Read local terminal evidence before refill; never infer closure from exit."""
    try:
        directory=Path(getattr(context,'recovery_directories',{}).get(case_id,context.group_root/'cases'/case_id))
        path=directory/'old-route-execution.json'
        if path.is_symlink():return False
        result=json.loads(path.read_bytes())
        if (result.get('schema')!='buildbench-old-route-execution-v1' or result.get('case_id')!=case_id
            or result.get('group_ref')!=context.group_ref or result.get('freeze_sha256')!=context.freeze_sha256):return False
        claim=result.get('claim_ref')
        if claim is None:
            return result.get('actual_Agent_executed') is False and result.get('status')=='inputblocked'
        receipt=result.get('native_terminal') or {};reference=result.get('terminal')
        if (receipt.get('schema')!='buildbench-old-route-claim-finished-v1' or receipt.get('status')!='closed'
            or receipt.get('claim_ref')!=claim or receipt.get('terminal')!=reference or reference is None):return False
        raw_checked(claim);terminal=checked(reference)
        if (terminal.get('schema')!='buildbench-old-route-case-terminal-v1' or terminal.get('claim_ref')!=claim
            or any(terminal.get(k)!=result.get(k) for k in ('case_id','task_id','request_sha256'))):return False
        if terminal.get('execution_state')=='exited':
            if result.get('actual_Agent_executed') is not True or result.get('process_exit')!=terminal.get('process_exit'):return False
            exit=checked(terminal['process_exit'])
            if any(exit.get(k)!=result.get(k) for k in ('task_id','request_sha256')):return False
            start=checked(exit['process_start']);cleanup=checked(exit['cleanup'])
            if cleanup.get('state')!='closed' or any(doc.get(k)!=result.get(k)
                for doc in (start,cleanup) for k in ('task_id','request_sha256')):return False
        elif terminal.get('execution_state')!='not_started' or terminal.get('process_exit') is not None or result.get('actual_Agent_executed') is not False:
            return False
        stage=terminal.get('stage');closed=terminal.get('closed_stage')
        if terminal['execution_state']=='exited' or stage is not None or closed is not None:
            if not stage or not closed or stage['path']==closed['path'] or raw_checked(stage)!=raw_checked(closed):return False
        return True
    except (OSError,ValueError,KeyError,TypeError):return False

def run_group(context):
    from tools.evident_eval.vm_authority import host_lock
    policy=context.policy;queue=context.queue;root=context.group_root;control=context.control_root;stop=[False]
    root.mkdir(parents=True,exist_ok=True)
    control.mkdir(parents=True,exist_ok=True)
    scheduler=queue.process_identity(os.getpid());context.scheduler_identity=scheduler
    require_case_window(context)
    account=context.account_getter(context.credential_provider())
    def stop_new_claims(signum,frame):stop[0]=True
    previous={sig:signal.signal(sig,stop_new_claims) for sig in (signal.SIGINT,signal.SIGTERM)}
    try:
        with host_lock(Path(policy['global_lock'])):
            # Exactly one dispatcher transfers the source-group authorization at
            # the existing old-writer/native idle boundary, never by PID alone.
            with ExitStack() as locks:
                for path in policy['old_writer_locks']:locks.enter_context(host_lock(Path(path)))
                authority=context.authority_factory()
                with authority.lease():
                    before=queue.ref(authority.budget.state_path)['sha256']
                    archive_path=control/'original-authority-before-group.json'
                    raw_before=Path(authority.budget.state_path).read_bytes()
                    with archive_path.open('xb') as archive:
                        archive.write(raw_before);archive.flush();os.fsync(archive.fileno())
                    archive_path.chmod(0o600)
                    registration=authority.register(scheduler,expected_state_sha256=before)
                    if policy.get('cash_opening') is not None:
                        fresh=dict(account,**context.tariff())
                        fresh['pricing_valid_until']=fresh.pop('valid_until')
                        snapshot=authority.snapshot(fresh_account=fresh)
                    else:snapshot=authority.snapshot()
            receipt=queue.once(control/'scheduler-admission.json',dict(schema='buildbench-old-route-scheduler-admission-v1',
                scheduler=scheduler,group_authorization=context.group_ref,registration=registration))
            require_case_window(context)
            queue.once(control/'startup-account.json',account)
            from decimal import Decimal
            initial_headroom=startup_cash_headroom(context,account,snapshot)
            queue.once(control/'startup-financial-snapshot.json',dict(snapshot=snapshot,account=account,
                usable_cash_and_cap_headroom_cny=str(initial_headroom),new_cap_granted=False))
            if initial_headroom<Decimal('2.225152'):
                return dict(status='budget_or_cash_admission_blocked',snapshot=queue.ref(control/'startup-financial-snapshot.json'),actual_Agent_starts=0)
            def command(cid,folder):
                require_unexecuted(context,cid)
                require_case_window(context)
                return [str(context.config['hosted_rounds']['python']['path']),'-X','utf8','-B',str(Path(__file__).resolve()),
                    'worker','--launch',context.launch_ref['path'],'--expected-launch-sha256',context.launch_ref['sha256'],
                    '--case',cid,'--scheduler-admission',receipt['path'],'--expected-scheduler-sha256',receipt['sha256']]
            def collected(cid,exited):
                if not worker_closed(context,cid):
                    stop[0]=True
                    queue.save(control/'unresolved-worker.json',dict(case_id=cid,worker_exit=exited,
                        reason='worker_execution_or_native_terminal_unresolved_no_automatic_replay'))
            return queue.dispatch([r['case_id'] for r in context.config['cases']],root,command,max_workers=4,
                case_directories=context.recovery_directories,
                poll_seconds=1,stop_requested=lambda:stop[0] or group_stopped(context),
                on_exit=collected,
                worker_env=dict(PATH='/usr/local/bin:/usr/bin:/bin',HOME='/home/han',LC_ALL='C.UTF-8',TZ='UTC',PYTHONDONTWRITEBYTECODE='1'))
    finally:
        for sig,handler in previous.items():signal.signal(sig,handler)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=('preflight','run','worker'))
    p.add_argument('--launch',type=Path,required=True);p.add_argument('--expected-launch-sha256',required=True)
    p.add_argument('--case');p.add_argument('--scheduler-admission',type=Path);p.add_argument('--expected-scheduler-sha256')
    args=p.parse_args();raw=args.launch.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=args.expected_launch_sha256:raise ValueError('launch identity changed')
    if os.name!='posix' or os.geteuid()!=1000:raise ValueError('canonical han Linux required')
    launch_ref=dict(path=str(args.launch),bytes=len(raw),sha256=args.expected_launch_sha256)
    context=load_context(launch_ref)
    if args.action=='preflight':
        report=dict(schema='buildbench-old-route-preflight-v1',fixed=200,maximum_workers=4,
            group_id=context.policy['group_id'],Agent_entrypoint=context.config['agent']['entrypoint'],
            Agent_zip_sha256=context.config['agent']['zip']['sha256'],Agent_seconds=1200,
            max_requests=2**63-1,max_tokens=2**63-1,shared_cap_cny='200',model_requests=0,
            native_authority_writes=0,status='prepared_not_started')
    elif args.action=='worker':
        if not args.case or not args.scheduler_admission or not args.expected_scheduler_sha256:raise ValueError('worker parent admission required')
        raw=args.scheduler_admission.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=args.expected_scheduler_sha256:raise ValueError('worker parent admission changed')
        admission=json.loads(raw)
        if admission['group_authorization']!=context.group_ref:raise ValueError('worker group changed')
        context.scheduler_identity=admission['scheduler']
        require_unexecuted(context,args.case)
        report=context.execute_worker_module.execute(context,args.case)
    else:report=run_group(context)
    print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
if __name__=='__main__':main()
