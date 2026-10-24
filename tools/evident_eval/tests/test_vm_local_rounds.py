"""Free host-only VM round/selection fixtures; no Agent, VM or network is used."""
import contextlib
import copy
import json
import pathlib
import sys
import tempfile
import types
import unittest
import zipfile
from unittest.mock import patch

from tools.evident_eval import local_rounds as local
from tools.evident_eval import platform_rounds as platform
from tools.evident_eval.source import save, sha
from tools.evident_eval.tests import test_local_rounds as fixtures


class VmLocalRounds(unittest.TestCase):
    rounds = fixtures.LocalRounds.rounds
    save_state = fixtures.LocalRounds.save_state
    feedback = fixtures.LocalRounds.feedback
    success = fixtures.LocalRounds.success

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.config = {'package_sha256':'fixture', 'case_ids':['case-a']}

    def candidate(self, number=1, bad_quality=False):
        root = self.root
        self.root = root/'fixtures'/str(number)
        try:
            ws, row = fixtures.LocalRounds.candidate(self, bad_quality)
        finally:
            self.root = root
        row['round'] = number
        quality = platform.read(row['quality_evidence']['path'])
        quality['round'] = number
        save(row['quality_evidence']['path'], quality)
        row['quality_evidence']['sha256'] = sha(row['quality_evidence']['path'])
        save(ws/'agent-process-receipt.json', {'exit_code':0, 'watchdog_timeout':False,
                                              'cleanup_error':None})
        return ws, row

    def isolated(self):
        return contextlib.ExitStack()

    def host(self, stack):
        stack.enter_context(patch.object(local, 'writer', side_effect=lambda _:contextlib.nullcontext()))
        stack.enter_context(patch.object(local, 'frozen', return_value=(self.config, {'case-a':{}})))

    def test_vm_factory_needs_explicit_vm_config_and_its_validation(self):
        from tools.evident_eval import runner
        archive = self.root/'original.tar'; archive.write_bytes(b'fixture')
        config = {**self.config, 'validation_source':'local_development', 'external_max_rounds':3,
            'max_build_attempts':0, 'source_archive':str(archive), 'source_archive_sha256':sha(archive),
            'build_profiles':{}, 'build_profiles_sha256':platform.digest({}),
            'controlled_runtime':{'delivery_policy':'after_delivery', 'agent_total_seconds':1200,
                                  'feedback_factory':'tools.evident_eval.vm_bridge:from_run'}}
        module = types.ModuleType('tools.evident_eval.vm_bridge')
        def check(value):
            if value['vm_runner'] != {'fixture':'valid'}:
                raise ValueError('vm_configuration_not_frozen')
        module.validate_config = check
        with patch.object(runner, 'evaluation_cases', return_value={'case-a':{}}), \
             patch.object(runner, 'git', return_value='fixture'), \
             patch.object(runner, 'require_freeze'), patch.dict(sys.modules, {module.__name__:module}):
            for vm, valid in [(None,False), ({'fixture':'invalid'},False), ({'fixture':'valid'},True)]:
                value = copy.deepcopy(config)
                if vm is not None: value['vm_runner'] = vm
                save(self.root/'run-config.json', value); save(self.root/'freeze.json', value)
                if valid:
                    self.assertEqual(local.frozen(self.root)[0]['validation_source'], 'local_development')
                else:
                    with self.assertRaises(ValueError): local.frozen(self.root)

    def test_vm_feedback_cannot_skip_guest_binding_verifier(self):
        _, row = self.candidate(); value = self.feedback(row)
        value['validator'] = 'new-vm-independent-v1'
        raw_path = pathlib.Path(value['build_evidence']['path'])
        raw = platform.read(raw_path); raw['validator'] = value['validator']; save(raw_path, raw)
        value['build_evidence']['sha256'] = sha(raw_path)
        exit_path = pathlib.Path(row['workspace'])/'agent-process-receipt.json'
        value['agent_exit_evidence'] = {'path':str(exit_path), 'sha256':sha(exit_path)}
        module = types.ModuleType('tools.evident_eval.vm_bridge')
        def reject(value, row, config): raise ValueError('guest_tree_identity_mismatch')
        module.validate_feedback = reject
        with patch.dict(sys.modules, {module.__name__:module}):
            with self.assertRaisesRegex(ValueError, 'guest_tree_identity_mismatch'):
                local.validate_feedback(row, value)

    def test_disabled_vm_paid_gate_fails_before_claim_or_agent_start(self):
        self.config.update(vm_runner={'execution_enabled':False},
                           pricing_valid_until_utc='2099-01-01T00:00:00Z')
        module = types.ModuleType('tools.evident_eval.vm_authority')
        def gate(config): raise ValueError('vm_paid_execution_disabled')
        module.paid_gate = gate
        with self.isolated() as stack:
            self.host(stack)
            stack.enter_context(patch.dict(sys.modules, {module.__name__:module}))
            stack.enter_context(patch('tools.evident_eval.runner.snapshot',
                                     side_effect=AssertionError('must not prepare Agent')))
            with self.assertRaisesRegex(ValueError, 'vm_paid_execution_disabled'):
                local.run_case(self.root, self.root/'native', 'case-a')
        self.assertFalse((self.root/'local-rounds.json').exists())

    def test_vm_review_required_alone_does_not_add_a_success_gate(self):
        ws, row = self.candidate(); value = self.success(row)
        value['validator'] = 'new-vm-independent-v1'; row['quality_review_required'] = True
        raw_path = pathlib.Path(value['build_evidence']['path']); raw = platform.read(raw_path)
        raw['validator'] = value['validator']; save(raw_path, raw)
        value['build_evidence']['sha256'] = sha(raw_path)
        value['agent_exit_evidence'] = {'path':str(ws/'agent-process-receipt.json'),
                                       'sha256':sha(ws/'agent-process-receipt.json')}
        self.save_state({'case-a':[row]})
        module = types.ModuleType('tools.evident_eval.vm_bridge')
        module.validate_feedback = lambda value, row, config: None
        with self.isolated() as stack:
            self.host(stack); stack.enter_context(patch.dict(sys.modules, {module.__name__:module}))
            result = local.record_feedback(self.root, value)
        self.assertEqual(result['status'], 'succeeded')
        self.assertIsNone(local.next_round([result]))

    def test_vm_config_rejects_generic_feedback_instead_of_bypassing_guest_proof(self):
        _, row = self.candidate(); self.save_state({'case-a':[row]})
        self.config['vm_runner'] = {'fixture':'valid'}
        value = self.feedback(row)
        with self.isolated() as stack:
            self.host(stack)
            with self.assertRaisesRegex(ValueError, 'vm_builder_validator_required'):
                local.record_feedback(self.root, value)

    def test_vm_build_cannot_promote_incomplete_guest_log_to_complete(self):
        _, row = self.candidate(); self.save_state({'case-a':[row]})
        self.config['vm_runner'] = {'fixture':'valid'}
        module = types.ModuleType('tools.evident_eval.vm_bridge')
        module.validate_feedback = lambda value, row, config: None
        def factory(final, case, run, config):
            def build(candidate):
                out = final/'output/vm-build'; out.mkdir()
                log = out/'build.log'; log.write_text('interrupted partial fixture log')
                raw = {'candidate_hash':candidate, 'status':'environment_error',
                    'validator':'new-vm-independent-v1', 'log_path':str(log),
                    'log_complete':False, 'phase':'unknown', 'artifacts':[]}
                save(out/'feedback.json', raw)
                save(out/'launch.json', {'candidate_hash':candidate,'official_environment':False})
                return raw
            return build
        with self.isolated() as stack:
            self.host(stack); stack.enter_context(patch.dict(sys.modules, {module.__name__:module}))
            stack.enter_context(patch('tools.evident_eval.controlled_runtime._builder', side_effect=factory))
            with self.assertRaisesRegex(ValueError, 'complete_bound_local_log_required'):
                local.validate_case(self.root, 'case-a')

    def test_vm_validation_honors_artifact_subdirectory_and_exit_evidence(self):
        ws, row = self.candidate(); self.save_state({'case-a':[row]})
        self.config['vm_runner'] = {'fixture':'valid'}
        module = types.ModuleType('tools.evident_eval.vm_bridge')
        module.validate_feedback = lambda value, row, config: None
        def factory(final, case, run, config):
            def build(candidate):
                out = final/'output/vm-build'; out.mkdir()
                artifact = out/'artifacts/candidate.deb'; artifact.parent.mkdir()
                artifact.write_bytes(b'actual fixture artifact')
                log = out/'build.log'; log.write_text('complete VM fixture log\n')
                raw = {'candidate_hash':candidate, 'status':'success', 'validator':'new-vm-independent-v1',
                    'log_path':str(log), 'log_complete':True, 'phase':'build', 'artifact_dir':str(artifact.parent),
                    'artifacts':[{'name':artifact.name,'bytes':artifact.stat().st_size,'sha256':sha(artifact)}]}
                save(out/'feedback.json', raw)
                save(out/'launch.json', {'candidate_hash':candidate,'official_environment':False})
                return raw
            return build
        with self.isolated() as stack:
            self.host(stack)
            stack.enter_context(patch.dict(sys.modules, {module.__name__:module}))
            stack.enter_context(patch('tools.evident_eval.controlled_runtime._builder', side_effect=factory))
            result = local.validate_case(self.root, 'case-a')
        self.assertEqual(result['status'], 'succeeded')
        self.assertEqual(pathlib.Path(result['validation']['artifact_dir']).name, 'artifacts')
        self.assertEqual(result['validation']['agent_exit_evidence']['sha256'], sha(ws/'agent-process-receipt.json'))

    def test_selection_prefers_earliest_pass_even_if_a_later_candidate_exists(self):
        _, first = self.candidate(1); first.update(validation=self.success(first), status='succeeded')
        _, second = self.candidate(2)
        self.save_state({'case-a':[first,second]})
        with self.isolated() as stack:
            self.host(stack); result = local.select_final(self.root)
        self.assertEqual(result['candidates']['case-a']['round'], 1)
        self.assertEqual(result['candidates']['case-a']['reason'], 'earliest_legal_local_pass')
        self.assertFalse((self.root/'final-upload-intent.json').exists())

    def test_selection_uses_last_legal_candidate_and_omits_rejected_candidate(self):
        _, first = self.candidate(1)
        _, last = self.candidate(3)
        _, rejected = self.candidate(2, bad_quality=True)
        self.save_state({'case-a':[first,rejected,last]})
        with self.isolated() as stack:
            self.host(stack); result = local.select_final(self.root)
        self.assertEqual(result['candidates']['case-a']['round'], 3)
        self.assertEqual(result['candidates']['case-a']['reason'], 'last_legal_candidate')

    def test_no_legal_candidate_creates_no_upload_package(self):
        _, rejected = self.candidate(bad_quality=True)
        self.save_state({'case-a':[rejected]})
        with self.isolated() as stack:
            self.host(stack); result = local.prepare_final_upload(self.root)
        self.assertEqual(result['state'], 'no_legal_candidates')
        self.assertFalse(list(self.root.glob('*.zip')))

    def test_explicit_vm_recovery_collects_old_attempt_without_second_build(self):
        ws,row=self.candidate(); self.config['vm_runner']={'fixture':'valid'}
        self.save_state({'case-a':[row]}); value=self.feedback(row)
        value.update(validator='new-vm-independent-v1',log_complete=True,
                     artifact_dir=str(pathlib.Path(value['log_path']).parent))
        raw_path=pathlib.Path(value['build_evidence']['path']); raw=platform.read(raw_path)
        raw['validator']=value['validator']; save(raw_path,raw)
        value['build_evidence']['sha256']=sha(raw_path)
        exit_ref={'path':str(ws/'agent-process-receipt.json'),'sha256':sha(ws/'agent-process-receipt.json')}
        value['agent_exit_evidence']=exit_ref
        value.pop('quality'); value.pop('quality_evidence')
        save(ws/'output/local-build-intent.json',{'feedback_source':local.SOURCE,'case_id':'case-a','round':1,
            'dsc_sha256':row['delivery']['dsc_sha256'],
            'candidate_hash':row['delivery']['roundtrip_inventory_sha256'],'agent_exit_evidence':exit_ref})
        module=types.ModuleType('tools.evident_eval.vm_bridge')
        module.validate_feedback=lambda value,row,config:None
        module.recover_from_run=lambda *args:value
        with self.isolated() as stack:
            self.host(stack); stack.enter_context(patch.dict(sys.modules,{module.__name__:module}))
            stack.enter_context(patch('tools.evident_eval.controlled_runtime._builder',
                                     side_effect=AssertionError('must not launch a second build')))
            result=local.validate_case(self.root,'case-a',recover=True)
        self.assertEqual(result['validation']['status'],'build_failed')
        self.assertTrue((ws/'output/local-build-feedback.json').is_file())

    def test_final_bundle_reuses_exact_dsc_and_rejects_changed_source(self):
        ws, row = self.candidate(); self.save_state({'case-a':[row]})
        with self.isolated() as stack:
            self.host(stack)
            first = local.prepare_final_upload(self.root)
            second = local.prepare_final_upload(self.root)
            self.assertEqual(first, second)
            with zipfile.ZipFile(first['path']) as archive:
                self.assertEqual(archive.read('cases/case-a/worktree/input/candidate.dsc'),
                                 b'offline fixture source identity')
            (ws/'output/agent-delivery/source.tar').write_bytes(b'changed')
            with self.assertRaises(ValueError): local.prepare_final_upload(self.root)

    def test_selection_is_immutable_and_stale_round_state_cannot_reuse_bundle(self):
        _, row = self.candidate(); self.save_state({'case-a':[row]})
        with self.isolated() as stack:
            self.host(stack); local.select_final(self.root)
            changed = copy.deepcopy(row); changed['reason'] = 'new evidence'
            self.save_state({'case-a':[changed]})
            with self.assertRaisesRegex(ValueError, 'final_selection_state_changed'):
                local.prepare_final_upload(self.root)

    def test_running_episode_blocks_selection(self):
        _, row = self.candidate(); row['status'] = 'running'; self.save_state({'case-a':[row]})
        with self.isolated() as stack:
            self.host(stack)
            with self.assertRaisesRegex(ValueError, 'running'):
                local.select_final(self.root)

    def test_reconciliation_and_raw_official_terminal_are_separate_and_bound(self):
        _, row = self.candidate(); self.save_state({'case-a':[row]})
        evidence = self.root/'official-observation.txt'; evidence.write_text('synthetic official receipt fixture')
        with self.isolated() as stack:
            self.host(stack); intent = local.prepare_final_upload(self.root)
            reconcile = {'upload_id':intent['upload_id'], 'bundle_sha256':intent['sha256'],
                'task_id':'DV-fixture', 'case_ids':['case-a'], 'source_url':
                'https://matrix.cstcloud.cn/build-bench/development-validation-run.html?run=DV-fixture',
                'evidence':[{'path':str(evidence),'sha256':sha(evidence)}]}
            local.record_final_reconciliation(self.root, reconcile)
            self.assertFalse((self.root/'final-official-terminal').exists())
            terminal = {**reconcile, 'case_id':'case-a', 'status':'build_failed',
                        'dsc_sha256':row['delivery']['dsc_sha256'], 'raw_status':'original fixture failure'}
            local.record_final_terminal(self.root, terminal)
            with self.assertRaises(ValueError):
                local.record_final_terminal(self.root, {**terminal,'dsc_sha256':'wrong'})
        self.assertEqual(platform.read(self.root/'final-upload-reconciliation.json'), reconcile)
        self.assertEqual(platform.read(self.root/'final-official-terminal/case-a.json'), terminal)
        self.assertEqual(platform.read(self.root/'local-rounds.json')['cases']['case-a'][0]['status'], 'delivered')


if __name__ == '__main__': unittest.main()
