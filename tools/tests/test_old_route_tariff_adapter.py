"""Free adapter tests: synthetic files/process facts, never a real provider/Agent."""
import copy
from datetime import datetime, timedelta, timezone
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


class AdapterTests(unittest.TestCase):
    def setUp(self):
        try:
            self.a = importlib.import_module('tools.old_route_tariff_adapter')
        except ModuleNotFoundError:
            self.fail('real tariff adapter has not been implemented')
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.now = datetime(2026, 11, 8, 1, tzinfo=timezone.utc)

    def document(self, name, value):
        return self.a.once(self.root / name, value)

    def idle_fixture(self):
        unknown = dict(status='unknown', reserve_cny='2.225152')
        terminal = self.document('terminal.json', {'claim': 'fixture'})
        group = self.document('group.json', {'fixture': True})
        state = dict(runner_intents={'u': unknown}, legacy_opening={'unknown_reserved_cny': '38.901192'},
            old_route_groups={'g': dict(group_authorization=group, scheduler={'pid': 11},
                claims={'c': dict(status='closed', claim={'worker': {'pid': 12}}, terminal=terminal)})})
        policy = dict(group_id='g', old_unknowns=[dict(intent_id='u', record_sha256=self.a.digest(unknown))],
            legacy_opening_sha256=self.a.digest(state['legacy_opening']), global_lock='global',
            authority_lock='native', old_writer_locks=['old'])
        return state, policy, group

    def test_all_idle_checks_original_unknown_and_no_hardcoded_pid_or_count(self):
        state, policy, group = self.idle_fixture()
        facts = self.a.idle_facts(state, policy, group, finished=lambda p: True,
            locks=lambda p: dict(path=p, records=[]))
        self.assertTrue(facts['ready'])
        self.assertEqual(facts['original_unknown_ids'], ['u'])
        state['runner_intents']['u']['reserve_cny'] = '0'
        with self.assertRaises(self.a.AdapterWait):
            self.a.idle_facts(state, policy, group, finished=lambda p: True,
                locks=lambda p: dict(path=p, records=[]))

    def test_live_worker_lock_or_unfunded_open_never_idle(self):
        state, policy, group = self.idle_fixture()
        for altered, finished, lock in [
            (state, lambda p: p['pid'] != 12, lambda p: dict(records=[])),
            (state, lambda p: True, lambda p: dict(records=[{'pid': 77}])),
            (dict(state, runner_intents=dict(state['runner_intents'], s={'status': 'sending'})),
             lambda p: True, lambda p: dict(records=[]))]:
            facts = self.a.idle_facts(altered, policy, group, finished=finished, locks=lock)
            self.assertFalse(facts['ready'])

    def test_alive_adoption_does_not_load_context_or_query_account(self):
        child = {'launch': {'path': 'unused'}, 'scheduler': {'pid': 123}}
        hooks = self.a.RealHooks(self.root, {'path': 'unused'}, process_dead=lambda p: False)
        with patch.object(hooks, '_operation', side_effect=AssertionError('no context child')):
            facts = hooks.observe(self.now.isoformat(), child)
        self.assertEqual(facts['child_status'], 'alive')
        self.assertFalse(facts['admission_ready'])

    def test_immutable_same_bytes_and_tampering(self):
        r = self.document('immutable.json', {'a': 1})
        self.assertEqual(r, self.document('immutable.json', {'a': 1}))
        with self.assertRaises(self.a.AdapterWait): self.document('immutable.json', {'a': 2})
        Path(r['path']).write_text('{"a":2}\n')
        with self.assertRaises(self.a.AdapterWait): self.a.checked(r)

    def test_unsupported_rate_wait_does_not_publish_allowed_proof(self):
        collector = self.document('collector.json', {})
        hooks = self.a.RealHooks(self.root, collector)
        fake = SimpleNamespace(MODEL={'model': 'deepseek-flash'}, MAX_AGE=timedelta(hours=4),
            PRICING_URL=self.a.PRICING_URL, OFFPEAK=self.a.RATES,
            fetch_public=Mock(return_value=b'changed'),
            extract_tariff=Mock(side_effect=ValueError('provider_tariff_changed')))
        with patch.object(self.a, 'load_module', return_value=fake):
            with self.assertRaises(self.a.AdapterWait) as raised:
                hooks.refresh(self.now.isoformat(), 'r1')
        self.assertEqual(raised.exception.code, 'unsupported_rate_wait')
        self.assertFalse(list(self.root.rglob('public-price-proof.json')))

    def test_spawn_existing_ticket_never_calls_popen(self):
        hooks = self.a.RealHooks(self.root, {'path': 'unused'})
        prepared = {'epoch_directory': str(self.root / 'epoch-1'), 'launch': {'path': 'unused'}}
        intent = dict(intent_id='a'*64, prepared_child=prepared)
        (self.root / 'epoch-1').mkdir()
        self.a.once(self.root / 'epoch-1/spawn-ticket.json', {'intent_id': intent['intent_id']})
        with patch.object(self.a.subprocess, 'Popen', side_effect=AssertionError('duplicate Popen')):
            self.assertEqual(hooks.reconcile_intent(self.now.isoformat(), intent)['status'], 'unknown')
            with self.assertRaises(self.a.AdapterWait): hooks.spawn(self.now.isoformat(), intent)

    def seal_fixture(self):
        source = self.document('source.json', {'fixture_source': True})
        cfg = self.document('config.json', {'cases': [{'case_id': f'case-{i}'} for i in range(200)]})
        freeze = self.document('freeze.json', {'config': self.a.checked(cfg)})
        state, policy, _ = self.idle_fixture()
        g = dict(policy, experiment_id='same200', config=cfg, freeze=freeze, authority_id='a', period_id='p',
            authority_lock=str(self.root / 'authority.lock'), native_authorization_sha256='n',
            successor_grant_sha256='s', account_identity_sha256='account', model={'model': 'deepseek-flash'},
            native_writer=source, authority_module=source, authorization_evidence=source,
            effective_combined_cap_cny='200', max_workers=4, agent_total_seconds=1200,
            fixed_denominator=200, code_commit='original-commit', explicit_human_authorization=True,
            agent_zip=source, code_review=source, additional_zero_dispatch_recoveries=source,
            preparation_overlay=source, prepared_input_recoveries=source, budget_amendment=source)
        group = self.document('prior-policy.json', g)
        launch_body = dict(group_authorization=group, code_commit='original-commit', operator=source,
            account_module=source, dependency_review=source, fixed_inputs_preflight=source,
            source_modules={k:source for k in ('authority','gateway','queue','worker','execute_worker')})
        launch = self.document('prior-launch.json', launch_body)
        state['old_route_groups']['g']['group_authorization'] = group
        raw = self.a.encoded(state)+b'\n'
        (self.root/'authority.json').write_bytes(raw)
        native = self.a.once(self.root/'snapshot.json', raw=raw)
        account = self.document('account.json', dict(source='authenticated_read_only_provider_api', currency='CNY',
            account_identity_sha256='account', model=g['model'], observed_at=self.now.isoformat(), cash_cny='60'))
        query = self.document('query.json', dict(started_at=self.now.isoformat(), POST=0, models=0, leases=0))
        idle = self.document('idle.json', {'ready': True})
        release = self.document('release.json', {'intents': {}})
        materials = self.document('materials.json', dict(frozen_launch=launch, group_authorization=group,
            native_bytes_unchanged=True, native_before=native, native_after=native, idle_before=idle, idle_after=idle,
            net_cash_less_preserved_holds_cny='18.873656', remaining_cap_after_spent_and_holds_cny='197.774848',
            runner_spent_cny='0', release_spent_cny='0', release_ledger_original=release, account=account,
            net_cash_cny='60', query=query, preserved_unknowns=source))
        raw_price = self.document('raw-price.json', {})
        price = self.document('price.json', dict(source_url=self.a.PRICING_URL, offpeak_policy_verified=True,
            http_status=200, model=g['model'], rates_cny_per_m=self.a.RATES,
            observed_at=self.now.isoformat(), valid_until=(self.now+timedelta(hours=4)).isoformat(), raw_ref=raw_price))
        auth = {k:g[k] for k in ('experiment_id','config','freeze','period_id','authority_id','effective_combined_cap_cny',
            'max_workers','agent_total_seconds','fixed_denominator','agent_zip','model')}
        auth.update(schema='buildbench-old-route-automatic-tariff-authorization-v1', explicit_human_authorization=True,
            automatic_tariff_maintenance_authorized=True, only_offpeak=True,
            all_spent_and_unknown_holds_preserved=True, paid_stage_replay_authorized=False,
            topup_or_cap_increase_authorized=False, Agent_model_ZIP_strategy_change_authorized=False, initial_launch_ref=launch)
        authorization = self.document('maintenance-auth.json', auth)
        return dict(launch=launch, scheduler={'pid': 1}), self.a.tariff_view(price), materials, authorization, g

    def test_sealed_successor_preserves_original_finance_inputs_and_rebinds_opening(self):
        child, tariff, materials, auth, prior = self.seal_fixture()
        before = (self.root/'authority.json').read_bytes()
        with patch.object(self.a, 'idle_facts', return_value={'ready': True}):
            result = self.a.seal_successor(child, tariff, materials, self.root/'sealed', now=self.now, authorization_ref=auth)
        g = self.a.checked(result['group_authorization']); opening = self.a.checked(g['cash_opening'])
        self.assertEqual(g['group_id'], 'g-maintenance')
        self.assertEqual(g['continuation_of'], self.a.checked(child['launch'])['group_authorization'])
        for field in ('config','freeze','agent_zip','model','native_writer','effective_combined_cap_cny',
            'max_workers','agent_total_seconds','preparation_overlay','prepared_input_recoveries'):
            self.assertEqual(g[field], prior[field], field)
        self.assertNotIn('additional_zero_dispatch_recoveries', g)
        self.assertEqual(opening['group_id'], g['group_id'])
        self.assertEqual(opening['authorization_evidence'], g['authorization_evidence'])
        self.assertEqual(g['authorization_evidence'], auth)
        review=self.a.checked(g['code_review'])
        self.assertEqual(self.a.checked(review['scope_evidence'])['automatic_maintenance_authorization'], auth)
        self.assertEqual(self.a.checked(result['launch'])['code_commit'], 'original-commit')
        self.assertEqual((self.root/'authority.json').read_bytes(), before)

    def test_authorization_wrong_model_or_launch_rejected_before_seal(self):
        child, tariff, materials, auth, _ = self.seal_fixture()
        for key, value in [('model', {'model':'wrong'}), ('effective_combined_cap_cny','201'),
                ('initial_launch_ref',self.document('foreign-launch.json', dict(self.a.checked(child['launch']),
                    operator=self.document('foreign-source.json', {}))))]:
            altered = self.a.checked(auth); altered[key] = value
            bad = self.document('bad-'+key+'.json', altered)
            with self.assertRaises(self.a.AdapterWait):
                self.a.seal_successor(child, tariff, materials, self.root/('reject-'+key), now=self.now, authorization_ref=bad)
            self.assertFalse((self.root/('reject-'+key)/'launch.json').exists())

    def test_no_account_get_until_all_old_claims_and_workers_closed(self):
        state, policy, group = self.idle_fixture()
        context = SimpleNamespace(policy=policy, group_ref=group,
            credential_provider=Mock(side_effect=AssertionError('no credential load')),
            account_getter=Mock(side_effect=AssertionError('no account GET')))
        with patch.object(self.a, 'idle_facts', return_value={'ready':False}):
            # State path must be valid but no runtime module/model is loaded.
            context.policy = dict(policy, authority_lock=str(self.root/'authority.lock'))
            (self.root/'authority.json').write_bytes(self.a.encoded(state))
            with self.assertRaises(self.a.AdapterWait):
                self.a.collect_materials(context, {}, self.root/'capture', install_guard=False)
        context.credential_provider.assert_not_called(); context.account_getter.assert_not_called()

    def test_prepare_reuses_ready_child_without_get_or_new_archive(self):
        child,tariff,materials,auth,_=self.seal_fixture()
        hooks = self.a.RealHooks(self.root, {'path':'unused'},authorization_ref=auth)
        with patch.object(self.a,'idle_facts',return_value={'ready':True}):
            saved=self.a.seal_successor(child,tariff,materials,self.root/'epochs/000001/attempt/sealed',now=self.now,authorization_ref=auth)
        self.a.once(self.root/'epochs/000001/prepared-child.json', saved)
        with patch.object(hooks, '_operation', side_effect=AssertionError('no GET/load')):
            self.assertEqual(hooks.prepare(self.now.isoformat(), 1, tariff, child), saved)
            with self.assertRaises(self.a.AdapterWait):hooks.prepare(self.now.isoformat(),1,{'reference':{}},child)
            other=dict(child,launch=self.document('other-launch.json',dict(self.a.checked(child['launch']),group_authorization={})))
            with self.assertRaises(self.a.AdapterWait):hooks.prepare(self.now.isoformat(),1,tariff,other)

    def test_changed_native_after_get_blocks_sealing_and_no_new_epoch(self):
        child, tariff, materials, auth, _ = self.seal_fixture()
        (self.root/'authority.json').write_bytes(b'{"changed":true}')
        with self.assertRaises(self.a.AdapterWait) as caught:
            self.a.seal_successor(child, tariff, materials, self.root/'sealed', now=self.now, authorization_ref=auth)
        self.assertEqual(caught.exception.code, 'native_changed_before_seal_wait')
        self.assertFalse((self.root/'sealed/launch.json').exists())

    def test_successor_plan_changes_only_explicit_runtime_and_proof(self):
        child, tariff, materials, auth, old = self.seal_fixture()
        new_source = self.document('new-source.json', {'approved':True})
        runtime = {k:self.a.checked(child['launch'])[k] for k in self.a.RUNTIME_FIELDS}
        runtime['code_commit'] = 'reviewed-runner-only'
        runtime['operator'] = new_source
        runtime['source_modules'] = dict(runtime['source_modules'], worker=new_source)
        overlay = self.document('approved-overlay.json', {'bound':True})
        body = dict(schema='buildbench-old-route-maintenance-successor-plan-v1',
            explicit_human_authorization=True, authorization_evidence=auth, initial_launch_ref=child['launch'],
            fixed_identity={k:old[k] for k in self.a.FIXED_PLAN_FIELDS}, runtime=runtime,
            code_review=new_source, preparation_overlay=overlay)
        # The fixture adds exact financial bindings required by the optional descriptor.
        plan = self.document('successor-plan.json', body)
        with patch.object(self.a,'idle_facts',return_value={'ready':True}):
            result = self.a.seal_successor(child,tariff,materials,self.root/'new',now=self.now,
                authorization_ref=auth,successor_plan_ref=plan)
        new = self.a.checked(result['group_authorization'])
        self.assertEqual(self.a.checked(result['launch'])['operator'],new_source)
        self.assertEqual(new['worker_module'],new_source)
        self.assertEqual(new['native_writer'],old['native_writer'])
        self.assertEqual(new['preparation_overlay'],overlay)
        altered = copy.deepcopy(body); altered['fixed_identity']['effective_combined_cap_cny']='201'
        bad=self.document('bad-plan.json',altered)
        with self.assertRaises(self.a.AdapterWait): self.a.successor_plan(bad,auth,child['launch'],old)

    def test_old_queue_empty_but_approved_input_recovery_is_executable(self):
        child,tariff,materials,auth,old=self.seal_fixture()
        folder=self.root/'cases/case-0';folder.mkdir(parents=True)
        for name in ('worker-process-intent.json','worker-exit.json'):(folder/name).write_text('{}')
        (folder/'old-route-execution.json').write_text('{"status":"inputblocked"}')
        manifest=self.document('approved-input-recoveries.json',{'fixture_bound_proof':True})
        runtime={k:self.a.checked(child['launch'])[k] for k in self.a.RUNTIME_FIELDS}
        plan=self.document('preview-plan.json',dict(schema='buildbench-old-route-maintenance-successor-plan-v1',
            explicit_human_authorization=True,authorization_evidence=auth,initial_launch_ref=child['launch'],
            fixed_identity={k:old[k] for k in self.a.FIXED_PLAN_FIELDS},runtime=runtime,
            code_review=old['code_review'],preparation_overlay=old['preparation_overlay'],
            prepared_input_recoveries=manifest,input_recovery_module=old['code_review']))
        context=SimpleNamespace(policy=old,group_ref=self.a.checked(child['launch'])['group_authorization'],
            config={'cases':[{'case_id':'case-0'}]},recovery_directories={},prior_executed_cases=set(),
            group_root=self.root,native=SimpleNamespace(offpeak_interval=lambda *args:True))
        self.assertFalse(self.a.queue_facts(context)['executable_cases'])
        target=folder/'zero-dispatch-recovery/approved'
        helper=SimpleNamespace(validate=Mock(return_value=({'case-0':target},{'case-0':1200},{})))
        idle=dict(ready=True,workers_dead=True,claims_closed=True,schedulers_dead=True,
            original_lock_available=True,reserved_sending_ids=[])
        with patch.object(self.a,'load_module',return_value=helper),patch.object(self.a,'idle_facts',return_value=idle):
            result=self.a.observe_context(context,child['launch'],successor_plan_ref=plan,authorization_ref=auth)
        self.assertTrue(result['remaining_work']);self.assertTrue(result['admission_ready'])
        self.assertEqual(result['evidence']['queue']['executable_cases'],['case-0'])
        helper.validate.assert_called_once()
        self.assertEqual(helper.validate.call_args.args[0]['continuation_of'],context.group_ref)

    def test_adopt_wrong_scheduler_fingerprint_rejected(self):
        state,policy,group=self.idle_fixture();policy=dict(policy,authority_lock=str(self.root/'authority.lock'))
        (self.root/'authority.json').write_bytes(self.a.encoded(state))
        self.assertEqual(self.a.validate_adoption(policy,group,{'pid':11}),{'pid':11})
        with self.assertRaises(self.a.AdapterWait):self.a.validate_adoption(policy,group,{'pid':11,'proc_start_ticks':999})

    def test_child_exit_before_registration_is_pending_not_case_failure(self):
        state,policy,group=self.idle_fixture();state['old_route_groups']={}
        policy=dict(policy,authority_lock=str(self.root/'authority.lock'))
        (self.root/'authority.json').write_bytes(self.a.encoded(state))
        value=self.a.observe_context(SimpleNamespace(policy=policy),{})
        self.assertTrue(value['remaining_work']);self.assertFalse(value['admission_ready'])
        self.assertEqual(value['evidence']['reason'],'child_exited_before_native_registration_pending_no_replay')

    def test_error_receipt_omits_key_and_keeps_long_provider_retry_after(self):
        error=RuntimeError('Authorization Bearer synthetic-provider-secret-key')
        error.retry_after_seconds=3600
        safe=self.a.safe_failure(error)
        self.assertNotIn('secret',json.dumps(safe))
        self.assertEqual(safe['retry_after_seconds'],3600)
        self.assertEqual(safe['code'],'isolated_operation_wait')

    def test_claimed_worker_without_execution_is_pending_not_full200(self):
        folder=self.root/'cases/case-a';folder.mkdir(parents=True)
        for name in ('worker-process-intent.json','worker-exit.json'):(folder/name).write_text('{}')
        context=SimpleNamespace(config={'cases':[{'case_id':'case-a'}]},group_root=self.root,
            prior_executed_cases=set(),recovery_directories={})
        facts=self.a.queue_facts(context)
        self.assertTrue(facts['remaining_work']);self.assertFalse(facts['full200_complete'])
        self.assertEqual(facts['unresolved_execution_cases'],['case-a'])

    def test_prepare_retirement_contract_is_hash_bound_and_has_zero_execution(self):
        hooks=self.a.RealHooks(self.root,{'unused':True})
        contract=hooks.preparation_contract()
        self.assertEqual(contract['schema'],'buildbench-old-route-metadata-preparation-contract-v1')
        self.assertTrue(contract['metadata_and_readonly_GET_only'])
        self.assertEqual(contract['adapter_module'],self.a.ref(Path(self.a.__file__).resolve()))
        for key in ('claims','funding','model_POST','controller_spawn'):self.assertIs(contract[key],False)
        self.assertTrue(contract['retire_before_spawn_only'])
        altered=self.document('changed-source.json',{})
        hooks.module_reference=altered
        Path(altered['path']).write_text('{"changed":true}')
        with self.assertRaises(self.a.AdapterWait):hooks.preparation_contract()

    @unittest.skipUnless(os.name=='posix','real inert exec handshake requires Linux /proc')
    def test_real_inert_child_receipt_same_pid_and_duplicate_intent_no_second_exec(self):
        marker=self.root/'inert-exec-marker'
        script=self.root/'inert_runner.py'
        script.write_text('from pathlib import Path\nPath('+repr(str(marker))+').write_text("inert-only")\n')
        config=self.document('inert-config.json',{'hosted_rounds':{'python':self.a.ref(Path(sys.executable).resolve())}})
        group=self.document('inert-group.json',{'config':config})
        launch=self.document('inert-launch.json',{'group_authorization':group,'operator':self.a.ref(script)})
        output=self.root/'inert-epoch';output.mkdir()
        intent=dict(intent_id='b'*64,prepared_child=dict(launch=launch,epoch_directory=str(output)))
        hooks=self.a.RealHooks(self.root,{'unused':True})
        result=hooks.spawn(self.a.utc(),intent)
        self.assertEqual(result['status'],'started')
        receipt=self.a.checked(self.a.ref(output/'child-process.json'))
        self.assertEqual(result['child']['scheduler'],receipt['scheduler'])
        import time
        for _ in range(100):
            if marker.exists():break
            time.sleep(.01)
        self.assertEqual(marker.read_text(),'inert-only')
        for process in hooks.children.values():process.wait(timeout=5)
        with patch.object(self.a.subprocess,'Popen',side_effect=AssertionError('no second child')):
            self.assertEqual(hooks.reconcile_intent(self.a.utc(),intent)['status'],'started')
            with self.assertRaises(self.a.AdapterWait):hooks.spawn(self.a.utc(),intent)


if __name__ == '__main__': unittest.main()
