"""Explicit recovery of one sealed R1 that never dispatched an Agent.

Loaded separately by a hash-bound operator; the frozen Runner driver is unchanged.
No intent is deleted and no workspace is prepared here. Existing launch evidence
always switches to observation. Model execution is possible only for dispatch.
"""
from contextlib import ExitStack, contextmanager
import copy
from datetime import datetime, timezone
import os
import re
from pathlib import Path

from tools.evident_eval import case_batch as b, case_catalog as c
from tools.evident_eval.hosted_round_native import verify_workspace
from tools.evident_eval.validation_rounds_vm import checked_agent_result, validate_agent_request
from tools.evident_eval.vm_authority import host_lock

APPROVAL_SCHEMA = 'buildbench-prepared-unstarted-recovery-approval-v1'
MARKER_SCHEMA = 'buildbench-prepared-unstarted-recovery-intent-v1'
BLOCK_REASONS = {'runner_same_account_balance_unavailable', 'runner_unreflected_account_commitments_exceed_cash',
    'Agent_admission:runner_same_account_balance_unavailable',
    'Agent_admission:runner_unreflected_account_commitments_exceed_cash'}
LAUNCH_FILES = ('workspace/output/process-intent.json', 'workspace/output/process-exit.json',
                'workspace/output/console.log', 'workspace/output/agent-result.json',
                'workspace/output/runtime-state/run-report.json', 'hosted-result.json',
                'hosted-export.json', 'receipt.json', 'export')


def _load(ref, roots):
    path = c.check_ref(ref, roots)
    value = c.read(path)
    c.need(b.ref(path) == ref, 'prepared_recovery_reference_changed_during_read')
    return value


def _inside(path, roots):
    path = c.plain(path)
    c.need(any(path.resolve().is_relative_to(c.plain(root).resolve()) for root in roots),
           'prepared_recovery_path_outside_roots')
    return path


WAIT_FIELDS = ('code', 'retryable', 'retry_after_seconds', 'wait_scope', 'diagnostic_ref', 'operation', 'attempts')


def _error_metadata(error):
    formatter = getattr(error, 'as_dict', None)
    if callable(formatter): return copy.deepcopy(formatter())
    return {key:copy.deepcopy(getattr(error, key)) for key in WAIT_FIELDS if hasattr(error, key)}


