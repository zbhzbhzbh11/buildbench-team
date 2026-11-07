"""Fixed-set, at-most-three Agent rounds; validation attempts never consume rounds.

No provider, credential or website client is imported by preparation or simulation.
All production work requires a new authorization and an explicitly admitted adapter.
"""
import argparse
from contextlib import nullcontext
import copy
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import shutil
from types import ModuleType
import uuid
import zipfile

from . import case_catalog as c, case_batch as b
from .source import save
from .vm_authority import host_lock, _money
from .validation_feedback import normalize_feedback, validate_feedback
from .shared_admission import SharedAdmissionPause

SCHEMA='buildbench-validation-rounds-config-v1'
PUBLIC200_PROFILE='public200_three_rounds_v1'
RESOURCE_CORRECTION_PROFILE='public200_resource_correction_v1'
PUBLIC200_IDS_SHA='3e126c41d33af7be6a7aa4e5465b309bd7bef7beed5f2086c76af0d271900894'
TERMINAL={'passed_local','passed_official','unchanged','duplicate','delivery_failed','timeout','agent_error','rounds_exhausted','policy_rejected','input_blocked'}


def validate_config(config):
    c.need(config.get('schema')==SCHEMA and config.get('mode') in ('local','official','auto'),'validation_config_schema_or_mode')
    c.need(config.get('stop_goal') in ('local_estimate','official_confirmed') and not (
        config['mode']=='local' and config['stop_goal']=='official_confirmed'),'mode_cannot_satisfy_stop_goal')
    c.need(config['mode']!='official' or config['stop_goal']=='official_confirmed','official_mode_requires_official_goal')
    c.need(config.get('official_submission','per_case') in ('per_case','operator_batch'),
        'official_submission_policy_required')
    cap=config.get('operator_agent_slice')
    c.need(cap is None or (type(cap) is int and 1<=cap<=200),'bounded_operator_agent_slice_required')
    c.need(type(config.get('max_rounds')) is int and 1<=config['max_rounds']<=3
        and config.get('agent_total_seconds')==1200 and type(config.get('max_validation_attempts')) is int
        and 1<=config['max_validation_attempts']<=3,'bounded_rounds_and_validation_attempts_required')
    c.need(re.fullmatch(r'[A-Za-z0-9._-]{1,120}',str(config.get('experiment_id',''))),'experiment_identity_required')
    cases=config.get('cases');c.need(isinstance(cases,list) and cases,'fixed_case_set_required')
    ids=[row['case_id'] for row in cases]
    c.need(len(ids)==len(set(ids)) and len({c.digest(cid)[:16] for cid in ids})==len(ids),'duplicate_case_identity')
    for row in cases:
        c.need(re.fullmatch(r'[A-Za-z0-9._-]{1,159}',row['case_id']) and re.fullmatch('[a-f0-9]{64}',row.get('original_sha256','')),'Case_original_identity_required')
        for route in ('local','official'):
            item=row.get(route,{})
            c.need(type(item.get('qualified')) is bool,'explicit_route_qualification_required')
            c.need(not item['qualified'] or bool(item.get('evidence')),'qualified_route_requires_evidence')
    c.need(config.get('launch_profile') in (None,PUBLIC200_PROFILE,RESOURCE_CORRECTION_PROFILE),'unknown_launch_profile')
    if config.get('launch_profile')==PUBLIC200_PROFILE:
        roster=''.join(cid+'\n' for cid in ids).encode('utf-8')
        c.need(len(ids)==200 and hashlib.sha256(roster).hexdigest()==PUBLIC200_IDS_SHA
            and config['max_rounds']==3 and config.get('official_submission')=='operator_batch',
            'public200_fixed_roster_and_three_rounds_required')
    if config.get('launch_profile')==RESOURCE_CORRECTION_PROFILE:
        scope=config.get('resource_correction') or {}
        roster=''.join(cid+'\n' for cid in ids).encode('utf-8')
        c.need(scope.get('schema')=='buildbench-runner200-resource-correction-config-v1'
            and scope.get('parent_roster_sha256')==PUBLIC200_IDS_SHA
            and scope.get('ordered_case_ids_sha256')==hashlib.sha256(roster).hexdigest()
            and isinstance(scope.get('selection_evidence'),dict) and 0<len(ids)<=200
            and config['mode']=='official' and config['max_rounds']==3 and config.get('official_submission')=='operator_batch',
            'public200_resource_correction_fixed_scope_required')
    c.need(config.get('allowed_roots') and config.get('registry_root'),'allowed_roots_and_registry_required')
    registry=c.plain(config['registry_root'])
    c.need(any(registry.is_relative_to(c.plain(root)) for root in config['allowed_roots']),'registry_outside_allowed_roots')
    return config


def eligible(case,route):
    spec=case[route]
    return spec['qualified'] is True and spec.get('known_blocked') is not True


def choose_route(config,case):
    order=('local','official') if config['mode']=='auto' else (config['mode'],)
    route=next((name for name in order if eligible(case,name)),None)
    return dict(schema='buildbench-validation-route-choice-v1',route=route,rule_version='qualified-local-first-v1',
        reason='qualified_route_without_known_block' if route else 'no_admitted_route',
        evidence=copy.deepcopy(case[route]['evidence']) if route else [],mode=config['mode'])


