"""Runner admission for the release-owned incremental budget and its request lock."""
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath
import re

from . import case_catalog as c
from .model_time_gate import require_request_start
from .vm_authority import _money

PERIOD_SCHEMA = 'buildbench-joint-incremental-budget-period-v1'
SNAPSHOT_SCHEMA = 'buildbench-joint-incremental-budget-snapshot-v1'
BINDING_SCHEMA = 'buildbench-hosted-incremental-budget-binding-v1'
RUNNER_OWNER = 'runner200'
RELEASE_OWNER = 'release061'
AGGREGATE = _money('120')
RELEASE_CAP = _money('5')
REQUEST_RESERVE = _money('2.225152')
MAX_INPUT_TOKENS = 1048576
MAX_OUTPUT_TOKENS = 16000
OFFPEAK_RATES = {'cache_hit':'0.02', 'cache_miss':'1', 'output':'4'}
HELD = {'reserved', 'sending', 'in_flight', 'unknown', 'unsettled'}


def _hash(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value) is not None


def _time(value):
    moment = datetime.fromisoformat(value.replace('Z', '+00:00')) if isinstance(value, str) else value
    c.need(isinstance(moment, datetime) and moment.utcoffset() is not None, 'incremental_budget_time_invalid')
    return moment


class IncrementalRequestGate:
    """Admit a single send inside a transaction held by the existing authority.

    The gateway supplies a context for its native lock and only that gateway
    writes reservations, send markers and settlements. The Runner creates no book.
    """

    def __init__(self, config, authorization, period, legacy_opening, release_closing, *, clock=None, cohort=None):
        self.config = config
        self.model = config['model']
        self.period = period
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.issued = _time(authorization.get('issued_at'))
        self.expires = _time(authorization.get('expires_at'))
        self.runner_limit = _money(config['budget'].get('limit_cny'))
        self.time_config = {'model_time_gate': {
            key: value for key, value in config['model_time_gate'].items() if key != 'peak_authorization'}}
        period_owner = config['experiment_id']
        if cohort is not None:
            from .hosted_cohort_successor import CohortTariff

            c.need(isinstance(cohort,CohortTariff) and cohort.cohort_experiment_id==period_owner
                   and cohort.cohort_config_sha256==c.digest(config)
                   and cohort.cohort_reference==authorization.get('cohort_successor'),
                   'incremental_cohort_authority_not_bound')
            period_owner = cohort.predecessor_experiment_id
        lock = PurePosixPath(period.get('authority_lock', ''))
        c.need(period.get('schema') == PERIOD_SCHEMA and period.get('authority_id')
            and period.get('period_id') and period['period_id'] == config['budget'].get('period_id')
            and period.get('runner_experiment_id') == period_owner
            and period.get('offpeak_only') is True and _money(period.get('aggregate_limit_cny')) == AGGREGATE
            and _money(period.get('release_limit_cny')) == RELEASE_CAP and 0 < self.runner_limit <= AGGREGATE
            and self.issued < self.expires and _hash(period.get('account_identity_sha256'))
            and _hash(period.get('successor_grant_sha256')) and lock.is_absolute()
            and '..' not in lock.parts and lock.name == 'authority.lock', 'incremental_period_identity_invalid')
        c.need(self.model.get('model') == 'deepseek-flash'
            and self.model.get('version') == 'DeepSeek-V4.1-Flash-1017'
            and self.model.get('protocol') == 'chat_completions'
            and self.model.get('endpoint') == 'https://api.deepseek.com/chat/completions',
            'incremental_deepseek_identity_invalid')
        c.need(legacy_opening.get('schema') == 'evident.budget.v1'
            and _money(legacy_opening.get('limit_cny')) == _money(200)
            and isinstance(legacy_opening.get('records'), list), 'incremental_legacy_opening_invalid')
        self.legacy_ids = set()
        self.legacy_holds = {}
        self.legacy_settled = _money(period.get('legacy_external_committed_cny'))
        for row in legacy_opening['records']:
            identity = row.get('id')
            c.need(isinstance(identity, str) and identity and identity not in self.legacy_ids,
                'incremental_legacy_identity_invalid')
            self.legacy_ids.add(identity)
            if row.get('status') == 'settled':
                self.legacy_settled += _money(row.get('cost_cny'))
            else:
                c.need(row.get('status') in HELD, 'incremental_legacy_status_invalid')
                self.legacy_holds[identity] = _money(row.get('reservation_cny'))
        c.need(release_closing.get('schema') == 'buildbench-joint-incremental-release-close-v1'
            and release_closing.get('period_id') == period['period_id']
            and release_closing.get('authority_id') == period['authority_id']
            and isinstance(release_closing.get('requests'), list), 'incremental_release_close_invalid')
        self.release_closing = {}
        for row in release_closing['requests']:
            identity = row.get('id')
            c.need(isinstance(identity, str) and identity and identity not in self.release_closing
                and identity not in self.legacy_ids and row.get('scope') == RELEASE_OWNER
                and row.get('period_id') == period['period_id']
                and (row.get('status') == 'settled' or row.get('status') in HELD),
                'incremental_release_close_request_invalid')
            self.release_closing[identity] = row.copy()

    def totals(self, snapshot):
        c.need(snapshot.get('schema') == SNAPSHOT_SCHEMA
            and all(snapshot.get(key) == self.period[key] for key in (
                'authority_id', 'period_id', 'authority_lock', 'successor_grant_sha256'))
            and snapshot.get('owner') == RUNNER_OWNER and snapshot.get('handoff_complete') is True
            and snapshot.get('dispatch_enabled') is True and snapshot.get('release_closed') is True,
            'incremental_budget_not_transferred')
        resolutions = snapshot.get('legacy_settlements', {})
        c.need(isinstance(resolutions, dict) and resolutions.keys() <= self.legacy_holds.keys(),
            'incremental_legacy_settlement_identity_invalid')
        legacy_settled = self.legacy_settled
        for identity, amount in resolutions.items():
            paid = _money(amount)
            c.need(paid <= self.legacy_holds[identity], 'incremental_legacy_settlement_exceeds_hold')
            legacy_settled += paid
        legacy_open = sum((value for key, value in self.legacy_holds.items() if key not in resolutions), _money(0))
        spent = {scope: _money(0) for scope in (RELEASE_OWNER, RUNNER_OWNER)}
        held = spent.copy()
        rows = {}
        c.need(isinstance(snapshot.get('requests'), list), 'incremental_request_ledger_required')
        for row in snapshot['requests']:
            identity, scope, status = row.get('id'), row.get('scope'), row.get('status')
            c.need(isinstance(identity, str) and identity and identity not in rows and identity not in self.legacy_ids
                and scope in spent and row.get('period_id') == self.period['period_id'],
                'incremental_request_identity_invalid')
            rows[identity] = row
            amount = _money(row.get('reservation_cny'))
            c.need(amount > 0, 'incremental_reservation_invalid')
            if status == 'settled':
                cost = _money(row.get('cost_cny'))
                c.need(cost <= amount, 'incremental_settlement_exceeds_hold')
                spent[scope] += cost
            else:
                c.need(status in HELD, 'incremental_request_state_invalid')
                held[scope] += amount
        live_release = {key: row for key, row in rows.items() if row['scope'] == RELEASE_OWNER}
        c.need(live_release.keys() == self.release_closing.keys(), 'incremental_release_close_requests_changed')
        for key, original in self.release_closing.items():
            live = live_release[key]
            if live != original:
                c.need(original['status'] in HELD and live == dict(original,status='settled',cost_cny=live.get('cost_cny')),
                    'incremental_release_close_charge_changed')
        release = spent[RELEASE_OWNER] + held[RELEASE_OWNER]
        runner = spent[RUNNER_OWNER] + held[RUNNER_OWNER]
        c.need(release <= RELEASE_CAP and release + runner <= AGGREGATE and runner <= self.runner_limit,
            'incremental_period_exhausted')
        return dict(committed=release+runner, runner_committed=runner, open_holds=sum(held.values()),
            legacy_settled=legacy_settled, legacy_open_holds=legacy_open, requests=rows)

    def _clock_gate(self):
        now = _time(self.clock())
        c.need(self.issued <= now < self.expires, 'incremental_request_authorization_expired')
        require_request_start(self.time_config, now=now)
        return now

    def dispatch(self, stage_request, request_key, payload_sha256, authority_transaction, send_once,
                 *, input_token_upper_bound, output_token_limit):
        """Return one transport response. Existing intents must use receipt recovery."""
        c.need(stage_request.get('experiment_id') == self.config['experiment_id'] and stage_request.get('task_id')
            and type(request_key) is int and request_key > 0 and _hash(payload_sha256),
            'incremental_stage_request_identity_invalid')
        c.need(type(input_token_upper_bound) is int and 0 < input_token_upper_bound <= MAX_INPUT_TOKENS
            and type(output_token_limit) is int and 0 < output_token_limit <= MAX_OUTPUT_TOKENS,
            'incremental_token_envelope_invalid')
        stage_sha = c.digest(stage_request)
        period_id = self.period['period_id']
        identity = c.digest({'period_id':period_id, 'stage_sha256':stage_sha, 'request_key':request_key})
        with authority_transaction as transaction:
            snapshot = transaction.snapshot()
            totals = self.totals(snapshot)
            c.need(identity not in totals['requests'], 'existing_intent_recovery_only')
            c.need(totals['committed'] + REQUEST_RESERVE <= AGGREGATE
                and totals['runner_committed'] + REQUEST_RESERVE <= self.runner_limit, 'incremental_period_exhausted')
            c.need(snapshot.get('halted') is not True, 'incremental_authority_paused')
            c.need(not any(row['scope'] == RUNNER_OWNER and row['status'] in HELD
                for row in totals['requests'].values()), 'incremental_runner_intent_unresolved')
            c.need(not any(row.get('stage_sha256') == stage_sha and row.get('payload_sha256') == payload_sha256
                for row in totals['requests'].values()), 'existing_intent_recovery_only')
            self._clock_gate()
            account = transaction.account()
            now = self._clock_gate()
            observed = _time(account.get('observed_at'))
            pricing_end = _time(account.get('pricing_valid_until'))
            c.need(account.get('source') == 'authenticated_read_only_provider_api'
                and account.get('account_identity_sha256') == self.period['account_identity_sha256']
                and account.get('currency') == 'CNY' and account.get('model') == self.model
                and account.get('rates_cny_per_m') == OFFPEAK_RATES
                and timedelta(0) <= now-observed <= timedelta(seconds=60) and now < pricing_end,
                'incremental_live_account_or_pricing_invalid')
            pending = _money(account.get('unreflected_commitments_cny'))
            c.need(pending >= totals['open_holds']+totals['legacy_open_holds']
                and _money(account.get('cash_cny')) >= pending+REQUEST_RESERVE,
                'live_account_balance_insufficient')
            intent = dict(id=identity, period_id=period_id, scope=RUNNER_OWNER, status='reserved',
                stage_sha256=stage_sha, request_key=request_key, payload_sha256=payload_sha256,
                input_token_upper_bound=input_token_upper_bound, output_token_limit=output_token_limit,
                reservation_cny=str(REQUEST_RESERVE), cost_cny=None)
            transaction.reserve(intent.copy())
            c.need(self.totals(transaction.snapshot())['requests'].get(identity) == intent,
                'incremental_reservation_not_durable')
            self._clock_gate()
            transaction.mark_sending(identity)
            expected = dict(intent, status='sending')
            c.need(self.totals(transaction.snapshot())['requests'].get(identity) == expected,
                'incremental_send_intent_not_durable')
            now = self._clock_gate()
            c.need(timedelta(0) <= now-observed <= timedelta(seconds=60) and now < pricing_end,
                'incremental_account_observation_expired_before_send')
            return send_once()