class RecoverPreparedUnstarted:
    """Same request, same workspace, at most one real native first dispatch.

    The caller supplies the already frozen runtime. A host recovery marker alone
    never proves execution: a fresh zero-launch check is required before every
    possible execute call. Native/process/model evidence permits observation only.
    """
    def __init__(self, batch, approval_ref):
        self.batch = batch
        self.roots = batch.config['allowed_roots']
        self.approval_ref = copy.deepcopy(approval_ref)
        self.approval = _load(approval_ref, self.roots)
        self.collection = _load(self.approval['collection'], self.roots)
        self.global_lock = _inside(self.collection['single_dispatcher_lock'], self.roots)
        self.predecessor = c.plain(self.approval['predecessor_batch'])
        # The separately hash-bound full collection owns cross-partition locks;
        # it does not widen this batch's material/input policy roots.
        self.partitions = [c.plain(row['root']) for row in self.collection['partitions']]
        self.writers = [self.predecessor, *self.partitions]
        c.need(batch.root in self.partitions and len(set(self.writers)) == len(self.writers),
               'prepared_recovery_lock_domain_changed')

    @contextmanager
    def locks(self):
        """Original ordering, nonblocking; never wait behind an active whole slice."""
        with ExitStack() as stack:
            stack.enter_context(host_lock(self.global_lock, blocking=False))
            for root in self.writers:
                stack.enter_context(host_lock(root / 'writer.lock', blocking=False))
            yield

    def _verify(self, runtime, driver):
        batch = self.batch; config = batch.config
        proof = _load(self.approval_ref, self.roots)
        c.need(proof == self.approval and _load(proof['collection'], self.roots) == self.collection,
               'prepared_recovery_approval_changed')
        c.need(not batch.freeze['simulation'] and runtime.simulation is False
               and runtime.config == driver.config == config
               and runtime.backend.backend.validate_binding('observe_agent') is driver
               and runtime.backend.backend.validate_binding('agent') is driver,
               'prepared_recovery_frozen_runtime_binding_changed')
        c.need(c.sha(batch.root / 'freeze.json') == batch.sha
               and all(not os.path.lexists(root / 'STOP') for root in self.partitions),
               'prepared_recovery_freeze_or_STOP_changed')
        expected = dict(schema=APPROVAL_SCHEMA, scope='same_prepared_R1_first_dispatch',
                        explicit_human_approval=True, experiment_id=config['experiment_id'],
                        freeze_sha256=batch.sha, config_sha256=c.digest(config), round=1,
                        agent_zip_sha256=config['agent']['zip']['sha256'], model_sha256=c.digest(config['model']),
                        budget_sha256=c.digest(config['budget']), runtime_factory=config['runtime_factory'],
                        native_module=config['hosted_rounds']['native_module'],
                        recovery_module=b.ref(Path(__file__).resolve()))
        c.need(all(proof.get(key) == value for key, value in expected.items()),
               'prepared_recovery_approval_identity_changed')
        for key in ('recovery_module','runtime_factory','native_module'):
            c.check_ref(proof[key], self.roots)
        c.need(b.ref(Path(driver.native_module.__file__)) == proof['native_module'],
               'prepared_recovery_native_module_changed')
        review = _load(proof['runtime_review'], self.roots)
        c.need(review.get('schema') == 'buildbench-runner200-isolation-runtime-source-v2',
               'prepared_recovery_sealed_runtime_review_required')
        request = _load(proof['stage_intent'], self.roots)
        validate_agent_request(request)
        c.need(request['round'] == 1 and request['stage'] == 'agent'
               and request['experiment_id'] == config['experiment_id'] and request['freeze_sha256'] == batch.sha
               and request['task_id'] == proof.get('task_id') and request['case_id'] == proof.get('case_id')
               and c.digest(request) == proof.get('request_sha256')
               and request['task_id'] == c.digest({k:v for k,v in request.items() if k != 'task_id'})[:32]
               and request['agent_total_seconds'] == 1200 and request['history'] == []
               and request['previous_candidate'] is None and request['feedback'] is None,
               'prepared_recovery_original_R1_request_changed')
        spec = batch.specs[request['case_id']]
        c.need(request['original_sha256'] == request['input_candidate_sha256'] == spec['original_sha256']
               and proof.get('input_materials') == spec['input_materials'],
               'prepared_recovery_original_materials_changed')
        for ref in spec['input_materials'].values(): c.check_ref(ref, self.roots)
        task = _inside(batch.task_directory(request), self.roots)
        c.need(c.plain(proof['stage_intent']['path']) == task / 'intent.json'
               and c.plain(proof['hosted_intent']['path']) == task / 'hosted-intent.json'
               and _load(proof['hosted_intent'], self.roots) == request,
               'prepared_recovery_original_intents_changed')
        seal = _load(proof['preparation_seal'], self.roots)
        c.need(c.plain(proof['preparation_seal']['path']) == task / 'workspace/output/hosted-round-preparation.json'
               and c.plain(proof['hosted_preparation']['path']) == task / 'hosted-preparation.json'
               and seal.get('schema') == 'buildbench-hosted-native-round-v1'
               and seal.get('request_sha256') == c.digest(request)
               and seal.get('native_preparation') == proof['native_preparation']
               and seal.get('native_baseline') == proof['native_baseline'],
               'prepared_recovery_preparation_seal_changed')
        prepared = _load(proof['native_preparation'], self.roots)
        baseline = _load(proof['native_baseline'], self.roots)
        hosted = _load(proof['hosted_preparation'], self.roots)
        c.need(prepared == baseline.get('preparation') and prepared.get('source_tree_sha256') == proof.get('source_tree_sha256')
               and re.fullmatch('[a-f0-9]{64}', str(proof.get('source_tree_sha256', '')))
               and prepared.get('request_sha256') == c.digest(request) and prepared.get('task_id') == request['task_id']
               and prepared.get('case_id') == request['case_id'] and prepared.get('round') == 1
               and prepared.get('source_archive_sha256') == request['original_sha256']
               and hosted.get('request_sha256') == c.digest(request)
               and hosted.get('source_tree_sha256') == prepared['source_tree_sha256'],
               'prepared_recovery_prepared_identity_changed')
        original = _load(proof['original_state'], self.roots)
        eligible_block = original.get('state') == 'blocked' and original.get('reason') in BLOCK_REASONS
        if 'shared_admission_wait' in proof:
            wait = _load(proof['shared_admission_wait'], self.roots)
            eligible_block = (original.get('state') == 'waiting' and original.get('reason') == 'shared_admission_wait'
                and original.get('shared_admission_wait') == proof['shared_admission_wait']
                and wait.get('schema') == 'buildbench-shared-admission-state-v1'
                and wait.get('status') in ('waiting_for_account', 'account_blocked')
                and wait.get('gate', {}).get('wait_scope') == 'shared_account'
                and wait.get('context') == dict(case_id=request['case_id'], task_id=request['task_id'],
                                              request_sha256=c.digest(request)))
        c.need(original.get('case_id') == request['case_id'] and eligible_block and len(original.get('rounds', [])) == 1
               and original['rounds'][0].get('agent_request') == request
               and original['rounds'][0].get('candidate') is None
               and original['rounds'][0].get('agent_receipt') is None
               and not original['rounds'][0].get('validations')
               and original['rounds'][0].get('actual_Agent_executed') is not True,
               'prepared_recovery_original_block_snapshot_required')
        row = batch.case(request['case_id'])
        c.need(len(row['rounds']) == 1 and row['rounds'][0]['agent_request'] == request,
               'prepared_recovery_case_advanced_or_request_changed')
        return request, task, original, row

    @staticmethod
    def _launch_evidence(task):
        return [name for name in LAUNCH_FILES if os.path.lexists(task / name)]

    def _zero_dispatch(self, driver, request, task):
        authority = driver.executor.authority
        evidence = self._launch_evidence(task)
        stage = _inside(c.plain(authority._stages) / request['task_id'], self.roots)
        if os.path.lexists(stage): evidence.append('native_stage')
        if evidence: return dict(zero=False, evidence=evidence)
        with authority.tariff_activation_guard():
            identity = authority._identity(copy.deepcopy(request))
            c.need(identity['request_sha256'] == c.digest(request), 'prepared_recovery_native_identity_changed')
            rows = authority._budget.runner_records()
            matching = [key for key,row in rows.items() if row.get('intent', {}).get('stage_sha256') == c.digest(request)]
            evidence = self._launch_evidence(task)
            if os.path.lexists(stage): evidence.append('native_stage')
            if matching: evidence.append('native_model_intent')
            return dict(zero=not evidence, evidence=evidence, matching_native_intent_ids=matching)

    def _attempt(self, folder, phase, reason, **fields):
        directory = folder / 'admission-attempts'
        prior = list(directory.glob('*.json')) if directory.exists() else []
        target = directory / f'{len(prior)+1:06d}.json'
        value = dict(schema='buildbench-prepared-recovery-admission-attempt-v1', phase=phase, reason=str(reason),
                     observed_at=datetime.now(timezone.utc).isoformat(), **fields)
        b.once(target, value)
        admission = copy.deepcopy(fields.get('admission', {}))
        metadata = {key:admission[key] for key in WAIT_FIELDS if key in admission}
        return dict(state='waiting', reason=str(reason), attempt=b.ref(target), admission=admission, **metadata)

    def _collect(self, runtime, request, task, folder):
        observed = runtime.observe_agent(copy.deepcopy(request), task)
        if observed.get('state') != 'completed':
            return dict(state='unknown', reason=observed.get('reason') or 'prepared_recovery_execution_unconfirmed')
        result = observed['result']
        checked_agent_result(request, result, simulation=False)
        c.need(result.get('state') == 'completed' and result.get('actual_Agent_executed') is True
               and all((item.get('status') if isinstance(item,dict) else item) == 'settled'
                       for item in result['model_request_states']), 'prepared_recovery_terminal_accounting_unconfirmed')
        receipt_value = dict(binding=c.digest(request), result=result)
        receipt_path = task / 'receipt.json'
        b.once(receipt_path, receipt_value)
        receipt = b.ref(receipt_path)
        row = self.batch.case(request['case_id']); current = row['rounds'][0]
        selection = folder / 'selection.json'
        if selection.exists():
            saved = c.read(c.plain(selection))
            c.need(saved.get('receipt') == receipt and current.get('agent_receipt') == receipt,
                   'prepared_recovery_selected_receipt_changed')
            return saved
        if current.get('agent_receipt') != receipt:
            c.need(current.get('agent_receipt') is None and current.get('candidate') is None
                   and not current.get('validations'), 'prepared_recovery_result_selection_already_advanced')
            row['state'] = 'agent'; row.pop('reason', None)
            self.batch._step(row, runtime, allow_new_agent=False)
            c.need(len(row['rounds']) == 1 and row['rounds'][0]['agent_request'] == request
                   and row['rounds'][0].get('agent_receipt') == receipt,
                   'prepared_recovery_normal_result_selection_failed')
            self.batch.persist(row)
        value = dict(state='completed', task_id=request['task_id'], request_sha256=c.digest(request),
                     receipt=receipt, delivery_status=result['delivery_status'], selected_case_state=row['state'])
        b.once(selection, value)
        return value

    def run(self, runtime, driver, *, action='dispatch'):
        c.need(action in ('plan', 'dispatch', 'observe'), 'prepared_recovery_action_invalid')
        with self.locks():
            request, task, original, row = self._verify(runtime, driver)
            with host_lock(task / 'hosted-driver.lock', blocking=False):
                folder = task / 'prepared-unstarted-recovery'
                marker = folder / 'intent.json'
                expected = dict(schema=MARKER_SCHEMA, task_id=request['task_id'], request_sha256=c.digest(request),
                                approval=self.approval_ref, original_state=self.approval['original_state'])
                if marker.exists():
                    c.need(c.read(c.plain(marker)) == expected
                           and c.read(c.plain(folder / 'original-state.json')) == original,
                           'prepared_recovery_existing_marker_changed')
                else:
                    c.need(row == original, 'prepared_recovery_original_block_state_changed')
                zero = self._zero_dispatch(driver, request, task)
                if not zero['zero']:
                    if marker.exists() and action != 'plan':
                        return self._collect(runtime, request, task, folder)
                    return dict(state='observe_only', reason='prepared_recovery_prior_launch_evidence', **zero)
                c.need(not (folder / 'selection.json').exists(), 'prepared_recovery_selection_without_launch_evidence')
                if action == 'observe':
                    return dict(state='prepared_unstarted', task_id=request['task_id'], **zero)
                prepared, _ = verify_workspace(self.batch.config, request, task / 'workspace', native_module=driver.native_module)
                c.need(prepared.get('source_tree_sha256') == self.approval['source_tree_sha256'],
                       'prepared_recovery_launch_tree_changed')
                if action == 'plan':
                    return dict(state='prepared_unstarted', task_id=request['task_id'], **zero)
                b.once(folder / 'original-state.json', original)
                b.once(marker, expected)
                b.once(folder / 'zero-dispatch-proof.json', dict(request_sha256=c.digest(request), **zero))
                gate = runtime.admit_agent(self.batch.config, request['case_id'])
                if gate.get('allowed') is not True:
                    return self._attempt(folder, 'admission', gate.get('reason', 'prepared_recovery_admission_refused'), admission=copy.deepcopy(gate))
                try:
                    runtime.backend._start_gate('agent', request)
                except (ValueError, OSError, RuntimeError) as error:
                    return self._attempt(folder, 'start_gate', error, admission=_error_metadata(error))
                # Host marker alone never overrides this second native zero-launch check.
                zero = self._zero_dispatch(driver, request, task)
                if not zero['zero']: return self._collect(runtime, request, task, folder)
                b.once(folder / 'dispatch-intent.json', expected)
                try:
                    observed = driver.executor.execute(request, task / 'workspace')
                    driver._finish(request, task, observed)
                except (ValueError, OSError, RuntimeError) as error:
                    failure = self._attempt(folder, 'execute_or_finish', error, admission=_error_metadata(error))
                    if self._launch_evidence(task) or os.path.lexists(c.plain(driver.executor.authority._stages) / request['task_id']):
                        return self._collect(runtime, request, task, folder)
                    return failure
                return self._collect(runtime, request, task, folder)