def _public_launch_evidence(config,auth):
    """Use the existing exact-ZIP hosted Smoke verifier before loading operator code."""
    from .platform_rounds import require_smoke
    roots=config['allowed_roots'];agent=config.get('agent') or {};model=config.get('model') or {}
    budget=config.get('budget') or {}
    c.need(all(isinstance(config.get(key),dict) for key in (
        'production_entry','provider_funding','website_access','runtime_factory'))
        and re.fullmatch('[0-9a-f]{40}',str(agent.get('source_commit','')))
        and isinstance(agent.get('version'),str) and agent.get('version') and isinstance(agent.get('switches'),dict)
        and all(isinstance(model.get(key),str) and model[key] for key in ('name','model','protocol','endpoint')),
        'public200_final_qualification_required')
    package=c.check_ref(agent.get('zip'),roots);smoke=c.check_ref(agent.get('smoke'),roots)
    require_smoke(dict(agent_package=str(package),package_sha256=agent['zip']['sha256'],
        hosted_smoke_receipt=str(smoke),hosted_smoke_receipt_sha256=agent['smoke']['sha256']))
    factory=config['runtime_factory']
    production=c.read(c.check_ref(config['production_entry'],roots))
    c.need(production.get('schema')=='buildbench-public200-production-admission-v1'
        and production.get('experiment_id')==config['experiment_id'] and production.get('native_preflight_verified') is True
        and production.get('three_round_driver_verified') is True and production.get('runtime_factory_sha256')==factory['sha256']
        and production.get('zip_sha256')==agent['zip']['sha256'],'public200_production_entry_not_qualified')
    c.check_ref(factory,roots)
    funds=c.read(c.check_ref(config['provider_funding'],roots))
    funding_limit = _money(budget.get('limit_cny'))
    observed_cash = _money(funds.get('verified_available_cny'))
    if budget.get('period_id'):
        from .hosted_budget_period import AGGREGATE, BINDING_SCHEMA
        binding = funds.get('joint_authority', {})
        funding_ok = (binding.get('schema') == BINDING_SCHEMA and binding.get('period_id') == budget['period_id']
            and bool(budget.get('period_authorization')) and observed_cash > 0 and funding_limit <= AGGREGATE)
    else:
        funding_ok = observed_cash >= funding_limit
    c.need(funds.get('schema')=='buildbench-public200-funding-v1' and funds.get('experiment_id')==config['experiment_id']
        and funds.get('model')==model and funds.get('price_window')=='verified_offpeak'
        and funding_ok and funding_limit==_money(auth.get('budget_cny'))>0,
        'public200_new_funding_and_offpeak_scope_required')
    website=c.read(c.check_ref(config['website_access'],roots))
    ids=[row['case_id'] for row in config['cases']]
    c.need(website.get('schema')=='buildbench-public200-website-access-v1'
        and website.get('experiment_id')==config['experiment_id'] and website.get('authenticated_readonly_verified') is True
        and website.get('supported_case_ids')==ids and website.get('suite')
        and all(type(website.get(k)) is int and website[k]>0 for k in ('max_batch_size','max_bundle_bytes','max_active_tasks'))
        and website.get('case_feedback_channel_verified') is True,
        'public200_current_website_contract_required')


def authorize(config,authorization,*,stage,now=None):
    """Reject before adapter construction; old R1 or peak authorization is insufficient."""
    validate_config(config);auth=authorization or {}
    c.need(config.get('execution_enabled') is True and auth.get('explicit_human_start') is True
        and auth.get('scope')=='validation_rounds' and auth.get('experiment_id')==config['experiment_id']
        and auth.get('config_sha256')==c.digest(config),'new_validation_experiment_authorization_required')
    now=now or dt.datetime.now(dt.timezone.utc)
    start=dt.datetime.fromisoformat(auth['issued_at'].replace('Z','+00:00'))
    end=dt.datetime.fromisoformat(auth['expires_at'].replace('Z','+00:00'))
    c.need(start.tzinfo is not None and end.tzinfo is not None,'authorization_timezone_required')
    if stage!='observe':c.need(start<=now<end,'authorization_expired')
    if config.get('launch_profile') in (PUBLIC200_PROFILE,RESOURCE_CORRECTION_PROFILE):
        _public_launch_evidence(config,auth)
    if stage=='agent':
        c.need(_money(config['budget'].get('limit_cny'))==_money(auth.get('budget_cny'))>0,'new_budget_authorization_required')
        from .model_time_gate import case_start
        # R1-specific peak permissions cannot authorize this new experiment.
        gate_config=copy.deepcopy(config);gate_config.setdefault('model_time_gate',{}).pop('peak_authorization',None)
        c.need(case_start(gate_config,now=now)['allowed'],'new_Agent_wait_for_verified_offpeak_window')
    elif stage=='official':c.need(config.get('website_write_enabled') is True and auth.get('website_write') is True,'website_write_not_authorized')
    return auth


def load_runtime(config,authorization):
    """Only an explicitly frozen operator factory can construct production I/O.

    This is executable operator code, never Case metadata or a discovered provider.
    Preparation, status and simulation never import it.
    """
    authorize(config,authorization,stage='observe')
    ref=config.get('runtime_factory');c.need(isinstance(ref,dict),'new_frozen_runtime_factory_not_bound')
    path=c.check_ref(ref,config['allowed_roots'])
    c.need(path.suffix=='.py' and ref.get('callable')=='create_runtime','explicit_runtime_factory_contract_required')
    source=path.read_bytes()
    c.need(len(source)==ref['bytes'] and hashlib.sha256(source).hexdigest()==ref['sha256'],
           'runtime_factory_changed_after_verification')
    module=ModuleType('_frozen_validation_runtime_'+ref['sha256'])
    module.__file__=str(path)
    exec(compile(source,str(path),'exec',dont_inherit=True),module.__dict__)
    runtime=module.create_runtime(copy.deepcopy(config),copy.deepcopy(authorization))
    from .validation_rounds_service import ServiceRuntime
    c.need(isinstance(runtime,ServiceRuntime) and runtime.simulation is False
        and runtime.config==config,'new_frozen_service_runtime_required')
    return runtime


