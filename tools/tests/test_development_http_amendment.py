"""HTTP policy changes preserve real prior accounting and every other cap."""
from copy import deepcopy
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import unittest

from tools.tests import test_development_loop_budget as budget_fixture
from tools import development_round_contract as contracts
from src.budget import Ledger
from src.common import BudgetError, write_json


def write_http_amendment(shared, authority_path):
    summary=shared.summary()
    path=shared.loop_root/'http-unlimited-amendment.json'
    data={'schema_version':'agent-development-http-amendment.1',
        'authorization_quote':contracts.HTTP_AUTHORIZATION_QUOTE,'loop_id':shared.authority['loop_id'],
        'loop_authority_path':str(authority_path),'loop_authority_sha256':contracts.sha(authority_path),
        'total_budget_path':str(shared.store.path),'total_budget_nonce':summary['identity']['nonce'],
        'preactivation_total_sha256':contracts.sha(shared.store.path),
        'preactivation_records_count':len(summary['records']),
        'preactivation_records_sha256':hashlib.sha256(json.dumps(summary['records'],sort_keys=True,
            separators=(',',':')).encode()).hexdigest(),
        'preactivation_totals':dict(actual_http=summary['actual_http'],known_actual_tokens=summary['known_actual_tokens'],
            cost_cny=str(sum((Decimal(r['charged_cny']) for r in summary['records']),Decimal(0))),
            build_calls=summary['build_calls']),
        'limits':deepcopy(contracts.UNLIMITED_LIMITS),'round_limits':deepcopy(contracts.UNLIMITED_ROUND_LIMITS)}
    write_json(path,data)
    return path,data