def bind_incremental_gateway(config, authorization, release_budget, binding, load_factory):
    """Read a publisher-owned period and pass its gate to the sole gateway."""
    roots = config['allowed_roots']
    period_ref = config['budget'].get('period_authorization')
    period = c.read(c.check_ref(period_ref, roots))
    successor_ref = config['hosted_rounds'].get('budget_successor_grant')
    successor = c.read(c.check_ref(successor_ref, roots))
    cohort = None
    period_owner = config['experiment_id']
    if 'cohort_successor' in authorization:
        from .hosted_cohort_successor import CohortTariff

        cohort = CohortTariff(config, authorization, period)
        period_owner = cohort.predecessor_experiment_id
    expected = dict(schema=BINDING_SCHEMA, authority_id=period['authority_id'], period_id=period['period_id'],
        authority_lock=period['authority_lock'], runner_experiment_id=period_owner,
        period_authorization_sha256=period_ref['sha256'], successor_grant_sha256=successor_ref['sha256'])
    c.need(all(binding.get(key) == value for key, value in expected.items())
        and release_budget.get('authority_id') == period['authority_id']
        and release_budget.get('period_id') == period['period_id']
        and release_budget.get('period_authorization_sha256') == period_ref['sha256']
        and release_budget.get('native_lock') == period['authority_lock']
        and release_budget.get('successor_authorization_sha256') == successor_ref['sha256']
        and period.get('successor_grant_sha256') == successor_ref['sha256']
        and authorization.get('budget_successor_sha256') == successor_ref['sha256'],
        'incremental_period_or_successor_binding_changed')
    c.need(release_budget.get('owner') == RUNNER_OWNER and release_budget.get('dispatch_enabled') is True
        and release_budget.get('handoff_complete') is True, 'incremental_budget_not_transferred')
    c.need(successor.get('schema') == 'buildbench-joint-incremental-successor-v1'
        and all(successor.get(key) == expected[key] for key in (
            'authority_id', 'period_id', 'runner_experiment_id'))
        and successor.get('agent_zip_sha256') == config['agent']['zip']['sha256']
        and successor.get('model') == config['model'], 'incremental_successor_grant_invalid')
    legacy = c.read(c.check_ref(period.get('legacy_opening_snapshot'), roots))
    closing = c.read(c.check_ref(period.get('release_closing_snapshot'), roots))
    gate = IncrementalRequestGate(config, authorization, period, legacy, closing, cohort=cohort)
    c.need(period.get('legacy_record_count') == len(gate.legacy_ids)
        and period.get('legacy_unresolved_count') == len(gate.legacy_holds),
        'incremental_legacy_opening_counts_changed')
    if 'tariff_renewal' in authorization:
        from .hosted_round_driver import _load
        from .hosted_tariff_renewal import TariffRenewal

        tariff = cohort if cohort is not None else TariffRenewal(config, authorization, period)
        successor_factory = _load(tariff.gateway_ref, roots, '_frozen_renewed_joint_budget_')
        authority = successor_factory.open_for_runner(config, authorization, request_gate=gate, tariff_policy=tariff)
    else:
        authority = load_factory().open_for_runner(config, authorization, request_gate=gate)
    c.need(getattr(authority,'request_gate',None) is gate and authority.binding == binding
        and authority.simulation is False, 'incremental_authority_gateway_not_bound')
    return authority
