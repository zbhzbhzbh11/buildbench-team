from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.evident_eval import hosted_budget_period as budget
from tools.evident_eval.case_batch import ref
from tools.evident_eval.source import save
from tools.evident_eval.validation_rounds import _public_launch_evidence


def stamp(value):
    return datetime.fromisoformat('2026-11-06T'+value+'+08:00')


MODEL = {'name':'DeepSeek','model':'deepseek-flash','version':'DeepSeek-V4.1-Flash-1017',
         'protocol':'chat_completions','endpoint':'https://api.deepseek.com/chat/completions'}


def record(identity, scope, state, amount):
    return dict(id=identity, period_id='period-a', scope=scope, status=state, reservation_cny=amount,
                cost_cny=amount if state=='settled' else None)


class Transaction:
    def __init__(self, fixture):
        self.fixture=fixture
        self.dispatches=[]

    def snapshot(self):
        return self.fixture.live

    def account(self):
        return dict(source='authenticated_read_only_provider_api', model=MODEL, currency='CNY',
            account_identity_sha256='1'*64, observed_at=self.fixture.now.isoformat(),
            rates_cny_per_m={'cache_hit':'0.02','cache_miss':'1','output':'4'},
            pricing_valid_until=stamp('23:59:00').isoformat(), cash_cny=self.fixture.cash,
            unreflected_commitments_cny=self.fixture.unreflected)

    def reserve(self, intent):
        self.fixture.live['requests'].append(dict(intent))
        if self.fixture.cross_on_reserve:
            self.fixture.now=stamp('14:00:00')

    def mark_sending(self, intent_id):
        next(row for row in self.fixture.live['requests'] if row['id']==intent_id)['status']='sending'

    def send(self):
        self.dispatches.append('sent')
        return 'response'