class DevelopmentHttpAmendmentTests(unittest.TestCase):
    def setUp(self):
        self.fixture = budget_fixture.DevelopmentLoopBudgetTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.shared = self.fixture.shared
        self.root = self.fixture.root

    def amendment(self):
        return write_http_amendment(self.shared,self.fixture.authority)

    def new_round(self, index, amendment):
        # Reuse the exact finite fixture contract shape; the registration itself
        # remains the real strict loader and persistent shared implementation.
        original = self.shared.register_round
        def register(ident, path):
            data = json.loads(Path(path).read_text())
            data['http_amendment'] = {'path': str(amendment), 'sha256': contracts.sha(amendment)}
            data['round_limits'].update(smoke_http=None, case_http=None, per_case_http=None)
            for entry in data['partitions'].values():
                entry['max_http'] = None
                local = Path(entry['local_path'])
                self.assertEqual(json.loads(local.read_text())['records'], [])
                local.unlink()  # Only a newly-created empty temporary fixture.
                Ledger(local, entry['max_cny'], None, None, stage_limits=None)
            write_json(path, data)
            return original(ident, path)
        from unittest.mock import patch
        with patch.object(self.shared, 'register_round', side_effect=register):
            return self.fixture.round(index)

    def test_activation_preserves_twenty_one_requests_and_all_closed_identities(self):
        ident, _, _ = self.fixture.round()
        for suffix, calls in (('case1', 12), ('case2', 9)):
            for _ in range(calls): self.fixture.send(self.fixture.adapter(ident, suffix))
        self.fixture.close(ident)
        before = json.loads(self.fixture.path.read_text())
        old_bytes = {Path(e['local_path']): Path(e['local_path']).read_bytes()
                     for e in before['generations'].values()}
        authority_bytes = self.fixture.authority.read_bytes()
        path, _ = self.amendment()
        self.shared.activate_http_amendment(path)
        after = json.loads(self.fixture.path.read_text())
        for key in ('identity', 'records', 'generations', 'rounds', 'builds'):
            self.assertEqual(after[key], before[key])
        for local, raw in old_bytes.items(): self.assertEqual(local.read_bytes(), raw)
        self.assertEqual(self.fixture.authority.read_bytes(), authority_bytes)
        reopened = self.fixture.m.DevelopmentLoopBudget(self.fixture.path, authority_path=self.fixture.authority)
        self.assertEqual(reopened.summary()['actual_http'], 21)
        self.assertEqual(reopened.summary()['limits']['max_attempts'], None)
        second, _, _ = self.new_round(2, path)
        for suffix, calls in (('smoke', 7), ('case1', 13), ('case2', 13), ('case3', 13)):
            entry = self.shared.get_partition(second + ':' + suffix)
            local = object.__new__(Ledger)
            from src.budget import _Store
            local.store = _Store(entry['local_path'])
            adapter = self.fixture.m.DevelopmentLedgerAdapter(self.shared, local, second + ':' + suffix)
            for _ in range(calls): self.fixture.send(adapter)
            summary = adapter.summary()
            self.assertIsNone(summary['limits']['max_attempts'])
            self.assertIsNone(summary['limits']['provider_limits'])
            self.assertIsNone(summary['limits']['stage_limits'])
            self.assertIsNone(summary['remaining_calls'])
        self.assertEqual(self.shared.summary()['actual_http'], 67)
        self.assertEqual(self.shared.summary()['history_plus_loop']['http'], 185)
        self.assertFalse(self.fixture.adapter(ident).preview('deepseek', 'smoke', 100, 20, 2, 8,
                         'frozen conservative ceiling')['fits'])

    def test_activation_is_idempotent_but_hash_nonce_and_reference_changes_fail_closed(self):
        path, _ = self.amendment()
        self.shared.activate_http_amendment(path)
        first = self.fixture.path.read_bytes()
        self.shared.activate_http_amendment(path)
        self.assertEqual(self.fixture.path.read_bytes(), first)
        value = json.loads(path.read_text(encoding='utf-8')); value['loop_id'] = 'other-loop'
        write_json(path, value)
        with self.assertRaises(BudgetError): self.shared.summary()
        with self.assertRaises(BudgetError):
            self.fixture.m.DevelopmentLoopBudget(self.fixture.path, authority_path=self.fixture.authority)

    def test_nonempty_amendment_list_always_requires_a_valid_reference(self):
        before = json.loads(self.fixture.path.read_text())
        for malformed in (None, {}, False, ''):
            with self.subTest(reference=malformed):
                write_json(self.fixture.path, {**before, 'http_amendments': [malformed]})
                with self.assertRaises(BudgetError):
                    self.fixture.m.DevelopmentLoopBudget(self.fixture.path, authority_path=self.fixture.authority)
        write_json(self.fixture.path, before)

    def test_open_round_and_wrong_snapshot_block_activation(self):
        ident, _, _ = self.fixture.round()
        path, data = self.amendment()
        with self.assertRaises(BudgetError): self.shared.activate_http_amendment(path)
        self.fixture.close(ident)
        with self.assertRaises(BudgetError): self.shared.activate_http_amendment(path)
        path, data = self.amendment()
        data['preactivation_total_sha256'] = 'e' * 64
        write_json(path, data)
        with self.assertRaises(BudgetError): self.shared.activate_http_amendment(path)

    def test_unsettled_request_and_uncertain_build_are_preserved_on_activation_refusal(self):
        ident,_,_=self.fixture.round()
        adapter=self.fixture.adapter(ident)
        pending=adapter.reserve('deepseek','smoke',100,20,2,8,'frozen conservative ceiling')
        path,_=self.amendment();before=self.fixture.path.read_bytes()
        with self.assertRaises(BudgetError):self.shared.activate_http_amendment(path)
        self.assertEqual(self.fixture.path.read_bytes(),before)
        self.assertEqual(self.shared.summary()['unsettled_attempts'],1)
        adapter.cancel_unsent(pending)
        meter=self.fixture.m.DevelopmentBuildMeter(self.shared,ident,self.fixture.data['case_ids'][0])
        build=meter.reserve('candidate',json.dumps(dict(case_id=self.fixture.data['case_ids'][0],
            candidate_sha256='a'*64,environment_sha256='b'*64)))
        meter.start(build);meter.finish(build,'timeout',release=False)
        path,_=self.amendment();before=self.fixture.path.read_bytes()
        with self.assertRaises(BudgetError):self.shared.activate_http_amendment(path)
        self.assertEqual(self.fixture.path.read_bytes(),before)
        self.assertTrue(self.shared.summary()['active_or_uncertain'])

    def test_sealed_prefix_cannot_be_deleted_or_refunded_with_matching_local_records(self):
        ident,_,_=self.fixture.round()
        self.fixture.send(self.fixture.adapter(ident,'case1'))
        self.fixture.close(ident)
        path,_=self.amendment();self.shared.activate_http_amendment(path)
        initial=json.loads(self.fixture.path.read_text(encoding='utf-8'))
        local=Path(initial['generations'][ident+':case1']['local_path'])
        local_initial=json.loads(local.read_text(encoding='utf-8'))
        for change in ('delete','refund'):
            with self.subTest(change=change):
                state=deepcopy(initial);seed=deepcopy(local_initial)
                if change=='delete':state['records'].clear();seed['records'].clear()
                else:
                    for record in (state['records'][0],seed['records'][0]):
                        record['usage']={'prompt_tokens':0,'completion_tokens':0};record['charged_cny']='0'
                write_json(self.fixture.path,state);write_json(local,seed)
                with self.assertRaises(BudgetError):self.shared.summary()
                with self.assertRaises(BudgetError):
                    self.fixture.m.DevelopmentLoopBudget(self.fixture.path,authority_path=self.fixture.authority)
                write_json(self.fixture.path,initial);write_json(local,local_initial)
        next_id,_,_=self.new_round(2,path)
        entry=self.shared.get_partition(next_id+':case1')
        from src.budget import _Store
        ledger=object.__new__(Ledger);ledger.store=_Store(entry['local_path'])
        adapter=self.fixture.m.DevelopmentLedgerAdapter(self.shared,ledger,next_id+':case1')
        self.fixture.send(adapter)
        reopened=self.fixture.m.DevelopmentLoopBudget(self.fixture.path,authority_path=self.fixture.authority)
        self.assertEqual(reopened.summary()['actual_http'],2)

    def test_no_fee_time_token_output_build_or_giant_number_relaxation_is_authorized(self):
        path, data = self.amendment()
        for section, key, changed in (('limits', 'max_cny', None), ('limits', 'max_candidate_builds', 7),
             ('limits', 'max_http', 10**9), ('round_limits', 'case_cny', '4'),
             ('round_limits', 'seconds', None), ('round_limits', 'token_limit', None),
             ('round_limits', 'max_output', 4097)):
            with self.subTest(key=key):
                bad = deepcopy(data); bad[section][key] = changed; write_json(path, bad)
                with self.assertRaises((BudgetError, ValueError)): self.shared.activate_http_amendment(path)
        self.assertNotIn('http_amendments', json.loads(self.fixture.path.read_text()))

    def test_null_http_without_exact_active_amendment_is_refused(self):
        path, _ = self.amendment()
        with self.assertRaises(BudgetError): self.new_round(1, path)
        self.assertEqual(self.shared.summary()['actual_http'], 0)

    def test_unknown_usage_still_reserves_full_bytes_and_local_cost_cap(self):
        path, _ = self.amendment(); self.shared.activate_http_amendment(path)
        ident, _, _ = self.new_round(1, path)
        entry = self.shared.get_partition(ident + ':case1')
        local = object.__new__(Ledger)
        from src.budget import _Store
        local.store = _Store(entry['local_path'])
        adapter = self.fixture.m.DevelopmentLedgerAdapter(self.shared, local, ident + ':case1')
        self.fixture.send(adapter, input_bytes=300000, unknown=True)
        summary = adapter.summary()
        self.assertEqual(summary['unknown_reserved_tokens'], 300532)
        self.assertAlmostEqual(summary['unknown_reserved_cny'], .601184)
        self.assertFalse(adapter.preview('deepseek', 'case1', 200000, 20, 2, 8,
                                         'frozen conservative ceiling')['fits'])
        self.assertEqual(summary['actual_http'], 1)
        self.assertEqual(summary['limits']['max_cny'], '1.000000')


