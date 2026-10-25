"""Offline local-feedback contract tests; these are not repair/build evidence."""
import contextlib
import copy
import importlib
import importlib.util
import json
import pathlib
import shutil
import tempfile
import types
import unittest
from unittest.mock import patch

from tools.evident_eval import platform_rounds
from tools.evident_eval.source import inventory, save, sha


class LocalRounds(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)

    def rounds(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.local_rounds'),
                             'local feedback must have its own honest host adapter')
        return importlib.import_module('tools.evident_eval.local_rounds')

    def save_state(self, cases):
        save(self.root/'local-rounds.json', {'schema':'evident-local-rounds-v1',
            'feedback_source':'local_development', 'package_sha256':'fixture', 'cases':cases})

    def candidate(self, bad_quality=False):
        ws = self.root/'case-a'/'round-1'
        for name in ('original-source/debian', 'work/repo', 'output/agent-delivery', 'input'):
            (ws/name).mkdir(parents=True)
        (ws/'original-source/debian/rules').write_text('#!/usr/bin/make -f\n%:\n\tdh $@\n')
        (ws/'original-source/probe').write_text('original\n')
        shutil.copytree(ws/'original-source', ws/'work/repo', dirs_exist_ok=True)
        (ws/'work/repo/probe').write_text('candidate\n')
        if bad_quality:
            with (ws/'work/repo/debian/rules').open('a') as stream:
                stream.write('override_dh_auto_test:\n\ttrue\n')
        dest = ws/'output/agent-delivery'
        (dest/'candidate.dsc').write_bytes(b'offline fixture source identity')
        (dest/'source.tar').write_bytes(b'offline fixture attachment')
        shutil.copytree(ws/'work/repo', dest/'roundtrip')
        delivery = {'status':'verified', 'dsc':str(dest/'candidate.dsc'),
            'dsc_sha256':sha(dest/'candidate.dsc'), 'candidate_hash':platform_rounds.digest(inventory(ws/'work/repo')),
            'roundtrip_inventory_sha256':platform_rounds.digest(inventory(dest/'roundtrip')),
            'source_files':[{'name':'source.tar', 'bytes':(dest/'source.tar').stat().st_size,
                             'sha256':sha(dest/'source.tar')}], 'metadata_changes':[]}
        save(ws/'output/case-result.json', {'model_status':'completed', 'stop_reason':'model_finish',
             'agent_delivery':delivery, 'agent_wall_seconds':1, 'cost_cny':'0', 'reserved_cny':'0'})
        save(ws/'output/trajectory.json', [])
        row = {'case_id':'case-a', 'round':1, 'workspace':str(ws), 'status':'running',
               'original_hash':platform_rounds.digest(inventory(ws/'original-source'))}
        self.rounds().finalize_row(ws, row, [])
        return ws, row

    def feedback(self, row, status='build_failed'):
        ws = pathlib.Path(row['workspace'])
        out = ws/'independent-final-workspace/output/build-01'; out.mkdir(parents=True, exist_ok=True)
        log = out/'build.log'; log.write_text('actual offline compiler fixture error\n')
        value = {'schema':'evident-local-feedback-v1', 'feedback_source':'local_development',
            'case_id':row['case_id'], 'round':row['round'],
            'dsc_sha256':row['delivery']['dsc_sha256'],
            'candidate_hash':row['delivery']['roundtrip_inventory_sha256'],
            'status':status, 'actionable':status=='build_failed', 'phase':'build',
            'validator':'local_docker_apt_development', 'official_environment':False,
            'validation_scope':'controlled_local', 'log_path':str(log), 'log_sha256':sha(log),
            'log_complete':True, 'quality':row['quality'], 'quality_evidence':row['quality_evidence'],
            'artifacts':[]}
        raw = {key:value[key] for key in ('candidate_hash','status','validator','log_path','artifacts')}
        save(out/'feedback.json', raw)
        save(out/'launch.json', {'candidate_hash':value['candidate_hash'],'official_environment':False})
        value['build_evidence'] = {'path':str(out/'feedback.json'), 'sha256':sha(out/'feedback.json')}
        value['launch_evidence'] = {'path':str(out/'launch.json'), 'sha256':sha(out/'launch.json')}
        return value

    def success(self, row):
        value = self.feedback(row, 'success')
        artifact = pathlib.Path(value['log_path']).parent/'toy.deb'; artifact.write_bytes(b'offline artifact')
        value.update(artifact_dir=str(artifact.parent), artifacts=[{'name':artifact.name,
                     'sha256':sha(artifact), 'bytes':artifact.stat().st_size}])
        raw_path = pathlib.Path(value['build_evidence']['path']); raw = json.loads(raw_path.read_text())
        raw['artifacts'] = value['artifacts']; save(raw_path, raw)
        value['build_evidence']['sha256'] = sha(raw_path)
        return value

    def manual_review(self, row, status='rejected'):
        ws = pathlib.Path(row['workspace']); log = ws/'output/independent-quality-test.log'
        log.write_text('quality test observed actual value 2; expected 1\n')
        raw = ws/'output/independent-quality-result.json'
        save(raw, {'expected':1, 'actual':2, 'candidate_hash':row['delivery']['roundtrip_inventory_sha256']})
        return {'schema':'evident-local-quality-review-v1', 'feedback_source':'local_development',
            'case_id':row['case_id'], 'round':row['round'], 'dsc_sha256':row['delivery']['dsc_sha256'],
            'candidate_hash':row['delivery']['roundtrip_inventory_sha256'], 'reviewer':'independent offline fixture reviewer',
            'status':status, 'conclusion':'reproducible fixture output mismatch',
            'reproduction':{'command':['python3','quality_probe.py'], 'result':'failed',
                            'log_path':str(log), 'log_sha256':sha(log), 'log_complete':True},
            'evidence':[{'path':str(raw),'sha256':sha(raw)}]}

    def test_local_build_failure_progresses_without_official_receipt(self):
        _, row = self.candidate()
        value = self.feedback(row)
        self.rounds().validate_feedback(row, value)
        row['validation'] = value
        self.assertEqual(self.rounds().next_round([row]), 2)
        self.assertNotIn('task_id', value)
        self.assertNotIn('source_url', value)
        with self.assertRaises((ValueError,KeyError)): platform_rounds.validate_feedback(row, value)

    def test_independent_quality_failure_progresses_without_calling_it_build_failure(self):
        _, row = self.candidate(bad_quality=True)
        value = self.success(row)
        self.rounds().validate_feedback(row, value)
        row.update(validation=value, status='quality_failed')
        self.assertEqual(value['status'], 'success')
        self.assertEqual(value['quality']['status'], 'rejected')
        self.assertEqual(self.rounds().next_round([row]), 2)

    def test_manual_reproducible_quality_failure_is_separate_from_terminal_build_success(self):
        _, row = self.candidate(); value = self.success(row); local = self.rounds()
        config = {'package_sha256':'fixture', 'case_ids':['case-a']}; self.save_state({'case-a':[row]})
        with patch.object(local, 'writer', side_effect=lambda _:contextlib.nullcontext()), \
             patch.object(local, 'frozen', return_value=(config, {'case-a':{}})):
            local.record_feedback(self.root, value)
            build_receipt = (self.root/'local-feedback/case-a/round-1.json').read_bytes()
            reviewed = local.record_quality(self.root, self.manual_review(row))
        self.assertEqual(reviewed['validation']['status'], 'success')
        self.assertEqual(reviewed['status'], 'quality_failed')
        self.assertEqual(local.next_round([reviewed]), 2)
        self.assertEqual((self.root/'local-feedback/case-a/round-1.json').read_bytes(), build_receipt)
        pathlib.Path(reviewed['quality_review']['reproduction']['log_path']).write_text('changed after review')
        with self.assertRaises(ValueError): local.validate_feedback(reviewed, reviewed['validation'])

    def test_manual_quality_pending_does_not_spend_round_and_unknown_cannot_pass(self):
        _, row = self.candidate(); local = self.rounds(); value = self.success(row)
        config = {'package_sha256':'fixture', 'case_ids':['case-a']}; self.save_state({'case-a':[row]})
        with patch.object(local, 'writer', side_effect=lambda _:contextlib.nullcontext()), \
             patch.object(local, 'frozen', return_value=(config, {'case-a':{}})):
            local.record_feedback(self.root, value)
            pending = local.record_quality(self.root, self.manual_review(row, 'review_required'))
            self.assertEqual(pending['status'], 'quality_pending'); self.assertIsNone(local.next_round([pending]))
            wrong = self.manual_review(row, 'clean'); wrong['reproduction']['result'] = 'unknown'
            with self.assertRaises(ValueError): local.record_quality(self.root, wrong)

    def test_same_candidate_rejected_quality_cannot_be_cleared_by_unrelated_passing_probe(self):
        _, row=self.candidate(); local=self.rounds(); config={'package_sha256':'fixture','case_ids':['case-a']}
        self.save_state({'case-a':[row]})
        with patch.object(local,'writer',side_effect=lambda _:contextlib.nullcontext()), \
             patch.object(local,'frozen',return_value=(config,{'case-a':{}})):
            local.record_feedback(self.root,self.success(row))
            rejected=local.record_quality(self.root,self.manual_review(row))
            passing=copy.deepcopy(rejected['quality_review']); passing.update(status='clean',conclusion='unrelated check passed')
            passing['reproduction'].update(command=['python3','unrelated.py'],result='passed')
            with self.assertRaisesRegex(ValueError,'rejected_quality_is_immutable'):
                local.record_quality(self.root,passing)
        current=json.loads((self.root/'local-rounds.json').read_text())['cases']['case-a'][-1]
        self.assertEqual(current['status'],'quality_failed'); self.assertEqual(current['quality_review']['status'],'rejected')

    def test_manual_quality_rejects_wrong_binding_outside_evidence_and_missing_success(self):
        _, row = self.candidate(); local = self.rounds()
        config = {'package_sha256':'fixture', 'case_ids':['case-a']}; self.save_state({'case-a':[row]})
        with patch.object(local, 'writer', side_effect=lambda _:contextlib.nullcontext()), \
             patch.object(local, 'frozen', return_value=(config, {'case-a':{}})):
            with self.assertRaises(ValueError): local.record_quality(self.root, self.manual_review(row))
            local.record_feedback(self.root, self.success(row))
            review = self.manual_review(row)
            outside = self.root/'outside.log'; outside.write_text('not workspace evidence')
            for wrong in [{**review, 'dsc_sha256':'wrong'}, {**review, 'reviewer':''},
                          {**review, 'candidate_hash':'wrong'},
                          {**review, 'evidence':[{'path':str(outside),'sha256':sha(outside)}]}]:
                with self.subTest(wrong=wrong), self.assertRaises(ValueError): local.record_quality(self.root, wrong)

    def test_environment_unknown_timeout_and_quality_pending_do_not_spend_rounds(self):
        for build, quality in [('environment_error','rejected'), ('timeout','clean'), ('success','review_required')]:
            row = {'round':1, 'status':'delivered', 'quality':{'status':quality},
                   'validation':{'status':build, 'actionable':False}}
            self.assertIsNone(self.rounds().next_round([row]))

    def test_bridge_quality_hold_cannot_be_overridden_by_static_clean(self):
        row = {'round':1, 'status':'quality_pending', 'quality':{'status':'clean', 'valid_repair':True},
               'validation':{'status':'success', 'actionable':False,
                             'validator_quality':{'status':'review_required'}}}
        self.assertIsNone(self.rounds().next_round([row]))
        row['validation']['validator_quality']['status'] = 'rejected'; row['status'] = 'quality_failed'
        self.assertEqual(self.rounds().next_round([row]), 2)

    def test_third_round_and_duplicate_candidates_stop(self):
        for status, number in [('delivered',3), ('duplicate',1)]:
            row = {'round':number, 'status':status,
                   'validation':{'status':'build_failed', 'actionable':True}}
            self.assertIsNone(self.rounds().next_round([row]))

    def test_wrong_source_case_candidate_log_and_quality_evidence_are_rejected(self):
        _, row = self.candidate(); value = self.feedback(row)
        for key, wrong in [('feedback_source','official_development_validation'), ('case_id','case-b'),
                           ('round',2), ('dsc_sha256','0'*64), ('candidate_hash','0'*64),
                           ('log_sha256','0'*64), ('official_environment',True),
                           ('quality',{'status':'clean', 'valid_repair':True})]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.rounds().validate_feedback(row, {**value, key:wrong})
        pathlib.Path(value['quality_evidence']['path']).write_text('{}')
        with self.assertRaises(ValueError): self.rounds().validate_feedback(row, value)

    def test_another_build_log_or_raw_candidate_cannot_be_rebound_by_case_fields(self):
        _, row = self.candidate(); local = self.rounds(); value = self.feedback(row)
        other = pathlib.Path(value['log_path']).parent/'another.log'; other.write_bytes(pathlib.Path(value['log_path']).read_bytes())
        with self.assertRaises(ValueError): local.validate_feedback(row, {**value, 'log_path':str(other)})
        raw_path = pathlib.Path(value['build_evidence']['path']); raw = json.loads(raw_path.read_text())
        raw['candidate_hash'] = 'other-candidate'; save(raw_path, raw)
        value['build_evidence']['sha256'] = sha(raw_path)
        with self.assertRaises(ValueError): local.validate_feedback(row, value)

    def test_launch_identity_and_actual_builder_evidence_cannot_change_after_success(self):
        _, row=self.candidate(); local=self.rounds(); value=self.success(row)
        launch=pathlib.Path(value['log_path']).parent/'launch.json'
        save(launch,{'candidate_hash':'another-candidate','official_environment':False})
        with self.assertRaises(ValueError): local.validate_feedback(row,value)

    def test_bridge_underlying_receipt_tampering_is_rejected_before_next_round(self):
        from tools.evident_eval import practical_bridge
        ws,row=self.candidate(); save(ws/'agent-process-receipt.json',{'exit_code':0})
        catalog=self.root/'catalog.json'; save(catalog,{'schema':'evident.practical-v29.v1',
                                                     'cases':{'case-a':{'image_id':'sha256:offline'}}})
        config={'package_sha256':'fixture','case_ids':['case-a'],'mode':'development',
            'validation_source':'local_development','practical_catalog':str(catalog),'practical_catalog_sha256':sha(catalog),
            'controlled_runtime':{'delivery_policy':'after_delivery','feedback_factory':'tools.evident_eval.practical_bridge:from_run'}}
        self.save_state({'case-a':[row]}); observed={}
        def legacy(workspace,case,run,config):
            def build(candidate,*,exported_source):
                out=workspace/'output/delivery-001'; out.mkdir(); build_dir=out/'build'; build_dir.mkdir()
                log=build_dir/'build.log'; log.write_text('fixture actual package build succeeded\n')
                receipt=build_dir/'receipt.json'; save(receipt,{'source':exported_source['dsc_sha256'],'status':'succeeded'})
                artifact=build_dir/'toy.deb'; artifact.write_bytes(b'offline fixture binary')
                files=[{'path':str(path),'sha256':sha(path),'bytes':path.stat().st_size} for path in (receipt,artifact)]
                raw={'candidate_hash':candidate,'status':'review_rejected','package_build_status':'succeeded',
                     'quality':{'status':'rejected','findings':[{'code':'fixture_reproducible_defect'}]},'valid_repair':False,
                     'artifacts':[{'name':artifact.name,'sha256':sha(artifact),'bytes':artifact.stat().st_size}],
                     'log_path':str(log),'submitted_dsc_sha256':exported_source['dsc_sha256'],
                     'verified_evidence_files':files}
                save(out/'feedback.json',raw); observed['receipt']=receipt; return raw
            return build
        local=self.rounds()
        with patch.object(local,'writer',side_effect=lambda _:contextlib.nullcontext()), \
             patch.object(local,'frozen',return_value=(config,{'case-a':{'case_id':'case-a'}})), \
             patch.object(practical_bridge,'_support',return_value=types.SimpleNamespace(from_run=legacy)):
            accepted=local.validate_case(self.root,'case-a')
        self.assertEqual(accepted['validation']['status'],'success')
        self.assertEqual(accepted['status'],'quality_failed'); self.assertEqual(local.next_round([accepted]),2)
        save(observed['receipt'],{'source':'OTHER-CANDIDATE','status':'succeeded'})
        with self.assertRaises(ValueError): local.validate_feedback(accepted,accepted['validation'])

    def test_quality_repair_can_clear_current_finding_but_history_survives(self):
        _, prior = self.candidate(bad_quality=True)
        second = self.root/'second'; shutil.copytree(pathlib.Path(prior['workspace']), second)
        (second/'work/repo/debian/rules').write_bytes((second/'original-source/debian/rules').read_bytes())
        dest = second/'output/agent-delivery'; shutil.rmtree(dest/'roundtrip')
        shutil.copytree(second/'work/repo', dest/'roundtrip')
        delivery = copy.deepcopy(prior['delivery']); delivery.update(dsc=str(dest/'candidate.dsc'),
            candidate_hash=platform_rounds.digest(inventory(second/'work/repo')),
            roundtrip_inventory_sha256=platform_rounds.digest(inventory(dest/'roundtrip')))
        (second/'output/local-quality.json').unlink()
        shutil.rmtree(second/'output/cumulative-clean-replay')
        save(second/'output/case-result.json', {'model_status':'completed', 'stop_reason':'model_finish',
                                              'agent_delivery':delivery})
        row = {'case_id':'case-a', 'round':2, 'workspace':str(second), 'original_hash':prior['original_hash']}
        self.rounds().finalize_row(second, row, [prior])
        self.assertEqual(row['quality']['status'], 'clean')
        self.assertTrue(row['quality']['valid_repair'])
        self.assertEqual(row['quality_history'][0]['quality']['status'], 'rejected')

    def test_independent_validation_uses_delivered_tree_once_and_records_real_local_files(self):
        ws, row = self.candidate(); save(ws/'agent-process-receipt.json', {'exit_code':0})
        config = {'package_sha256':'fixture', 'case_ids':['case-a']}
        self.save_state({'case-a':[row]})
        local = self.rounds(); observations = []
        def builder(final, case, run, config):
            self.assertEqual((final/'work/repo/probe').read_text(), 'candidate\n')
            self.assertTrue((ws/'agent-process-receipt.json').is_file())
            self.assertTrue(run.resolve().is_relative_to(final.resolve()))
            self.assertTrue((final/'input/delivered-source.json').is_file())
            def build(candidate):
                observations.append(candidate)
                out = final/'output/build-02'; out.mkdir()
                (out/'phase').write_text('build'); (out/'build.log').write_text('compiler failure\n')
                raw = {'candidate_hash':candidate, 'status':'build_failed', 'artifacts':[],
                       'log_path':str(out/'build.log'), 'validator':'local_docker_apt_development'}
                save(out/'feedback.json', raw)
                save(out/'launch.json', {'candidate_hash':candidate,'official_environment':False})
                return raw
            return build
        with patch.object(local, 'writer', side_effect=lambda _:contextlib.nullcontext()), \
             patch.object(local, 'frozen', return_value=(config, {'case-a':{}})), \
             patch('tools.evident_eval.controlled_runtime._builder', side_effect=builder):
            first = local.validate_case(self.root, 'case-a')
            second = local.validate_case(self.root, 'case-a')
        self.assertEqual(len(observations), 1)
        self.assertEqual(first, second)
        self.assertTrue(first['validation']['independent_acceptance_after_agent_exit'])
        self.assertEqual(first['validation']['feedback_source'], 'local_development')
        self.assertEqual(local.next_round([first]), 2)

    def test_completed_agent_process_is_recovered_without_second_model_call(self):
        ws, row = self.candidate(); row['status'] = 'running'
        save(ws/'agent-process-receipt.json', {'exit_code':0})
        config = {'package_sha256':'fixture', 'case_ids':['case-a']}
        self.save_state({'case-a':[row]})
        local = self.rounds()
        with patch.object(local, 'writer', side_effect=lambda _:contextlib.nullcontext()), \
             patch.object(local, 'frozen', return_value=(config, {'case-a':{}})), \
             patch('tools.evident_eval.controlled_runtime.run_episode', side_effect=AssertionError('no model replay')):
            recovered = local.run_case(self.root, self.root/'native', 'case-a')
        self.assertEqual(recovered['status'], 'delivered')

    def test_partial_agent_or_build_claim_requires_audit(self):
        ws, row = self.candidate(); config = {'package_sha256':'fixture', 'case_ids':['case-a']}
        local = self.rounds(); row['status'] = 'running'
        self.save_state({'case-a':[row]})
        with patch.object(local, 'writer', side_effect=lambda _:contextlib.nullcontext()), \
             patch.object(local, 'frozen', return_value=(config, {'case-a':{}})):
            with self.assertRaisesRegex(ValueError, 'audit_no_model_replay'):
                local.run_case(self.root, self.root/'native', 'case-a')
            row['status'] = 'delivered'; self.save_state({'case-a':[row]})
            save(ws/'agent-process-receipt.json', {'exit_code':0})
            save(ws/'output/local-build-intent.json', {'existing':'claim'})
            with self.assertRaisesRegex(ValueError, 'audit_no_replay'): local.validate_case(self.root, 'case-a')

    def test_terminal_local_feedback_is_immutable(self):
        _, row = self.candidate(); value = self.feedback(row)
        config = {'package_sha256':'fixture', 'case_ids':['case-a']}
        self.save_state({'case-a':[row]})
        local = self.rounds()
        with patch.object(local, 'writer', side_effect=lambda _:contextlib.nullcontext()), \
             patch.object(local, 'frozen', return_value=(config, {'case-a':{}})):
            local.record_feedback(self.root, value); local.record_feedback(self.root, value)
            with self.assertRaisesRegex(ValueError, 'terminal_local_feedback'):
                local.record_feedback(self.root, {**value, 'elapsed_seconds':999})

    def test_pending_other_case_does_not_block_local_next_round(self):
        cfg = {'package_sha256':'fixture', 'case_ids':['case-a','case-b'], 'source_archive':'unused',
               'pricing_valid_until_utc':'2099-01-01T00:00:00Z'}
        self.save_state({'case-a':[{'round':1, 'status':'delivered',
            'workspace':'previous', 'validation':{'status':'build_failed', 'actionable':True}}],
            'case-b':[{'round':1, 'status':'delivered', 'validation':{'status':'queued'}}]})
        local = self.rounds()
        with patch.object(local, 'writer', side_effect=lambda _:contextlib.nullcontext()), \
             patch.object(local, 'frozen', return_value=(cfg, {'case-a':{},'case-b':{}})), \
             patch('tools.evident_eval.runner.snapshot', return_value=self.root/'agent'), \
             patch.object(platform_rounds, 'prepare_round', return_value={'original_hash':'original','round_start_hash':'prior'}), \
             patch('tools.evident_eval.controlled_runtime.run_episode'), \
             patch.object(local, 'finalize_row', side_effect=lambda ws,row,prior:row.update(status='delivered')):
            row = local.run_case(self.root, self.root/'native', 'case-a')
        self.assertEqual(row['round'], 2)
        self.assertEqual(len(json.loads((self.root/'local-rounds.json').read_text())['cases']['case-b']), 1)

    def test_local_state_cannot_be_reused_for_a_new_agent_or_case_selection(self):
        self.save_state({'case-a':[]})
        for config in [{'package_sha256':'different-package', 'case_ids':['case-a']},
                       {'package_sha256':'fixture', 'case_ids':['case-b']}]:
            with self.subTest(config=config), self.assertRaisesRegex(ValueError, 'state_identity'):
                self.rounds().state(self.root, config)

    def test_future_price_window_fails_before_claiming_a_paid_round(self):
        local=self.rounds(); config={'package_sha256':'fixture','case_ids':['case-a'],
            'pricing_valid_from_utc':'2098-01-01T00:00:00Z','pricing_valid_until_utc':'2099-01-01T00:00:00Z'}
        with patch.object(local,'writer',side_effect=lambda _:contextlib.nullcontext()), \
             patch.object(local,'frozen',return_value=(config,{'case-a':{}})):
            with self.assertRaisesRegex(ValueError,'not_started'):
                local.run_case(self.root,self.root/'native','case-a')
        self.assertFalse((self.root/'local-rounds.json').exists())

    def test_local_source_routes_to_independent_rounds_through_existing_runner(self):
        from tools.evident_eval import controlled_runtime
        save(self.root/'run-config.json', {'controlled_runtime':{'delivery_policy':'after_delivery'},
                                         'validation_source':'local_development'})
        with patch.object(self.rounds(), 'run_cases', return_value=['local independent cases']):
            self.assertEqual(controlled_runtime.run_cases(self.root, self.root, ['case-a']),
                             ['local independent cases'])

    def test_explicit_local_200_authorization_preserves_existing_unknown_reservations(self):
        from tools.evident_eval import controlled_runtime
        from tools.evident_eval.tests.test_controlled_runtime import ControlledRuntime
        (self.root/'authorization').mkdir()
        _, run, _, config = ControlledRuntime().make(self.root/'authorization')
        ledger = pathlib.Path(config['ledger_path'])
        records = [{'id':'prior-unknown', 'status':'unsettled', 'reservation_cny':36.2}]
        save(ledger, {'schema':'evident.budget.v1', 'limit_cny':200, 'records':records})
        baseline_path = pathlib.Path(config['controlled_runtime']['authorization_baseline'])
        baseline = json.loads(baseline_path.read_text()); baseline.update(
            authorization_kind='user-local-rounds-200cny', limit_cny='200',
            ledger_records_start=1, ledger_records_prefix=records,
            reserved_start_cny='36.2', baseline_committed_cny='36.2',
            additional_limit_cny='163.8', additional_budget_scope='remaining_shared_limit')
        save(baseline_path, baseline)
        config.update(budget_cap_cny=200)
        config['controlled_runtime'].update(delivery_policy='after_delivery',
                                            authorization_baseline_sha256=sha(baseline_path))
        actual_path, prefix, limit = controlled_runtime.authorization(config, run)
        self.assertEqual(actual_path, ledger)
        self.assertEqual(prefix, records)
        self.assertEqual(str(limit), '163.8')
        self.assertEqual(json.loads(ledger.read_text())['records'], records)


if __name__ == '__main__': unittest.main()
