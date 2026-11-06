"""Explicitly injected three-round service; no provider discovery or real fallback.

Production backends must carry new_frozen_backend=True and
validation_rounds_binding={experiment_id, config_sha256}. The caller owns that
trusted boundary. A JSON configuration never creates or authenticates a backend.
"""
import copy
from contextlib import contextmanager
from pathlib import Path

from . import case_catalog as c
from .source import save


class ServiceRuntime:
    def __init__(self, config, *, backend=None, official_adapter=None, authorization=None, simulation=False):
        self.config=copy.deepcopy(config);self.backend=backend;self.official_adapter=official_adapter
        self.authorization=copy.deepcopy(authorization);self.simulation=bool(simulation)
        self._group_observations=None
        if not self.simulation:
            from .validation_rounds import authorize
            authorize(self.config,self.authorization,stage='observe')
            binding=getattr(backend,'validation_rounds_binding',{})
            c.need(backend is not None and getattr(backend,'new_frozen_backend',False) is True
                and binding.get('experiment_id')==self.config['experiment_id']
                and binding.get('config_sha256')==c.digest(self.config),'new_frozen_backend_not_bound')
        else:
            c.need(backend is None or getattr(backend,'simulation',False) is True,'simulation_backend_required')
        if official_adapter is not None:
            c.need(official_adapter.simulation==self.simulation,'official_service_simulation_boundary')
            c.need(official_adapter.contract.get('experiment_id')==self.config['experiment_id'],'official_service_experiment_binding')
        if not self.simulation and self.config.get('launch_profile')=='public200_three_rounds_v1':
            website=c.read(c.check_ref(self.config['website_access'],self.config['allowed_roots']))
            c.need(official_adapter is not None and all(official_adapter.contract.get(key)==website[key]
                for key in ('suite','max_batch_size','max_bundle_bytes','max_active_tasks'))
                and official_adapter.contract.get('supported_cases')==website['supported_case_ids'],
                'public200_official_adapter_not_bound_to_verified_contract')

    @contextmanager
    def observation_pass(self):
        """Read each grouped receipt once per sweep; a later sweep observes afresh."""
        self._group_observations={}
        try:yield
        finally:self._group_observations=None

    def admit_agent(self, config, cid):
        c.need(c.digest(config)==c.digest(self.config),'service_frozen_config_changed')
        if not self.simulation:
            from .validation_rounds import authorize
            try:authorize(self.config,self.authorization,stage='agent')
            except (ValueError,KeyError) as error:return dict(allowed=False,reason=str(error))
        c.need(self.backend is not None,'new_frozen_backend_not_bound')
        gate=getattr(self.backend,'admit_agent',None)
        if gate is None:
            return dict(allowed=False,reason='backend_budget_STOP_admission_not_bound')
        result=gate(copy.deepcopy(config),cid)
        c.need(isinstance(result,dict) and type(result.get('allowed')) is bool,'backend_admission_contract')
        return result

    def _agent_result(self, request, result):
        result=copy.deepcopy(result)
        c.need(isinstance(result,dict),'Agent_result_required')
        if result.get('state')!='completed':return result
        c.need(result.get('task_id')==request['task_id'] and result.get('binding')==c.digest(request),'Agent_service_binding_changed')
        c.need(type(result.get('actual_Agent_executed')) is bool,'actual_Agent_execution_evidence_required')
        states=result.get('model_request_states')
        c.need(isinstance(states,list),'Agent_request_accounting_required')
        result['raw_model_request_states']=copy.deepcopy(states)
        result['model_request_states']=[row.get('status') if isinstance(row,dict) else row for row in states]
        c.need(all(row in ('settled','simulated_settled') for row in result['model_request_states']),'unsettled_Agent_requests_preserved')
        if not self.simulation:c.need('simulated_settled' not in result['model_request_states'],'simulated_accounting_in_production')
        return result

    def perform_agent(self, request, directory):
        gate=self.admit_agent(self.config,request['case_id'])
        c.need(gate.get('allowed') is True,'Agent_admission:'+gate.get('reason','blocked'))
        return self._agent_result(request,self.backend.perform_agent(copy.deepcopy(request),Path(directory)))

    def observe_agent(self, request, directory):
        c.need(self.backend is not None,'new_frozen_backend_not_bound')
        result=self.backend.observe_agent(copy.deepcopy(request),Path(directory))
        if result.get('state')=='completed' and 'result' in result:
            return dict(state='completed',result=self._agent_result(request,result['result']))
        checked=self._agent_result(request,result)
        return dict(state='completed',result=checked) if checked.get('state')=='completed' else checked

    def _local(self, request, directory, observe=False):
        c.need(self.backend is not None,'local_validation_backend_not_bound')
        name='observe_local' if observe else 'validate_local'
        result=copy.deepcopy(getattr(self.backend,name)(copy.deepcopy(request),Path(directory)))
        if result.get('state')=='completed' and 'result' in result:
            result=result['result']
        c.need(isinstance(result,dict),'local_validation_result_required')
        if result.get('state')=='completed' and result.get('feedback',{}).get('status') in ('waiting','unknown'):
            result['state']='running' if result['feedback']['status']=='waiting' else 'unknown'
        return result

    def _official(self, request, directory, observe=False):
        adapter=self.official_adapter;c.need(adapter is not None,'official_browser_channel_not_bound')
        c.need(request.get('experiment_id')==self.config['experiment_id'],'official_stage_experiment_binding')
        candidate=request['candidate'];bundle=candidate['bundle']
        c.need(bundle['sha256']==request.get('bundle_sha256') and candidate['tree_sha256']==request['candidate_sha256'],'official_stage_candidate_binding')
        row=dict(case_id=request['case_id'],round=request['round'],candidate_sha256=request['candidate_sha256'],
                 original_sha256=request['original_sha256'],bundle=copy.deepcopy(bundle))
        operator_batch=self.config.get('official_submission')=='operator_batch'
        if operator_batch:row['attempt']=request['attempt']
        path=Path(directory)/'official-intent-binding.json'
        stored=c.read(path) if path.is_file() else None
        if stored:c.need(stored['stage_request_sha256']==c.digest(request),'official_stage_request_changed')
        group=stored.get('group_candidates',[row]) if stored else [row]
        c.need(row in group,'official_group_candidate_changed')
        auth=stored.get('group_authorization') if stored and 'group_authorization' in stored else (self.authorization or {}).get('official_authorizations',{}).get(request['task_id'])
        def submit_once():
            if not self.simulation:
                from .validation_rounds import authorize
                authorize(self.config,self.authorization,stage='official')
            # Admission must precede even the service's local stage marker.
            payload=adapter._payload(group)
            adapter._authorize(payload,auth)
            if stored:
                from .official_validation import _intent_identity
                c.need(_intent_identity(payload)==stored['intent_id'],'official_group_intent_changed')
            try:
                return adapter.submit(group,authorization=auth)
            except ValueError as error:
                if str(error)=='official_active_task_limit_wait':
                    return dict(status='slot_wait', feedback=[])
                raise
        if observe or operator_batch:
            if not path.is_file():return dict(state='unknown',reason='official_intent_not_known_no_resubmit')
            stored=c.read(path);c.need(stored['stage_request_sha256']==c.digest(request),'official_stage_request_changed')
            if adapter.intent_path(stored['intent_id']).is_file():
                identity=stored['intent_id'];cache=self._group_observations if operator_batch else None
                if cache is not None and identity in cache:result=cache[identity]
                else:
                    result=adapter.recover(identity)
                    if cache is not None:cache[identity]=result
            elif not operator_batch:
                # The adapter guarantees no remote write without its durable intent.
                # Busy slots and a crash before that intent can safely be admitted again.
                result=submit_once()
            else:
                return dict(state='unknown',reason='official_group_not_admitted_no_submit')
        else:
            if path.exists():return self._official(request,directory,observe=True)
            if not self.simulation:
                from .validation_rounds import authorize
                authorize(self.config,self.authorization,stage='official')
            # Save the deterministic identity before submit, closing a service crash window.
            payload=adapter._payload(group)
            adapter._authorize(payload,auth)
            if stored:
                from .official_validation import _intent_identity
                c.need(_intent_identity(payload)==stored['intent_id'],'official_group_intent_changed')
            from .official_validation import _intent_identity
            intent_id=_intent_identity(adapter._payload([row]))
            save(path,dict(stage_request_sha256=c.digest(request),intent_id=intent_id))
            result=submit_once()
        status=result.get('status','unknown')
        feedback=next((copy.deepcopy(item) for item in result.get('feedback',[]) if item.get('case_id')==request['case_id']),None)
        if feedback is None and not operator_batch and result.get('task_id') and status in (
                'failed','build_failed','invalid_worktree','system_error','cancelled','timeout'):
            from .validation_feedback import normalize_feedback,validate_feedback
            official_request={**request,'task_id':result['task_id']}
            feedback=validate_feedback(official_request,normalize_feedback(official_request,dict(
                raw_status=status,phase=result.get('receipt',{}).get('phase','unknown'))),[adapter.root/'logs'])
        if feedback is None and status=='succeeded' and not operator_batch:
            raise ValueError('official_terminal_success_evidence_missing')
        if (operator_batch and feedback and feedback['status']=='failed' and not feedback['actionable']
                and feedback['category'] in ('undetermined','source_failure')):
            return dict(state='unknown',reason='official_failure_log_evidence_pending',
                        task_id=request['task_id'],official_task_id=result.get('task_id'))
        if feedback is None or feedback.get('status') in ('waiting','unknown'):
            return dict(state='running' if status in ('checking','queued','preparing','running','cancelling','slot_wait') else 'unknown',task_id=request['task_id'],
                        official_task_id=result.get('task_id'),reason=status)
        real_task=result.get('task_id')
        proof=result.get('case_receipt_refs',{}).get(request['case_id'])
        if not operator_batch:proof=proof or result.get('receipt_ref')
        c.need(feedback.get('task_id')==real_task and proof,'official_confirmed_receipt_required')
        feedback.update(stage_task_id=request['task_id'],official_task_id=real_task)
        value=dict(state='completed',task_id=request['task_id'],binding=c.digest(request),feedback=feedback,
            official_binding=dict(stage_task_id=request['task_id'],official_task_id=real_task,
                                  intent_id=result['intent']['intent_id'],receipt=proof))
        return value

    def has_official_group_intent(self,request,directory):
        adapter=self.official_adapter
        marker=Path(directory)/'official-intent-binding.json'
        if adapter is None or not marker.is_file():return False
        value=c.read(marker)
        c.need(value['stage_request_sha256']==c.digest(request),'official_stage_request_changed')
        c.need(bool(value.get('group_candidates')),'operator_batch_group_binding_required')
        return adapter.intent_path(value['intent_id']).is_file()

    def submit_batch(self, requests, directories, authorization=None):
        """Explicit same-round shared-bundle batch; stages subsequently only recover it.

        authorization is a new hash-bound adapter authorization. Only its public
        approval fields are archived; credentials are never accepted here.
        """
        from .official_validation import _intent_identity
        from .vm_authority import host_lock
        adapter=self.official_adapter
        c.need(adapter is not None and requests and len(requests)==len(directories),'official_batch_requests_required')
        c.need(len({str(Path(directory).absolute()) for directory in directories})==len(directories),'official_batch_stage_directories_unique')
        rows=[]
        for request in requests:
            c.need(request.get('route')=='official' and request.get('experiment_id')==self.config['experiment_id'],'official_batch_request_binding')
            candidate=request['candidate'];bundle=candidate['bundle']
            c.need(candidate['tree_sha256']==request['candidate_sha256'] and bundle['sha256']==request['bundle_sha256'],'official_batch_candidate_binding')
            rows.append(dict(case_id=request['case_id'],round=request['round'],candidate_sha256=request['candidate_sha256'],
                             original_sha256=request['original_sha256'],bundle=copy.deepcopy(bundle)))
            if self.config.get('official_submission')=='operator_batch':rows[-1]['attempt']=request['attempt']
        payload=adapter._payload(rows);identity=_intent_identity(payload)
        auth=copy.deepcopy(authorization)
        if auth is not None:
            fields={'explicit','scope','experiment_id','intent_sha256','issued_at','expires_at'}
            c.need(isinstance(auth,dict) and set(auth)<=fields,'official_batch_public_authorization_fields_only')
        if not self.simulation:
            from .validation_rounds import authorize
            authorize(self.config,self.authorization,stage='official')
        adapter._authorize(payload,auth)
        markers=[(Path(directory)/'official-intent-binding.json',dict(stage_request_sha256=c.digest(request),
                 intent_id=identity,group_candidates=copy.deepcopy(payload['candidates']))
                 | ({} if self.config.get('official_submission')=='operator_batch' else {'group_authorization':auth}))
                 for request,directory in zip(requests,directories)]
        adapter.root.mkdir(parents=True,exist_ok=True)
        with host_lock(adapter.root/'group-service.lock'):
            for path,value in markers:
                if path.exists():c.need(c.read(path)==value,'official_batch_stage_intent_conflict')
            for path,value in markers:
                if not path.exists():save(path,value)
            if adapter.intent_path(identity).is_file():
                return adapter.recover(identity)
            try:return adapter.submit(payload['candidates'],authorization=auth)
            except ValueError as error:
                if str(error)=='official_active_task_limit_wait':return dict(status='slot_wait',intent_id=identity,feedback=[])
                raise

    def perform_validation(self, request, directory):
        return self._official(request,directory) if request['route']=='official' else self._local(request,directory)

    def observe_validation(self, request, directory):
        value=self._official(request,directory,observe=True) if request['route']=='official' else self._local(request,directory,observe=True)
        return dict(state='completed',result=value) if value.get('state')=='completed' else value