class DevelopmentHttpRuntimeTests(unittest.TestCase):
    def setUp(self):
        from tools.tests import test_development_evaluation_runtime as fixture
        self.fixture = fixture.DevelopmentRuntimeTests(methodName='runTest')
        self.fixture._http_unlimited = True
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_actual_official_main_runs_fourteen_native_requests_bound_to_the_amendment(self):
        import io
        import os
        from unittest.mock import patch
        from tools import threecase_evaluation_runtime as runtime
        from src import main
        from src.common import digest
        from src.controller import SYSTEM
        fixture = self.fixture
        source = b'line0\nline1\nline2\nline3\nline4\nline5\nline6\n'
        (Path(fixture.fixture.bindings[0]['workspace'])/'work/repo/input/probe.txt').write_bytes(source)
        config = fixture.prepare()
        steps = [{'action':'read_file','path':'input/probe.txt','offset':0,'limit':6}]
        for offset in range(1,7):
            data = dict(stage='compile',log_lines=[1],hypothesis='Observe the next source discriminator.',
                supporting_evidence=['Observed compiler error at log line 1.'],opposing_evidence=[],
                source_evidence=[dict(path='input/probe.txt',sha256=digest(source),offset=0,end_offset=offset*6)],
                missing_information=['The next exact source range remains unread.'],next_step='Read the bounded question.',
                hypothesis_status='suspected',next_action='fill_gap',gaps=[dict(id='G1',question='What is the next byte?',
                    target=dict(tool='read_file',path='input/probe.txt',offset=offset*6,limit=6),
                    expected_discriminator='Current byte is present or absent.',status='open',resolution='')])
            steps.append({'action':'record_diagnosis','diagnosis':data})
            steps.append(dict(action='read_file',path='input/probe.txt',offset=offset*6,limit=6,
                              evidence=dict(gap_id='G1',reason='Read this accepted exact discriminator.')))
        steps.append({'action':'finish','message':'Observed source; no candidate, target build unverified.'})
        bodies = []
        class Response(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self,*args): self.close()
        def opened(request,timeout=None):
            body=json.loads(request.data); bodies.append(body); index=len(bodies)
            self.assertEqual(fixture.total.summary()['actual_http'],index)
            self.assertEqual(body['instructions'],SYSTEM)
            facts=json.loads(body['input'][0]['content'])
            self.assertIsNone(facts['budget']['remaining_calls'])
            step=steps[index-1]; args={k:v for k,v in step.items() if k!='action'}
            return Response(json.dumps(dict(status='completed',usage=dict(input_tokens=30,output_tokens=20),
                output=[dict(type='function_call',call_id=f'real-{index}',name=step['action'],arguments=json.dumps(args))])).encode())
        with patch.dict(os.environ,config['environment'],clear=True), \
                patch('urllib.request.build_opener',return_value=type('Opener',(),{'open':staticmethod(opened)})()):
            undo=runtime.install_hooks(config)
            try: result=main.main()
            finally: undo()
        receipt=runtime.close_official(config,result)
        report=runtime._json(Path(config['workspace'])/'output/runtime-state/run-report.json')
        destination=os.environ.get('BUILD_BENCH_HTTP_AMENDMENT_EVIDENCE_DIR')
        if destination:
            target=Path(destination)/'official-main';target.mkdir(parents=True,exist_ok=True)
            write_json(target/'report.json',report)
            for index,body in enumerate(bodies,1):write_json(target/f'{index:02d}.request.json',body)
            (target/'history.json').write_bytes((Path(config['workspace'])/'output/runtime-state/history.json').read_bytes())
        self.assertEqual(len(bodies),14,report['diagnosis'])
        self.assertEqual(receipt['actual_http'],14)
        self.assertEqual(fixture.total.summary()['known_actual_tokens'],700)
        self.assertEqual(runtime._json(config['ledger_path'])['limits'],runtime._ledger_limits(None))
        self.assertIsNone(runtime._json(config['case_budget_path'])['max_calls'])
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertFalse(report['candidate']['modified_paths'])
        with self.assertRaises(runtime.RuntimeBindingError): fixture.prepare()

    def test_real_subprocess_preflight_does_not_change_any_canonical_timer_or_ledger(self):
        from tools import threecase_evaluation_runtime as runtime
        fixture=self.fixture
        before=(fixture.root/'total-budget.json').read_bytes()
        local=Path(fixture.fixture.bindings[0]['ledger_path']); seed=local.read_bytes()
        result=runtime.run_official(fixture.fixture.bindings[0]['workspace'],fixture.fixture.snapshot,
            fixture.root/'unlimited-preflight',environment=fixture.environment,registry_path=fixture.fixture.registry,
            case_index=1,mode='preflight',development=fixture.development)
        self.assertEqual(result['actual_http'],0)
        self.assertEqual((fixture.root/'total-budget.json').read_bytes(),before)
        self.assertEqual(local.read_bytes(),seed)
        self.assertFalse(Path(fixture.fixture.bindings[0]['case_budget_path']).exists())

    def test_environment_cannot_remove_http_limits_without_the_contract_reference(self):
        from tools import threecase_evaluation_runtime as runtime
        with self.assertRaises(runtime.RuntimeBindingError):
            runtime._environment(self.fixture.environment,'unused',development=None)