class RoundBatch:
    @classmethod
    def create(cls,directory,config,*,simulation=False):
        validate_config(config);directory=c.plain(Path(directory).absolute())
        registry=c.plain(config['registry_root']);registry.mkdir(parents=True,exist_ok=True)
        with host_lock(registry/'writer.lock'):
            marker=registry/(c.digest(config['experiment_id'])+'.json')
            identity=dict(experiment_id=config['experiment_id'],directory=str(directory),config_sha256=c.digest(config),simulation=simulation)
            if marker.exists():
                existing=c.read(marker)
                c.need(existing.get('initialization')=='incomplete' and all(existing.get(key)==value for key,value in identity.items()),
                    'experiment_already_registered_no_round_reset')
            else:
                c.need(not directory.exists(),'preserve_existing_round_experiment')
                b.once(marker,{**identity,'initialization':'incomplete'})
            directory.mkdir(parents=True,exist_ok=True)
            if not (directory/'freeze.json').exists():
                b.once(directory/'freeze.json',dict(schema='buildbench-validation-rounds-freeze-v1',simulation=simulation,
                    run_id=uuid.uuid4().hex,config=copy.deepcopy(config)))
            c.need(c.read(directory/'freeze.json')['config']==config and c.read(directory/'freeze.json')['simulation']==simulation,
                'partial_initialization_freeze_changed')
            result=cls(directory)
            for case in config['cases']:
                if (result.folder(case['case_id'])/'state.json').exists():result.case(case['case_id'])
                else:result.persist(dict(case_id=case['case_id'],state='ready',rounds=[],local_estimate_success=False,
                        official_confirmed_success=False,route_history=[],pending=None))
            save(marker,{**identity,'initialization':'complete'})
        return result

    def __init__(self,directory):
        self.root=c.plain(Path(directory).absolute());self.freeze=c.read(self.root/'freeze.json')
        self.sha=c.sha(self.root/'freeze.json');self.config=validate_config(self.freeze['config'])
        self.specs={row['case_id']:row for row in self.config['cases']}

    def folder(self,cid):
        c.need(cid in self.specs,'Case_outside_frozen_set');return self.root/'cases'/c.digest(cid)[:16]

    def case(self,cid):
        value=c.read(self.folder(cid)/'state.json')
        c.need(value['case_id']==cid and [row['round'] for row in value['rounds']]==list(range(1,len(value['rounds'])+1))
            and len(value['rounds'])<=self.config['max_rounds'],'Case_round_identity_changed')
        return value

    def persist(self,row):save(self.folder(row['case_id'])/'state.json',row)

    def history(self,row):
        result=[]
        for item in row['rounds'][:-1]:
            c.check_ref(item['candidate']['archive'],self.config['allowed_roots'])
            latest=item['validations'][-1]
            feedback=self.checked_feedback(latest['request'],latest['feedback'],latest.get('official_binding'))
            c.need(feedback==item['feedback'] and feedback['category']=='source_failure' and feedback['actionable'],
                'latest_actionable_feedback_required')
            history_entry = dict(case_id=row['case_id'],round=item['round'],
                original_sha256=self.specs[row['case_id']]['original_sha256'],
                candidate=copy.deepcopy(item['candidate']),feedback=copy.deepcopy(feedback))
            if self.config.get('hosted_rounds'):
                history_entry['validation_attempt'] = latest['request']['attempt']
            result.append(history_entry)
        return result

    def checked_feedback(self,request,feedback,official_binding=None):
        bound=copy.deepcopy(request)
        if request['route']=='official' and official_binding:
            c.need(official_binding['stage_task_id']==request['task_id']
                and feedback.get('stage_task_id')==request['task_id'],'official_stage_identity_changed')
            receipt=c.read(c.check_ref(official_binding['receipt'],self.config['allowed_roots']))
            raw_path=c.check_ref(receipt['raw_receipt'],self.config['allowed_roots'])
            task=official_binding['official_task_id']
            c.need(feedback.get('official_task_id')==task and receipt['task_id']==task and receipt['experiment_id']==request['experiment_id']
                and receipt['bundle_sha256']==request['bundle_sha256']
                and receipt['intent_id']==official_binding['intent_id'],'official_task_binding_changed')
            identity=('case_id','round','candidate_sha256','original_sha256')
            if self.config.get('official_submission')=='operator_batch':identity+=('attempt',)
            c.need(any(all(row.get(key)==request[key] for key in identity)
                for row in receipt['candidates']),'official_candidate_binding_changed')
            if self.config.get('official_submission')=='operator_batch':
                raw=c.read(raw_path)
                matching=[row for row in raw.get('cases',[]) if row.get('case_id')==request['case_id']]
                c.need(raw.get('task_id')==task and len(matching)==1
                    and matching[0].get('raw_status',matching[0].get('status',raw.get('status')))==feedback['raw_status'],
                    'official_case_status_receipt_missing_or_changed')
            bound['task_id']=task
        elif request['route']=='official':c.need(self.freeze['simulation'],'official_server_receipt_required')
        return validate_feedback(bound,feedback,self.config['allowed_roots'])

    def request(self,row,stage,*,route=None,attempt=None):
        current=row['rounds'][-1];prior=self.history(row);previous=prior[-1] if prior else None
        request=dict(schema='buildbench-validation-stage-request-v1',experiment_id=self.config['experiment_id'],
            freeze_sha256=self.sha,case_id=row['case_id'],round=current['round'],stage=stage,
            original_sha256=self.specs[row['case_id']]['original_sha256'])
        if stage=='agent':request.update(previous_candidate=previous['candidate'] if previous else None,
            input_candidate_sha256=previous['candidate']['tree_sha256'] if previous else request['original_sha256'],
            feedback=previous['feedback'] if previous else None,history=prior,agent_total_seconds=self.config['agent_total_seconds'])
        else:
            candidate=copy.deepcopy(current['candidate'])
            if route=='official' and current.get('official_bundle'):candidate['bundle']=current['official_bundle']
            request.update(route=route,attempt=attempt,candidate_sha256=candidate['tree_sha256'],candidate=candidate)
            if route=='official':request['bundle_sha256']=candidate['bundle']['sha256']
        request['task_id']=c.digest(request)[:32];return request

    def task(self,runtime,request):
        directory=self.task_directory(request);intent=directory/'intent.json';receipt=directory/'receipt.json'
        if receipt.exists():
            c.need(c.read(intent)==request,'stage_intent_changed');saved=c.read(receipt)
            c.need(saved['binding']==c.digest(request),'stage_receipt_identity_changed');return saved['result']
        stage=request['stage'];operation='agent' if stage=='agent' else 'validation'
        if intent.exists():
            c.need(c.read(intent)==request,'stage_intent_changed')
            try:observed=getattr(runtime,'observe_'+operation)(request,directory)
            except SharedAdmissionPause:raise
            except ValueError:raise
            except Exception as error:observed=dict(state='unknown',reason=str(error))
            if observed.get('state')!='completed':return None
            result=observed['result']
        else:
            b.once(intent,request)
            try:result=getattr(runtime,'perform_'+operation)(request,directory)
            except SharedAdmissionPause:raise
            except ValueError:raise
            except Exception:return None  # The saved intent must only be observed.
        if result.get('state')!='completed':return None
        c.need(result.get('binding')==c.digest(request) and result.get('task_id')==request['task_id'],'stage_response_identity_changed')
        if stage=='agent':
            states=result.get('model_request_states',[])
            c.need(isinstance(states,list) and all((state.get('status') if isinstance(state,dict) else state) in (
                ('settled','simulated_settled') if self.freeze['simulation'] else ('settled',)) for state in states),
                'unsettled_model_requests_preserved_no_new_round')
        elif result['feedback']['status'] in ('waiting','unknown'):return None
        b.once(receipt,dict(binding=c.digest(request),result=result));return result

    def task_directory(self,request):
        return self.folder(request['case_id'])/'tasks'/request['task_id']

    def archive_candidate(self,row,candidate):
        current=row['rounds'][-1]
        c.need(candidate.get('origin')=='this_experiment' and candidate.get('net_modified') is True
            and candidate.get('case_id')==row['case_id'] and candidate.get('round')==current['round']
            and re.fullmatch('[a-f0-9]{64}',candidate.get('tree_sha256','')),'candidate_origin_or_identity_changed')
        source=c.check_ref(candidate['archive'],self.config['allowed_roots'])
        folder=self.folder(row['case_id'])/('r%d'%current['round']);stage=folder/'candidate.staging';final=folder/'candidate'
        manifest=dict(schema='buildbench-validation-candidate-archive-v1',candidate=copy.deepcopy(candidate),
            request_sha256=c.digest(current['agent_request']))
        if not final.exists():
            stage.mkdir(parents=True,exist_ok=True);target=stage/'source.tar'
            if target.exists():c.need(c.sha(target)==candidate['archive']['sha256'],'partial_archive_changed')
            else:shutil.copyfile(source,target)
            b.once(stage/'manifest.json',manifest);stage.rename(final)
        c.need(c.read(final/'manifest.json')==manifest and c.sha(final/'source.tar')==candidate['archive']['sha256'],'archived_candidate_changed')
        admitted=copy.deepcopy(candidate);admitted['archive']=b.ref(final/'source.tar');return admitted

    def make_official_bundle(self,case_ids,target,*,suite_id):
        """Offline grouping after delivery. Candidate identity/history never changes."""
        from .source import make_bundle,source_filename
        c.need(case_ids and len(set(case_ids))==len(case_ids),'unique_group_cases_required')
        exports=[];rows=[];numbers=set()
        with host_lock(self.root/'writer.lock'):
            for cid in case_ids:
                row=self.case(cid);current=row['rounds'][-1];candidate=current['candidate'];spec=self.specs[cid]
                c.need(row['state'] in ('validation','waiting') and row.get('next_route')=='official'
                    and candidate and candidate['origin']=='this_experiment' and candidate['net_modified'] is True,
                    'pending_this_experiment_candidate_required')
                c.need(eligible(spec,'official') and spec['official'].get('suite_id')==suite_id,'qualified_group_suite_required')
                attempt=1+sum(x['request']['route']=='official' for x in current['validations'])
                task_root=self.folder(cid)/'tasks'
                for intent in task_root.glob('*/intent.json'):
                    prior=c.read(intent)
                    same_attempt=(self.config.get('official_submission')!='operator_batch'
                        or prior.get('attempt')==attempt)
                    c.need(not(prior.get('round')==current['round'] and prior.get('route')=='official' and same_attempt),
                        'saved_official_intent_must_not_be_repacked')
                if self.config.get('official_submission')=='operator_batch':
                    for marker in task_root.glob('*/official-intent-binding.json'):
                        c.need(not any(row['case_id']==cid and row['round']==current['round']
                            and row.get('attempt')==attempt for row in c.read(marker).get('group_candidates',[])),
                            'saved_official_group_intent_must_not_be_repacked')
                c.check_ref(candidate['archive'],self.config['allowed_roots']);audit=candidate['delivery']
                c.need(audit['status']=='verified' and audit.get('source_origin')!='original','verified_delivery_required')
                dsc=c.plain(audit['dsc']);c.need(c.sha(dsc)==audit['dsc_sha256'],'delivery_DSC_changed')
                for item in audit['source_files']:
                    path=c.plain(dsc.parent/source_filename(item['name']))
                    c.need(path.stat().st_size==item['bytes'] and c.sha(path)==item['sha256'],'delivery_attachment_changed')
                exports.append((cid,audit));rows.append(row);numbers.add(current['round'])
            c.need(len(numbers)==1,'same_round_group_required')
            target=c.plain(Path(target).absolute());c.need(any(target.is_relative_to(c.plain(root)) for root in self.config['allowed_roots']),'bundle_outside_allowed_roots')
            if self.config.get('official_submission')=='operator_batch':
                c.need(not target.exists(),'preserve_existing_bundle')
                temporary=target.with_name('.packing-'+uuid.uuid4().hex[:12])
                make_bundle(exports,temporary,suite_id=suite_id,portable_source_files=True)
                c.need(not target.exists(),'preserve_existing_bundle')
                temporary.rename(target)
            else:make_bundle(exports,target,suite_id=suite_id)
            ref=b.ref(target)
            for row in rows:
                row['rounds'][-1]['official_bundle']=ref;self.persist(row)
            return ref

    def _official_group(self,target):
        c.need(self.config.get('official_submission')=='operator_batch','operator_batch_policy_required')
        c.need(c.sha(self.root/'freeze.json')==self.sha,'experiment_freeze_changed')
        target=c.plain(Path(target).absolute())
        c.need(any(target.is_relative_to(c.plain(root)) for root in self.config['allowed_roots']),
            'bundle_outside_allowed_roots')
        with zipfile.ZipFile(target) as archive:
            c.need(archive.getinfo('manifest.json').file_size<=1024*1024,'official_group_manifest_size_limit')
            manifest=json.loads(archive.read('manifest.json'))
        suite=manifest['suite_id'];ids=[entry['case_id'] for entry in manifest['cases']]
        c.need(manifest['schema_version']=='0.1' and ids and len(ids)==len(set(ids)),
            'official_group_manifest_invalid')
        bundle=b.ref(target);requests=[];candidates=[]
        for cid in ids:
            row=self.case(cid);current=row['rounds'][-1] if row['rounds'] else {}
            spec=self.specs[cid]
            c.need(row['state'] in ('validation','waiting') and row.get('next_route')=='official'
                and eligible(spec,'official') and spec['official'].get('suite_id')==suite
                and current.get('official_bundle')==bundle,'official_group_not_bound_to_pending_candidate')
            attempt=1+sum(item['request']['route']=='official' for item in current['validations'])
            c.need(attempt<=self.config['max_validation_attempts'],'validation_retry_limit')
            request=self.request(row,'validation',route='official',attempt=attempt)
            requests.append(request)
            candidates.append({key:request[key] for key in ('case_id','round','attempt','candidate_sha256','original_sha256')} | {'bundle':bundle})
        from .official_validation import group_payload, _intent_identity
        payload=group_payload(self.config['experiment_id'],suite,self.freeze['simulation'],candidates)
        return requests,payload,_intent_identity(payload)

    def plan_official_group(self,target):
        """Inspect the exact approval digest without loading a runtime or a website client."""
        with host_lock(self.root/'writer.lock'):
            _,payload,identity=self._official_group(target)
            return dict(intent_id=identity,intent_sha256=c.digest(payload),payload=payload)

    def submit_official_group(self,runtime,target,authorization=None):
        """Stage only the entire frozen ZIP; never run an Agent during this operation."""
        c.need(bool(getattr(runtime,'simulation',False))==self.freeze['simulation'],'runtime_simulation_boundary')
        c.need(getattr(runtime,'config',None)==self.config,'service_frozen_config_changed')
        with host_lock(self.root/'writer.lock'):
            c.need(not (self.root/'STOP').exists(),'experiment_STOP_blocks_official_group')
            requests,payload,_=self._official_group(target)
            adapter=getattr(runtime,'official_adapter',None)
            c.need(adapter and adapter.contract.get('suite')==payload['suite'],'official_group_suite_binding_changed')
            return runtime.submit_batch(requests,[self.task_directory(row) for row in requests],authorization)

    def _step(self,row,runtime,allow_new_agent=True):
        cid=row['case_id'];spec=self.specs[cid]
        if row['state'] in TERMINAL or row['state']=='blocked':return
        if not row['rounds'] or row['state']=='ready':
            if not allow_new_agent:return
            if not choose_route(self.config,spec)['route']:row.update(state='blocked',reason='no_admitted_validation_route');return
            if row['rounds']:
                last=row['rounds'][-1];self.checked_feedback(last['validations'][-1]['request'],last['feedback'],last['validations'][-1].get('official_binding'))
                c.check_ref(last['candidate']['archive'],self.config['allowed_roots'])
            gate=runtime.admit_agent(self.config,cid)
            if not gate.get('allowed'):
                # A prior round is complete. Remain at the new Agent admission step;
                # "waiting" with a prior candidate would re-enter its validation.
                row.update(state='ready' if row['rounds'] else 'waiting',reason='Agent_'+gate.get('reason','admission'));return
            if not self.freeze['simulation']:
                materials=spec.get('input_materials',{})
                c.need(set(materials)>={'source_archive','initial_log','case_metadata'}
                    and materials['source_archive']['sha256']==spec['original_sha256'],'original_material_bindings_required')
                for key,ref in materials.items():
                    # Continuation takes the checked latest feedback above, not the
                    # potentially multi-GB R1 log. Keep the original binding in freeze.
                    if key=='initial_log' and row['rounds'] and self.config.get('launch_profile') in (
                        PUBLIC200_PROFILE,RESOURCE_CORRECTION_PROFILE):continue
                    c.check_ref(ref,self.config['allowed_roots'])
            number=len(row['rounds'])+1;c.need(number<=self.config['max_rounds'],'fourth_Agent_round_forbidden')
            row['rounds'].append(dict(round=number,candidate=None,feedback=None,validations=[],agent_request=None,agent_receipt=None))
            row.update(state='agent');self.persist(row)
        current=row['rounds'][-1]
        if current['candidate'] is None:
            request=self.request(row,'agent');current['agent_request']=request;self.persist(row)
            result=self.task(runtime,request)
            if result is None:row.update(state='waiting',reason='Agent_running_or_unknown');return
            current['agent_receipt']=b.ref(self.folder(cid)/'tasks'/request['task_id']/'receipt.json')
            current['actual_Agent_executed']=result.get('actual_Agent_executed')
            if result['delivery_status']!='candidate_saved':
                c.need(result['delivery_status'] in TERMINAL,'unknown_Agent_delivery_status')
                row.update(state=result['delivery_status'],reason='Agent_delivery_terminal_no_substitute_candidate');return
            current['candidate']=self.archive_candidate(row,result['candidate'])
            previous=[item['candidate']['tree_sha256'] for item in row['rounds'][:-1] if item['candidate']]
            if current['candidate']['tree_sha256'] in previous:row.update(state='duplicate',reason='known_candidate_without_new_evidence');return
            choice=choose_route(self.config,spec);row['route_history'].append(dict(round=current['round'],**choice))
            row.update(state='validation',next_route=choice['route']);return
        route=row['next_route'];attempt=1+sum(item['request']['route']==route for item in current['validations'])
        if attempt>self.config['max_validation_attempts']:row.update(state='blocked',reason='validation_retry_limit');return
        operator_batch=route=='official' and self.config.get('official_submission')=='operator_batch'
        if operator_batch and not current.get('official_bundle'):
            row.update(state='waiting',reason='official_waiting_for_bundle');return
        request=self.request(row,'validation',route=route,attempt=attempt)
        has_intent=getattr(runtime,'has_official_group_intent',None)
        if operator_batch and not (has_intent and has_intent(request,self.task_directory(request))):
            row.update(state='waiting',reason='official_waiting_for_group_admission');return
        result=self.task(runtime,request)
        if result is None:row.update(state='waiting',reason=route+'_validation_running_or_unknown');return
        feedback=self.checked_feedback(request,result['feedback'],result.get('official_binding'))
        if feedback['status'] in ('waiting','unknown'):
            # A nonterminal observation cannot be a durable terminal receipt.
            row.update(state='waiting',reason='validation_nonterminal_feedback');return
        current['validations'].append(dict(request=request,feedback=feedback,
            receipt=b.ref(self.folder(cid)/'tasks'/request['task_id']/'receipt.json'),official_binding=result.get('official_binding')))
        current['feedback']=feedback
        if feedback['status']=='passed':
            row['local_estimate_success' if route=='local' else 'official_confirmed_success']=True
            row['local_success_candidate_sha256' if route=='local' else 'official_success_candidate_sha256']=request['candidate_sha256']
            if route=='official':row.update(state='passed_official');return
            if self.config['stop_goal']=='local_estimate':row.update(state='passed_local');return
            if not eligible(spec,'official'):row.update(state='blocked',reason='official_confirmation_route_not_admitted');return
            row.update(state='validation',next_route='official');return
        if feedback['category']=='source_failure' and feedback['actionable'] is True:
            row.update(state='ready' if current['round']<self.config['max_rounds'] else 'rounds_exhausted');return
        other='official' if route=='local' else 'local'
        if (feedback['category'] in ('environment_blocked','runner_blocked') and feedback.get('infrastructure_failure_proven') is True
                and feedback.get('infrastructure_evidence') and feedback.get('raw_status') not in ('timeout','cancelled','invalid_worktree')
                and self.config['mode']=='auto'
                and eligible(spec,other) and not any(item['request']['route']==other for item in current['validations'])):
            row['route_history'].append(dict(round=current['round'],route=other,reason='infrastructure_same_candidate_fallback',
                evidence=copy.deepcopy(spec[other]['evidence']),rule_version='qualified-local-first-v1'))
            row.update(state='validation',next_route=other);return
        row.update(state='blocked',reason=feedback['category'])

    def resume_validation(self,cid,repair):
        with host_lock(self.root/'writer.lock'):
            row=self.case(cid);last=row['rounds'][-1];feedback=last['feedback']
            c.need(row['state']=='blocked' and feedback['category'] in ('environment_blocked','runner_blocked')
                and repair.get('schema')=='buildbench-validation-infrastructure-repair-v1'
                and repair.get('experiment_id')==self.config['experiment_id'] and repair.get('case_id')==cid
                and repair.get('candidate_sha256')==last['candidate']['tree_sha256']
                and repair.get('feedback_sha256')==c.digest(feedback) and repair.get('reason') and repair.get('evidence')
                and repair.get('route') in ('local','official') and eligible(self.specs[cid],repair['route']),
                'same_candidate_infrastructure_repair_evidence_required')
            b.once(self.folder(cid)/'repairs'/(c.digest(repair)+'.json'),repair)
            if repair['route']=='official' and self.config.get('official_submission')=='operator_batch':
                last.pop('official_bundle',None)
            row.update(state='validation',next_route=repair['route']);self.persist(row)

    def run(self,runtime,*,passes=16,new_agent_limit=None):
        c.need(bool(getattr(runtime,'simulation',False))==self.freeze['simulation'],'runtime_simulation_boundary')
        if new_agent_limit is None:new_agent_limit=self.config.get('operator_agent_slice')
        c.need(new_agent_limit is None or (type(new_agent_limit) is int and 0<=new_agent_limit<=200),
            'invalid_new_Agent_round_limit')
        started=0
        if not self.freeze['simulation']:authorize(self.config,getattr(runtime,'authorization',None),stage='observe')
        with host_lock(self.root/'writer.lock'):
            c.need(c.sha(self.root/'freeze.json')==self.sha,'experiment_freeze_changed')
            for _ in range(passes):
                changed=False
                with getattr(runtime,'observation_pass',nullcontext)():
                    for cid in self.specs:
                        if (self.root/'STOP').exists():return self.export()
                        row=self.case(cid);before=c.digest(row);prior_rounds=len(row['rounds'])
                        try:self._step(row,runtime,allow_new_agent=new_agent_limit is None or started<new_agent_limit)
                        except (ValueError,OSError) as error:row.update(state='blocked',reason=str(error))
                        started+=len(row['rounds'])-prior_rounds
                        if before!=c.digest(row):self.persist(row);changed=True
                if not changed:break
        return self.export()

    def export(self):
        cases=[self.case(cid) for cid in self.specs];actual=[item.get('actual_Agent_executed') for row in cases for item in row['rounds']]
        return dict(schema='buildbench-validation-rounds-export-v1',run_id=self.freeze['run_id'],experiment_id=self.config['experiment_id'],
            freeze_sha256=self.sha,fixed_case_ids=list(self.specs),fixed_denominator=len(cases),simulation=self.freeze['simulation'],
            actual_Agent_executed=False if self.freeze['simulation'] else True if True in actual else None if actual else False,
            experiment_route={'local':'pure_local_three_rounds','official':'pure_official_three_rounds','auto':'mixed_feedback_three_rounds'}[self.config['mode']],
            cases=cases,semantics='execution_facts_only_no_new_score_formula')

    def compat_export(self):
        """Read-only legacy view. Original requests and route results stay intact."""
        value=self.export();cases=[]
        mapping=dict(passed_local='passed',passed_official='passed',ready='ready',agent='running',validation='running',
            blocked='undetermined',waiting='undetermined',delivery_failed='no_legal_delivery',timeout='agent_error',input_blocked='runner_blocked')
        for case in value['cases']:
            rounds=[]
            for row in case['rounds']:
                candidate=row['candidate'] or dict(available=False);builds=[]
                for index,item in enumerate(row['validations'],1):
                    feedback=item['feedback'];raw=item['request'];request={**raw,'attempt':index,'input_candidate_sha256':raw['candidate_sha256']}
                    diagnostic=dict(schema='buildbench-build-diagnosis-v1',phase=feedback['phase'],category=feedback['category'],
                        evidence=[feedback.get('log') or {},feedback.get('artifact_evidence') or {}],
                        reasons=[feedback.get('evidence_context',{}).get('reason','verified_validation_status')],uncertainties=[],
                        trusted_feedback=feedback['actionable'],suggested_action='continue_if_actionable_else_preserve',
                        raw_status=feedback['raw_status'],returncode=None)
                    builds.append(dict(attempt=index,request=request,original_request=raw,diagnosis=diagnostic,
                        feedback=feedback,receipt=item['receipt'],route=raw['route']))
                rounds.append(dict(round=row['round'],agent=dict(request=row['agent_request'],receipt=row['agent_receipt']),
                    candidate=candidate,builds=builds))
            cases.append(dict(schema='buildbench-case-state-v1',case_id=case['case_id'],freeze_sha256=self.sha,
                state=mapping.get(case['state'],case['state']),configuration_status='configuration_checked',rounds=rounds,
                original_state=case['state'],local_estimate_success=case['local_estimate_success'],
                official_confirmed_success=case['official_confirmed_success'],raw_case=case))
        return dict(schema='buildbench-runner-export-v1',run_id=value['run_id'],freeze_sha256=self.sha,
            fixed_case_ids=value['fixed_case_ids'],experiment_kind='simulation' if self.freeze['simulation'] else 'validation_rounds',
            agent_executed=value['actual_Agent_executed'],purpose='three_round_development_facts',cases=cases,
            semantics='execution_facts_and_diagnostics_only',source_protocol=value['schema'])


