"""Offline Linux child-process tests of host-only DeepSeek configuration.

The temporary Agent copy replaces only its HTTP method. Controller, Provider
metering, wall controls, and the real temporary shared ledger all execute.
"""
import decimal
import hashlib
import json
import pathlib
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

from tools.evident_eval import controlled_runtime as runtime
from tools.evident_eval.tests import test_controlled_runtime as fixtures
from tools.evident_eval.tests import test_candidate_delivery as delivery_fixtures

REPO = pathlib.Path(__file__).resolve().parents[3]
D = decimal.Decimal


def offline_http(self, raw):
    """External HTTP boundary only; never read credentials or open a socket."""
    workspace = self.trace.parent.parent
    count_path = workspace/'requests'
    count = int(count_path.read_text())+1 if count_path.exists() else 1
    count_path.write_text(str(count))
    (workspace/'observed-provider.json').write_text(json.dumps({
        'endpoint': self.endpoint, 'model': json.loads(raw)['model'],
        'input': str(self.input_cny_per_m), 'cached': str(self.cached_input_cny_per_m),
        'output': str(self.output_cny_per_m)}))
    if (workspace/'offline-transport-mode').read_text() == 'slow':
        time.sleep(10)
    if (workspace/'offline-transport-mode').read_text() == 'deferred' and count == 3:
        name, args = 'check_build_result', {}
    elif (workspace/'offline-transport-mode').read_text() == 'deferred' and count == 4:
        name, args = 'modify_file_tool', {'file_path':'probe',
            'expected_hash':hashlib.sha256(b'after\n').hexdigest(),'new_content':'final\n'}
    elif count == 1:
        name, args = 'get_file_content_tool', {'file_path': 'probe'}
    elif count == 2:
        name, args = 'modify_file_tool', {'file_path': 'probe',
            'expected_hash': hashlib.sha256(b'before\n').hexdigest(), 'new_content': 'after\n'}
    else:
        name, args = 'finish', {'summary': 'offline fixture'}
    return {'status': 'completed', 'output': [{'type': 'function_call',
        'call_id': 'offline-'+str(count), 'name': name, 'arguments': json.dumps(args)}],
        'usage': {'input_tokens': 10, 'input_tokens_details': {'cached_tokens': 4},
                  'output_tokens': 5}}


def delivered_feedback(workspace, case, run, config):
    backend = fixtures.fixture_feedback(workspace, case, run, config)
    def build(candidate):
        receipt = backend(candidate)
        audit = workspace/'input/delivered-source.json'
        receipt['delivered_source_metadata'] = json.loads(audit.read_text()) if audit.exists() else None
        return receipt
    return build


def quality_feedback(workspace, case, run, config):
    backend = fixtures.fixture_feedback(workspace, case, run, config)
    return lambda candidate: {**backend(candidate), **config['fixture_final_feedback']}


