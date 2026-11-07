"""Explicit, fail-closed boundary for the fixed-list three-round Runner.

This module never discovers credentials or attaches an old paid experiment.
A production backend must be newly frozen for this experiment. Offline tests
can inject an inert backend with ``simulation=True``; this does not grant pay.
"""
from __future__ import annotations

import copy
import datetime as dt
from pathlib import Path
import re

from . import platform_rounds as platform

MODE = 'validation_rounds'


class AgentAdmissionRefused(ValueError):
    """Preserve a structured prelaunch denial for the outer shared scheduler."""
    def __init__(self, grant):
        self.grant = copy.deepcopy(grant)
        super().__init__(grant.get('reason', 'driver_budget_or_runtime_admission_refused'))

    def as_dict(self):
        return copy.deepcopy(self.grant)


def need(ok, reason):
    if not ok:
        raise ValueError('validation_rounds_'+reason)


def _hash(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None


def validate_agent_request(request):
    """Bind continuation to the exact last accepted candidate and feedback.

``original_sha256`` identifies the original input, not necessarily its extracted
tree. Tree identities remain in the candidate and native VM proof separately.
    """
    number=request.get('round');history=request.get('history')
    need(type(number) is int and 1 <= number <= 3, 'round_limit')
    need(all(isinstance(request.get(k),str) and request[k] for k in
             ('experiment_id','case_id','task_id')), 'request_identity')
    need(all(_hash(request.get(k)) for k in
             ('freeze_sha256','original_sha256','input_candidate_sha256')), 'request_hash')
    need(request.get('agent_total_seconds') == 1200, 'local_experiment_time_limit')
    need(isinstance(history,list) and len(history)==number-1, 'complete_history_required')
    for index,row in enumerate(history,1):
        need(type(row.get('round')) is int and row['round']==index and row.get('case_id')==request['case_id']
             and row.get('original_sha256')==request['original_sha256'], 'history_identity')
        candidate=row.get('candidate')
        need(isinstance(candidate,dict) and _hash(candidate.get('tree_sha256')), 'history_candidate_required')
        feedback=row.get('feedback')
        need(isinstance(feedback,dict) and feedback.get('case_id')==request['case_id']
             and type(feedback.get('round')) is int and feedback['round']==index and feedback.get('original_sha256')==request['original_sha256']
             and feedback.get('candidate_sha256')==candidate['tree_sha256'], 'history_feedback_identity')
    if history:
        need(request.get('previous_candidate')==history[-1]['candidate']
             and request['input_candidate_sha256']==history[-1]['candidate']['tree_sha256'], 'previous_candidate_changed')
        need(request.get('feedback')==history[-1]['feedback'], 'latest_feedback_changed')
    else:
        need(request.get('previous_candidate') is None and request.get('feedback') is None, 'unexpected_previous_input')
        need(request['input_candidate_sha256']==request['original_sha256'], 'initial_input_identity_changed')
    return request


def validate_vm_config(config):
    """Validate the new mode without relaxing any legacy VM contract."""
    vm=config.get('vm_runner',{});control=config.get('controlled_runtime',{})
    need(config.get('experiment_mode')==MODE, 'VM_mode')
    ids=config.get('case_ids');binding=config.get('validation_rounds_binding',{})
    need(isinstance(ids,list) and ids and len(ids)==len(set(ids))
         and set(vm.get('routes',{}))==set(ids), 'VM_case_list')
    need(all(route.get('source_return_mode')=='posix_archive_v1' for route in vm['routes'].values()),
         'VM_POSIX_archive_required')
    need(type(config.get('external_max_rounds')) is int and 1<=config['external_max_rounds']<=3
         and config.get('max_build_attempts')==0
         and control.get('delivery_policy')=='after_delivery' and control.get('agent_total_seconds')==1200,
         'VM_runtime_contract')
    need(isinstance(binding.get('experiment_id'),str) and binding['experiment_id']
         and _hash(binding.get('freeze_sha256')), 'VM_new_experiment_binding')
    originals=binding.get('original_sha256s',{})
    need(set(originals)==set(ids) and all(_hash(value) for value in originals.values()), 'VM_original_input_bindings')
    from .vm_bridge import VM_UUID,ENGINE,REMOTE,FINGERPRINT,request_digest
    need(vm.get('schema')=='evident-vm-runner-v1' and vm.get('expected_vm_uuid')==VM_UUID
         and vm.get('expected_engine_id')==ENGINE and vm.get('remote_root')==REMOTE
         and vm.get('serial_root')==REMOTE+'-serial', 'VM_environment_identity')
    ssh=vm.get('ssh',{})
    need(ssh.get('host_key_sha256')==FINGERPRINT and ssh.get('user')=='bbvalidator'
         and ssh.get('port')==22, 'VM_SSH_identity')
    need(config.get('vm_runner_sha256')==request_digest(vm), 'VM_config_hash')
    # This lower-level config is the source-only native preparation contract.
    # Runtime activation uses an explicit FrozenBackend with its own admitted
    # Driver; toggling this preparation document cannot authorize that Driver.
    need(vm.get('paid_enabled') is not True and vm.get('execution_enabled') is not True
         and config.get('execution_enabled') is not True, 'native_execution_requires_bound_production_driver')
    return vm


def checked_agent_result(request,result,*,simulation=False):
    from .case_catalog import digest
    need(isinstance(result,dict) and result.get('state') in ('completed','running','unknown','not_started'),
         'invalid_agent_observation')
    need(result.get('task_id',request['task_id'])==request['task_id'], 'agent_receipt_task_changed')
    if result['state']!='completed':
        return result
    need(result.get('task_id')==request['task_id'] and result.get('binding')==digest(request),
         'agent_result_binding_changed')
    need(type(result.get('actual_Agent_executed')) is bool, 'actual_execution_evidence_required')
    states=result.get('model_request_states')
    need(isinstance(states,list), 'request_accounting_required')
    allowed=('settled','simulated_settled') if simulation else ('settled',)
    settled=all((item.get('status') if isinstance(item,dict) else item) in allowed for item in states)
    if result.get('candidate') is not None:
        need(settled, 'unsettled_model_request_candidate_blocked')
        need(result.get('delivery_status') in ('candidate_saved','unchanged'), 'candidate_delivery_status')
        candidate=result['candidate']
        need(_hash(candidate.get('tree_sha256')), 'candidate_tree_hash')
    return result


def checked_validation_result(request,result,allowed_roots):
    from .validation_feedback import validate_feedback
    from .case_catalog import digest
    need(isinstance(result,dict) and result.get('state') in ('completed','running','unknown','not_started'),
         'invalid_validation_observation')
    if result['state']=='completed':
        need(result.get('task_id')==request['task_id'] and result.get('binding')==digest(request),
             'validation_result_binding_changed')
        result=copy.deepcopy(result)
        result['feedback']=validate_feedback(request,result['feedback'],allowed_roots)
    return result


def bind_guest_request(request,native):
    """Attach normalized inputs after the exact prior guest logs are installed."""
    validate_agent_request(request)
    result=copy.deepcopy(native);core=copy.deepcopy(request)
    need(result.get('case_id')==core['case_id'] and result.get('round')==core['round'], 'native_request_identity')
    rows=result.get('previous',{}).get('rows',[])
    need(len(rows)==len(core['history']), 'native_request_history_length')
    for archived,row in zip(core['history'],rows):
        mapped=copy.deepcopy(row['validation']);original=copy.deepcopy(archived['feedback'])
        # Only the derived log location changes. Raw platform identities,
        # completeness and hashes continue to describe the original evidence.
        original['log']['path']=mapped['log']['path']
        need(original==mapped, 'native_feedback_content_changed')
        archived['feedback']=mapped
    if rows:core['feedback']=copy.deepcopy(rows[-1]['validation'])
    validate_agent_request(core)
    result['validation_rounds_request']=core
    return result


class FrozenBackend:
    """Combine explicitly selected, newly bound Driver adapters.

No driver is discovered or constructed here. Each supplied adapter must expose
``validation_rounds_admission`` equal to this complete admission. A legacy VM
experiment without that binding is rejected before its methods are called.
Agent adapters implement admit_agent/perform_agent/observe_agent; local build
adapters implement validate_local/observe_local. Existing driver adapters may
instead expose perform/observe when that is their already chosen protocol.
    """
    def __init__(self,agent_driver,local_validator,admission):
        self.agent_driver=agent_driver;self.local_validator=local_validator
        self._admission=copy.deepcopy(admission)

    @property
    def admission(self):return copy.deepcopy(self._admission)

    def validate_binding(self,operation):
        need(operation in self._admission.get('allowed_operations',[]),'backend_operation_not_admitted')
        component=self.agent_driver if operation in ('agent','observe_agent') else self.local_validator
        need(component is not None and getattr(component,'validation_rounds_admission',None)==self._admission,
             'backend_component_binding_changed')
        return component

    def admit_agent(self,config,cid):
        driver=self.validate_binding('agent')
        need(callable(getattr(driver,'admit_agent',None)),'driver_budget_admission_required')
        return driver.admit_agent(config,cid)

    def perform_agent(self,request,directory):
        driver=self.validate_binding('agent')
        perform=getattr(driver,'perform_agent',None) or getattr(driver,'perform',None)
        need(callable(perform),'bound_driver_perform_required')
        return perform(request,directory)

    def observe_agent(self,request,directory):
        driver=self.validate_binding('observe_agent')
        observe=getattr(driver,'observe_agent',None) or getattr(driver,'observe',None)
        need(callable(observe),'bound_driver_observe_required')
        return observe(request,directory)

    def validate_local(self,request,directory):
        validator=self.validate_binding('local')
        perform=getattr(validator,'validate_local',None) or getattr(validator,'perform',None)
        need(callable(perform),'bound_local_validator_required')
        return perform(request,directory)

    def observe_local(self,request,directory):
        validator=self.validate_binding('observe_local')
        observe=getattr(validator,'observe_local',None) or getattr(validator,'observe',None)
        need(callable(observe),'bound_local_observer_required')
        return observe(request,directory)


class Runtime:
    """Runner protocol; injected backend is an explicit trusted I/O boundary.

The default instance cannot launch paid work or a full build. An explicitly
supplied FrozenBackend must bind the new freeze and selected Agent/model/budget.
Official upload orchestration belongs to validation_rounds_service, which can
wrap this Runtime as its admitted Agent/local backend.
    """
    def __init__(self,directory_or_config,config=None,*,authorization=None,backend=None,simulation=False,clock=None):
        self.directory=None if config is None else Path(directory_or_config).absolute()
        self.config=copy.deepcopy(directory_or_config if config is None else config)
        self.authorization=copy.deepcopy(authorization);self.backend=backend;self.simulation=simulation
        self.clock=clock or (lambda:dt.datetime.now(dt.timezone.utc))

    @property
    def validation_rounds_binding(self):
        from .case_catalog import digest
        return dict(experiment_id=self.config.get('experiment_id'),config_sha256=digest(self.config))

    @property
    def new_frozen_backend(self):
        if self.simulation:return False
        try:self._production_admission('observe_agent');return True
        except (ValueError,KeyError,OSError,TypeError):return False

    def _production_admission(self,operation,request=None,*,cid=None):
        from . import case_catalog as c,validation_rounds as rounds
        readonly=operation.startswith('observe_')
        if not readonly:need(self.config.get('execution_enabled') is True,'execution_disabled')
        need(isinstance(self.backend,FrozenBackend),'new_frozen_backend_required')
        need(self.directory is not None,'production_freeze_directory_required')
        if not readonly:need(not (self.directory/'STOP').exists(),'STOP_preserved')
        rounds.authorize(self.config,self.authorization,stage='observe' if readonly else operation,now=self.clock())
        frozen=c.plain(self.directory/'freeze.json');freeze=c.read(frozen)
        need(freeze.get('schema')=='buildbench-validation-rounds-freeze-v1'
             and freeze.get('config')==self.config and freeze.get('simulation') is False,'production_freeze_changed')
        package=self.config.get('agent',{});model=self.config.get('model',{});budget=self.config.get('budget',{})
        need(all(isinstance(value,dict) for value in (package,model,budget)),'frozen_execution_identities_required')
        need(re.fullmatch('[0-9a-f]{40}',str(package.get('source_commit',''))) is not None,'Agent_source_commit_required')
        zip_path=c.check_ref(package.get('zip'),self.config['allowed_roots'])
        need(all(isinstance(model.get(key),str) and model[key] for key in ('name','model','protocol','endpoint')),
             'frozen_model_identity_required')
        need(budget.get('scope')=='validation_rounds' and budget.get('experiment_id')==self.config['experiment_id'],
             'new_budget_scope_required')
        admission=self.backend.admission;auth=self.authorization or {}
        expected=dict(experiment_id=self.config['experiment_id'],config_sha256=c.digest(self.config),
            freeze_sha256=c.sha(frozen),agent_zip_sha256=c.sha(zip_path),agent_source_commit=package['source_commit'],
            model_sha256=c.digest(model),budget_sha256=c.digest(budget),budget_scope='validation_rounds',
            originals={item['case_id']:item['original_sha256'] for item in self.config['cases']})
        need(admission.get('schema')=='buildbench-validation-frozen-backend-v1','new_backend_admission_required')
        for key,value in expected.items():
            need(admission.get(key)==value,'backend_binding_changed:'+key)
            if key!='originals':need(auth.get(key)==value,'authorization_binding_changed:'+key)
        operations=admission.get('allowed_operations')
        need(isinstance(operations,list) and auth.get('allowed_operations')==operations
             and operation in operations,'authorization_operation_not_admitted')
        self.backend.validate_binding(operation)
        if request is not None:
            cid=request.get('case_id')
            need(request.get('experiment_id')==expected['experiment_id']
                 and request.get('freeze_sha256')==expected['freeze_sha256']
                 and request.get('original_sha256')==expected['originals'].get(cid),'request_outside_new_freeze')
        if cid is not None:need(cid in expected['originals'],'Case_outside_new_freeze')
        return admission

    def admit_agent(self,config,cid):
        need(config==self.config,'runtime_config_changed')
        if self.directory is not None and (self.directory/'STOP').exists():
            return dict(allowed=False,reason='STOP_preserved')
        if not self.simulation:
            if self.config.get('execution_enabled') is not True:return dict(allowed=False,reason='execution_disabled')
            try:
                self._production_admission('agent',cid=cid)
                value=self.backend.admit_agent(self.config,cid)
                need(isinstance(value,dict) and type(value.get('allowed')) is bool,'driver_admission_result')
                return value
            except (ValueError,KeyError,OSError,TypeError) as error:return dict(allowed=False,reason=str(error))
        need(self.backend is not None and getattr(self.backend,'simulation',False) is True, 'inert_backend_required')
        return self.backend.admit_agent(config,cid) if hasattr(self.backend,'admit_agent') else dict(allowed=True,reason='inert_backend')

    def _start_gate(self,operation='agent',request=None):
        if self.simulation:
            need(self.backend is not None and getattr(self.backend,'simulation',False) is True, 'inert_backend_required')
            return
        self._production_admission(operation,request)
        if operation=='agent':
            grant=self.backend.admit_agent(self.config,request['case_id'])
            need(isinstance(grant,dict) and type(grant.get('allowed')) is bool,'driver_admission_result')
            if not grant['allowed']:
                raise AgentAdmissionRefused(grant)

    def perform_agent(self,request,directory):
        validate_agent_request(request);self._start_gate('agent',request)
        return checked_agent_result(request,self.backend.perform_agent(copy.deepcopy(request),Path(directory)),simulation=self.simulation)

    def observe_agent(self,request,directory):
        validate_agent_request(request)
        if self.backend is None:
            return dict(state='unknown',task_id=request['task_id'],reason='no_new_frozen_VM_backend')
        if not self.simulation:self._production_admission('observe_agent',request)
        else:need(getattr(self.backend,'simulation',False) is True, 'inert_backend_required')
        value=self.backend.observe_agent(copy.deepcopy(request),Path(directory))
        if value.get('state')=='completed' and 'result' in value:
            checked_agent_result(request,value['result'],simulation=self.simulation)
            return value
        return checked_agent_result(request,value,simulation=self.simulation)

    def perform_validation(self,request,directory):
        if not self.simulation:
            need(request.get('route')=='local','official_validation_requires_service_adapter')
            return self.validate_local(request,directory)
        self._start_gate('local',request)
        result=self.backend.perform_validation(copy.deepcopy(request),Path(directory))
        return checked_validation_result(request,result,self.config.get('allowed_roots',[]))

    def observe_validation(self,request,directory):
        # Model tariffs and Agent execution gates never block free observation.
        if self.backend is None:return dict(state='unknown',reason='no_new_frozen_validation_backend')
        if not self.simulation:
            need(request.get('route')=='local','official_observation_requires_service_adapter')
            return self.observe_local(request,directory)
        need(getattr(self.backend,'simulation',False) is True, 'inert_backend_required')
        result=self.backend.observe_validation(copy.deepcopy(request),Path(directory))
        if result.get('state')=='completed':
            result=copy.deepcopy(result)
            result['result']=checked_validation_result(request,result['result'],self.config.get('allowed_roots',[]))
        return result

    def validate_local(self,request,directory):
        self._start_gate('local',request)
        need(request.get('route')=='local', 'local_route_required')
        result=self.backend.validate_local(copy.deepcopy(request),Path(directory))
        return checked_validation_result(request,result,self.config.get('allowed_roots',[]))

    def observe_local(self,request,directory):
        if self.backend is None:
            return dict(state='unknown',task_id=request['task_id'],reason='no_new_frozen_VM_backend')
        if not self.simulation:self._production_admission('observe_local',request)
        else:need(getattr(self.backend,'simulation',False) is True, 'inert_backend_required')
        result=self.backend.observe_local(copy.deepcopy(request),Path(directory))
        if result.get('state')=='completed':
            result=copy.deepcopy(result)
            result['result']=checked_validation_result(request,result['result'],self.config.get('allowed_roots',[]))
        return result