class IncrementalBudgetTests(unittest.TestCase):
    def setUp(self):
        self.now=stamp('13:00:00')
        self.cash='200'
        self.unreflected='40'
        self.cross_on_reserve=False
        self.config=dict(experiment_id='runner-new',model=MODEL,budget={'period_id':'period-a','limit_cny':'120'},
            model_time_gate=dict(timezone='Asia/Shanghai',case_margin_seconds=120,
                calendar=dict(source_url='official',ordinary_weekday_ranges=[['2026-11-06','2026-11-06']])))
        self.authorization=dict(issued_at=stamp('00:00:00').isoformat(),expires_at=stamp('23:59:00').isoformat())
        self.period=dict(schema=budget.PERIOD_SCHEMA,authority_id='only-one',period_id='period-a',
            runner_experiment_id='runner-new',aggregate_limit_cny='120',release_limit_cny='5',
            account_identity_sha256='1'*64,authority_lock='/native/shared/authority.lock',
            offpeak_only=True,successor_grant_sha256='2'*64,legacy_external_committed_cny='1')
        self.old=dict(schema='evident.budget.v1',run_id='old',limit_cny=200,records=[
            {'id':'old-paid','status':'settled','cost_cny':'198','reservation_cny':'198'},
            {'id':'old-unknown','status':'unsettled','cost_cny':None,'reservation_cny':'2'}])
        self.live=dict(schema=budget.SNAPSHOT_SCHEMA,authority_id='only-one',period_id='period-a',
            authority_lock=self.period['authority_lock'],successor_grant_sha256='2'*64,owner='runner200',
            handoff_complete=True,dispatch_enabled=True,release_closed=True,
            requests=[record('regression-1','release061','settled','3')],
            legacy_settlements={})
        self.stage={'experiment_id':'runner-new','task_id':'task-a'}
        self.tx=Transaction(self)
        self.closing=dict(schema='buildbench-joint-incremental-release-close-v1',period_id='period-a',
                          authority_id='only-one',requests=[dict(self.live['requests'][0])])
        self.gate=budget.IncrementalRequestGate(self.config,self.authorization,self.period,self.old,
                                                self.closing,
                                                clock=lambda:self.now)

    def send(self, key=1, *, transport=None, input_cap=1000):
        return self.gate.dispatch(self.stage,key,'f'*64,nullcontext(self.tx),transport or self.tx.send,
            input_token_upper_bound=input_cap,output_token_limit=16000)

    def test_full_legacy_ledger_does_not_reduce_incremental_allowance(self):
        self.assertEqual(self.send(),'response')
        self.assertEqual(len(self.tx.dispatches),1)

    def test_current_period_includes_release_spend_and_every_hold(self):
        self.live['requests'] += [record('r1','runner200','settled','103'),
                                  record('r2','runner200','unknown','8'),
                                  record('r3','runner200','reserved','4'),
                                  record('r4','runner200','in_flight','1')]
        with self.assertRaisesRegex(ValueError,'incremental_period_exhausted'):
            self.send()
        self.assertEqual(self.tx.dispatches,[])

    def test_late_old_settlement_stays_outside_increment(self):
        before=self.gate.totals(self.live)
        self.live['legacy_settlements']={'old-unknown':'0.45'}
        after=self.gate.totals(self.live)
        self.assertEqual(before['committed'],after['committed'])
        self.assertEqual(str(after['legacy_open_holds']),'0')
        self.assertEqual(self.send(),'response')

    def test_account_cash_still_limits_current_request(self):
        self.cash='42'
        with self.assertRaisesRegex(ValueError,'live_account_balance_insufficient'):
            self.send()

    def test_peak_and_crossing_before_send(self):
        self.now=stamp('14:00:00')
        with self.assertRaisesRegex(ValueError,'model_time_wait'):
            self.send()
        self.assertEqual(len(self.live['requests']),1)
        self.now=stamp('13:59:59')
        self.cross_on_reserve=True
        with self.assertRaisesRegex(ValueError,'model_time_wait'):
            self.send()
        self.assertEqual(self.live['requests'][-1]['status'],'reserved')
        self.assertEqual(self.tx.dispatches,[])

    def test_transfer_must_be_complete(self):
        self.live['owner']='release061'
        self.live['handoff_complete']=False
        with self.assertRaisesRegex(ValueError,'incremental_budget_not_transferred'):
            self.send()

    def test_recovery_cannot_dispatch_same_intent_again(self):
        self.assertEqual(self.send(),'response')
        for state in ('sending','unknown','settled'):
            self.live['requests'][-1]['status']=state
            if state=='settled':
                self.live['requests'][-1]['cost_cny']='0.01'
            with self.assertRaisesRegex(ValueError,'existing_intent_recovery_only'):
                self.send()
        self.assertEqual(self.tx.dispatches,['sent'])

    def test_ambiguous_transport_failure_leaves_durable_send_intent(self):
        def ambiguous():
            self.tx.dispatches.append('transport-entered')
            raise OSError('simulated lost response')
        with self.assertRaises(OSError):
            self.send(transport=ambiguous)
        self.assertEqual(self.live['requests'][-1]['status'], 'sending')
        with self.assertRaisesRegex(ValueError, 'existing_intent_recovery_only'):
            self.send()
        with self.assertRaisesRegex(ValueError, 'incremental_runner_intent_unresolved'):
            self.send(2)
        self.assertEqual(self.tx.dispatches, ['transport-entered'])

    def test_transferred_regression_charge_cannot_disappear(self):
        self.live['requests']=[]
        with self.assertRaisesRegex(ValueError, 'incremental_release_close_requests_changed'):
            self.send()

    def test_token_envelope_cannot_exceed_the_priced_reserve(self):
        with self.assertRaisesRegex(ValueError, 'incremental_token_envelope_invalid'):
            self.send(input_cap=1048577)
        self.assertEqual(len(self.live['requests']),1)

    def test_factory_needs_transferred_same_period_and_receives_live_gate(self):
        with tempfile.TemporaryDirectory() as path:
            root=Path(path)
            self.config['allowed_roots']=[str(root)]
            self.config['agent']={'zip':{'sha256':'3'*64}}
            legacy=root/'legacy.json'
            save(legacy,self.old)
            successor=root/'successor.json'
            save(successor,dict(schema='buildbench-joint-incremental-successor-v1', authority_id='only-one',
                period_id='period-a', runner_experiment_id='runner-new', agent_zip_sha256='3'*64, model=MODEL))
            successor_ref=ref(successor)
            period=root/'period.json'
            closing=root/'closing.json'
            save(closing,self.closing)
            save(period,dict(self.period,successor_grant_sha256=successor_ref['sha256'],
                legacy_opening_snapshot=ref(legacy),legacy_record_count=2,legacy_unresolved_count=1,
                release_closing_snapshot=ref(closing)))
            self.config['hosted_rounds']={'budget_successor_grant':successor_ref}
            self.config['budget']['period_authorization']=ref(period)
            self.authorization['budget_successor_sha256']=successor_ref['sha256']
            binding=dict(schema=budget.BINDING_SCHEMA,authority_id='only-one',period_id='period-a',
                authority_lock=self.period['authority_lock'],runner_experiment_id='runner-new',
                period_authorization_sha256=ref(period)['sha256'],successor_grant_sha256=successor_ref['sha256'])
            release=dict(authority_id='only-one',period_id='period-a',
                period_authorization_sha256=ref(period)['sha256'],native_lock=self.period['authority_lock'],
                successor_authorization_sha256=successor_ref['sha256'],owner='release061',
                handoff_complete=False,dispatch_enabled=False)
            loaded=[]
            def loader():
                loaded.append('factory')
                return SimpleNamespace(open_for_runner=lambda cfg,auth,request_gate:
                    SimpleNamespace(binding=binding,simulation=False,request_gate=request_gate))
            with self.assertRaisesRegex(ValueError,'incremental_budget_not_transferred'):
                budget.bind_incremental_gateway(self.config,self.authorization,release,binding,loader)
            self.assertEqual(loaded,[])
            release.update(owner='runner200',handoff_complete=True,dispatch_enabled=True)
            authority=budget.bind_incremental_gateway(self.config,self.authorization,release,binding,loader)
            self.assertIsInstance(authority.request_gate,budget.IncrementalRequestGate)
            self.assertEqual(loaded,['factory'])

    def test_launch_funding_evidence_distinguishes_period_cap_from_observed_cash(self):
        with tempfile.TemporaryDirectory() as path:
            root=Path(path)
            def evidence(name, value):
                target=root/name
                save(target,value)
                return ref(target)
            package=evidence('package.json',{})
            factory=evidence('factory.json',{})
            self.config.update(allowed_roots=[str(root)],runtime_factory=factory,cases=[{'case_id':'case'}],
                agent=dict(source_commit='a'*40,version='fixture',switches={},zip=package,smoke=package),
                production_entry=evidence('production.json',dict(schema='buildbench-public200-production-admission-v1',
                    experiment_id='runner-new',native_preflight_verified=True,three_round_driver_verified=True,
                    runtime_factory_sha256=factory['sha256'],zip_sha256=package['sha256'])),
                website_access=evidence('website.json',dict(schema='buildbench-public200-website-access-v1',
                    experiment_id='runner-new',authenticated_readonly_verified=True,supported_case_ids=['case'],
                    suite='fixture',max_batch_size=1,max_bundle_bytes=100,max_active_tasks=1,
                    case_feedback_channel_verified=True)),
                provider_funding=evidence('funding.json',dict(schema='buildbench-public200-funding-v1',
                    experiment_id='runner-new',model=MODEL,price_window='verified_offpeak',
                    verified_available_cny='64.42',joint_authority=dict(schema=budget.BINDING_SCHEMA,period_id='period-a'))))
            self.config['budget']['period_authorization']=package
            auth={'budget_cny':'120'}
            with patch('tools.evident_eval.platform_rounds.require_smoke') as smoke:
                _public_launch_evidence(self.config,auth)
                smoke.assert_called_once()
                del self.config['budget']['period_id']
                with self.assertRaisesRegex(ValueError,'public200_new_funding'):
                    _public_launch_evidence(self.config,auth)
