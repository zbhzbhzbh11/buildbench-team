"""Stage-intent-only recovery fixtures; never call a provider, builder or Agent."""
import copy
from pathlib import Path
import shutil
import unittest
from unittest.mock import Mock

from tools.evident_eval import case_batch as b, case_catalog as c
from tools.evident_eval.tests import test_hosted_prepared_recovery as prepared_fixtures
from tools.evident_eval import hosted_unprepared_recovery as u


class UnpreparedRecoveryTest(unittest.TestCase):
    def setUp(self):
        f=prepared_fixtures.PreparedRecoveryTest();f.setUp();self.f=f;self.addCleanup(f.doCleanups)
        assert f.workspace.resolve().is_relative_to(f.root)
        shutil.rmtree(f.workspace)
        (f.task/'hosted-intent.json').unlink();(f.task/'hosted-preparation.json').unlink()
        wait=f.write('unprepared-shared-wait.json',dict(schema='buildbench-shared-admission-state-v1',status='waiting_for_account',
            gate=dict(wait_scope='shared_account'),context=dict(case_id='case-00',task_id=f.request['task_id'],request_sha256=c.digest(f.request))))
        row=f.batch.case('case-00');row.update(state='waiting',reason='shared_admission_wait',shared_admission_wait=wait);f.batch.persist(row)
        proof=copy.deepcopy(f.proof)
        for key in ('hosted_intent','hosted_preparation','preparation_seal','native_preparation','native_baseline','source_tree_sha256'):
            proof.pop(key)
        proof.update(schema=u.APPROVAL_SCHEMA,recovery_module=b.ref(Path(u.__file__).resolve()),
            original_state=f.write('unprepared-original.json',row),shared_admission_wait=wait)
        self.proof=proof;self.approval=f.write('unprepared-approval.json',proof)
        f.runtime.perform_agent=Mock(side_effect=self.perform)
        f.executor.execute=Mock(side_effect=AssertionError('helper must use normal runtime.perform_agent'))

    def perform(self,request,task):
        f=self.f;self.assertEqual(request,f.request);self.assertEqual(task,f.task)
        b.once(task/'hosted-intent.json',request);(f.workspace/'output').mkdir(parents=True)
        return f.finish(request,task,f.execute(request,f.workspace))

    def recover(self,action='dispatch'):
        return u.RecoverUnpreparedUnstarted(self.f.batch,self.approval).run(self.f.runtime,self.f.driver,action=action)

    def test_only_existing_intent_is_prepared_once_by_normal_runtime_then_observed(self):
        f=self.f;intent=(f.task/'intent.json').read_bytes()
        self.assertEqual(self.recover('plan')['state'],'unprepared_unstarted')
        f.runtime.perform_agent.assert_not_called();self.assertFalse(f.workspace.exists())
        result=self.recover();self.assertEqual(result['state'],'completed')
        self.assertEqual(self.recover(),result);f.runtime.perform_agent.assert_called_once_with(f.request,f.task)
        f.executor.execute.assert_not_called();self.assertEqual((f.task/'intent.json').read_bytes(),intent)
        self.assertEqual(len(f.batch.case('case-00')['rounds']),1)
        self.assertEqual(c.read(f.task/'unprepared-unstarted-recovery/original-state.json'),c.read(self.proof['original_state']['path']))

    def test_legacy_exact_balance_denial_before_preparation_preserves_original_attempt(self):
        f=self.f;row=f.batch.case('case-00')
        row.update(state='blocked',reason='Agent_admission:runner_same_account_balance_unavailable')
        row.pop('shared_admission_wait');f.batch.persist(row)
        proof=copy.deepcopy(self.proof);proof.pop('shared_admission_wait')
        proof['original_state']=f.write('legacy-original.json',row)
        self.approval=f.write('legacy-unprepared-approval.json',proof)
        result=self.recover()
        self.assertEqual(result['state'],'completed')
        f.runtime.perform_agent.assert_called_once_with(f.request,f.task)
        self.assertEqual(len(f.batch.case('case-00')['rounds']),1)
        self.assertEqual(c.read(f.task/'unprepared-unstarted-recovery/original-state.json'),row)

    def test_marker_before_runtime_interruption_can_resume_while_still_zero_dispatch(self):
        f=self.f;f.runtime.backend._start_gate.side_effect=KeyboardInterrupt('before normal runtime')
        with self.assertRaises(KeyboardInterrupt):self.recover()
        f.runtime.perform_agent.assert_not_called();self.assertFalse(f.workspace.exists())
        f.runtime.backend._start_gate.side_effect=None
        self.assertEqual(self.recover()['state'],'completed');f.runtime.perform_agent.assert_called_once()

    def test_partial_preparation_is_preserved_and_never_reprepared(self):
        f=self.f
        for evidence in ('hosted-intent.json','workspace','unexpected-material'):
            with self.subTest(evidence=evidence):
                path=f.task/evidence
                if evidence=='workspace':path.mkdir()
                else:path.write_text('partial fixture')
                self.assertEqual(self.recover()['state'],'pending_preparation')
                f.runtime.perform_agent.assert_not_called()
                if path.is_dir():path.rmdir()
                else:path.unlink()

    def test_existing_native_launch_and_unknown_outcome_never_replay(self):
        f=self.f;f.stage.mkdir()
        self.assertEqual(self.recover()['state'],'observe_only');f.runtime.perform_agent.assert_not_called()
        f.stage.rmdir()
        def uncertain(request,task):
            f.stage.mkdir();raise RuntimeError('unknown stage result')
        f.runtime.perform_agent.side_effect=uncertain
        self.assertEqual(self.recover()['state'],'unknown');self.assertEqual(self.recover()['state'],'unknown')
        f.runtime.perform_agent.assert_called_once();self.assertEqual(f.batch.case('case-00')['state'],'waiting')

    def test_shared_wait_wrong_context_or_missing_ref_is_rejected(self):
        f=self.f
        for bad in ('missing','wrong_context','wrong_sha'):
            with self.subTest(bad=bad):
                proof=copy.deepcopy(self.proof)
                if bad=='missing':proof.pop('shared_admission_wait')
                elif bad=='wrong_sha':proof['shared_admission_wait']['sha256']='0'*64
                else:
                    wait=c.read(proof['shared_admission_wait']['path']);wait['context']['task_id']='wrong'
                    ref=f.write('wrong-unprepared-context.json',wait)
                    original=c.read(proof['original_state']['path']);original['shared_admission_wait']=ref
                    proof.update(shared_admission_wait=ref,original_state=f.write('wrong-unprepared-original.json',original))
                path=f.root/('unprepared-bad-'+bad+'.json');path.write_bytes(c.encoded(proof))
                with self.assertRaises((ValueError,KeyError)):u.RecoverUnpreparedUnstarted(f.batch,b.ref(path)).run(f.runtime,f.driver)
                f.runtime.perform_agent.assert_not_called()

    def test_shared_wait_gate_refusal_and_exception_metadata_remain_waiting(self):
        f=self.f;metadata=dict(code='balance_unavailable',retryable=True,retry_after_seconds=60,wait_scope='shared_account',operation='balance',attempts=3)
        f.runtime.admit_agent.return_value=dict(allowed=False,reason='provider unavailable',**metadata)
        result=self.recover();self.assertEqual(result['admission'],f.runtime.admit_agent.return_value)
        f.runtime.perform_agent.assert_not_called();self.assertFalse(f.workspace.exists())
        class Error(ValueError):
            def as_dict(self):return dict(reason='session unavailable',**metadata)
        f.runtime.admit_agent.return_value=dict(allowed=True);f.runtime.perform_agent.side_effect=Error('session unavailable')
        result=self.recover();self.assertEqual(result['admission'],Error().as_dict())
        self.assertEqual(f.batch.case('case-00')['state'],'waiting')

    def test_wrong_frozen_task_and_STOP_refuse_without_preparing(self):
        f=self.f;proof={**self.proof,'task_id':'0'*32};path=f.root/'wrong-unprepared-task.json';path.write_bytes(c.encoded(proof))
        with self.assertRaises(ValueError):u.RecoverUnpreparedUnstarted(f.batch,b.ref(path)).run(f.runtime,f.driver)
        (f.batch.root/'STOP').write_text('preserve')
        with self.assertRaisesRegex(ValueError,'STOP'):self.recover()
        f.runtime.perform_agent.assert_not_called();self.assertFalse(f.workspace.exists())


if __name__=='__main__':unittest.main()
