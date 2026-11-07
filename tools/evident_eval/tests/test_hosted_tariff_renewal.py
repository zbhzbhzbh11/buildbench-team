from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from tools.evident_eval import case_catalog as c
from tools.evident_eval.case_batch import ref
from tools.evident_eval.source import save


MODEL = dict(name='DeepSeek', model='deepseek-flash', version='DeepSeek-V4.1-Flash-1017',
             protocol='chat_completions', endpoint='https://api.deepseek.com/chat/completions')
RATES = dict(cache_hit='0.02', cache_miss='1', output='4')
PRICING_URL = 'https://api-docs.deepseek.com/zh-cn/quick_start/pricing/'


class TariffRenewalTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.batch = self.root/'batch'
        self.batch.mkdir()
        self.now = datetime(2026, 11, 7, 1, tzinfo=timezone.utc)
        self.price = self.write('original-pricing.json',dict(valid_until=(self.now+timedelta(hours=1)).isoformat()))
        self.old_gateway = self.root/'original.py'
        self.old_gateway.write_text('# original reviewed gateway\n')
        self.gateway = self.root/'successor.py'
        self.gateway.write_text('# successor reviewed gateway\n')
        self.review_ref = self.write('review.json',dict(schema='buildbench-runner200-tariff-runtime-review-v1',
            runner_commit='a'*40,gateway_commit='b'*40,gateway=ref(self.gateway),runner_modules=[]))
        self.config = dict(experiment_id='fixed-run',allowed_roots=[str(self.root)],model=MODEL,
            agent={'zip':{'sha256':'a'*64}},hosted_rounds=dict(batch_root=str(self.batch),
            joint_authority_factory=ref(self.old_gateway),incremental_gateway={'pricing':self.price}))
        save(self.batch/'freeze.json',{'config':self.config})
        self.base = dict(explicit_human_start=True,experiment_id='fixed-run',scope='validation_rounds',
            issued_at=(self.now-timedelta(hours=1)).isoformat(),expires_at=(self.now+timedelta(days=1)).isoformat(),
            config_sha256=c.digest(self.config),freeze_sha256=c.sha(self.batch/'freeze.json'))
        self.period = dict(period_id='period-1',authority_id='authority-1',authority_lock=str(self.root/'authority.lock'),
            successor_grant_sha256='b'*64,account_identity_sha256='c'*64)
        self.base_ref = self.write('original-auth.json',self.base)
        self.raw = self.root/'pricing.html';self.raw.write_text('isolated provider tariff fixture')

    def write(self,name,value):
        path=self.root/name
        save(path,value)
        return ref(path)

    def envelope(self, *, sequence=1, predecessor=None, provider=None, tariff=None, **extra):
        observed = self.now-timedelta(minutes=2)
        account = dict(schema='buildbench-runner200-tariff-provider-observation-v1',source='authenticated_read_only_provider_api',
            observed_at=observed.isoformat(),account_identity_sha256=self.period['account_identity_sha256'],model=MODEL,
            models_http_status=200,balance_http_status=200,currency='CNY',cash_cny='60.00',model_requests=0)
        prices = dict(schema='buildbench-runner200-offpeak-tariff-observation-v1',source_url=PRICING_URL,
            observed_at=observed.isoformat(),valid_until=(observed+timedelta(hours=4)).isoformat(),http_status=200,
            model=MODEL,rates_cny_per_m=RATES,offpeak_policy_verified=True,raw_ref=ref(self.raw))
        account.update(provider or {})
        prices.update(tariff or {})
        data = dict(schema='buildbench-runner200-tariff-renewal-v1',sequence=sequence,experiment_id='fixed-run',
            freeze_sha256=self.base['freeze_sha256'],config_sha256=self.base['config_sha256'],**self.period,
            agent_zip_sha256='a'*64,model=MODEL,original_gateway_sha256=ref(self.old_gateway)['sha256'],
            previous_pricing_sha256=predecessor or self.price['sha256'],base_authorization=self.base_ref,gateway=ref(self.gateway),
            runtime_review=self.review_ref,
            provider_observation=self.write(f'provider-{sequence}.json',account),
            tariff_observation=self.write(f'tariff-{sequence}.json',prices),
            valid_until=(observed+timedelta(hours=4)).isoformat())
        data.update(extra)
        return {**self.base,'tariff_renewal':self.write(f'renewal-{sequence}.json',data)}

    def policy(self,auth=None):
        from tools.evident_eval.hosted_tariff_renewal import TariffRenewal
        return TariffRenewal(self.config,auth or self.envelope(),self.period,clock=lambda:self.now)

    def test_proof_requires_activation_and_unchanged_raw_bytes(self):
        policy=self.policy()
        with self.assertRaisesRegex(ValueError,'tariff_renewal_not_active'):
            policy.valid_until()
        policy.activate(nullcontext())
        self.assertEqual(policy.valid_until(),self.now+timedelta(hours=4,minutes=-2))
        self.raw.write_text('modified after activation')
        with self.assertRaises(ValueError):
            policy.valid_until()

    def test_budget_amendment_is_orthogonal_to_frozen_tariff_base(self):
        auth = self.envelope()
        auth['budget_amendment'] = self.write('amendment.json', {'review': 'independent cap authority'})
        auth['budget_runtime_review'] = self.write('runtime-review-v2.json', {'review': 'source repair'})
        auth['gateway_recovery'] = self.write('gateway-recovery.json', {'review': 'separately checked connectivity repair'})
        auth['parallel_admission'] = self.write('parallel.json', {'review': 'separately checked two-slot authority'})
        auth['parallel_claim'] = self.write('claim.json', {'review': 'native claim'})
        auth['parallel_scheduler'] = {'review': 'same native scheduler identity'}
        auth['parallel_probe_only'] = True
        policy = self.policy(auth)
        policy.activate(nullcontext())
        self.assertGreater(policy.valid_until(), self.now)

    def test_expired_proof_still_loads_for_observation_but_cannot_admit(self):
        auth=self.envelope()
        self.policy(auth).activate(nullcontext())
        self.now+=timedelta(hours=5)
        with self.assertRaisesRegex(ValueError,'tariff_renewal_expired'):
            self.policy(auth).valid_until()

    def test_wrong_account_rates_case_freeze_and_artificial_expiry_refuse(self):
        for change in (dict(provider={'account_identity_sha256':'d'*64}),
                       dict(tariff={'rates_cny_per_m':{**RATES,'output':'0'}}),
                       dict(freeze_sha256='d'*64),
                       dict(valid_until=(self.now+timedelta(hours=5)).isoformat())):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.policy(self.envelope(**change))

    def test_successor_rejects_rollback_and_requires_previous_proof(self):
        first=self.policy()
        first.activate(nullcontext())
        self.now+=timedelta(hours=1)
        with self.assertRaisesRegex(ValueError,'tariff_renewal_predecessor'):
            self.policy(self.envelope(sequence=2)).activate(nullcontext())
        second=self.policy(self.envelope(sequence=2,predecessor=first.reference['sha256']))
        second.activate(nullcontext())
        with self.assertRaisesRegex(ValueError,'tariff_renewal_not_active'):
            first.valid_until()
        with self.assertRaisesRegex(ValueError,'tariff_renewal_predecessor'):
            first.activate(nullcontext())
        self.assertEqual(second.valid_until(),self.now+timedelta(hours=4,minutes=-2))
        save(first.active_path,first.record)
        with self.assertRaisesRegex(ValueError,'tariff_renewal_newer_or_conflicting_receipt'):
            first.valid_until()
        self.assertEqual(second.activate(nullcontext()),second.record)

    def test_activation_leaves_running_agent_and_published_pointer_untouched(self):
        policy=self.policy()
        output=self.batch/'cases/a/tasks/t/workspace/output'
        output.mkdir(parents=True)
        identity={'task_id':'running-task','request_sha256':'e'*64}
        save(output/'process-intent.json',identity)
        with self.assertRaisesRegex(ValueError,'tariff_renewal_previous_agent_process_not_closed'):
            policy.activate(nullcontext())
        self.assertFalse(policy.active_path.exists())
        save(output/'process-exit.json',{**identity,'exit_code':0})
        policy.activate(nullcontext())
        self.assertTrue(policy.active_path.is_file())
