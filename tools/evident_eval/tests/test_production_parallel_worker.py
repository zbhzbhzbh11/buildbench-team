"""Production composition against inert adapters and temporary files only."""
import copy
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from tools.evident_eval import production_parallel_worker as m,case_catalog as c,case_batch as b


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        for name in ('socket.create_connection','subprocess.Popen'):
            guard=patch(name,side_effect=AssertionError('no external execution'));guard.start();self.addCleanup(guard.stop)
        self.request=dict(case_id='isolated-case',task_id='a'*32,round=1)
        self.task=self.root/'cases'/c.digest('isolated-case')[:16]/'tasks'/('a'*32);self.task.mkdir(parents=True)
        self.authorization=dict(parallel_admission={'fixture':'reviewed-standalone-authority'})
        path=self.root/'authorization.json';path.write_text(json.dumps(self.authorization))
        self.worker=dict(pid=123,proc_start_ticks=2,boot_id='fixture-only')
        claim=self.root/'claim.json';claim.write_text(json.dumps(dict(worker=self.worker,
            task_id=self.request['task_id'],request_sha256=c.digest(self.request))))
        self.job=dict(batch_root=str(self.root),task_directory=str(self.task),request=self.request,simulation=False,
            claim_ref=b.ref(claim),scheduler={'fixture':'scheduler'},allowed_roots=[str(self.root)],
            options=dict(authorization=b.ref(path),runtime_review={'fixture':'sealed-review'}))

    def test_bootstrap_hash_failure_stops_before_loading_any_runtime(self):
        path=self.root/'review.json';path.write_text('{}')
        bad=dict(self.job,options=dict(runtime_review={**b.ref(path),'sha256':'0'*64}))
        with self.assertRaisesRegex(ValueError,'worker_reference_hash_changed'):m._bootstrap(bad)

    @unittest.skipUnless(os.name=='posix' and hasattr(os,'uname') and os.uname().sysname=='Linux','Linux production wrapper')
    def test_execution_binding_is_added_to_authorization_not_frozen_config_or_raw_result(self):
        config=dict(fixture='immutable config',allowed_roots=[str(self.root)])
        batch=SimpleNamespace(config=config,freeze={'simulation':False},sha='f'*64,
            case=lambda cid:dict(rounds=[dict(agent_request=self.request)]),task_directory=lambda req:self.task)
        authority=SimpleNamespace(last_account_admission=None)
        driver=SimpleNamespace(executor=SimpleNamespace(authority=authority))
        result=dict(state='completed',task_id='a'*32,binding=c.digest(self.request),delivery_status='input_blocked',
            actual_Agent_executed=False,model_request_states=[],candidate=None)
        runtime=SimpleNamespace(backend=SimpleNamespace(backend=SimpleNamespace(validate_binding=lambda operation:driver)),
            perform_agent=Mock(return_value=result))
        rounds=SimpleNamespace(RoundBatch=Mock(return_value=batch),load_runtime=Mock(return_value=runtime))
        with patch.object(m,'_bootstrap',return_value=(c,b,rounds)),\
                patch('tools.evident_eval.parallel_hosted_executor.ParallelHostedExecutor',return_value=SimpleNamespace(authority=authority)):
            self.assertIs(m.run_worker(self.job),result)
        self.assertEqual(config,dict(fixture='immutable config',allowed_roots=[str(self.root)]))
        auth=rounds.load_runtime.call_args.args[1]
        self.assertEqual(auth['parallel_claim'],self.job['claim_ref']);self.assertEqual(auth['parallel_scheduler'],self.job['scheduler'])
        self.assertEqual(json.loads(Path(self.job['options']['authorization']['path']).read_bytes()),self.authorization)

    def test_cleanup_wrong_claim_or_process_request_never_signals(self):
        source=self.task/'workspace/output/process-start-v2.json';source.parent.mkdir(parents=True)
        source.write_text(json.dumps(dict(schema='buildbench-hosted-process-start-v2',task_id='a'*32,
            request_sha256=c.digest(self.request),agent_total_seconds=1200,pid=123,pgid=123,sid=123)))
        with patch('tools.evident_eval.parallel_hosted_executor.cleanup_group',side_effect=AssertionError('wrong claim must not signal')):
            with self.assertRaises(ValueError):m.cleanup_case(self.job,dict(self.worker,pid=124))

    def test_cleanup_uses_existing_closed_receipt_without_resignaling(self):
        folder=self.task/'workspace/output';folder.mkdir(parents=True)
        source=dict(schema='buildbench-hosted-process-start-v2',task_id='a'*32,
            request_sha256=c.digest(self.request),agent_total_seconds=1200,pid=123,pgid=123,sid=123)
        (folder/'process-start-v2.json').write_text(json.dumps(source))
        (folder/'process-cleanup-v1.json').write_text(json.dumps(dict(state='closed',task_id='a'*32,request_sha256=c.digest(self.request))))
        with patch('tools.evident_eval.parallel_hosted_executor.cleanup_group',side_effect=AssertionError('already closed')):
            self.assertEqual(m.cleanup_case(self.job,self.worker)['state'],'closed')

    def test_unknown_dispatch_keeps_raw_result_and_uses_bound_process_facts(self):
        folder=self.task/'workspace/output';folder.mkdir(parents=True)
        identity=dict(task_id=self.request['task_id'],request_sha256=c.digest(self.request))
        b.once(folder/'process-intent.json',identity)
        b.once(folder/'process-start-v2.json',dict(identity,schema='buildbench-hosted-process-start-v2',
            pid=321,proc_start_ticks=42,boot_id='recorded-boot'))
        b.once(folder/'process-exit.json',dict(identity,exit_code=1,timed_out=False))
        raw=dict(state='unknown',actual_Agent_executed=None)
        authority=SimpleNamespace(last_account_admission=None,last_send_failure=dict(
            schema='buildbench-runner-send-failure-v1',status='failed',phase='ticket_preflight',
            entered_transport=False,delivery_and_billing='undetermined'))
        result=m._execution_diagnosis(self.request,self.task,raw,authority,c,b)
        self.assertIs(result['actual_Agent_executed'],True)
        self.assertEqual(result['category'],'runner_blocked')
        self.assertEqual(result['gateway_send_failure'],authority.last_send_failure)
        self.assertEqual(raw,dict(state='unknown',actual_Agent_executed=None))

    def test_nochange_duplicate_and_unknown_without_positive_diagnosis_are_distinct(self):
        authority=SimpleNamespace(last_account_admission=None,last_send_failure=None)
        for status in ('unchanged','duplicate','no_legal_delivery'):
            result=m._execution_diagnosis(self.request,self.task,
                dict(state='completed',delivery_status=status,actual_Agent_executed=False),authority,c,b)
            self.assertEqual(result['category'],'execution_recorded')
            self.assertIs(result['actual_Agent_executed'],False)
        result=m._execution_diagnosis(self.request,self.task,dict(state='unknown'),authority,c,b)
        self.assertEqual(result['category'],'undetermined')
        self.assertIsNone(result['actual_Agent_executed'])

    def test_changed_process_identity_is_not_an_executed_Agent_fact(self):
        folder=self.task/'workspace/output';folder.mkdir(parents=True)
        b.once(folder/'process-intent.json',dict(task_id='wrong',request_sha256=c.digest(self.request)))
        result=m._execution_diagnosis(self.request,self.task,dict(state='unknown'),
            SimpleNamespace(last_account_admission=None,last_send_failure=None),c,b)
        self.assertIsNone(result['actual_Agent_executed'])
        self.assertEqual(result['category'],'runner_blocked')
        self.assertIn('process_evidence_identity_mismatch',result['uncertainties'])


if __name__=='__main__':unittest.main()
