"""Versioned tariff evidence for continuing an immutable Hosted Runner batch."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import re

from . import case_catalog as c
from .case_batch import once
from .hosted_budget_period import OFFPEAK_RATES, _hash, _time
from .source import save
from .vm_authority import _money, host_lock

SCHEMA = 'buildbench-runner200-tariff-renewal-v1'
PROVIDER_SCHEMA = 'buildbench-runner200-tariff-provider-observation-v1'
PRICE_SCHEMA = 'buildbench-runner200-offpeak-tariff-observation-v1'
ACTIVATION_SCHEMA = 'buildbench-runner200-active-tariff-v1'
PRICING_URL = 'https://api-docs.deepseek.com/zh-cn/quick_start/pricing/'
EVIDENCE_TTL = timedelta(hours=4)


class TariffRenewal:
    def __init__(self, config, authorization, period, *, clock=None):
        self.roots = config['allowed_roots']
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.batch = c.plain(config['hosted_rounds']['batch_root'])
        self.root = self.batch.parent/'tariff-renewals'
        self.active_path = self.root/'active.json'
        self.authorization_reference = deepcopy(authorization.get('tariff_renewal'))
        self.reference = deepcopy(self.authorization_reference)
        proof = self._read(self.reference)
        base = self._read(proof['base_authorization'])
        config_sha = c.digest(config)
        freeze_sha = c.sha(self.batch/'freeze.json')
        c.need(base == {key: value for key, value in authorization.items()
                       if key not in ('tariff_renewal', 'budget_amendment', 'budget_runtime_review', 'gateway_recovery',
                                      'parallel_admission','parallel_claim','parallel_scheduler','parallel_probe_only')}
            and base.get('explicit_human_start') is True and base.get('scope')=='validation_rounds'
            and base.get('config_sha256')==config_sha and base.get('freeze_sha256')==freeze_sha,
            'tariff_renewal_base_authorization_changed')
        identity = dict(experiment_id=config['experiment_id'], config_sha256=config_sha, freeze_sha256=freeze_sha,
            agent_zip_sha256=config['agent']['zip']['sha256'], model=config['model'],
            original_gateway_sha256=config['hosted_rounds']['joint_authority_factory']['sha256'])
        identity.update({key: period[key] for key in ('authority_id','period_id','authority_lock',
            'successor_grant_sha256','account_identity_sha256')})
        c.need(proof.get('schema')==SCHEMA and all(proof.get(key)==value for key,value in identity.items())
            and type(proof.get('sequence')) is int and proof['sequence']>=1
            and _hash(proof.get('previous_pricing_sha256')), 'tariff_renewal_frozen_identity_changed')
        self.gateway_ref = deepcopy(proof['gateway'])
        gateway_path = c.check_ref(self.gateway_ref,self.roots)
        self.review_ref = deepcopy(proof['runtime_review'])
        review = self._read(self.review_ref)
        c.need(gateway_path.suffix=='.py' and self.gateway_ref['sha256']!=identity['original_gateway_sha256'],
            'tariff_renewal_successor_gateway_required')
        c.need(review.get('schema')=='buildbench-runner200-tariff-runtime-review-v1'
            and review.get('gateway')==self.gateway_ref, 'tariff_renewal_runtime_review_changed')
        self.provider_ref = deepcopy(proof['provider_observation'])
        self.tariff_ref = deepcopy(proof['tariff_observation'])
        provider, tariff = self._read(self.provider_ref), self._read(self.tariff_ref)
        self.raw_ref = deepcopy(tariff.get('raw_ref'))
        c.check_ref(self.raw_ref,self.roots)
        c.need(provider.get('schema')==PROVIDER_SCHEMA and provider.get('source')=='authenticated_read_only_provider_api'
            and provider.get('account_identity_sha256')==identity['account_identity_sha256']
            and provider.get('model')==config['model'] and provider.get('currency')=='CNY'
            and provider.get('models_http_status')==provider.get('balance_http_status')==200
            and provider.get('model_requests')==0 and _money(provider.get('cash_cny'))>0,
            'tariff_renewal_provider_account_evidence_invalid')
        c.need(tariff.get('schema')==PRICE_SCHEMA and tariff.get('source_url')==PRICING_URL
            and tariff.get('model')==config['model'] and tariff.get('rates_cny_per_m')==OFFPEAK_RATES
            and tariff.get('http_status')==200 and tariff.get('offpeak_policy_verified') is True,
            'tariff_renewal_public_tariff_evidence_invalid')
        provider_time, price_time = _time(provider['observed_at']), _time(tariff['observed_at'])
        self.observed_at = max(provider_time, price_time)
        self.expires = min(provider_time+EVIDENCE_TTL, price_time+EVIDENCE_TTL,
            _time(tariff['valid_until']), _time(base['expires_at']))
        c.need(abs(provider_time-price_time)<=timedelta(minutes=15) and self.observed_at<=self.clock()
            and self.expires==_time(proof['valid_until']), 'tariff_renewal_evidence_lifetime_invalid')
        self.original = config['hosted_rounds']['incremental_gateway']['pricing']
        self.original_expires = _time(self._read(self.original)['valid_until'])
        self.record = dict(schema=ACTIVATION_SCHEMA, experiment_id=config['experiment_id'], freeze_sha256=freeze_sha,
            sequence=proof['sequence'], previous_pricing_sha256=proof['previous_pricing_sha256'],
            valid_until=self.expires.isoformat(), reference=self.reference)
        self.receipt_path = self.root/f"{proof['sequence']:04d}-{self.reference['sha256']}.json"

    def _read(self, reference):
        return c.read(c.check_ref(reference,self.roots))

    def _check_evidence(self):
        for ref in (self.reference,self.review_ref,self.provider_ref,self.tariff_ref,self.raw_ref):
            c.check_ref(ref,self.roots)
        c.need(self.observed_at<=self.clock()<self.expires,'tariff_renewal_expired')

    def _check_no_newer_receipt(self):
        for path in self.root.glob('*.json'):
            match = re.fullmatch(r'(\d+)-[a-f0-9]{64}\.json',path.name)
            if match and int(match[1])>=self.record['sequence']:
                c.need(path==self.receipt_path,'tariff_renewal_newer_or_conflicting_receipt')

    def valid_until(self):
        c.need(self.active_path.is_file() and c.read(c.plain(self.active_path))==self.record
            and c.read(c.plain(self.receipt_path))==self.record, 'tariff_renewal_not_active')
        self._check_no_newer_receipt()
        self._check_evidence()
        return self.expires

    def activate(self, authority_guard):
        """Persist renewal evidence only after the batch and native authority are idle."""
        with host_lock(self.batch/'writer.lock'), authority_guard:
            self._check_evidence()
            c.need(c.sha(self.batch/'freeze.json')==self.record['freeze_sha256']
                and not (self.batch/'STOP').exists(),'tariff_renewal_freeze_or_STOP_changed')
            for intent in (self.batch/'cases').glob('*/tasks/*/workspace/output/process-intent.json'):
                entered = c.read(intent)
                exit_path = intent.with_name('process-exit.json')
                exited = c.read(exit_path) if exit_path.is_file() else {}
                c.need(entered and all(exited.get(key)==value for key,value in entered.items()),
                    'tariff_renewal_previous_agent_process_not_closed')
            previous = c.read(c.plain(self.active_path)) if self.active_path.is_file() else None
            if previous == self.record:
                self.valid_until()
                return self.record
            last_sequence, last_sha, last_expiry = 0, self.original['sha256'], self.original_expires
            if previous is not None:
                c.need(previous.get('schema')==ACTIVATION_SCHEMA and previous.get('experiment_id')==self.record['experiment_id']
                    and previous.get('freeze_sha256')==self.record['freeze_sha256'],'tariff_renewal_predecessor_identity_changed')
                last_sequence, last_sha, last_expiry = previous['sequence'], previous['reference']['sha256'], _time(previous['valid_until'])
                c.need(c.read(c.plain(self.root/f'{last_sequence:04d}-{last_sha}.json'))==previous,
                    'tariff_renewal_predecessor_receipt_changed')
                c.check_ref(previous['reference'],self.roots)
            c.need(self.record['sequence']==last_sequence+1 and self.record['previous_pricing_sha256']==last_sha
                and self.expires>last_expiry,'tariff_renewal_predecessor_invalid')
            self._check_no_newer_receipt()
            once(self.receipt_path,self.record)
            save(self.active_path,self.record)
            return self.record