class DevelopmentHttpHostTests(unittest.TestCase):
    def test_real_prepare_seeds_nullable_registry_local_and_smoke_limits_with_finite_fees(self):
        from tools.tests import test_development_round_host as fixture
        subject=fixture.DevelopmentRoundHostTests(methodName='runTest');subject.setUp()
        self.addCleanup(subject.doCleanups)
        subject.prepare_original_workspace_fixture(http_unlimited=True)


import sys
from tools.tests import test_threecase_phase_wrapper as phase_fixture


@unittest.skipUnless(sys.platform=='win32' and phase_fixture.PWSH,'Real D-path PowerShell fixtures require Windows.')
class DevelopmentHttpWrapperTests(unittest.TestCase):
    def setUp(self):
        from tools.tests import test_development_wrapper_binding as fixture
        self.fixture=fixture.DevelopmentWrapperBindingTests(methodName='runTest');self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f=self.fixture; native=f.authority['loop_root']
        self.amendment_path=f.loop/'http-unlimited-amendment.json'
        self.amendment=dict(schema_version='agent-development-http-amendment.1',
            authorization_quote=contracts.HTTP_AUTHORIZATION_QUOTE,loop_id=f.authority['loop_id'],
            loop_authority_path=native+'/authorization.json',loop_authority_sha256=f.sha(f.authority_path),
            total_budget_path=native+'/total-budget.json',total_budget_nonce='a'*32,
            preactivation_total_sha256='b'*64,preactivation_records_count=21,preactivation_records_sha256='c'*64,
            preactivation_totals=dict(actual_http=21,known_actual_tokens=180748,cost_cny='0.420092',build_calls=0),
            limits=contracts.UNLIMITED_LIMITS,round_limits=contracts.UNLIMITED_ROUND_LIMITS)
        f.write(self.amendment_path,self.amendment)
        f.data['http_amendment']=dict(path=native+'/http-unlimited-amendment.json',sha256=f.sha(self.amendment_path))
        f.data['round_limits']=deepcopy(contracts.UNLIMITED_ROUND_LIMITS)
        for entry in f.data['partitions'].values():entry['max_http']=None
        f.write(f.contract_path,f.data)

    def test_actual_powershell_accepts_the_exact_nullable_amended_binding(self):
        value=self.fixture.bind()
        self.assertTrue(value['accepted'],value)
        self.assertEqual(value['binding']['sha256'],self.fixture.sha(self.fixture.contract_path))
        self.assertEqual(value['argv'].count('--round-contract'),1)

    def test_changed_amendment_digest_or_fee_fails_before_phase_marker(self):
        f=self.fixture
        f.data['http_amendment']['sha256']='f'*64;f.write(f.contract_path,f.data)
        f.assert_rejected_before_marker()
        self.amendment['limits']={**contracts.UNLIMITED_LIMITS,'max_cny':'31'}
        f.write(self.amendment_path,self.amendment)
        f.data['http_amendment']['sha256']=f.sha(self.amendment_path);f.write(f.contract_path,f.data)
        f.assert_rejected_before_marker()


if __name__ == '__main__': unittest.main()