class SimulatedRuntime:
    simulation=True
    def __init__(self,root,*,outcomes=None,agent_outcomes=None,duplicate=False,blocked_gate=None,quality='clean'):
        self.root=c.plain(Path(root).absolute());self.root.mkdir(parents=True,exist_ok=True)
        self.outcomes=outcomes or {};self.agent_outcomes=agent_outcomes or ['candidate_saved'];self.duplicate=duplicate
        self.blocked_gate=blocked_gate;self.quality=quality
        if not (self.root/'service.json').exists():save(self.root/'service.json',dict(simulation=True,calls=[],unknown_reservations=['preserved-fixture']))
    @property
    def calls(self):return c.read(self.root/'service.json')['calls']
    @property
    def counts(self):return {kind:sum(row['kind']==kind for row in self.calls) for kind in ('agent','local','official')}
    @property
    def agent_requests(self):return [row['request'] for row in self.calls if row['kind']=='agent']
    @property
    def validation_requests(self):return [row['request'] for row in self.calls if row['kind']!='agent']
    def admit_agent(self,config,cid):return dict(allowed=self.blocked_gate is None,reason=self.blocked_gate or 'simulated_admitted')
    def _record(self,request,result,kind):
        value=c.read(self.root/'service.json');c.need(not any(row['request']['task_id']==request['task_id'] for row in value['calls']),'simulation_repeated_external_stage')
        b.once(self.root/(request['task_id']+'.json'),result);value['calls'].append(dict(kind=kind,request=request));save(self.root/'service.json',value)
        return result
    def observe_agent(self,request,directory):return self._observe(request)
    def observe_validation(self,request,directory):return self._observe(request)
    def _observe(self,request):
        path=self.root/(request['task_id']+'.json')
        return dict(state='completed',result=c.read(path)) if path.exists() else dict(state='unknown')
    def perform_agent(self,request,directory):
        number=request['round'];status=self.agent_outcomes[min(number-1,len(self.agent_outcomes)-1)]
        result=dict(state='completed',binding=c.digest(request),task_id=request['task_id'],delivery_status=status,
            actual_Agent_executed=False,model_request_states=['simulated_settled'])
        if status=='candidate_saved':
            path=self.root/(request['task_id']+'.tar');path.write_bytes(b'ISOLATED SIMULATED SOURCE '+request['case_id'].encode()+str(1 if self.duplicate else number).encode())
            result['candidate']=dict(origin='this_experiment',net_modified=True,case_id=request['case_id'],round=number,
                tree_sha256=c.sha(path),archive=b.ref(path),bundle=b.ref(path),quality=self.quality)
        return self._record(request,result,'agent')
    def perform_validation(self,request,directory):
        route=request['route'];choices=self.outcomes.get(route,['passed']);index=sum(row['kind']==route and row['request']['case_id']==request['case_id'] for row in self.calls)
        category=choices[min(index,len(choices)-1)];log=self.root/(request['task_id']+'.log');log.write_text('fixture.cc:19: error: isolated source failure\n',encoding='utf-8')
        raw=dict(raw_status='succeeded' if category=='passed' else 'failed' if category=='source_failure' else 'system_error',
            category=category,phase='compile',log={**b.ref(log),'completeness':'public_excerpt' if route=='official' else 'full_public'},
            evidence_context=dict(excerpt='fixture.cc:19: error: isolated source failure',reason='explicit isolated fixture diagnostic'),
            structured_evidence=dict(kind='compiler_diagnostic',source=route,phase='compile',location='fixture.cc:19'),
            artifact_evidence=dict(verified=True,task_id=request['task_id'],candidate_sha256=request['candidate_sha256']),
            complete_build=True,required_checks_passed=True,environment_bound=True,
            additional_quality=dict(status=self.quality,scope='extra_ABI_only'))
        if category in ('environment_blocked','runner_blocked'):
            raw.update(infrastructure_failure_proven=True,infrastructure_evidence=['isolated-preflight-fixture-v1'])
        value=normalize_feedback(request,raw)
        result=dict(state='completed',binding=c.digest(request),task_id=request['task_id'],feedback=value)
        return self._record(request,result,route)


