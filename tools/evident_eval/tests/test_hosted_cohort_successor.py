from contextlib import nullcontext
from datetime import timedelta
from decimal import Decimal
import unittest

from tools.evident_eval import case_catalog as c
from tools.evident_eval.case_batch import ref
from tools.evident_eval.source import save
from tools.evident_eval.tests import test_hosted_tariff_renewal as fixtures


class CohortTests(unittest.TestCase):
    def setUp(self):
        original = fixtures.TariffRenewalTests()
        original.setUp()
        self.addCleanup(original.doCleanups)
        self.old = original
        self.root = original.root.resolve()
        self.new_batch = self.root/'successor/batch'
        self.new_batch.mkdir(parents=True)
        self.new_gateway = self.root/'cohort-gateway.py'
        self.new_gateway.write_text('# cohort-reviewed gateway')
        self.old.period.update(runner_experiment_id='fixed-run',authority_lock='/native/shared/authority.lock')
        period_ref = original.write('period.json',self.old.period)
        self.old_case = dict(case_id='case-a',original_sha256='c'*64,input_materials={'source':{'sha256':'c'*64}})
        old_env = dict(BB_AGENT_MAX_ATTEMPTS='30',BB_AGENT_TOKEN_LIMIT='480000',BB_AGENT_MAX_OUTPUT='16000',
                       BB_AGENT_CONTEXT_BYTES='120000',BB_AGENT_MODEL_TIMEOUT='600',BB_AGENT_MAX_SECONDS='1200')
        original.config.update(cases=[self.old_case],mode='official',official_submission='operator_batch',
            max_rounds=3,agent_total_seconds=1200,model_time_gate={'timezone':'Asia/Shanghai'},
            registry_root=str(self.root/'old-registry'),budget={'experiment_id':'fixed-run','period_id':'period-1',
            'limit_cny':'119.65','period_authorization':period_ref,'scope':'validation_rounds'})
        original.config['hosted_rounds'].update(agent_env=old_env,
            budget_successor_grant={'sha256':self.old.period['successor_grant_sha256']})
        save(original.batch/'freeze.json',{'config':original.config})
        original.base.update(config_sha256=c.digest(original.config),freeze_sha256=c.sha(original.batch/'freeze.json'))
        original.base_ref = original.write('original-auth.json',original.base)
        self.old_auth = original.envelope()
        original.policy(self.old_auth).activate(nullcontext())
        self.stop = original.batch/'STOP'
        save(self.stop,{'schema':'buildbench-runner200-operator-stop-v1','boundary':'next_case_after_current_attempt_settles',
            'experiment_id':'fixed-run','freeze_sha256':original.base['freeze_sha256']})
        self.new_env = dict(old_env,BB_AGENT_MAX_ATTEMPTS=str(2**63-1),BB_AGENT_TOKEN_LIMIT=str(2**63-1))
        self.new = {**original.config,'experiment_id':'successor-run','registry_root':str(self.root/'new-registry'),
            'budget':dict(original.config['budget'],experiment_id='successor-run'),
            'hosted_rounds':dict(original.config['hosted_rounds'],batch_root=str(self.new_batch),agent_env=self.new_env,
                incremental_gateway={'pricing':self.old_auth['tariff_renewal']})}
        self.proof_extra = {}

    def policy(self):
        from tools.evident_eval.hosted_cohort_successor import CohortTariff
        save(self.new_batch/'freeze.json',{'config':self.new})
        self.proof = dict(schema='buildbench-runner200-cohort-successor-v1',scope='same_authority_resource_correction',
            explicit_human_approval=True,experiment_id=self.new['experiment_id'],freeze_sha256=c.sha(self.new_batch/'freeze.json'),
            config_sha256=c.digest(self.new),predecessor_experiment_id=self.old.config['experiment_id'],
            predecessor_freeze=ref(self.old.batch/'freeze.json'),predecessor_stop=ref(self.stop),
            predecessor_tariff_authorization=self.old.write('old-tariff-auth.json',self.old_auth),
            authorization_evidence=self.old.write('human.json',{'source_message':'fixture'}),
            period_authorization_sha256=self.old.config['budget']['period_authorization']['sha256'],
            successor_grant_sha256=self.old.period['successor_grant_sha256'],authority_lock=self.old.period['authority_lock'],
            cohort_case_ids=['case-a'],agent_env=self.new_env,gateway=ref(self.new_gateway))
        self.proof.update(self.proof_extra)
        self.auth = dict(experiment_id=self.new['experiment_id'],explicit_human_start=True,scope='validation_rounds',
            config_sha256=self.proof['config_sha256'],freeze_sha256=self.proof['freeze_sha256'],
            tariff_renewal=self.old_auth['tariff_renewal'],cohort_successor=self.old.write('cohort-proof.json',self.proof),
            issued_at=self.old.base['issued_at'],expires_at=self.old.base['expires_at'])
        return CohortTariff(self.new,self.auth,self.old.period,clock=lambda:self.old.now)

    def test_activation_keeps_exact_old_stop_and_uses_shared_existing_tariff(self):
        policy = self.policy()
        stop_ref = ref(self.stop)
        with self.assertRaisesRegex(ValueError,'cohort_successor_not_active'):
            policy.valid_until()
        policy.activate(nullcontext())
        self.assertEqual(ref(self.stop),stop_ref)
        self.assertEqual(policy.request_limits,(2**63-1,2**63-1))
        self.assertEqual(policy.valid_until(),self.old.policy(self.old_auth).valid_until())
        self.stop.unlink()
        with self.assertRaisesRegex(ValueError,'cohort_predecessor_STOP_changed'):
            policy.valid_until()

    def test_activation_checks_old_nested_agent_exit(self):
        policy = self.policy()
        output = self.old.batch/'cases/a/tasks/t/preparation-attempts/0002/workspace/output'
        save(output/'process-intent.json',{'task_id':'fixture','request_sha256':'c'*64})
        with self.assertRaisesRegex(ValueError,'cohort_predecessor_process_not_closed'):
            policy.activate(nullcontext())
        self.assertFalse(policy.cohort_active_path.exists())

    def test_only_two_limits_can_change_and_source_cannot_change(self):
        self.new['hosted_rounds']['agent_env'] = dict(self.new_env,BB_AGENT_MAX_OUTPUT='16001')
        with self.assertRaisesRegex(ValueError,'cohort_successor_agent_resource_scope_changed'):
            self.policy()
        self.new['hosted_rounds']['agent_env'] = self.new_env
        self.new['cases'] = [{**self.old_case,'original_sha256':'d'*64}]
        with self.assertRaisesRegex(ValueError,'cohort_successor_original_material_changed'):
            self.policy()

    def test_existing_period_retains_old_runner_spend_and_legacy_holds(self):
        from tools.evident_eval import hosted_budget_period as budget
        policy = self.policy()
        period = dict(self.old.period,schema=budget.PERIOD_SCHEMA,aggregate_limit_cny='120',
                      release_limit_cny='5',offpeak_only=True,legacy_external_committed_cny='0')
        legacy = {'schema':'evident.budget.v1','limit_cny':200,'records':[
            {'id':'older-paid','status':'settled','cost_cny':'40'},
            {'id':'older-held','status':'unknown','reservation_cny':'38.901192'}]}
        release = {'id':'release','period_id':period['period_id'],'scope':'release061','status':'settled',
                   'reservation_cny':'2.225152','cost_cny':'0.34913584'}
        close = {**{key:period[key] for key in ('authority_id','period_id')},
                 'schema':'buildbench-joint-incremental-release-close-v1','requests':[release]}
        with self.assertRaisesRegex(ValueError,'incremental_period_identity_invalid'):
            budget.IncrementalRequestGate(self.new,self.auth,period,legacy,close)
        gate = budget.IncrementalRequestGate(self.new,self.auth,period,legacy,close,cohort=policy)
        snap = {**{key:period[key] for key in ('authority_id','period_id','authority_lock','successor_grant_sha256')},
                'schema':budget.SNAPSHOT_SCHEMA,'owner':'runner200','handoff_complete':True,'dispatch_enabled':True,
                'release_closed':True,'requests':[release,{'id':'predecessor-request','period_id':period['period_id'],
                    'scope':'runner200','status':'settled','reservation_cny':'20','cost_cny':'17'}]}
        self.assertEqual(gate.totals(snap)['committed'],Decimal('17.34913584'))
        self.assertEqual(gate.totals(snap)['legacy_open_holds'],Decimal('38.901192'))
        self.assertEqual(gate.runner_limit,Decimal('119.65'))

    def test_successor_can_renew_its_own_tariff_without_clearing_old_stop(self):
        initial = self.policy()
        initial.activate(nullcontext())
        initial_expiry = initial.valid_until()
        old_stop = ref(self.stop)
        base = {key:value for key,value in self.auth.items() if key not in ('cohort_successor','tariff_renewal')}
        self.old.now += timedelta(hours=1)
        fresh_ref = self.old.envelope(sequence=2)['tariff_renewal']
        fresh = c.read(fresh_ref['path'])
        fresh.update(experiment_id=self.new['experiment_id'],config_sha256=base['config_sha256'],
            freeze_sha256=base['freeze_sha256'],sequence=1,previous_pricing_sha256=self.old_auth['tariff_renewal']['sha256'],
            base_authorization=self.old.write('cohort-base.json',base),gateway=ref(self.new_gateway),
            runtime_review=self.old.write('cohort-tariff-review.json',dict(
                schema='buildbench-runner200-tariff-runtime-review-v1',gateway=ref(self.new_gateway))))
        from tools.evident_eval.hosted_cohort_successor import CohortTariff
        renewed = CohortTariff(self.new,{**self.auth,'tariff_renewal':self.old.write('cohort-renewal.json',fresh)},
                              self.old.period,clock=lambda:self.old.now)
        with self.assertRaisesRegex(ValueError,'tariff_renewal_not_active'):
            renewed.valid_until()
        renewed.activate_tariff(nullcontext())
        self.assertGreater(renewed.valid_until(),initial_expiry)
        with self.assertRaisesRegex(ValueError,'cohort_successor_tariff_has_advanced'):
            initial.valid_until()
        self.assertEqual(ref(self.stop),old_stop)