class ControlledDeepSeek(unittest.TestCase):
    def qualify_fixture(self,run,cfg):
        from tools.evident_eval.source import save,sha
        package=run/'fixture.zip';package.write_bytes(b'offline only')
        evidence=run/'fixture-raw.json';save(evidence,{'fixture':True})
        receipt=run/'fixture-smoke.json'
        save(receipt,{'source_url':'https://matrix.cstcloud.cn/build-bench/my-submissions.html',
            'submission_id':'offline-fixture','run_id':'hosted-offline-fixture','status':'passed',
            'zip_sha256':sha(package),'model_access':'passed','agent_execution':'passed',
            'independent_final_validation':'passed','evidence':[{'path':str(evidence),'sha256':sha(evidence)}]})
        cfg.update(agent_package=str(package),package_sha256=sha(package),
            hosted_smoke_receipt=str(receipt),hosted_smoke_receipt_sha256=sha(receipt),max_build_attempts=0)
        cfg['controlled_runtime']['delivery_policy']='after_delivery'
        import zipfile
        source=run/'previous-candidate.zip'
        with zipfile.ZipFile(source,'w') as z:
            z.writestr('manifest.json',json.dumps({'cases':[{'case_id':'offline-case','worktree':'cases/offline-case/worktree'}]}))
            z.writestr('cases/offline-case/worktree/input/fixture.dsc',b'fixture dsc')
        prior_log=run/'previous.log';prior_log.write_text('error: offline fixture source failure')
        audit=run/'prior-log-audit.json'
        save(audit,{'source_url':'https://matrix.cstcloud.cn/build-bench/development-validation-run.html?run=DV-fixture',
            'task_id':'DV-fixture','case_id':'offline-case','status':'verified','diagnostically_usable':True,
            'failure_class':'source_failure','error_excerpt':'error: offline fixture source failure',
            'log_path':str(prior_log),'log_sha256':sha(prior_log),'uploaded_bundle_path':str(source),
            'uploaded_bundle_sha256':sha(source),'candidate_dsc_sha256':hashlib.sha256(b'fixture dsc').hexdigest(),
            'evidence':[{'path':str(evidence),'sha256':sha(evidence)}]})
        cfg.update(log_archive_audit=str(audit),log_archive_audit_sha256=sha(audit))
        cfg['pricing_valid_until_utc']='2100-01-01T00:00:00Z'
        return cfg

    def test_platform_round_real_process_check_continue_finish_no_builder(self):
        with tempfile.TemporaryDirectory() as directory:
            ws,run,case,cfg=self.make(directory,'deferred')
            self.qualify_fixture(run,cfg)
            cfg['controlled_runtime']['feedback_factory']='nonexistent:must_never_be_imported'
            result=runtime.run_episode(ws,self.agent(directory),case,run,cfg,
                secret='offline-placeholder',cleanup=lambda:[])
            self.assertEqual(result['model_status'],'completed',result)
            self.assertEqual(result['stop_reason'],'model_finish')
            self.assertEqual(result['build_attempts'],0)
            self.assertEqual(result['synchronous_build_feedback_seconds'],0)
            self.assertEqual(result['actual_transport_attempts'],5)
            self.assertEqual(result['build_status'],'unverified')
            self.assertEqual((ws/'work/repo/probe').read_text(),'final\n')
            self.assertEqual(result['agent_delivery']['status'],'verified')
            runtime.verified_delivery(ws,result['agent_delivery'])

    def test_platform_round_without_smoke_never_launches_model(self):
        with tempfile.TemporaryDirectory() as directory:
            ws,run,case,cfg=self.make(directory)
            cfg['controlled_runtime']['delivery_policy']='after_delivery'
            with self.assertRaisesRegex(ValueError,'smoke'):
                runtime.run_episode(ws,self.agent(directory),case,run,cfg,
                    secret='offline-placeholder',cleanup=lambda:[])
            self.assertFalse((ws/'agent-process-start.json').exists())
            self.assertFalse((ws/'requests').exists())

    def test_platform_round_200_authorization_preserves_prefix_and_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            ws,run,case,cfg=self.make(directory)
            records=self.prefix()
            ledger=self.baseline(cfg,records,'116.59169328')
            book=json.loads(ledger.read_text());book['limit_cny']=200;ledger.write_text(json.dumps(book))
            baseline=pathlib.Path(cfg['controlled_runtime']['authorization_baseline'])
            value=json.loads(baseline.read_text());value.update(limit_cny=200,authorization_kind='user-platform-rounds-200cny')
            baseline.write_text(json.dumps(value))
            cfg['controlled_runtime'].update(delivery_policy='after_delivery',authorization_baseline_sha256=hashlib.sha256(baseline.read_bytes()).hexdigest())
            cfg['budget_cap_cny']=200
            path,prefix,limit=runtime.authorization(cfg,run)
            self.assertEqual(prefix,records)
            self.assertEqual(limit,D('116.59169328'))
            import sys
            with patch.object(sys,'path',[str(REPO/'agents/evident-buildbench'),*sys.path]):
                from src.budget import Ledger,BudgetExceeded
            guarded=runtime.GroupLedger(Ledger(path,200),prefix,limit,BudgetExceeded,runtime.WallBudget(time.monotonic(),1))
            with self.assertRaises(BudgetExceeded):guarded.reserve(117,'offline-case')
            self.assertEqual(json.loads(ledger.read_text())['records'],records)
            cfg['controlled_runtime']['delivery_policy']='candidate_first'
            with self.assertRaises(ValueError):runtime.authorization(cfg,run)

    def test_platform_round_smoke_alone_cannot_bypass_missing_log_audit(self):
        with tempfile.TemporaryDirectory() as directory:
            ws,run,case,cfg=self.make(directory);self.qualify_fixture(run,cfg)
            cfg.pop('log_archive_audit')
            with self.assertRaisesRegex(ValueError,'log_archive_audit'):
                runtime.run_episode(ws,self.agent(directory),case,run,cfg,secret='offline-placeholder',cleanup=lambda:[])
            self.assertFalse((ws/'agent-process-start.json').exists())
    def make(self, directory, mode='normal', total=3, peak=False):
        ws, run, case, cfg = fixtures.ControlledRuntime().make(directory, mode, total)
        cfg['provider'] = {'name': 'deepseek', 'model': 'deepseek-flash',
                           'protocol': 'responses', 'endpoint': 'https://api.deepseek.com/responses'}
        cfg['pricing'] = {'currency': 'CNY', 'uncached_input_cny_per_m': 2 if peak else 1,
                          'cached_input_cny_per_m': .04 if peak else .02,
                          'output_cny_per_m': 8 if peak else 4}
        del cfg['controlled_runtime']['provider_factory']
        (ws/'offline-transport-mode').write_text(mode)
        return ws, run, case, cfg

    def agent(self, directory):
        agent = pathlib.Path(directory)/'offline-agent'
        shutil.copytree(REPO/'agents/evident-buildbench/src', agent/'src')
        with (agent/'src/provider.py').open('a') as stream:
            stream.write('\nfrom tools.evident_eval.tests.test_controlled_deepseek import offline_http\n'
                         'Provider.http = offline_http\n')
        return agent

    def baseline(self, cfg, records, limit, scope='remaining_shared_limit'):
        ledger = pathlib.Path(cfg['ledger_path'])
        book = json.loads(ledger.read_text()); book['records'] = records
        ledger.write_text(json.dumps(book))
        baseline = pathlib.Path(cfg['controlled_runtime']['authorization_baseline'])
        value = json.loads(baseline.read_text())
        value.update(ledger_records_start=2, ledger_records_prefix=records[:2],
            settled_start_cny='80', reserved_start_cny='3.40830672',
            baseline_committed_cny='83.40830672', additional_limit_cny=limit,
            additional_budget_scope=scope)
        baseline.write_text(json.dumps(value))
        cfg['controlled_runtime']['authorization_baseline_sha256'] = hashlib.sha256(baseline.read_bytes()).hexdigest()
        return ledger

    def prefix(self):
        return [{'id': 'prior-spent', 'stage': 'old', 'status': 'settled', 'cost_cny': 80},
                {'id': 'prior-unknown', 'stage': 'old', 'status': 'unsettled',
                 'reservation_cny': 3.40830672}]

    def test_explicit_deepseek_valley_and_peak_meter_real_child_with_configured_rates(self):
        for peak, expected_cost in ((False, '0.00007824'), (True, '0.00015648')):
            with self.subTest(peak=peak), tempfile.TemporaryDirectory() as directory:
                ws, run, case, cfg = self.make(directory, peak=peak)
                result = runtime.run_episode(ws, self.agent(directory), case, run, cfg,
                    secret='offline-placeholder', cleanup=lambda: [])
                self.assertEqual(result['model_status'], 'completed', result)
                self.assertEqual(result['cost_cny'], expected_cost)
                self.assertEqual(result['actual_transport_attempts'], 3)
                self.assertEqual((ws/'work/repo/probe').read_text(), 'after\n')
                observed = json.loads((ws/'observed-provider.json').read_text())
                self.assertEqual(observed, {'endpoint': 'https://api.deepseek.com/responses',
                    'model': 'deepseek-flash', 'input': '2' if peak else '1',
                    'cached': '0.04' if peak else '0.02', 'output': '8' if peak else '4'})

    def test_deepseek_slow_transport_retains_unknown_and_enforces_total_deadline(self):
        with tempfile.TemporaryDirectory() as directory:
            ws, run, case, cfg = self.make(directory, 'slow', .65)
            result = runtime.run_episode(ws, self.agent(directory), case, run, cfg,
                secret='offline-placeholder', cleanup=lambda: [])
            self.assertEqual(result['model_status'], 'timed_out', result)
            self.assertLess(result['agent_wall_seconds'], 1.1)
            self.assertEqual((ws/'work/repo/probe').read_text(), 'before\n')
            records = json.loads(pathlib.Path(cfg['ledger_path']).read_text())['records']
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]['status'], 'unsettled')
            self.assertGreater(D(result['reserved_cny']), 0)

    def test_deepseek_candidate_first_still_stops_before_feedback_and_preserves_source_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            ws, run, case, cfg = self.make(directory)
            cfg['controlled_runtime']['delivery_policy'] = 'candidate_first'
            result = runtime.run_episode(ws, self.agent(directory), case, run, cfg,
                secret='offline-placeholder', cleanup=lambda: [])
            self.assertEqual(result['stop_reason'], 'candidate_saved_for_independent_acceptance', result)
            self.assertEqual(result['build_attempts'], 0)
            self.assertEqual(result['build_status'], 'unverified')
            delivery = result['agent_delivery']
            self.assertEqual(runtime.verified_delivery(ws, delivery)['dsc_sha256'], delivery['dsc_sha256'])
            (ws/'work/repo/probe').write_text('changed after exit\n')
            with self.assertRaisesRegex(ValueError, 'candidate_changed_after_agent_exit'):
                runtime.verified_delivery(ws, delivery)

    def test_deepseek_slow_build_cancels_owned_detached_process(self):
        with tempfile.TemporaryDirectory() as directory:
            ws, run, case, cfg = self.make(directory, 'slow-build', .65)
            result = runtime.run_episode(ws, self.agent(directory), case, run, cfg,
                secret='offline-placeholder', cleanup=lambda: [])
            self.assertEqual(result['model_status'], 'timed_out', result)
            self.assertEqual((ws/'work/repo/probe').read_text(), 'after\n')
            stat = pathlib.Path('/proc')/(ws/'descendant.pid').read_text()/'stat'
            self.assertTrue(not stat.exists() or stat.read_text().split(') ', 1)[1][0] == 'Z')

    def test_mismatched_deepseek_identity_and_prices_fail_before_launch(self):
        mutations = [('provider', 'endpoint', 'https://example.invalid/responses'),
            ('provider', 'model', 'deepseek-chat'), ('provider', 'protocol', 'chat_completions'),
            ('provider', 'name', 'official'), ('pricing', 'currency', 'USD'),
            ('pricing', 'uncached_input_cny_per_m', 0), ('pricing', 'cached_input_cny_per_m', .04),
            ('pricing', 'output_cny_per_m', 8)]
        for section, key, value in mutations:
            with self.subTest(section=section, key=key), tempfile.TemporaryDirectory() as directory:
                ws, run, case, cfg = self.make(directory)
                cfg[section][key] = value
                with self.assertRaises(ValueError):
                    runtime.run_episode(ws, REPO/'agents/evident-buildbench', case, run, cfg,
                        secret='offline-placeholder', cleanup=lambda: [])
                self.assertFalse((ws/'agent-process-start.json').exists())

    def test_missing_profile_or_official_mode_never_falls_back_or_reads_keys(self):
        for mutation in ('missing-provider', 'empty-provider', 'missing-mode', 'competition'):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                ws, run, case, cfg = self.make(directory)
                if mutation == 'missing-provider':
                    del cfg['provider']
                elif mutation == 'empty-provider':
                    cfg['provider'] = {}
                elif mutation == 'missing-mode':
                    del cfg['mode']
                else:
                    cfg['mode'] = 'competition'
                with patch('tools.evident_eval.runner.credentials', side_effect=AssertionError('key_read_forbidden')):
                    with self.assertRaises(ValueError):
                        runtime.run_episode(ws, REPO/'agents/evident-buildbench', case, run, cfg)
                self.assertFalse((ws/'agent-process-start.json').exists())

    def test_longcat_default_host_constructor_and_metering_remain_compatible(self):
        with tempfile.TemporaryDirectory() as directory:
            ws, run, case, cfg = fixtures.ControlledRuntime().make(directory)
            del cfg['controlled_runtime']['provider_factory']
            (ws/'offline-transport-mode').write_text('normal')
            result = runtime.run_episode(ws, self.agent(directory), case, run, cfg,
                secret='offline-placeholder', cleanup=lambda: [])
            self.assertEqual(result['model_status'], 'completed', result)
            self.assertEqual(result['cost_cny'], '0.00015648')
            observed = json.loads((ws/'observed-provider.json').read_text())
            self.assertEqual(observed['model'], 'LongCat-2.0')
            self.assertEqual(observed['endpoint'], 'https://api.longcat.chat/openai/v1/responses')

    def test_explicit_remaining_shared_scope_allows_more_than10_within_original100(self):
        with tempfile.TemporaryDirectory() as directory:
            ws, run, case, cfg = self.make(directory)
            prefix = self.prefix()
            ledger = self.baseline(cfg, prefix, '16.59169328')
            result = runtime.run_episode(ws, self.agent(directory), case, run, cfg,
                secret='offline-placeholder', cleanup=lambda: [])
            self.assertEqual(result['model_status'], 'completed', result)
            book = json.loads(ledger.read_text())
            self.assertEqual(book['limit_cny'], 100)
            self.assertEqual(book['records'][:2], prefix)
            self.assertEqual(book['records'][1]['status'], 'unsettled')

    def test_expanded_group_rejects_over_remaining_unknown_scope_and_legacy_over10(self):
        for limit, scope in [('16.59169329', 'remaining_shared_limit'),
                             ('10.01', None), ('16', 'unknown')]:
            with self.subTest(limit=limit, scope=scope), tempfile.TemporaryDirectory() as directory:
                ws, run, case, cfg = self.make(directory)
                self.baseline(cfg, self.prefix(), limit, scope)
                with self.assertRaisesRegex(ValueError, 'additional_group_limit_invalid'):
                    runtime.run_episode(ws, REPO/'agents/evident-buildbench', case, run, cfg,
                        secret='offline-placeholder', cleanup=lambda: [])
                self.assertFalse((ws/'agent-process-start.json').exists())

    def test_expanded_group_keeps_all_unknown_reservations_in_reserve_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            ws, run, case, cfg = self.make(directory)
            records = [*self.prefix(), {'id': 'group-unknown', 'stage': 'offline-case',
                'status': 'unsettled', 'reservation_cny': 16.58}]
            ledger = self.baseline(cfg, records, '16.59169328')
            result = runtime.run_episode(ws, self.agent(directory), case, run, cfg,
                secret='offline-placeholder', cleanup=lambda: [])
            self.assertEqual(result['model_status'], 'budget_exhausted', result)
            self.assertFalse((ws/'requests').exists())
            self.assertEqual(json.loads(ledger.read_text())['records'], records)

    def test_final_builder_receives_exact_delivered_or_salvaged_export_metadata(self):
        from tools.evident_eval import runner
        for mode, origin in [('normal', 'agent_budget_delivery'), ('slow', 'post_Agent_salvage')]:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                root = pathlib.Path(directory)
                prepared, run, case, cfg = self.make(directory, mode, .65 if mode == 'slow' else 3)
                cfg['controlled_runtime'].update(delivery_policy='candidate_first',
                    feedback_factory='tools.evident_eval.tests.test_controlled_deepseek:delivered_feedback')
                delivery_fixtures.CandidateDelivery().freeze(run, case, cfg)
                agent = self.agent(directory)
                def prepare(archive, case, workspace):
                    shutil.copytree(prepared, workspace)
                def salvage(result, workspace, native, scope, cid):
                    result['source_export'] = fixtures.fixture_export(workspace, workspace/'output/salvaged-source')
                    result['source_validation'] = 'verified'
                    return result
                with patch.object(runner, 'snapshot', return_value=agent), \
                     patch.object(runner, 'credentials', return_value='offline-placeholder'), \
                     patch('tools.evident_eval.source.prepare_case', side_effect=prepare), \
                     patch.object(runner, 'record_source_export', side_effect=salvage):
                    result = runtime.run_cases(run, root/'native', [case['case_id']])[0]
                self.assertEqual(result['source_export']['source_origin'], origin)
                self.assertEqual(result['final_acceptance']['delivered_source_metadata'], result['source_export'])
                self.assertTrue(result['independent_acceptance_after_agent_exit'])
                self.assertEqual(result['timed_repair_success'], mode == 'normal')

    def test_timed_package_success_keeps_explicit_quality_gate_for_valid_repairs(self):
        from tools.evident_eval import runner
        cases = [
            ('rejected', {'quality': {'status': 'rejected'}, 'valid_repair': False}, False),
            ('review_required', {'quality': {'status': 'review_required'}, 'valid_repair': False}, False),
            ('approved', {'quality': {'status': 'clean'}, 'valid_repair': True}, True),
            ('valid_only', {'valid_repair': True}, True),
            ('invalid_only', {'valid_repair': False}, False),
            ('quality_rejected_only', {'quality': {'status': 'rejected'}}, False),
            ('quality_review_only', {'quality': {'status': 'review_required'}}, False),
            ('contradictory_approval', {'quality': {'status': 'rejected'}, 'valid_repair': True}, False),
            ('legacy_no_quality', {}, True),
        ]
        for label, feedback, valid in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as directory:
                root = pathlib.Path(directory)
                prepared, run, case, cfg = self.make(directory)
                cfg['fixture_final_feedback'] = feedback
                cfg['controlled_runtime'].update(delivery_policy='candidate_first',
                    feedback_factory='tools.evident_eval.tests.test_controlled_deepseek:quality_feedback')
                delivery_fixtures.CandidateDelivery().freeze(run, case, cfg)
                agent = self.agent(directory)
                def prepare(archive, case, workspace):
                    shutil.copytree(prepared, workspace)
                with patch.object(runner, 'snapshot', return_value=agent), \
                     patch.object(runner, 'credentials', return_value='offline-placeholder'), \
                     patch('tools.evident_eval.source.prepare_case', side_effect=prepare):
                    result = runtime.run_cases(run, root/'native', [case['case_id']])[0]
                self.assertEqual(result['timed_repair_success'], valid, result)
                self.assertTrue(result['timed_package_build_success'], result)
                self.assertEqual(result['build_status'], 'success')
                self.assertEqual(result['package_build_status'], 'succeeded')
                for key, value in feedback.items():
                    self.assertEqual(result['final_acceptance'][key], value)


if __name__ == '__main__':
    unittest.main()