def main():
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest='action',required=True)
    item=sub.add_parser('prepare');item.add_argument('config');item.add_argument('directory')
    for action in ('status','simulate','run'):
        item=sub.add_parser(action);item.add_argument('directory')
        if action=='run':
            item.add_argument('--authorization',required=True)
            item.add_argument('--new-agent-limit',type=int,help='max new rounds in this invocation; 0 only observes existing work')
            item.add_argument('--official-bundle')
            item.add_argument('--official-authorization')
    pack=sub.add_parser('pack-official');pack.add_argument('directory');pack.add_argument('bundle')
    pack.add_argument('--suite',required=True);pack.add_argument('case_ids',nargs='+')
    plan=sub.add_parser('plan-official');plan.add_argument('directory');plan.add_argument('bundle')
    args=parser.parse_args()
    if args.action=='prepare':
        cfg=c.read(args.config);c.need(cfg.get('execution_enabled') is False and cfg.get('website_write_enabled') is False,'only_disabled_preparation_here')
        batch=RoundBatch.create(Path(args.directory),cfg);(batch.root/'STOP').write_text('Prepared only; fresh authorization required.\n')
    else:batch=RoundBatch(args.directory)
    if args.action=='run':
        c.need(bool(args.official_bundle)==bool(args.official_authorization),'paired_official_bundle_and_authorization_required')
        auth=c.read(args.authorization);authorize(batch.config,auth,stage='observe')
        c.need(not (batch.root/'STOP').exists(),'experiment_STOP_blocks_execution')
        runtime=load_runtime(batch.config,auth)
        if args.official_bundle:
            result=batch.submit_official_group(runtime,args.official_bundle,c.read(args.official_authorization))
            print(json.dumps(result,ensure_ascii=False));return
        batch.run(runtime,new_agent_limit=args.new_agent_limit)
    elif args.action=='pack-official':
        c.need(batch.config.get('official_submission')=='operator_batch','operator_batch_policy_required')
        result=batch.make_official_bundle(args.case_ids,args.bundle,suite_id=args.suite)
        print(json.dumps(result,ensure_ascii=False));return
    elif args.action=='plan-official':
        print(json.dumps(batch.plan_official_group(args.bundle),ensure_ascii=False));return
    elif args.action=='simulate':
        c.need(batch.freeze['simulation'],'simulation_batch_required');batch.run(SimulatedRuntime(batch.root/'simulated-service'))
    print(json.dumps(batch.export(),ensure_ascii=False))

if __name__=='__main__':main()
