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
        self.config_sha256 = c.digest(config)
        self.aggregate_limit = _money('200')
        self.runner_limit = _money(config['budget']['limit_cny'])+_money('80')

    def check_snapshot(self, snapshot):
        c.check_ref(self.reference,self.roots)
        c.check_ref(self.review_ref,self.roots)
        c.need(snapshot.get('effective_combined_cap_cny')=='200'
               and snapshot.get('budget_cap_amendment')==self.reference,
               'incremental_native_cap_amendment_not_active')
