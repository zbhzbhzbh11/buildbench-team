"""Bind a resource-correction cohort to the existing release period and tariff."""

from copy import deepcopy

from . import case_catalog as c
from .hosted_budget_period import _time
from .hosted_tariff_renewal import TariffRenewal
from .source import save
from .vm_authority import host_lock


SCHEMA = 'buildbench-runner200-cohort-successor-v1'
ACTIVATION_SCHEMA = 'buildbench-runner200-cohort-activation-v1'
RESOURCE_LIMIT = 2**63-1
STOP_SCHEMA = 'buildbench-runner200-operator-stop-v1'


def _checked_read(reference, roots):
    path = c.check_ref(reference, roots)
    value = c.read(path)
    c.check_ref(reference, roots)
    return value


def _process_intents(batch):
    for pattern in ('*/tasks/*/workspace/output/process-intent.json',
                    '*/tasks/*/preparation-attempts/*/workspace/output/process-intent.json'):
        yield from (batch/'cases').glob(pattern)


class CohortTariff(TariffRenewal):
    """Price and authority continuity for one separately authorized cohort."""

    def __init__(self, config, authorization, period, *, clock=None):
        self.cohort_roots = config['allowed_roots']
        self.cohort_reference = deepcopy(authorization.get('cohort_successor'))
        proof = _checked_read(self.cohort_reference,self.cohort_roots)
        self.cohort_experiment_id = config['experiment_id']
        self.cohort_config_sha256 = c.digest(config)
        self.cohort_batch = c.plain(config['hosted_rounds']['batch_root'])
        freeze = self.cohort_batch/'freeze.json'
        freeze_sha = c.sha(freeze)
        roster = [row['case_id'] for row in config['cases']]
        expected = dict(schema=SCHEMA, scope='same_authority_resource_correction', experiment_id=self.cohort_experiment_id,
            freeze_sha256=freeze_sha,config_sha256=self.cohort_config_sha256,cohort_case_ids=roster,
            period_authorization_sha256=config['budget']['period_authorization']['sha256'],
            successor_grant_sha256=period['successor_grant_sha256'],authority_lock=period['authority_lock'],
            predecessor_experiment_id=period['runner_experiment_id'])
        c.need(proof.get('explicit_human_approval') is True and all(proof.get(key)==value for key,value in expected.items())
               and roster and len(set(roster))==len(roster) and c.read(freeze)['config']==config
               and authorization.get('explicit_human_start') is True and authorization.get('scope')=='validation_rounds'
               and all(authorization.get(key)==expected[key] for key in ('experiment_id','freeze_sha256','config_sha256')),
               'cohort_successor_authorization_identity_changed')
        self.predecessor_experiment_id = proof['predecessor_experiment_id']
        self.predecessor_freeze_ref = deepcopy(proof['predecessor_freeze'])
        predecessor = _checked_read(self.predecessor_freeze_ref,self.cohort_roots)['config']
        self.predecessor_batch = c.plain(predecessor['hosted_rounds']['batch_root'])
        c.need(predecessor['experiment_id']==self.predecessor_experiment_id!=self.cohort_experiment_id
               and self.predecessor_batch/'freeze.json'==c.plain(self.predecessor_freeze_ref['path'])
               and self.predecessor_batch.parent!=self.cohort_batch.parent
               and c.plain(predecessor['registry_root'])!=c.plain(config['registry_root']),
               'cohort_successor_namespace_not_distinct')
        self.predecessor_stop_ref = deepcopy(proof['predecessor_stop'])
        self._check_predecessor_stop()
        self.human_ref = deepcopy(proof['authorization_evidence'])
        c.check_ref(self.human_ref,self.cohort_roots)
        predecessor_auth = _checked_read(proof['predecessor_tariff_authorization'],self.cohort_roots)
        predecessor_tariff = predecessor_auth['tariff_renewal']
        self._verify_continuity(config,predecessor,proof,predecessor_tariff)

        self.cohort_expires = _time(authorization['expires_at'])
        self.cohort_active_path = self.cohort_batch.parent/'cohort-successor/active.json'
        gateway = deepcopy(proof['gateway'])
        c.need(c.check_ref(gateway,self.cohort_roots).suffix=='.py','cohort_successor_reviewed_gateway_required')
        self.uses_predecessor_tariff = authorization.get('tariff_renewal')==predecessor_tariff
        if self.uses_predecessor_tariff:
            super().__init__(predecessor,predecessor_auth,period,clock=clock)
            c.need(self.gateway_ref!=gateway,'cohort_successor_reviewed_gateway_required')
        else:
            tariff_auth = {key:value for key,value in authorization.items()
                           if key not in ('cohort_successor','budget_amendment','budget_runtime_review','gateway_recovery',
                                          'parallel_admission','parallel_claim','parallel_scheduler','parallel_probe_only')}
            super().__init__(config,tariff_auth,period,clock=clock)
            c.need(self.gateway_ref==gateway,'cohort_successor_reviewed_gateway_required')
        self.gateway_ref = gateway
        self.cohort_record = dict(schema=ACTIVATION_SCHEMA, experiment_id=self.cohort_experiment_id,
            freeze_sha256=freeze_sha,config_sha256=self.cohort_config_sha256,reference=self.cohort_reference,
            predecessor_stop=self.predecessor_stop_ref,period_id=period['period_id'],gateway=gateway)

    @staticmethod
    def _verify_continuity(config, predecessor, proof, predecessor_tariff):
        original_budget = dict(config['budget'],experiment_id=predecessor['experiment_id'])
        current = config['hosted_rounds']
        previous = predecessor['hosted_rounds']
        required = ('agent','model','model_time_gate','mode','official_submission','max_rounds','agent_total_seconds')
        runtime_refs = ('release_handoff','budget_successor_grant','python','native_module','joint_authority_factory')
        c.need(original_budget==predecessor['budget']
               and all(config.get(key)==predecessor.get(key) for key in required)
               and all(current.get(key)==previous.get(key) for key in runtime_refs)
               and current['incremental_gateway']==dict(previous['incremental_gateway'],pricing=predecessor_tariff),
               'cohort_successor_execution_or_budget_scope_changed')
        expected_env = dict(previous['agent_env'],BB_AGENT_MAX_ATTEMPTS=str(RESOURCE_LIMIT),
                            BB_AGENT_TOKEN_LIMIT=str(RESOURCE_LIMIT))
        c.need(proof.get('agent_env')==current['agent_env']==expected_env
               and all(expected_env.get(key)==value for key,value in (
                   ('BB_AGENT_MAX_OUTPUT','16000'),('BB_AGENT_CONTEXT_BYTES','120000'),
                   ('BB_AGENT_MODEL_TIMEOUT','600'),('BB_AGENT_MAX_SECONDS','1200'))),
               'cohort_successor_agent_resource_scope_changed')
        originals = {row['case_id']:row for row in predecessor['cases']}
        for row in config['cases']:
            original = originals.get(row['case_id'])
            c.need(original is not None and row['original_sha256']==original['original_sha256']
                   and row['input_materials']==original['input_materials'],
                   'cohort_successor_original_material_changed')

    @property
    def request_limits(self):
        return RESOURCE_LIMIT, RESOURCE_LIMIT

    def _check_predecessor_stop(self):
        stop = self.predecessor_batch/'STOP'
        c.need(stop.is_file() and c.plain(self.predecessor_stop_ref['path'])==stop,
               'cohort_predecessor_STOP_changed')
        record = _checked_read(self.predecessor_stop_ref,self.cohort_roots)
        c.need(record.get('schema')==STOP_SCHEMA and record.get('boundary')=='next_case_after_current_attempt_settles'
               and record.get('experiment_id')==self.predecessor_experiment_id
               and record.get('freeze_sha256')==self.predecessor_freeze_ref['sha256'],
               'cohort_predecessor_STOP_changed')

    def _check_cohort_active(self):
        c.need(self.cohort_active_path.is_file() and c.read(c.plain(self.cohort_active_path))==self.cohort_record,
               'cohort_successor_not_active')
        self._check_predecessor_stop()
        c.check_ref(self.cohort_reference,self.cohort_roots)

    def valid_until(self):
        self._check_cohort_active()
        if self.uses_predecessor_tariff:
            successor_tariffs = self.cohort_batch.parent/'tariff-renewals'
            c.need(not (successor_tariffs/'active.json').exists()
                   and not any(successor_tariffs.glob('[0-9]*-*.json')),
                   'cohort_successor_tariff_has_advanced')
        return min(super().valid_until(),self.cohort_expires)

    def activate(self, authority_guard):
        """Publish this cohort only while both batches and the native authority are idle."""
        with host_lock(self.predecessor_batch/'writer.lock'), host_lock(self.cohort_batch/'writer.lock'), authority_guard:
            self._check_predecessor_stop()
            c.check_ref(self.predecessor_freeze_ref,self.cohort_roots)
            c.check_ref(self.cohort_reference,self.cohort_roots)
            c.check_ref(self.human_ref,self.cohort_roots)
            c.check_ref(self.gateway_ref,self.cohort_roots)
            c.need(c.sha(self.cohort_batch/'freeze.json')==self.cohort_record['freeze_sha256'],
                   'cohort_successor_freeze_changed')
            if self.cohort_active_path.is_file():
                self.valid_until()
                return self.cohort_record
            c.need(self.uses_predecessor_tariff and not any(_process_intents(self.cohort_batch)),
                   'cohort_successor_first_activation_requires_predecessor_tariff_and_fresh_batch')
            for intent in _process_intents(self.predecessor_batch):
                entered = c.read(c.plain(intent))
                exit_path = intent.with_name('process-exit.json')
                exited = c.read(c.plain(exit_path)) if exit_path.is_file() else {}
                c.need(entered and all(exited.get(key)==value for key,value in entered.items()),
                       'cohort_predecessor_process_not_closed')
            c.need(self.clock()<min(super().valid_until(),self.cohort_expires),'cohort_successor_tariff_expired')
            save(c.plain(self.cohort_active_path),self.cohort_record)
            return self.cohort_record

    def activate_tariff(self, authority_guard):
        """Renew within the successor batch without clearing the predecessor STOP."""
        with host_lock(self.predecessor_batch/'writer.lock'):
            self._check_cohort_active()
            c.need(not self.uses_predecessor_tariff,'cohort_successor_uses_existing_predecessor_tariff')
            return super().activate(authority_guard)
