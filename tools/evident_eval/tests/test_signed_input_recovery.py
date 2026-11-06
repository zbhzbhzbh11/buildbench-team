from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch

from tools.evident_eval import case_batch as b, case_catalog as c, validation_rounds as rounds
from tools.evident_eval.tests.test_validation_rounds import config


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        cfg = config(self.root, mode='official')
        cfg['agent']['zip'] = {'sha256': 'a'*64}
        materials = {}
        for key in ('source_archive','case_metadata','initial_log'):
            path = self.root/key
            path.write_text(key)
            materials[key] = b.ref(path)
        cfg['cases'][0].update(original_sha256=materials['source_archive']['sha256'], input_materials=materials)
        native = self.root/'native.py'
        overlay = self.root/'overlay.py'
        native.write_text('# frozen')
        overlay.write_text('# reviewed')
        cfg['hosted_rounds'] = {'native_module': b.ref(native)}
        self.batch = rounds.RoundBatch.create(self.root/'batch', cfg)
        row = self.batch.case('case-00')
        row['rounds'] = [dict(round=1, candidate=None, feedback=None, validations=[], agent_receipt=None)]
        self.request = self.batch.request(row,'agent')
        row.update(state='waiting', reason='Agent_running_or_unknown')
        row['rounds'][0]['agent_request'] = self.request
        self.batch.persist(row)
        self.task = self.batch.task_directory(self.request)
        b.once(self.task/'intent.json',self.request)
        b.once(self.task/'hosted-intent.json',self.request)
        self.workspace = self.task/'workspace'
        self.workspace.mkdir()
        (self.workspace/'original-evidence').write_text('preserve')
        self.attempt = self.task/'preparation-attempts/0002'
        self.stage = self.root/'native-stages'/self.request['task_id']
        self.stage.parent.mkdir()
        self.records = {}
        authority = SimpleNamespace(_stages=self.stage.parent, _identity=lambda request:{'request_sha256':c.digest(request)},
            _budget=SimpleNamespace(runner_records=lambda:self.records), tariff_activation_guard=self.authority_guard)
        self.executor = SimpleNamespace(authority=authority, execute=Mock(side_effect=self.execute))
        self.driver = SimpleNamespace(config=cfg, native_module=SimpleNamespace(__file__=str(native),
            _signed_dsc_overlay_path=str(overlay)), executor=self.executor, _finish=Mock())
        vm = SimpleNamespace(backend=SimpleNamespace(validate_binding=lambda operation:self.driver), _start_gate=Mock())
        self.result = dict(state='completed', task_id=self.request['task_id'], binding=c.digest(self.request),
            actual_Agent_executed=True, delivery_status='unchanged', model_request_states=[])
        self.runtime = SimpleNamespace(config=cfg, simulation=False, backend=vm,
            admit_agent=Mock(return_value={'allowed':True}),
            observe_agent=Mock(return_value=dict(state='completed', result=self.result)))
        self.deployment = dict(schema='buildbench-signed-input-deployment-v1', explicit_human_approval=True,
            scope='same_frozen_r1_signed_input_preparation', experiment_id=cfg['experiment_id'],
            freeze_sha256=self.batch.sha, config_sha256=c.digest(cfg), agent_zip_sha256=cfg['agent']['zip']['sha256'],
            budget_sha256=c.digest(cfg['budget']), original_native_module=b.ref(native),
            modules={'overlay': b.ref(overlay)}, case_ids=['case-00'])
        self.deployment_path = self.root/'deployment.json'
        b.once(self.deployment_path,self.deployment)
        self.proof = dict(schema='buildbench-signed-input-recovery-authorization-v1', explicit_human_approval=True,
            experiment_id=cfg['experiment_id'], freeze_sha256=self.batch.sha, config_sha256=c.digest(cfg),
            case_id='case-00', round=1, task_id=self.request['task_id'], request_sha256=c.digest(self.request),
            input_materials=materials, agent_zip_sha256=cfg['agent']['zip']['sha256'], budget_sha256=c.digest(cfg['budget']),
            original_native_module=b.ref(native), replacement_native_module=b.ref(overlay),
            expected_source_tree_sha256='c'*64, deployment=b.ref(self.deployment_path),
            stage_intent=b.ref(self.task/'intent.json'), hosted_intent=b.ref(self.task/'hosted-intent.json'))
        self.proof_path = self.root/'proof.json'
        b.once(self.proof_path,self.proof)
        self.prepared_source_tree_sha256 = 'c'*64

    @contextmanager
    def authority_guard(self):
        yield

    def execute(self, request, workspace):
        self.assertEqual(request,self.request)
        self.assertEqual(workspace,self.attempt/'workspace')
        self.stage.mkdir()
        return self.result

    def prepare(self, cfg, request, directory, native):
        self.assertEqual(request,self.request)
        self.assertEqual(directory,self.attempt)
        b.once(directory/'workspace/output/hosted-round-preparation.json',{'request':c.digest(request)})
        return {'request_sha256':c.digest(request)}

    def recover(self, action='prepare'):
        from tools.evident_eval import signed_input_recovery as recovery
        with patch.object(recovery,'prepare_workspace',side_effect=self.prepare), patch.object(recovery,'verify_workspace',
                return_value=({'request_sha256':c.digest(self.request),
                               'source_tree_sha256':self.prepared_source_tree_sha256},{})):
            return recovery.recover_prelaunch(self.batch,self.runtime,self.driver,self.request,b.ref(self.proof_path),action=action)

    def test_separate_preparation_and_same_stage_once(self):
        before = (self.task/'intent.json').read_bytes()
        self.assertEqual(self.recover()['state'],'prepared')
        self.assertEqual(self.recover()['state'],'prepared')
        self.executor.execute.assert_not_called()
        self.assertEqual(self.recover('dispatch')['state'],'completed')
        self.assertEqual(self.recover('dispatch')['state'],'completed')
        self.executor.execute.assert_called_once()
        self.assertEqual((self.task/'intent.json').read_bytes(),before)
        self.assertEqual((self.workspace/'original-evidence').read_text(),'preserve')
        row = self.batch.case('case-00')
        self.assertEqual(row['state'],'unchanged')
        self.assertEqual(len(row['rounds']),1)
        self.assertEqual(row['rounds'][0]['agent_receipt'],b.ref(self.attempt/'receipt.json'))

    def test_original_gateway_or_fee_intent_blocks_preparation(self):
        self.records['fixture'] = {'status':'canceled','intent':{'stage_sha256':c.digest(self.request)}}
        with self.assertRaisesRegex(ValueError,'prior_gateway_or_model_intent'):
            self.recover()
        self.assertFalse(self.attempt.exists())
        self.executor.execute.assert_not_called()

    def test_original_process_evidence_blocks_preparation_and_is_untouched(self):
        original = self.workspace/'output/process-intent.json'
        b.once(original,{'task_id':self.request['task_id']})
        original_ref = b.ref(original)
        with self.assertRaisesRegex(ValueError,'original_stage_not_prelaunch'):
            self.recover()
        self.assertEqual(b.ref(original),original_ref)
        self.assertFalse(self.attempt.exists())
        self.executor.execute.assert_not_called()

    def test_crash_after_gateway_start_observes_only(self):
        self.recover()
        def crash(request, workspace):
            self.stage.mkdir()
            raise KeyboardInterrupt('fixture')
        self.executor.execute.side_effect = crash
        with self.assertRaises(KeyboardInterrupt):
            self.recover('dispatch')
        self.runtime.observe_agent.return_value = {'state':'unknown','reason':'fixture'}
        self.assertEqual(self.recover('dispatch')['state'],'unknown')
        self.executor.execute.assert_called_once()

    def test_host_only_dispatch_intent_can_resume_after_exact_no_launch_proof(self):
        self.recover()
        self.executor.execute.side_effect = KeyboardInterrupt('before gateway')
        with self.assertRaises(KeyboardInterrupt):
            self.recover('dispatch')
        self.assertEqual(self.recover('observe')['state'],'dispatch_intent_unlaunched')
        self.runtime.observe_agent.assert_not_called()
        self.executor.execute.side_effect = self.execute
        self.assertEqual(self.recover('dispatch')['state'],'completed')
        self.assertTrue(self.stage.is_dir())

    def test_recovered_candidate_is_archived_with_the_original_request(self):
        candidate_archive = self.root/'fixture-candidate.tar'
        candidate_archive.write_bytes(b'fixture candidate')
        self.result.update(delivery_status='candidate_saved', candidate=dict(origin='this_experiment', net_modified=True,
            case_id='case-00', round=1, tree_sha256='b'*64, archive=b.ref(candidate_archive)))
        self.recover()
        self.assertEqual(self.recover('dispatch')['delivery_status'],'candidate_saved')
        row = self.batch.case('case-00')
        self.assertEqual(row['next_route'],'official')
        self.assertEqual(row['state'],'validation')
        self.assertEqual(row['rounds'][0]['agent_request'],self.request)
        archived = c.check_ref(row['rounds'][0]['candidate']['archive'],self.batch.config['allowed_roots'])
        self.assertEqual(archived.read_bytes(),candidate_archive.read_bytes())

    def test_observing_selected_r1_does_not_rewrite_later_r2_state(self):
        self.recover()
        result = self.recover('dispatch')
        row = self.batch.case('case-00')
        row['rounds'].append({'round':2,'existing_r2_evidence':'must remain'})
        self.batch.persist(row)
        state = self.batch.folder('case-00')/'state.json'
        original = state.read_bytes()
        self.assertEqual(self.recover('observe'),result)
        self.assertEqual(state.read_bytes(),original)
        self.executor.execute.assert_called_once()

    def test_changed_reviewed_overlay_rejects_before_creating_attempt(self):
        Path(self.driver.native_module._signed_dsc_overlay_path).write_text('# tampered')
        with self.assertRaisesRegex(ValueError,'authorization_identity_changed'):
            self.recover()
        self.assertFalse(self.attempt.exists())

    def test_deployment_bytes_must_match_the_proof_reference(self):
        self.deployment_path.write_bytes(c.encoded({**self.deployment,'explicit_human_approval':False}))
        with self.assertRaisesRegex(ValueError,'material_identity_mismatch'):
            self.recover()
        self.assertFalse(self.attempt.exists())

    def test_deployment_scope_and_case_are_checked_even_with_a_matching_reference(self):
        for change in ({'scope':'observe_only'}, {'case_ids':['unrelated-case']}):
            with self.subTest(change=change):
                self.deployment_path.write_bytes(c.encoded({**self.deployment,**change}))
                self.proof_path.write_bytes(c.encoded({**self.proof,'deployment':b.ref(self.deployment_path)}))
                with self.assertRaisesRegex(ValueError,'deployment_scope_or_identity_changed'):
                    self.recover()
                self.assertFalse(self.attempt.exists())

    def test_dispatch_rejects_tree_different_from_offline_approved_source(self):
        self.recover()
        self.prepared_source_tree_sha256 = 'd'*64
        with self.assertRaisesRegex(ValueError,'prepared_source_tree_changed'):
            self.recover('dispatch')
        self.assertFalse((self.attempt/'dispatch-intent.json').exists())
        self.executor.execute.assert_not_called()

    def test_gate_refusal_preserves_sealed_attempt_without_dispatch_intent(self):
        self.recover()
        self.runtime.admit_agent.return_value = {'allowed':False,'reason':'offpeak boundary'}
        self.assertEqual(self.recover('dispatch')['reason'],'offpeak boundary')
        self.assertFalse((self.attempt/'dispatch-intent.json').exists())
        self.executor.execute.assert_not_called()

    def test_original_terminal_receipt_is_preserved_as_attempt_one(self):
        original = {**self.result,'actual_Agent_executed':False,'delivery_status':'input_blocked'}
        b.once(self.task/'hosted-result.json',original)
        b.once(self.task/'receipt.json',{'binding':c.digest(self.request),'result':original})
        old_ref = b.ref(self.task/'receipt.json')
        row = self.batch.case('case-00')
        row['state'] = 'input_blocked'
        row['rounds'][0].update(actual_Agent_executed=False,agent_receipt=old_ref)
        self.batch.persist(row)
        self.recover()
        self.assertEqual(self.recover('dispatch')['state'],'completed')
        self.assertEqual(b.ref(self.task/'receipt.json'),old_ref)
        old_state = c.read(self.attempt/'original-state.json')
        self.assertEqual(old_state['rounds'][0]['agent_receipt'],old_ref)


if __name__ == '__main__':
    unittest.main()
