"""Read an explicit increase of the existing incremental cap, preserving its scope."""
from copy import deepcopy
from pathlib import Path

from . import case_catalog as c
from .case_batch import ref
from .vm_authority import _money


SCHEMA = 'buildbench-incremental-budget-cap-amendment-v1'


class BudgetAmendment:
    def __init__(self, config, authorization, period):
        roots = config['allowed_roots']
        self.reference = deepcopy(authorization.get('budget_amendment'))
        self.roots = roots
        path = c.check_ref(self.reference,roots)
        proof = c.read(path)
        c.need(ref(path)==self.reference,'incremental_cap_amendment_changed_while_reading')
        expected = dict(schema=SCHEMA,scope='shared_incremental_release_runner_period',
            authority_id=period['authority_id'],period_id=period['period_id'],authority_lock=period['authority_lock'],
            successor_grant_sha256=period['successor_grant_sha256'],
            native_authorization_sha256=config['hosted_rounds']['incremental_gateway']['authority_authorization']['sha256'],
            previous_combined_cap_cny='120',effective_combined_cap_cny='200',additional_cap_cny='80')
        c.need(proof.get('explicit_human_authorization') is True
               and all(proof.get(key)==value for key,value in expected.items())
               and period.get('aggregate_limit_cny')=='120', 'incremental_cap_amendment_scope_changed')
        frozen = c.plain(config['hosted_rounds']['batch_root'])/'freeze.json'
        matched = False
        for freeze_ref in proof['freeze_set']:
            # A shared cap names other partitions; this config authorizes reads
            # only of its own freeze. Never widen its frozen allowed roots.
            if Path(freeze_ref['path'])==frozen:
                checked = c.check_ref(freeze_ref,roots)
                c.need(c.read(checked)['config']==config,'incremental_cap_amendment_freeze_changed')
                matched = True
        c.need(matched,'incremental_cap_amendment_experiment_not_authorized')
        self.native_writer = deepcopy(proof['native_writer'])
        self.effective_gateway = deepcopy(proof['effective_gateway'])
        self.registered_native_writer = deepcopy(self.native_writer)
        self.registered_gateway = deepcopy(self.effective_gateway)
        self.receipt_source_bindings = [dict(native_writer=deepcopy(self.native_writer),
                                             effective_gateway=deepcopy(self.effective_gateway))]
        self.review_ref = deepcopy(proof['runner_review'])
        c.check_ref(proof['authorization_evidence'],roots)
        review = c.read(c.check_ref(self.review_ref,roots))
        c.need(review.get('schema')=='buildbench-budget-cap-runtime-review-v1'
               and review.get('effective_gateway')==self.effective_gateway
               and review.get('native_writer')==self.native_writer,
               'incremental_cap_amendment_runtime_review_changed')
        required_modules = ('hosted_budget_amendment.py','hosted_budget_period.py','hosted_cohort_successor.py')
        if 'budget_runtime_review' in authorization:
            original_review_ref = self.review_ref
            self.review_ref = deepcopy(authorization['budget_runtime_review'])
            review = c.read(c.check_ref(self.review_ref,roots))
            c.need(review.get('schema')=='buildbench-budget-cap-runtime-review-v2'
                   and review.get('scope')=='runner_source_repair_same_native_authority'
                   and review.get('explicit_human_authorization') is True
                   and review.get('supersedes')==original_review_ref
                   and review.get('budget_amendment')==self.reference
                   and review.get('effective_gateway')==self.effective_gateway
                   and review.get('native_writer')==self.native_writer,
                   'incremental_cap_runtime_repair_scope_changed')
            c.check_ref(review['authorization_evidence'],roots)
            required_modules += ('hosted_tariff_renewal.py',)
        package = Path(__file__).resolve().parent
        modules = {item['path']:item for item in review['runner_modules']}
        for name in required_modules:
            actual = package/name
            c.need(modules.get(str(actual))==ref(actual),'incremental_cap_amendment_runner_source_changed')
            c.check_ref(modules[str(actual)],roots)
        for source in (self.native_writer,self.effective_gateway):
            c.need(c.check_ref(source,roots).suffix=='.py','incremental_cap_amendment_reviewed_python_required')
        self.gateway_recovery_refs = []
        if 'gateway_recovery' in authorization:
            recovery_ref = deepcopy(authorization['gateway_recovery'])
            recovery_path = c.check_ref(recovery_ref,roots)
            recovery = c.read(recovery_path)
            c.need(ref(recovery_path)==recovery_ref,'gateway_connectivity_repair_changed_while_reading')
            runner_module = ref(Path(__file__).resolve())
            frozen_ref = ref(frozen)
            expected_recovery = dict(schema='buildbench-gateway-connectivity-repair-v1',
                scope='balance_read_only_retry_same_authority', original_gateway=self.effective_gateway,
                native_writer=self.native_writer, budget_amendment=self.reference,
                freeze_sha256=frozen_ref['sha256'], config_sha256=c.digest(config),
                model=config['model'], agent_zip_sha256=config['agent']['zip']['sha256'],
                runner_module=runner_module)
            c.need(isinstance(recovery,dict) and recovery.get('explicit_human_authorization') is True
                   and all(recovery.get(key)==value for key,value in expected_recovery.items()),
                   'gateway_connectivity_repair_scope_changed')
            replacement = deepcopy(recovery.get('replacement_gateway'))
            c.need(c.check_ref(replacement,roots).suffix=='.py',
                   'gateway_connectivity_repair_reviewed_python_required')
            self.gateway_recovery_refs = [recovery_ref,frozen_ref,runner_module,
                deepcopy(recovery.get('authorization_evidence')),deepcopy(recovery.get('code_review')),
                deepcopy(self.effective_gateway),deepcopy(self.native_writer),replacement]
            for source in self.gateway_recovery_refs:
                c.check_ref(source,roots)
            self.effective_gateway = replacement
            self.receipt_source_bindings.append(dict(native_writer=deepcopy(self.native_writer),
                                                      effective_gateway=deepcopy(self.effective_gateway)))
        self.parallel_source_refs = []
        if 'parallel_admission' in authorization:
            parallel_ref = deepcopy(authorization['parallel_admission'])
            parallel = c.read(c.check_ref(parallel_ref, roots))
            expected_parallel = dict(schema='buildbench-runner-parallel-admission-v1',
                scope='two_case_same_native_authority',explicit_human_authorization=True,max_slots=2,
                effective_combined_cap_cny='200',agent_total_seconds=1200,owner_recovery_allowed=True,
                predecessor_native_writer=self.native_writer,predecessor_gateway=self.effective_gateway,
                budget_amendment=self.reference,model=config['model'],agent_zip_sha256=config['agent']['zip']['sha256'],
                runner_module=ref(Path(__file__).resolve()),
                native_authorization_sha256=config['hosted_rounds']['incremental_gateway']['authority_authorization']['sha256'],
                **{key:period[key] for key in ('authority_id','period_id','authority_lock','successor_grant_sha256','account_identity_sha256')})
            c.need(all(parallel.get(key)==value for key,value in expected_parallel.items()),
                   'parallel_source_authorization_changed')
            c.need(any(item==ref(frozen) for item in parallel.get('freeze_set',[])), 'parallel_own_freeze_not_authorized')
            self.parallel_source_refs = [parallel_ref] + [deepcopy(parallel[key]) for key in
                ('native_writer','gateway','predecessor_native_writer','predecessor_gateway','scheduler_module',
                 'worker_module','runner_module','collection','code_review','authorization_evidence')]
            for source in self.parallel_source_refs:c.check_ref(source,roots)
            for key in ('native_writer','gateway','scheduler_module','worker_module'):
                c.need(c.check_ref(parallel[key],roots).suffix=='.py','parallel_reviewed_python_required')
            self.native_writer=deepcopy(parallel['native_writer'])
            self.effective_gateway=deepcopy(parallel['gateway'])
            # Only complete, separately reviewed historical source pairs may
            # read old isolation receipts. Never form a writer/gateway cross
            # product, and never replace the original cap's registered source.
            same_policy=('schema','scope','max_slots','effective_combined_cap_cny','agent_total_seconds',
                'owner_recovery_allowed','authority_id','period_id','authority_lock','successor_grant_sha256',
                'account_identity_sha256','native_authorization_sha256','budget_amendment','model',
                'agent_zip_sha256','collection','freeze_set','predecessor_native_writer','predecessor_gateway')
            seen_history=set()
            for history_ref in parallel.get('historical_parallel_authorizations',[]):
                history_path=c.check_ref(history_ref,roots)
                c.need(history_ref['sha256'] not in seen_history,'parallel_historical_source_duplicated')
                seen_history.add(history_ref['sha256'])
                history=c.read(history_path)
                c.need(ref(history_path)==history_ref and history.get('explicit_human_authorization') is True
                       and all(history.get(key)==parallel.get(key) for key in same_policy),
                       'parallel_historical_policy_changed')
                refs=[history_ref]+[deepcopy(history[key]) for key in
                    ('native_writer','gateway','scheduler_module','worker_module','runner_module','code_review','authorization_evidence')]
                for source in refs:c.check_ref(source,roots)
                self.parallel_source_refs.extend(refs)
                self.receipt_source_bindings.append(dict(native_writer=deepcopy(history['native_writer']),
                                                          effective_gateway=deepcopy(history['gateway'])))
            self.receipt_source_bindings.append(dict(native_writer=deepcopy(self.native_writer),
                                                      effective_gateway=deepcopy(self.effective_gateway)))
        self.config_sha256 = c.digest(config)
        self.aggregate_limit = _money('200')
        self.runner_limit = _money(config['budget']['limit_cny'])+_money('80')

    def check_snapshot(self, snapshot):
        c.check_ref(self.reference,self.roots)
        c.check_ref(self.review_ref,self.roots)
        for source in self.gateway_recovery_refs:
            c.check_ref(source,self.roots)
        for source in self.parallel_source_refs:c.check_ref(source,self.roots)
        c.need(snapshot.get('effective_combined_cap_cny')=='200'
               and snapshot.get('budget_cap_amendment')==self.reference,
               'incremental_native_cap_amendment_not_active')
