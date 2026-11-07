"""First dispatch of a frozen R1 with only a saved stage intent.

Uses the normal runtime preparation/execution path. It cannot resume a partial
workspace, replace an intent, add a round or replay a native/model dispatch.
"""
import copy
import os
from pathlib import Path

from tools.evident_eval import case_batch as b, case_catalog as c
from tools.evident_eval.hosted_prepared_recovery import RecoverPreparedUnstarted, _load, BLOCK_REASONS
from tools.evident_eval.validation_rounds_vm import validate_agent_request
from tools.evident_eval.vm_authority import host_lock

APPROVAL_SCHEMA = 'buildbench-unprepared-unstarted-recovery-approval-v1'
MARKER_SCHEMA = 'buildbench-unprepared-unstarted-recovery-intent-v1'


def _details(error):
    formatter = getattr(error, 'as_dict', None)
    if callable(formatter): return copy.deepcopy(formatter())
    return {key:copy.deepcopy(getattr(error,key)) for key in ('code','retryable','retry_after_seconds',
        'wait_scope','diagnostic_ref','operation','attempts') if hasattr(error,key)}


class RecoverUnpreparedUnstarted(RecoverPreparedUnstarted):
    """Explicit approved shared-wait continuation, before any hosted preparation."""
    def _verify(self, runtime, driver):
        batch = self.batch; cfg = batch.config; proof = _load(self.approval_ref, self.roots)
        c.need(proof == self.approval and _load(proof['collection'], self.roots) == self.collection,
               'unprepared_recovery_approval_changed')
        c.need(not batch.freeze['simulation'] and runtime.simulation is False
               and runtime.config == driver.config == cfg
               and runtime.backend.backend.validate_binding('observe_agent') is driver
               and runtime.backend.backend.validate_binding('agent') is driver,
               'unprepared_recovery_runtime_binding_changed')
        c.need(c.sha(batch.root/'freeze.json') == batch.sha
               and all(not os.path.lexists(root/'STOP') for root in self.partitions),
               'unprepared_recovery_freeze_or_STOP_changed')
        expected = dict(schema=APPROVAL_SCHEMA, scope='same_prepared_R1_first_dispatch', explicit_human_approval=True,
            experiment_id=cfg['experiment_id'], freeze_sha256=batch.sha, config_sha256=c.digest(cfg), round=1,
            agent_zip_sha256=cfg['agent']['zip']['sha256'], model_sha256=c.digest(cfg['model']), budget_sha256=c.digest(cfg['budget']),
            runtime_factory=cfg['runtime_factory'], native_module=cfg['hosted_rounds']['native_module'],
            recovery_module=b.ref(Path(__file__).resolve()))
        c.need(all(proof.get(key) == value for key,value in expected.items()), 'unprepared_recovery_approval_identity_changed')
        for key in ('recovery_module','runtime_factory','native_module'):c.check_ref(proof[key],self.roots)
        c.need(b.ref(Path(driver.native_module.__file__)) == proof['native_module'], 'unprepared_recovery_native_changed')
        review = _load(proof['runtime_review'], self.roots)
        c.need(review.get('schema') == 'buildbench-runner200-isolation-runtime-source-v2', 'unprepared_recovery_runtime_review_required')
        request = _load(proof['stage_intent'], self.roots);validate_agent_request(request)
        c.need(request['round'] == 1 and request['stage'] == 'agent' and request['experiment_id'] == cfg['experiment_id']
               and request['freeze_sha256'] == batch.sha and request['task_id'] == proof.get('task_id')
               and request['case_id'] == proof.get('case_id') and c.digest(request) == proof.get('request_sha256')
               and request['task_id'] == c.digest({k:v for k,v in request.items() if k != 'task_id'})[:32]
               and request['agent_total_seconds'] == 1200 and request['history'] == []
               and request['previous_candidate'] is None and request['feedback'] is None,
               'unprepared_recovery_original_request_changed')
        spec = batch.specs[request['case_id']]
        c.need(request['input_candidate_sha256'] == request['original_sha256'] == spec['original_sha256']
               and proof.get('input_materials') == spec['input_materials'], 'unprepared_recovery_original_inputs_changed')
        for ref in spec['input_materials'].values():c.check_ref(ref,self.roots)
        task = c.plain(batch.task_directory(request))
        c.need(c.plain(proof['stage_intent']['path']) == task/'intent.json', 'unprepared_recovery_stage_path_changed')
        original = _load(proof['original_state'],self.roots)
        eligible = (original.get('state') == 'blocked' and original.get('reason') in BLOCK_REASONS
            and 'shared_admission_wait' not in proof and 'shared_admission_wait' not in original)
        if not eligible:
            c.need(proof.get('shared_admission_wait') is not None, 'unprepared_recovery_shared_wait_ref_required')
            wait = _load(proof['shared_admission_wait'],self.roots)
            eligible = (original.get('state') == 'waiting'
               and original.get('reason') == 'shared_admission_wait'
               and original.get('shared_admission_wait') == proof['shared_admission_wait']
               and wait.get('schema') == 'buildbench-shared-admission-state-v1'
               and wait.get('status') in ('waiting_for_account','account_blocked')
               and wait.get('gate',{}).get('wait_scope') == 'shared_account'
               and wait.get('context') == dict(case_id=request['case_id'],task_id=request['task_id'],request_sha256=c.digest(request)))
        c.need(original.get('case_id') == request['case_id'] and eligible
               and len(original.get('rounds',[])) == 1 and original['rounds'][0].get('agent_request') == request
               and original['rounds'][0].get('candidate') is None and original['rounds'][0].get('agent_receipt') is None
               and not original['rounds'][0].get('validations') and original['rounds'][0].get('actual_Agent_executed') is not True,
               'unprepared_recovery_bound_shared_wait_required')
        row = batch.case(request['case_id'])
        c.need(len(row['rounds']) == 1 and row['rounds'][0].get('agent_request') == request,
               'unprepared_recovery_case_advanced')
        return request,task,original,row

    @staticmethod
    def _partial(task):
        permitted = {'intent.json','hosted-driver.lock','unprepared-unstarted-recovery'}
        return sorted(path.name for path in task.iterdir() if path.name not in permitted)

    def _collect(self,runtime,request,task,folder):
        observed = runtime.observe_agent(copy.deepcopy(request),task)
        if observed.get('state') != 'completed':
            return dict(state='unknown',reason=observed.get('reason') or 'unprepared_recovery_outcome_unknown')
        result = observed['result']
        c.need(result.get('binding') == c.digest(request) and result.get('task_id') == request['task_id'],
               'unprepared_recovery_observed_identity_changed')
        if result.get('actual_Agent_executed') is False:
            return dict(state='pending_preparation',reason='unprepared_recovery_preparation_did_not_execute_Agent',
                        delivery_status=result.get('delivery_status'))
        return super()._collect(runtime,request,task,folder)

    def run(self,runtime,driver,*,action='dispatch'):
        c.need(action in ('plan','dispatch','observe'),'unprepared_recovery_action_invalid')
        with self.locks():
            request,task,original,row = self._verify(runtime,driver)
            with host_lock(task/'hosted-driver.lock',blocking=False):
                folder=task/'unprepared-unstarted-recovery';marker=folder/'intent.json'
                expected=dict(schema=MARKER_SCHEMA,task_id=request['task_id'],request_sha256=c.digest(request),
                              approval=self.approval_ref,original_state=self.approval['original_state'])
                if marker.exists():
                    c.need(c.read(c.plain(marker)) == expected and c.read(c.plain(folder/'original-state.json')) == original,
                           'unprepared_recovery_existing_marker_changed')
                else:c.need(row == original,'unprepared_recovery_original_state_changed')
                zero=self._zero_dispatch(driver,request,task)
                if not zero['zero']:
                    if marker.exists() and action != 'plan':return self._collect(runtime,request,task,folder)
                    return dict(state='observe_only',reason='unprepared_recovery_prior_launch_evidence',**zero)
                partial=self._partial(task)
                if partial:
                    return dict(state='pending_preparation',reason='unprepared_recovery_partial_material_preserved',evidence=partial)
                c.need(not (folder/'selection.json').exists(),'unprepared_recovery_selection_without_launch')
                if action in ('plan','observe'):return dict(state='unprepared_unstarted',task_id=request['task_id'],**zero)
                b.once(folder/'original-state.json',original);b.once(marker,expected)
                b.once(folder/'zero-dispatch-proof.json',dict(request_sha256=c.digest(request),**zero))
                gate=runtime.admit_agent(self.batch.config,request['case_id'])
                if gate.get('allowed') is not True:
                    return self._attempt(folder,'admission',gate.get('reason','admission_refused'),admission=copy.deepcopy(gate))
                try:runtime.backend._start_gate('agent',request)
                except (ValueError,OSError,RuntimeError) as error:
                    return self._attempt(folder,'start_gate',error,admission=_details(error))
                zero=self._zero_dispatch(driver,request,task)
                if not zero['zero']:return self._collect(runtime,request,task,folder)
                if self._partial(task):return dict(state='pending_preparation',reason='unprepared_recovery_partial_material_preserved')
                b.once(folder/'dispatch-intent.json',expected)
                try:
                    # The normal runtime owns preparation, original Hosted intent and first execution.
                    runtime.perform_agent(copy.deepcopy(request),task)
                except (ValueError,OSError,RuntimeError) as error:
                    failure=self._attempt(folder,'normal_runtime',error,admission=_details(error))
                    if self._launch_evidence(task) or os.path.lexists(c.plain(driver.executor.authority._stages)/request['task_id']):
                        return self._collect(runtime,request,task,folder)
                    return failure
                return self._collect(runtime,request,task,folder)
