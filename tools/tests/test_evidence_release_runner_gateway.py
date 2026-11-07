"""Exercise the successor gateway with a native-authority double and no upstream I/O."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
import hashlib
import importlib
import importlib.util
import json
import os
import sys
import unittest
from unittest.mock import patch

from tools import evidence_release_runner_gateway as gateway


class Budget:
    def __init__(self, root):
        self.root = root
        self.rows = {}
        self.held = False
        self.observe_only = False
        self.handoff = 'b' * 64

    @contextmanager
    def lease(self, owner, *, successor_authorization_sha256, observe_only=False, reconcile_only=False):
        assert not self.held and owner == 'runner200' and successor_authorization_sha256 == self.handoff
        self.held = True
        self.observe_only = observe_only
        try:
            yield self
        finally:
            self.held = False
            self.observe_only = False

    def snapshot(self):
        assert self.held
        return {'owner': 'runner200', 'halted': any(x['status'] != 'settled' for x in self.rows.values())}

    def runner_records(self):
        assert self.held
        return self.rows.copy()

    def release_records(self):
        assert self.held
        return {'a' * 64: {'status': 'settled', 'reserve_cny': '2.225152', 'actual_cny': '0.12'}}

    def legacy_account_commitments(self):
        return Decimal('38.901192')

    def reserve_runner(self, identity, *, account_balance_cny, max_seconds, unreflected_commitments_cny, intent,
                       stage_request=None):
        assert self.held and identity not in self.rows and max_seconds <= 600
        assert Decimal(str(account_balance_cny)) >= Decimal(str(unreflected_commitments_cny)) + Decimal('2.225152')
        assert stage_request is not None and gateway.digest(stage_request)==intent['stage_sha256']
        self.rows[identity] = {'status': 'reserved', 'reserve_cny': '2.225152', 'intent': dict(intent)}

    def mark_runner_sending(self, identity):
        assert self.held and self.rows[identity]['status'] == 'reserved'
        self.rows[identity].update(status='sending',sent_at='2026-11-06T20:00:00+08:00')

    def mark_runner_unknown(self, identity):
        assert self.held and self.rows[identity]['status'] == 'sending'
        self.rows[identity]['status'] = 'unknown'

    def cancel_runner(self, identity):
        assert self.held and self.rows[identity]['status'] == 'reserved'
        self.rows[identity]['status'] = 'canceled'

    def settle_runner(self, identity, *, usage, response_sha256):
        assert self.held and self.rows[identity]['status'] == 'sending'
        self.rows[identity].update(status='settled', actual_cny='0.000024', usage=usage, response_sha256=response_sha256)

    def recover_runner(self, identity, *, response_receipt, expected_sha256):
        assert self.held and self.rows[identity]['status'] == 'unknown'
        raw = response_receipt.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected_sha256:
            raise ValueError('recovery digest changed')
        proof = json.loads(raw)
        assert proof['sent_at'] == self.rows[identity]['sent_at']
        self.rows[identity].update(status='settled', actual_cny='0.000024', usage=proof['usage'],
                                   response_sha256=proof['response_sha256'])


class Gate:
    def __init__(self, root):
        self.period = dict(authority_id='evidence-release061-runner200-20261106', period_id='period',
                           authority_lock=str(root/'authority.lock'), successor_grant_sha256='b'*64,
                           account_identity_sha256=gateway.account_identity('fixture-key'))
        self.legacy_holds = {'old': Decimal('38.901192')}

    def _clock_gate(self):
        return datetime(2026, 11, 6, 20, tzinfo=timezone(timedelta(hours=8)))

    def totals(self, snapshot):
        assert snapshot['schema'] == 'buildbench-joint-incremental-budget-snapshot-v1'
        rows = {x['id']: x for x in snapshot['requests']}
        return {'requests': rows, 'legacy_open_holds': Decimal('38.901192'), 'open_holds': Decimal(0),
                'committed': sum(Decimal(x['cost_cny']) for x in rows.values() if x['status'] == 'settled')}

    def dispatch(self, request, key, payload_sha, transaction, send_once, *, input_token_upper_bound, output_token_limit):
        with transaction as tx:
            account = tx.account()
            assert account['source'] == 'authenticated_read_only_provider_api'
            assert Decimal(account['unreflected_commitments_cny']) >= Decimal('39.021192')
            identity = gateway.digest({'period_id': 'period', 'stage_sha256': gateway.digest(request), 'request_key': key})
            intent = dict(id=identity, period_id='period', scope='runner200', status='reserved',
                          stage_sha256=gateway.digest(request), request_key=key, payload_sha256=payload_sha,
                          input_token_upper_bound=input_token_upper_bound, output_token_limit=output_token_limit,
                          reservation_cny='2.225152', cost_cny=None)
            tx.reserve(intent)
            assert self.totals(tx.snapshot())['requests'][identity] == intent
            tx.mark_sending(identity)
            assert self.totals(tx.snapshot())['requests'][identity]['status'] == 'sending'
            return send_once()


class GatewayTests(unittest.TestCase):
    def setUp(self):
        # The Windows-mounted checkout cannot provide the native 0700 evidence modes.
        tmp = TemporaryDirectory(dir='/tmp' if os.name == 'posix' else None)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.budget = Budget(self.root)
        self.gate = Gate(self.root)
        self.clock = self.gate._clock_gate
        self.sends = 0
        self.credential_reads = 0
        self.balance = '64'
        self.error = None
        self.config = {'experiment_id': 'runner', 'cases': [{'case_id': 'c', 'original_sha256': '1'*64}],
                       'model': {'model': 'deepseek-flash'}, 'hosted_rounds': {'agent_env': {}},
                       'model_time_gate': {'case_margin_seconds': 120}}
        self.request = {'experiment_id':'runner','case_id':'c','round':1,'original_sha256':'1'*64,
                        'agent_total_seconds':1200, 'freeze_sha256':'2'*64}
        self.request['task_id'] = gateway.digest(self.request)[:32]
        self.payload = {'model':'deepseek-flash','messages':[{'role':'user','content':'fixture'}],'max_tokens':16}
        self.bridge = SimpleNamespace(
            _json_bytes=lambda value:json.dumps(value,sort_keys=True,separators=(',',':')).encode(),
            _parse_json=json.loads,
            ChatProxy=SimpleNamespace(_map_request=lambda owner,payload:payload.copy(),
                                       _official_get_balance=lambda owner,key:self.balance,
                                       _real_send=lambda owner,payload,key,timeout:self.send(payload,timeout),
                                       _normalize_response=lambda response:response),
        )

    def credentials(self):
        self.credential_reads += 1
        return 'fixture-key'

    def send(self, payload, timeout):
        self.sends += 1
        assert self.budget.held and timeout <= 600
        assert list(self.budget.rows.values())[-1]['status'] == 'sending'
        if self.error: raise self.error
        usage = {'prompt_tokens':20,'completion_tokens':1,'total_tokens':21,
                 'prompt_cache_hit_tokens':0,'prompt_cache_miss_tokens':20}
        body = json.dumps({'id':'fixture-id','model':'deepseek-flash','usage':usage}).encode()
        return SimpleNamespace(status=200, body=body, headers={})

    def make(self):
        return gateway.RunnerGateway(self.config, self.gate, {}, self.budget, self.bridge,
                                    self.credentials, lambda: self.clock()+timedelta(hours=1),
                                    freeze_sha256='2'*64, clock=self.clock)

    def test_renewal_requires_proof_for_the_entire_stage_before_admission(self):
        proof = {'path': '/fixture/price.json', 'bytes': 400, 'sha256': 'c' * 64}
        expiry = self.clock() + timedelta(seconds=1319)
        obj = gateway.RunnerGateway(self.config, self.gate, {}, self.budget, self.bridge,
                                    self.credentials, lambda: expiry, freeze_sha256='2'*64,
                                    clock=self.clock, renewal_pricing_reference=proof)
        self.assertEqual(obj.admit('c'), {'allowed': False, 'reason': 'runner_renewed_tariff_window_too_short'})
        with self.assertRaisesRegex(ValueError, 'runner_renewed_tariff_window_too_short'), obj.session(self.request):
            self.fail('the renewed proof expires before the full stage horizon')
        self.assertEqual(self.credential_reads, 0)
        self.assertFalse((self.root/'runner-stages').exists())

    def test_renewal_audits_stage_and_post_without_changing_their_identity(self):
        proof = {'path': '/fixture/price.json', 'bytes': 400, 'sha256': 'c' * 64}
        expiry = self.clock() + timedelta(seconds=1320)
        checks = []

        def verify_pricing():
            checks.append(expiry)
            return expiry

        obj = gateway.RunnerGateway(self.config, self.gate, {}, self.budget, self.bridge,
                                    self.credentials, verify_pricing, freeze_sha256='2'*64,
                                    clock=self.clock, renewal_pricing_reference=proof)
        stage_directory = self.root/'runner-stages'/self.request['task_id']
        with obj.session(self.request):
            stage = json.loads((stage_directory/'stage.json').read_bytes())
            stage_audit = json.loads((stage_directory/'tariff-renewal.json').read_bytes())
            self.assertEqual(stage['request_sha256'], gateway.digest(self.request))
            self.assertNotIn('pricing_receipt', stage)
            self.assertEqual(stage_audit['request_sha256'], stage['request_sha256'])
            self.assertEqual(stage_audit['pricing_receipt'], proof)
            self.assertEqual(obj.handle_request(self.payload).status, 200)
        self.assertEqual(stage, json.loads((stage_directory/'closed.json').read_bytes()))
        [intent_id] = self.budget.rows
        request_audit = json.loads((stage_directory/intent_id/'tariff-renewal.json').read_bytes())
        self.assertEqual(request_audit['pricing_receipt'], proof)
        self.assertEqual(request_audit['intent_id'], intent_id)
        self.assertEqual(request_audit['pricing_valid_until'], expiry.isoformat())
        self.assertEqual(intent_id, gateway.digest({'period_id': 'period',
            'stage_sha256': gateway.digest(self.request), 'request_key': 1}))
        self.assertGreaterEqual(len(checks), 4)
        self.assertTrue(self.make().request_states(self.request)['closed'])

    def test_renewal_rechecks_proof_after_read_only_admission_elapsed(self):
        proof = {'path': '/fixture/price.json', 'bytes': 400, 'sha256': 'c' * 64}
        now = [self.clock()]
        expiry = now[0] + timedelta(seconds=1320)
        self.gate._clock_gate = lambda: now[0]

        def delayed_balance(owner, key):
            now[0] += timedelta(seconds=1)
            return self.balance

        self.bridge.ChatProxy._official_get_balance = delayed_balance
        obj = gateway.RunnerGateway(self.config, self.gate, {}, self.budget, self.bridge,
                                    self.credentials, lambda: expiry, freeze_sha256='2'*64,
                                    clock=self.clock, renewal_pricing_reference=proof)
        self.assertEqual(obj.admit('c'), {'allowed': False, 'reason': 'runner_renewed_tariff_window_too_short'})

    def test_renewal_failure_before_send_cancels_reserved_request_without_post(self):
        proof = {'path': '/fixture/price.json', 'bytes': 400, 'sha256': 'c' * 64}
        expiry = self.clock() + timedelta(hours=1)

        def verify_pricing():
            if self.budget.rows:
                raise ValueError('fixture renewal hash changed')
            return expiry

        obj = gateway.RunnerGateway(self.config, self.gate, {}, self.budget, self.bridge,
                                    self.credentials, verify_pricing, freeze_sha256='2'*64,
                                    clock=self.clock, renewal_pricing_reference=proof)
        with obj.session(self.request):
            with self.assertRaisesRegex(ValueError, 'renewal hash changed'):
                obj.handle_request(self.payload)
        self.assertEqual(self.sends, 0)
        self.assertEqual([row['status'] for row in self.budget.rows.values()], ['canceled'])

    def test_tariff_activation_is_observe_only_and_requires_closed_stages(self):
        def no_clock():
            self.fail('activation unexpectedly called the paid clock gate')

        self.gate._clock_gate = no_clock
        obj = self.make()
        stage_directory = self.root/'runner-stages'/self.request['task_id']
        stage_directory.mkdir(parents=True)
        (stage_directory/'stage.json').write_text('{"fixture": "opened"}')
        (stage_directory/'closed.json').write_text('{"fixture": "mismatched"}')
        with self.assertRaisesRegex(ValueError, 'runner_gateway_previous_stage_not_closed'), obj.tariff_activation_guard():
            self.fail('mismatched gateway stage must block activation')
        (stage_directory/'closed.json').write_text('{"fixture": "opened"}')
        with obj.tariff_activation_guard():
            self.assertTrue(self.budget.held)
            self.assertTrue(self.budget.observe_only)
        self.assertFalse(self.budget.held)
        self.assertEqual(self.credential_reads, 0)
        self.budget.rows['fixture'] = {'status': 'unknown', 'intent': {'id': 'fixture'}}
        with self.assertRaisesRegex(ValueError, 'runner_gateway_unresolved_native_intent'), obj.tariff_activation_guard():
            self.fail('unresolved native intent must block activation')

    def test_factory_rejects_missing_or_unbound_renewal_before_opening_materials(self):
        package = ModuleType('tools.evident_eval')
        package.case_catalog = SimpleNamespace()
        package.hosted_budget_period = SimpleNamespace(IncrementalRequestGate=Gate)
        package.model_time_gate = SimpleNamespace()
        modules = {
            'tools.evident_eval': package,
            'tools.evident_eval.validation_rounds': SimpleNamespace(authorize=lambda *args, **kwargs: None),
            'tools.evident_eval.validation_rounds_vm': SimpleNamespace(validate_agent_request=None),
        }

        class FixtureRenewal:
            authorization_reference = {'path': '/fixture/renewal.json', 'bytes': 900, 'sha256': 'd' * 64}
            reference = authorization_reference

        modules['tools.evident_eval.hosted_tariff_renewal'] = SimpleNamespace(TariffRenewal=FixtureRenewal)
        with patch.dict(sys.modules, modules):
            with self.assertRaisesRegex(ValueError, 'runner_gateway_tariff_policy_not_authorized'):
                gateway.open_for_runner({}, {}, request_gate=self.gate, tariff_policy=FixtureRenewal())
            with self.assertRaisesRegex(ValueError, 'runner_gateway_tariff_policy_required'):
                gateway.open_for_runner({}, {'tariff_renewal': {}}, request_gate=self.gate)
            with self.assertRaisesRegex(ValueError, 'runner_gateway_tariff_authorization_changed'):
                gateway.open_for_runner({}, {'tariff_renewal': {}}, request_gate=self.gate,
                                        tariff_policy=FixtureRenewal())

    def test_session_reserves_under_native_lease_and_recovery_never_posts(self):
        obj = self.make()
        self.assertEqual(self.credential_reads, 0)
        with obj.session(self.request) as stage:
            self.assertEqual(stage['request_sha256'], gateway.digest(self.request))
            self.assertTrue(Path(stage['token_file']).is_file())
            self.assertEqual(obj.handle_request(self.payload).status, 200)
        self.assertFalse(Path(stage['token_file']).exists())
        seen = self.make().request_states(self.request)
        self.assertTrue(seen['closed'])
        self.assertEqual([r['status'] for r in seen['requests']], ['settled'])
        with self.assertRaisesRegex(ValueError, 'already'), obj.session(self.request):
            self.fail('replayed a completed stage')
        self.assertEqual(self.sends, 1)

    def test_unknown_send_keeps_durable_hold_and_blocks_new_stage(self):
        self.error = TimeoutError('fixture ambiguous')
        obj = self.make()
        with obj.session(self.request):
            with self.assertRaisesRegex(RuntimeError, 'unknown'):
                obj.handle_request(self.payload)
        seen = obj.request_states(self.request)
        self.assertEqual([r['status'] for r in seen['requests']], ['unknown'])
        self.assertFalse(obj.admit('c')['allowed'])
        self.assertEqual(self.sends, 1)

    def test_changed_account_rejects_before_reserve(self):
        self.gate.period['account_identity_sha256'] = hashlib.sha256(b'other').hexdigest()
        obj = self.make()
        self.assertFalse(obj.admit('c')['allowed'])
        self.assertFalse(self.budget.rows)
        self.assertEqual(self.sends, 0)

    def test_nominal_cash_without_legacy_hold_headroom_rejects(self):
        self.balance = '40'
        self.assertFalse(self.make().admit('c')['allowed'])
        self.assertEqual(self.sends, 0)

    def test_reviewed_cohort_can_exceed_both_old_resource_caps_without_replaying(self):
        raised = 2**63-1
        self.config['hosted_rounds']['agent_env'] = {
            'BB_AGENT_MAX_ATTEMPTS': str(raised), 'BB_AGENT_TOKEN_LIMIT': str(raised)}
        obj = gateway.RunnerGateway(self.config, self.gate, {}, self.budget, self.bridge,
                                    self.credentials, lambda: self.clock()+timedelta(hours=1),
                                    freeze_sha256='2'*64, clock=self.clock, cohort_request_limits=(raised,raised))
        with obj.session(self.request):
            for i in range(31):
                self.assertEqual(obj.handle_request({**self.payload,'messages':[{'role':'user','content':str(i)}]}).status,200)
                if i==0:
                    next(iter(self.budget.rows.values()))['usage']['total_tokens'] = 480000
        self.assertEqual(self.sends,31)
        self.assertEqual(len(self.budget.rows),31)

    def test_large_env_limits_alone_do_not_change_the_original_gateway(self):
        raised = 2**63-1
        self.config['hosted_rounds']['agent_env'] = {
            'BB_AGENT_MAX_ATTEMPTS': str(raised), 'BB_AGENT_TOKEN_LIMIT': str(raised)}
        obj = self.make()
        with obj.session(self.request):
            self.assertEqual(obj.handle_request(self.payload).status,200)
            next(iter(self.budget.rows.values()))['usage']['total_tokens'] = 480000
            with self.assertRaisesRegex(ValueError,'case_request_or_token_limit'):
                obj.handle_request({**self.payload,'messages':[{'role':'user','content':'second'}]})
        self.assertEqual(self.sends,1)

    def test_isolated_case_is_rejected_before_credentials_or_stage_reentry(self):
        snapshot = self.budget.snapshot
        self.budget.snapshot = lambda: {**snapshot(),'quarantined_case_ids':['c']}
        obj = self.make()
        self.assertEqual(obj.admit('c'),{'allowed':False,'reason':'runner_gateway_isolated_case_cannot_restart'})
        with self.assertRaisesRegex(ValueError,'isolated_case_cannot_restart'), obj.session(self.request):
            self.fail('isolated case reentered gateway stage')
        self.assertEqual(self.credential_reads,0)
        self.assertEqual(self.sends,0)
        self.assertFalse((self.root/'runner-stages').exists())

    def test_exact_saved_response_reconciliation_never_resends(self):
        settle = self.budget.settle_runner

        def interrupted(*args,**kwargs):
            raise OSError('settlement write failed after response capture')

        self.budget.settle_runner = interrupted
        obj = self.make()
        with obj.session(self.request):
            with self.assertRaises(gateway.DispatchUncertain):
                obj.handle_request(self.payload)
        self.budget.settle_runner = settle
        [identity] = self.budget.rows
        folder = self.root/'runner-stages'/self.request['task_id']/identity
        proof = folder/'response-receipt.json'
        old = (folder/'upstream-response.raw').read_bytes()
        (folder/'upstream-response.raw').write_bytes(b'altered')
        expected = hashlib.sha256(proof.read_bytes()).hexdigest()
        with self.assertRaisesRegex(ValueError, 'wire'):
            obj.recover_request(self.request,identity,expected_receipt_sha256=expected)
        (folder/'upstream-response.raw').write_bytes(old)
        obj.recover_request(self.request,identity,expected_receipt_sha256=expected)
        self.assertEqual(obj.request_states(self.request)['requests'],[{'intent_id':identity,'status':'settled'}])
        self.assertEqual(self.sends,1)

    def test_pinned_runner_gate_accepts_native_transaction_contract(self):
        relative_source = Path('tmp/runner200-three-round-20261106/tools/evident_eval/hosted_budget_period.py')
        source = next((parent/relative_source for parent in Path(__file__).resolve().parents
                       if (parent/relative_source).is_file()), None)
        if source is None:
            self.skipTest('Runner200 checkout is not available')
        # Load the external checkout separately from the suite's existing tools package.
        name = '_release_test_runner_evident_eval'
        package = importlib.util.spec_from_file_location(
            name, source.parent / '__init__.py', submodule_search_locations=[str(source.parent)],
        )
        module = importlib.util.module_from_spec(package)
        with patch.dict(sys.modules, {name: module}):
            package.loader.exec_module(module)
            runner = importlib.import_module(name + '.hosted_budget_period')
        self.assertEqual(Path(runner.__file__).resolve(),source)
        self.config.update(model={'name':'DeepSeek','model':'deepseek-flash','version':'DeepSeek-V4.1-Flash-1017',
                                  'protocol':'chat_completions','endpoint':'https://api.deepseek.com/chat/completions'},
                           budget={'period_id':'period','limit_cny':'120'},
                           model_time_gate={'timezone':'Asia/Shanghai','case_margin_seconds':120,
                               'calendar':{'source_url':'synthetic','ordinary_weekday_ranges':[['2026-11-06','2026-11-06']]}})
        period = {**self.gate.period,'schema':runner.PERIOD_SCHEMA,'runner_experiment_id':'runner',
                  'aggregate_limit_cny':'120','release_limit_cny':'5','offpeak_only':True,
                  'legacy_external_committed_cny':'0','authority_lock':'/native/test/authority.lock'}
        legacy = {'schema':'evident.budget.v1','limit_cny':200,
                  'records':[{'id':'old','status':'unsettled','reservation_cny':'38.901192'}]}
        close = {'schema':'buildbench-joint-incremental-release-close-v1','period_id':'period',
                 'authority_id':period['authority_id'],
                 'requests':[{'id':'a'*64,'period_id':'period','scope':'release061','status':'settled',
                              'reservation_cny':'2.225152','cost_cny':'0.12'}]}
        auth = {'issued_at':'2026-11-06T18:00:00+08:00','expires_at':'2026-11-06T22:00:00+08:00'}
        self.gate = runner.IncrementalRequestGate(self.config,auth,period,legacy,close,clock=self.clock)
        obj = self.make()
        with obj.session(self.request):
            self.assertEqual(obj.handle_request(self.payload).status,200)
        self.assertTrue(obj.request_states(self.request)['closed'])
        self.assertEqual(self.sends,1)


if __name__ == '__main__':
    unittest.main()
