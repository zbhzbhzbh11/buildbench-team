"""Pure bootstrap checks. No credentials, authority files or provider calls."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('_old_route_bootstrap_free',Path(__file__).parents[1]/'old_route_execute.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)


class GetRetryTests(unittest.TestCase):
    class Error(ValueError):
        def __init__(self,delay,retryable=True):
            self.retry_after_seconds=delay;self.retryable=retryable

    def test_long_provider_retry_after_is_not_shortened(self):
        calls=[]
        def get():calls.append(1);raise self.Error(300)
        with patch.object(m.time,'sleep') as sleep:
            with self.assertRaises(self.Error):m.get_only(get,self.Error)
        self.assertEqual(len(calls),1);sleep.assert_not_called()

    def test_short_get_wait_is_preserved_and_three_attempts_maximum(self):
        calls=[]
        def get():calls.append(1);raise self.Error(4)
        with patch.object(m.time,'sleep') as sleep:
            with self.assertRaises(self.Error):m.get_only(get,self.Error)
        self.assertEqual(len(calls),3)
        self.assertEqual([x.args for x in sleep.call_args_list],[(4,),(4,)])

    @unittest.skipUnless(sys.platform=='linux','Canonical Linux hash-bound runtime')
    def test_actual_bound_runtime_builds_context_without_authority_or_network(self):
        repo=Path(__file__).parents[2];project=repo.parent.parent
        operator=repo/'tools/old_route_execute.py'
        script=r'''
import hashlib,importlib.util,json,sys
from pathlib import Path
from types import SimpleNamespace
operator=Path(sys.argv[1]);project=Path(sys.argv[2]);temp=Path(sys.argv[3]);repo=operator.parents[1]
def ref(path):
 raw=path.read_bytes();return dict(path=str(path),bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest())
def save(name,value):
 path=temp/name;path.write_text(json.dumps(value));return ref(path)
def read(ref):return json.loads(Path(ref['path']).read_bytes())
out=project/'测试结果/runner200-old-route061-20261107'
config=ref(out/'config-v1.json');freeze=ref(out/'input-freeze-v2.json');c=read(config)
period=read(c['budget']['period_authorization']);section=c['hosted_rounds']['incremental_gateway']
sources={k:ref(repo/'tools'/v) for k,v in dict(queue='old_route_runner.py',gateway='old_route_gateway.py',
 worker='old_route_worker.py',execute_worker='old_route_execute_worker.py').items()}
sources['authority']=ref(project/'tmp/old-route-authority-20261107/tools/old_route_authority.py')
policy=dict(config=config,freeze=freeze,runner_module=ref(operator),max_workers=4,agent_total_seconds=1200,
 allow_new_group_repeat_R1=True,native_authorization_sha256=section['authority_authorization']['sha256'],
 native_writer=ref(project/'tmp/runner-parallel-send-recovery-20261107/tools/evidence_release_budget.py'),
 period_id=period['period_id'],successor_grant_sha256=period['successor_grant_sha256'],
 authority_lock=period['authority_lock'],group_id='free-context-only',model=c['model'],
 account_identity_sha256=period['account_identity_sha256'])
for k,v in dict(queue='queue_module',authority='authority_module',gateway='gateway_module',worker='worker_module',execute_worker='execute_worker_module').items():policy[v]=sources[k]
group=save('group.json',policy)
launch=save('launch.json',dict(schema='buildbench-old-route-launch-v1',group_authorization=group,
 source_modules=sources,operator=ref(operator),
 dependency_review=ref(project/'测试结果/runner200-biopython-gateway-recovery-20261107/production-v4/runtime-source-review.json'),
 account_module=ref(project/'tmp/runner-parallel-send-recovery-20261107/tools/evidence_release_runner_gateway.py')))
spec=importlib.util.spec_from_file_location('_pure_old_route_context',operator);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
# All launch-time operations below must be pure code/metadata loading.
import socket
socket.create_connection=lambda *a,**k:(_ for _ in ()).throw(AssertionError('no network'))
socket.socket.connect=lambda *a,**k:(_ for _ in ()).throw(AssertionError('no network'))
context=module.load_context(launch)
assert context.case_root==context.group_root/'cases'
assert context.control_root==context.group_root/'control'/context.policy['group_id']
assert context.trial.TrialProxy._loopback
assert context.execute_worker_module.execute and context.worker_module.prepare
assert context.queue.process_identity()['pid']==__import__('os').getpid()
assert 'runner_account_authentication_failed' in context.shared_stop_codes
print('bound-context-only: no factory, credentials, Agent or provider invoked')
'''
        with tempfile.TemporaryDirectory() as folder:
            done=subprocess.run([sys.executable,'-B','-c',script,str(operator),str(project),folder],
                capture_output=True,text=True,timeout=45)
        self.assertEqual(done.returncode,0,done.stderr)
        self.assertIn('bound-context-only',done.stdout)

    def test_existing_result_with_unclosed_claim_cannot_refill(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);path=root/'cases/case-a/old-route-execution.json';path.parent.mkdir(parents=True)
            value=dict(schema='buildbench-old-route-execution-v1',case_id='case-a',group_ref={'sha256':'group'},
                freeze_sha256='freeze',actual_Agent_executed=True,claim_ref={'sha256':'claim'},status='unknown')
            path.write_text(json.dumps(value))
            context=SimpleNamespace(group_root=root,group_ref={'sha256':'group'},freeze_sha256='freeze')
            self.assertFalse(m.worker_closed(context,'case-a'))

    def test_input_refusal_without_claim_or_agent_is_collectable(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);path=root/'cases/case-a/old-route-execution.json';path.parent.mkdir(parents=True)
            path.write_text(json.dumps(dict(schema='buildbench-old-route-execution-v1',case_id='case-a',
                group_ref={'sha256':'group'},freeze_sha256='freeze',actual_Agent_executed=False,status='inputblocked')))
            context=SimpleNamespace(group_root=root,group_ref={'sha256':'group'},freeze_sha256='freeze')
            self.assertTrue(m.worker_closed(context,'case-a'))

    def test_source_unknown_with_durable_native_closed_case_is_collectable(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);case=root/'cases/case-a';case.mkdir(parents=True)
            def record(name,value):
                path=case/name;path.write_text(json.dumps(value));raw=path.read_bytes()
                return dict(path=str(path),bytes=len(raw),sha256=m.hashlib.sha256(raw).hexdigest())
            binding=dict(case_id='case-a',task_id='task',request_sha256='r'*64)
            claim=record('claim.json',binding)
            start=record('start.json',binding);cleanup=record('cleanup.json',dict(**binding,state='closed'))
            exit=record('exit.json',dict(**binding,process_start=start,cleanup=cleanup,exit_code=0,timed_out=False))
            stage=record('stage.json',binding);closed=record('closed.json',binding)
            terminal=record('terminal.json',dict(schema='buildbench-old-route-case-terminal-v1',**binding,
                claim_ref=claim,execution_state='exited',process_exit=exit,stage=stage,closed_stage=closed))
            result=dict(schema='buildbench-old-route-execution-v1',**binding,group_ref={'sha256':'group'},
                freeze_sha256='freeze',actual_Agent_executed=True,status='unknown',claim_ref=claim,
                process_exit=exit,terminal=terminal,native_terminal=dict(schema='buildbench-old-route-claim-finished-v1',
                    status='closed',claim_ref=claim,terminal=terminal))
            record('old-route-execution.json',result)
            context=SimpleNamespace(group_root=root,group_ref={'sha256':'group'},freeze_sha256='freeze')
            self.assertTrue(m.worker_closed(context,'case-a'))
            (case/'closed.json').write_text('{}')
            self.assertFalse(m.worker_closed(context,'case-a'))


if __name__=='__main__':unittest.main()
