"""Free worker tests. Subprocesses are inert Python fixtures, never the Agent."""
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.evident_eval import case_batch as b, case_catalog as c


class ExecuteTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.events=[];self.fail_command=False
        self.script='pass';self.archive_error=False;self.gateway_delay=0;self.failure=None
        self.request=dict(task_id='task-a',case_id='case-a',round=1)
        owner=self
        class Authority:
            @contextmanager
            def lease(self,**kwargs):yield self
            def claim(self,*args,**kwargs):
                owner.events.append('claim');return owner.claim_ref
            def finish_claim(self,*args,**kwargs):
                owner.events.append('finish');owner.terminal_args=(args,kwargs)
                return dict(state='closed')
        self.authority=Authority()
        def prepare(config,cid,directory,**kw):
            self.events.append('prepare');directory=Path(directory)
            output=directory/'workspace/output';output.mkdir(parents=True)
            saved=dict(request=self.request,workspace=str(directory/'workspace'),case_directory=str(directory))
            b.once(directory/'prep.json',saved);return {**saved,'record':b.ref(directory/'prep.json')}
        def command(config,prep,**kw):
            if self.fail_command:raise ValueError('SECRET-not-to-be-copied')
            self.events.append('command')
            return dict(argv=[sys.executable,'-B','-c',self.script],cwd=str(self.root),env={},timeout_seconds=1200)
        def archive(config,prep,**kw):
            self.events.append('archive')
            if self.archive_error:raise ValueError('SECRET-agent-result-missing')
            return dict(delivery_status='unchanged',source_state='unchanged',candidate=None)
        class Gateway:
            def __init__(self,**kwargs):
                import time
                owner.gateway_kwargs=kwargs;time.sleep(owner.gateway_delay)
                root=Path(kwargs['storage_root']);root.mkdir(parents=True)
                b.once(root/'stage.json',dict(stage=True))
                self.stage_reference=b.ref(root/'stage.json');self.closed_reference=None;self.last_failure=owner.failure
                self.root=root
            @contextmanager
            def session(self):
                owner.events.append('session')
                try:yield dict(base_url='http://127.0.0.1:1',token_file='fixture',task_id='task-a',request_sha256=c.digest(owner.request))
                finally:
                    owner.events.append('closed');b.once(self.root/'closed.json',dict(closed=True))
                    self.closed_reference=b.ref(self.root/'closed.json')
        b.once(self.root/'claim.json',dict(claim_id='claim-a'))
        self.claim_ref=b.ref(self.root/'claim.json')
        queue=SimpleNamespace(read=c.read,ref=b.ref,once=b.once,digest=c.digest,
            process_identity=lambda:dict(pid=os.getpid(),proc_start_ticks=1,boot_id='fixture'))
        self.ctx=SimpleNamespace(config={'agent':{'zip':{'sha256':'agent-fixture'}}},freeze_sha256='f'*64,
            group_ref={'path':'group-fixture'},scheduler_identity={'pid':123},case_root=self.root/'cases',
            storage_root=self.root/'stages',worker_module=SimpleNamespace(prepare=prepare,agent_command=command,archive=archive),
            gateway_module=SimpleNamespace(OldRouteGateway=Gateway),authority_factory=lambda:self.authority,
            legacy_proxy=object(),trial=SimpleNamespace(TrialProxy=SimpleNamespace(_loopback='fixture')),
            credential_provider=lambda:None,account_getter=lambda key:None,tariff=lambda:None,period_id='p',
            model={'model':'fixture'},account_identity_sha256='a'*64,queue=queue)
        self.ctx.group_root=self.root/'group';self.ctx.group_root.mkdir()
        self.ctx.shared_stop_codes={'runner_account_authentication_failed','old_route_tariff_expired_or_changed'}

    def module(self):
        from tools import old_route_execute_worker as m
        return m

    @unittest.skipUnless(sys.platform=='linux','Linux process identity')
    def test_inert_process_closes_before_archive_and_native_finish(self):
        m=self.module();result=m.execute(self.ctx,'case-a')
        self.assertEqual(result['kind'],'nochange')
        self.assertLess(self.events.index('closed'),self.events.index('archive'))
        self.assertLess(self.events.index('archive'),self.events.index('finish'))
        self.assertEqual(self.gateway_kwargs['max_requests'],2**63-1)
        self.assertEqual(self.gateway_kwargs['max_tokens'],2**63-1)
        output=self.root/'cases/case-a/workspace/output'
        start=c.read(output/'process-start-v2.json');exit=c.read(output/'process-exit.json')
        self.assertEqual(start['pid'],start['pgid']);self.assertEqual(start['pid'],start['sid'])
        self.assertEqual(start['request_sha256'],c.digest(self.request))
        self.assertEqual(exit['exit_code'],0);self.assertFalse(exit['timed_out'])

    @unittest.skipUnless(sys.platform=='linux','Linux process identity')
    def test_setup_time_is_not_reset_and_timeout_does_not_kill_sibling(self):
        m=self.module();self.gateway_delay=1;self.script='import time;time.sleep(10)'
        sibling=subprocess.Popen([sys.executable,'-c','import time;time.sleep(10)'],start_new_session=True)
        try:
            with patch.object(m,'TOTAL_SECONDS',2):result=m.execute(self.ctx,'case-a')
            self.assertEqual(result['kind'],'timeout');self.assertIsNone(sibling.poll())
            exit=c.read(self.root/'cases/case-a/workspace/output/process-exit.json')
            self.assertTrue(exit['timed_out']);self.assertEqual(exit['exit_code'],124)
            self.assertLess(self.gateway_kwargs['remaining_seconds'](),0)
        finally:sibling.terminate();sibling.wait()

    def test_command_failure_has_no_agent_intent_or_popen_and_safe_error(self):
        m=self.module();self.fail_command=True
        with patch.object(m.subprocess,'Popen',side_effect=AssertionError('must not launch')):
            result=m.execute(self.ctx,'case-a')
        self.assertEqual(result['kind'],'inputblocked')
        self.assertFalse((self.root/'cases/case-a/workspace/output/process-intent.json').exists())
        evidence=c.read(Path(result['error']['path']))
        self.assertNotIn('SECRET',str(evidence));self.assertTrue(evidence['frames'])
        terminal=c.read(self.root/'cases/case-a/old-route-terminal.json')
        self.assertEqual(terminal['schema'],'buildbench-old-route-case-terminal-v1')
        self.assertEqual(terminal['execution_state'],'not_started')
        self.assertIsNone(terminal['process_exit']);self.assertIn('finish',self.events)

    def test_native_wait_before_agent_is_diagnosed_as_runner_blocked(self):
        from tools.old_route_authority import AuthorityBlocked
        @contextmanager
        def blocked(**kwargs):
            raise AuthorityBlocked('old_route_native_lease_wait_exhausted',retryable=True,wait_scope='native_authority')
            yield
        self.authority.lease=blocked;m=self.module()
        with patch.object(m.subprocess,'Popen',side_effect=AssertionError('must not launch')):
            result=m.execute(self.ctx,'case-a')
        self.assertEqual(result.get('runner_diagnostic',{}).get('category'),'runner_blocked')
        error=c.read(result['error']['path'])
        self.assertEqual(error.get('code'),'old_route_native_lease_wait_exhausted')
        self.assertEqual(error.get('metadata',{}).get('wait_scope'),'native_authority')
        self.assertFalse((self.root/'cases/case-a/workspace/output/process-intent.json').exists())

    @unittest.skipUnless(sys.platform=='linux','Linux process identity')
    def test_missing_agent_result_is_unknown_not_original_substitution(self):
        m=self.module();self.archive_error=True;result=m.execute(self.ctx,'case-a')
        self.assertEqual(result['kind'],'unknown');self.assertNotIn('candidate',result)
        self.assertIn('finish',self.events)
        terminal=c.read(self.root/'cases/case-a/old-route-terminal.json')
        self.assertEqual(terminal['execution_state'],'exited')

    @unittest.skipUnless(sys.platform=='linux','Linux process identity')
    def test_native_finish_failure_is_unknown_and_does_not_run_twice(self):
        m=self.module()
        self.authority.finish_claim=lambda *a,**k:(_ for _ in ()).throw(ValueError('SECRET-native'))
        result=m.execute(self.ctx,'case-a');self.assertEqual(result['kind'],'unknown')
        with patch.object(m.subprocess,'Popen',side_effect=AssertionError('no replay')):
            again=m.execute(self.ctx,'case-a')
        self.assertEqual(again,result)

    @unittest.skipUnless(sys.platform=='linux','Linux process identity')
    def test_only_explicit_shared_failure_stops_next_claims(self):
        m=self.module();self.failure=dict(phase='account_GET',billing='no_native_intent_confirmed',
            exception=dict(code='runner_account_authentication_failed',metadata=dict(http_status=401,retryable=False)))
        result=m.execute(self.ctx,'case-a')
        self.assertEqual(result['gateway_failure'],self.failure)
        stop=c.read(self.ctx.group_root/'STOP_NEW_CLAIMS')
        self.assertEqual(stop['code'],'runner_account_authentication_failed')
        self.assertEqual(result['status'],result['kind']);self.assertTrue(result['actual_Agent_executed'])

    @unittest.skipUnless(sys.platform=='linux','Linux process identity')
    def test_single_case_unknown_and_stale_account_do_not_globally_stop(self):
        m=self.module();self.failure=dict(phase='final_send_gate',billing='undetermined',
            exception=dict(code='old_route_account_observation_expired'))
        result=m.execute(self.ctx,'case-a')
        self.assertEqual(result['kind'],'unknown')
        self.assertFalse((self.ctx.group_root/'STOP_NEW_CLAIMS').exists())

    def test_claim_shared_code_stops_without_popen_or_credential_text(self):
        m=self.module()
        class Blocked(ValueError):code='runner_account_authentication_failed'
        def blocked(*args,**kwargs):raise Blocked('SECRET-raw-error')
        self.authority.claim=blocked
        with patch.object(m.subprocess,'Popen',side_effect=AssertionError('no Agent')):
            result=m.execute(self.ctx,'case-a')
        marker=c.read(self.ctx.group_root/'STOP_NEW_CLAIMS')
        self.assertEqual(marker['code'],'runner_account_authentication_failed')
        self.assertFalse(result['actual_Agent_executed']);self.assertNotIn('SECRET',str(marker))

    @unittest.skipUnless(sys.platform=='linux','Linux process identity')
    def test_zero_dispatch_recovery_uses_new_directory_and_only_remaining_time_once(self):
        m=self.module();old=self.ctx.case_root/'case-a';old.mkdir(parents=True)
        (old/'old-failure.txt').write_text('original failure must remain')
        recovery=old/'zero-dispatch-recovery/recovery-fixture'
        proof=dict(case_id='case-a',recovery_id='recovery-fixture',recovery_directory=str(recovery),
            agent_seconds_used=1196,remaining_seconds=4)
        b.once(self.root/'recovery-proof.json',proof)
        self.ctx.recovery_directories={'case-a':recovery}
        self.ctx.recovery_remaining_seconds={'case-a':4}
        self.ctx.recovery_proofs={'case-a':b.ref(self.root/'recovery-proof.json')}
        self.script='import time;time.sleep(10)';self.gateway_delay=.2
        result=m.execute(self.ctx,'case-a')
        self.assertEqual(result['kind'],'timeout')
        self.assertTrue((recovery/'workspace/output/process-exit.json').exists())
        self.assertFalse((old/'workspace').exists())
        self.assertEqual((old/'old-failure.txt').read_text(),'original failure must remain')
        self.assertEqual(result['agent_seconds_available'],4)
        self.assertEqual(result['authorized_remaining_seconds'],4)
        self.assertEqual(result['effective_deadline_seconds'],2)
        self.assertEqual(result['recovery_proof'],self.ctx.recovery_proofs['case-a'])
        self.assertLessEqual(self.gateway_kwargs['remaining_seconds'](),0)
        with patch.object(m.subprocess,'Popen',side_effect=AssertionError('no second Agent')):
            self.assertEqual(m.execute(self.ctx,'case-a'),result)


if __name__=='__main__':unittest.main()
