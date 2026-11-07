"""Prepared first-dispatch recovery fixtures; no network, model, build or subprocess."""
from contextlib import contextmanager
import copy
import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tools.evident_eval import case_batch as b, case_catalog as c, validation_rounds as rounds
from tools.evident_eval.tests.test_validation_rounds import config
from tools.evident_eval import hosted_prepared_recovery as m


class PreparedRecoveryTest(unittest.TestCase):
    def setUp(self):
        directory=os.getenv('BB_PREPARED_RECOVERY_TEST_TMPDIR')
        if os.name=='nt' and directory is None:
            directory='D:/竞赛/build-bench/测试结果/runner200-local-admission-recovery-20261107/tests/scratch'
        if directory:Path(directory).mkdir(parents=True,exist_ok=True)
        self.tmp=tempfile.TemporaryDirectory(dir=directory);self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        for target in ('subprocess.run','subprocess.Popen','socket.create_connection'):
            guard=patch(target,side_effect=AssertionError('external execution forbidden'));guard.start();self.addCleanup(guard.stop)
        cfg=config(self.root,mode='official');cfg['allowed_roots'].append(str(Path(m.__file__).resolve().parent));cfg['agent']={'zip':{'sha256':'a'*64}}
        cfg['model']={'fixture':'no model'};cfg['budget']={'fixture':'no money'}
        native=self.root/'native.py';native.write_text('# sealed fixture native')
        factory=self.root/'factory.py';factory.write_text('# sealed fixture factory')
        cfg.update(hosted_rounds={'native_module':b.ref(native)},runtime_factory={**b.ref(factory),'callable':'create_runtime'})
        materials={}
        for role in ('source_archive','case_metadata','initial_log'):
            path=self.root/role;path.write_text(role);materials[role]=b.ref(path)
        cfg['cases'][0].update(original_sha256=materials['source_archive']['sha256'],input_materials=materials)
        self.batch=rounds.RoundBatch.create(self.root/'batch',cfg)
        row=self.batch.case('case-00');row['rounds']=[dict(round=1,candidate=None,feedback=None,validations=[],agent_request=None,agent_receipt=None)]
        self.request=self.batch.request(row,'agent');row['rounds'][0]['agent_request']=self.request
        row.update(state='blocked',reason='runner_same_account_balance_unavailable');self.batch.persist(row)
        self.task=self.batch.task_directory(self.request);b.once(self.task/'intent.json',self.request);b.once(self.task/'hosted-intent.json',self.request)
        self.workspace=self.task/'workspace';output=self.workspace/'output';output.mkdir(parents=True)
        self.prepared=dict(status='prepared',case_id='case-00',task_id=self.request['task_id'],round=1,
            request_sha256=c.digest(self.request),source_archive_sha256=self.request['original_sha256'],source_tree_sha256='b'*64,
            input_candidate_sha256=self.request['input_candidate_sha256'],workspace=str(self.workspace))
        b.once(output/'native-preparation.json',self.prepared)
        b.once(output/'native-baseline.json',dict(preparation=self.prepared,source={}))
        seal=dict(schema='buildbench-hosted-native-round-v1',request_sha256=c.digest(self.request),
            native_preparation=b.ref(output/'native-preparation.json'),native_baseline=b.ref(output/'native-baseline.json'))
        b.once(output/'hosted-round-preparation.json',seal);b.once(self.task/'hosted-preparation.json',self.prepared)
        self.original=self.write('original-state.json',row)
        self.predecessor=self.root/'predecessor';self.predecessor.mkdir()
        self.collection=self.write('collection.json',dict(single_dispatcher_lock=str(self.root/'global.lock'),partitions=[dict(root=str(self.batch.root))]))
        review=self.write('runtime-review.json',dict(schema='buildbench-runner200-isolation-runtime-source-v2'))
        self.proof=dict(schema=m.APPROVAL_SCHEMA,scope='same_prepared_R1_first_dispatch',explicit_human_approval=True,
            experiment_id=cfg['experiment_id'],freeze_sha256=self.batch.sha,config_sha256=c.digest(cfg),case_id='case-00',round=1,
            task_id=self.request['task_id'],request_sha256=c.digest(self.request),agent_zip_sha256=cfg['agent']['zip']['sha256'],
            model_sha256=c.digest(cfg['model']),budget_sha256=c.digest(cfg['budget']),input_materials=materials,
            runtime_factory=cfg['runtime_factory'],native_module=cfg['hosted_rounds']['native_module'],runtime_review=review,
            recovery_module=b.ref(Path(m.__file__).resolve()),original_state=self.original,
            stage_intent=b.ref(self.task/'intent.json'),hosted_intent=b.ref(self.task/'hosted-intent.json'),
            hosted_preparation=b.ref(self.task/'hosted-preparation.json'),preparation_seal=b.ref(output/'hosted-round-preparation.json'),
            native_preparation=seal['native_preparation'],native_baseline=seal['native_baseline'],source_tree_sha256='b'*64,
            collection=self.collection,predecessor_batch=str(self.predecessor))
        self.proof_ref=self.write('approval.json',self.proof)
        self.stage=self.root/'native-stages'/self.request['task_id'];self.stage.parent.mkdir()
        self.records={}
        self.authority=SimpleNamespace(_stages=self.stage.parent,_identity=lambda request:{'request_sha256':c.digest(request)},
            _budget=SimpleNamespace(runner_records=lambda:self.records),tariff_activation_guard=self.native_guard)
        self.executor=SimpleNamespace(authority=self.authority,execute=Mock(side_effect=self.execute))
        self.driver=SimpleNamespace(config=cfg,native_module=SimpleNamespace(__file__=str(native)),executor=self.executor,
            _finish=Mock(side_effect=self.finish))
        self.result=dict(state='completed',task_id=self.request['task_id'],binding=c.digest(self.request),exit_code=0,
            actual_Agent_executed=True,delivery_status='unchanged',model_request_states=['settled'],candidate=None)
        vm=SimpleNamespace(backend=SimpleNamespace(validate_binding=lambda operation:self.driver),_start_gate=Mock())
        self.runtime=SimpleNamespace(config=cfg,simulation=False,backend=vm,admit_agent=Mock(return_value={'allowed':True}),
            observe_agent=Mock(side_effect=self.observe))
        self.verify=patch.object(m,'verify_workspace',return_value=(self.prepared,{}));self.verify.start();self.addCleanup(self.verify.stop)

    def write(self,name,value):
        path=self.root/name;b.once(path,value);return b.ref(path)

    @contextmanager
    def native_guard(self):
        yield

    def execute(self,request,workspace):
        self.assertEqual(request,self.request);self.assertEqual(workspace,self.workspace)
        self.stage.mkdir();b.once(self.stage/'stage.json',{'fixture':True})
        b.once(workspace/'output/process-intent.json',{'task_id':request['task_id'],'request_sha256':c.digest(request)})
        b.once(workspace/'output/process-exit.json',{'task_id':request['task_id'],'request_sha256':c.digest(request),'exit_code':0})
        return self.result

    def finish(self,request,task,observed):
        self.assertEqual(observed,self.result);b.once(task/'hosted-result.json',self.result);return self.result

    def observe(self,request,task):
        path=task/'hosted-result.json'
        return dict(state='completed',result=c.read(path)) if path.exists() else dict(state='unknown',reason='fixture_uncertain')

    def recover(self,action='dispatch'):
        return m.RecoverPreparedUnstarted(self.batch,self.proof_ref).run(self.runtime,self.driver,action=action)

    def test_plan_is_readonly_and_completed_recovery_is_idempotent_same_r1(self):
        original_intent=(self.task/'intent.json').read_bytes();old_state=c.read(self.original['path'])
        self.assertEqual(self.recover('plan')['state'],'prepared_unstarted')
        self.assertFalse((self.task/'prepared-unstarted-recovery').exists());self.executor.execute.assert_not_called()
        result=self.recover();self.assertEqual(result['state'],'completed')
        row=self.batch.case('case-00');self.assertEqual(row['state'],'unchanged');self.assertEqual(len(row['rounds']),1)
        self.assertEqual(row['rounds'][0]['agent_request'],self.request)
        state_bytes=(self.batch.folder('case-00')/'state.json').read_bytes()
        self.assertEqual(self.recover(),result);self.executor.execute.assert_called_once()
        self.assertEqual((self.task/'intent.json').read_bytes(),original_intent)
        self.assertEqual((self.batch.folder('case-00')/'state.json').read_bytes(),state_bytes)
        saved=c.read(self.task/'prepared-unstarted-recovery/original-state.json');self.assertEqual(saved,old_state)

    def test_exact_historical_admission_prefix_is_recognized_without_rewriting_snapshot(self):
        row=self.batch.case('case-00')
        row['reason']='Agent_admission:runner_same_account_balance_unavailable'
        self.batch.persist(row)
        self.proof['original_state']=self.write('prefixed-original-state.json',row)
        self.proof_ref=self.write('prefixed-approval.json',self.proof)
        self.assertEqual(self.recover()['state'],'completed')
        saved=c.read(self.task/'prepared-unstarted-recovery/original-state.json')
        self.assertEqual(saved['reason'],row['reason'])

    def test_shared_scheduler_wait_reuses_same_prepared_attempt_after_service_returns(self):
        row=self.batch.case('case-00')
        wait=self.write('shared-wait.json',dict(schema='buildbench-shared-admission-state-v1',
            status='waiting_for_account',gate=dict(wait_scope='shared_account'),context=dict(
                case_id='case-00',task_id=self.request['task_id'],request_sha256=c.digest(self.request))))
        row.update(state='waiting',reason='shared_admission_wait',shared_admission_wait=wait)
        self.batch.persist(row)
        self.proof.update(original_state=self.write('original-shared-wait.json',row),shared_admission_wait=wait)
        self.proof_ref=self.write('shared-wait-approval.json',self.proof)
        self.assertEqual(self.recover()['state'],'completed')
        self.assertEqual(len(self.batch.case('case-00')['rounds']),1)
        self.executor.execute.assert_called_once()

    def test_hash_bound_collection_can_name_other_partition_writer_outside_input_roots(self):
        sibling=self.root.parent/(self.root.name+'-other-partition')
        collection=c.read(self.collection['path']);collection['partitions'].append(dict(root=str(sibling)))
        path=self.root/'collection-with-other.json';path.write_bytes(c.encoded(collection))
        proof={**self.proof,'collection':b.ref(path)};approval=self.root/'shared-approval.json';approval.write_bytes(c.encoded(proof))
        operator=m.RecoverPreparedUnstarted(self.batch,b.ref(approval))
        self.assertIn(sibling,operator.writers)
        self.assertNotIn(str(sibling),operator.roots)

    def test_active_global_lock_refuses_without_task_mutation(self):
        held=threading.Event();release=threading.Event()
        def holder():
            with m.host_lock(self.root/'global.lock'):
                held.set();release.wait(5)
        thread=threading.Thread(target=holder);thread.start();self.assertTrue(held.wait(2))
        try:
            with self.assertRaisesRegex(ValueError,'host_writer_active'):self.recover()
        finally:release.set();thread.join(2)
        self.executor.execute.assert_not_called();self.assertFalse((self.task/'prepared-unstarted-recovery').exists())

    def test_admission_unavailable_and_insufficient_keep_exact_reasons_and_block(self):
        before=(self.batch.folder('case-00')/'state.json').read_bytes()
        for reason in ('runner_same_account_balance_unavailable','runner_unreflected_account_commitments_exceed_cash'):
            self.runtime.admit_agent.return_value=dict(allowed=False,reason=reason)
            result=self.recover();self.assertEqual(result['state'],'waiting');self.assertEqual(result['reason'],reason)
            self.assertEqual((self.batch.folder('case-00')/'state.json').read_bytes(),before)
        self.executor.execute.assert_not_called();self.runtime.backend._start_gate.assert_not_called()

    def test_shared_balance_wait_metadata_survives_gate_and_session_errors(self):
        metadata=dict(code='balance_unavailable',retryable=True,retry_after_seconds=60,
            wait_scope='shared_account',diagnostic_ref={'fixture':'diagnostic'})
        self.runtime.admit_agent.return_value=dict(allowed=False,reason='balance unavailable',**metadata)
        result=self.recover()
        for key,value in metadata.items():self.assertEqual(result[key],value)
        self.assertEqual(result['admission'],self.runtime.admit_agent.return_value)
        error=ValueError('session balance unavailable')
        for key,value in metadata.items():setattr(error,key,value)
        self.runtime.admit_agent.return_value={'allowed':True}
        self.executor.execute.side_effect=error
        result=self.recover()
        for key,value in metadata.items():self.assertEqual(result[key],value)
        self.assertEqual(self.batch.case('case-00')['state'],'blocked')

    def test_marker_interruption_before_first_execute_resumes_only_after_zero_proof(self):
        self.runtime.backend._start_gate.side_effect=KeyboardInterrupt('before execute')
        with self.assertRaises(KeyboardInterrupt):self.recover()
        self.executor.execute.assert_not_called()
        self.runtime.backend._start_gate.side_effect=None
        self.assertEqual(self.recover()['state'],'completed');self.executor.execute.assert_called_once()

    def test_existing_process_native_stage_or_any_native_intent_never_executes(self):
        for evidence in ('process','stage','canceled_intent'):
            with self.subTest(evidence=evidence):
                process=self.workspace/'output/process-intent.json'
                if evidence=='process':b.once(process,{'fixture':'incomplete process'})
                if evidence=='stage':self.stage.mkdir()
                if evidence=='canceled_intent':self.records['x']=dict(status='canceled',intent=dict(stage_sha256=c.digest(self.request)))
                result=self.recover();self.assertIn(result['state'],('observe_only','unknown'))
                self.executor.execute.assert_not_called()
                if process.exists():process.unlink()
                if self.stage.exists():self.stage.rmdir()
                self.records.clear()

    def test_error_after_native_stage_or_uncertain_receipt_never_reexecutes(self):
        def uncertain(request,workspace):
            self.stage.mkdir();raise RuntimeError('response was not received')
        self.executor.execute.side_effect=uncertain
        self.assertIn(self.recover()['state'],('observe_only','unknown'))
        self.assertIn(self.recover()['state'],('observe_only','unknown'))
        self.executor.execute.assert_called_once();self.assertEqual(self.batch.case('case-00')['state'],'blocked')

    def test_wrong_identity_or_changed_approval_source_blocks_before_dispatch(self):
        for update in (dict(case_id='wrong'),dict(task_id='0'*32),dict(round=2),dict(recovery_module={**self.proof['recovery_module'],'sha256':'0'*64})):
            with self.subTest(update=update):
                path=self.root/'bad-approval.json';path.write_bytes(c.encoded({**self.proof,**update}))
                with self.assertRaises(ValueError):m.RecoverPreparedUnstarted(self.batch,b.ref(path)).run(self.runtime,self.driver)
                self.executor.execute.assert_not_called()
        self.assertFalse((self.task/'prepared-unstarted-recovery').exists())

    def test_STOP_and_changed_prepared_tree_block_first_execution(self):
        stop=self.batch.root/'STOP';stop.write_text('preserve')
        with self.assertRaisesRegex(ValueError,'STOP'):self.recover()
        stop.unlink();self.prepared={**self.prepared,'source_tree_sha256':'c'*64}
        m.verify_workspace.return_value=(self.prepared,{})
        with self.assertRaisesRegex(ValueError,'tree'):self.recover()
        self.executor.execute.assert_not_called()

    def test_existing_result_receipt_mismatch_is_never_replayed(self):
        self.recover();receipt=self.task/'receipt.json';value=c.read(receipt);value['result']['task_id']='wrong';receipt.write_bytes(c.encoded(value))
        with self.assertRaises(ValueError):self.recover()
        self.executor.execute.assert_called_once()

    def test_real_modified_result_uses_normal_candidate_archiving(self):
        archive=self.root/'candidate.tar';archive.write_bytes(b'fixture candidate')
        self.result.update(delivery_status='candidate_saved',candidate=dict(origin='this_experiment',net_modified=True,
            case_id='case-00',round=1,tree_sha256='d'*64,archive=b.ref(archive)))
        self.assertEqual(self.recover()['state'],'completed')
        row=self.batch.case('case-00');self.assertEqual(len(row['rounds']),1);self.assertEqual(row['state'],'validation')
        self.assertEqual(row['rounds'][0]['candidate']['archive']['sha256'],c.sha(archive))


if __name__=='__main__':unittest.main()
