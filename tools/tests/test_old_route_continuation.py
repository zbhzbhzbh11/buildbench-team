"""Source epoch continuation fixtures; no Agent, credentials, model or real ledger."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).parents[2]
def load(name,file):
    spec=importlib.util.spec_from_file_location(name,ROOT/'tools'/file)
    value=importlib.util.module_from_spec(spec);spec.loader.exec_module(value);return value

operator=load('_continuation_operator','old_route_execute.py')
queue=load('_continuation_queue','old_route_runner.py')


class ContinuationTests(unittest.TestCase):
    def prior_fixture(self,root):
        def record(path,value):
            queue.once(path,value);return queue.ref(path)
        old=dict(group_id='original',experiment_id='experiment',config={'sha256':'config'},freeze={'sha256':'freeze'},
            collection={'sha256':'collection'},agent_zip={'sha256':'agent'},model={'model':'frozen'},
            authority_id='authority',period_id='period',authority_lock='/original/authority.lock',
            native_authorization_sha256='auth',successor_grant_sha256='successor',budget_amendment={'sha256':'cap'},
            effective_combined_cap_cny='200',account_identity_sha256='account',fixed_denominator=200,
            max_workers=4,agent_total_seconds=1200)
        oldref=record(root/'old-group.json',old);rows=[]
        for n in range(4):
            cid='case-'+str(n);directory=root/'cases'/cid;output=directory/'workspace/output'
            bind=dict(case_id=cid,task_id='task-'+str(n),request_sha256=str(n)*64)
            claim=record(directory/'claim.json',bind)
            start=record(output/'process-start-v2.json',bind)
            cleanup=record(output/'cleanup.json',dict(**bind,state='closed'))
            exit=record(output/'process-exit.json',dict(**bind,exit_code=1,timed_out=False,process_start=start,cleanup=cleanup))
            stage=record(directory/'stage.json',bind);closed=record(directory/'closed.json',bind)
            terminal=record(directory/'terminal.json',dict(schema='buildbench-old-route-case-terminal-v1',**bind,
                claim_ref=claim,execution_state='exited',process_exit=exit,stage=stage,closed_stage=closed))
            execution=record(directory/'old-route-execution.json',dict(schema='buildbench-old-route-execution-v1',**bind,
                group_ref=oldref,freeze_sha256='freeze',actual_Agent_executed=True,status='agenterror',claim_ref=claim,
                process_exit=exit,terminal=terminal,native_terminal=dict(schema='buildbench-old-route-claim-finished-v1',
                    status='closed',claim_ref=claim,terminal=terminal)))
            intent=record(directory/'worker-process-intent.json',dict(case_id=cid))
            rows.append(dict(case_id=cid,execution=execution,worker_intent=intent,process_start=start,process_exit=exit))
        manifest=dict(schema='buildbench-old-route-prior-executed-cases-v1',experiment_id='experiment',
            group_authorization=oldref,cases=rows)
        prior=record(root/'prior.json',manifest)
        policy={**old,'group_id':'original-source-v2','continuation_of':oldref,'explicit_human_authorization':True,
            'prior_executed_cases':prior}
        config=dict(cases=[dict(case_id='case-'+str(n)) for n in range(200)],hosted_rounds=dict(batch_root=str(root)))
        return policy,config,manifest

    def test_prior_manifest_closes_original_four_and_prevents_direct_worker_dispatch(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(queue.os,'fsync'):
            policy,config,manifest=self.prior_fixture(Path(folder))
            prior=operator.prior_executed_cases(policy,config)
            self.assertEqual(prior,frozenset('case-'+str(n) for n in range(4)))
            context=SimpleNamespace(prior_executed_cases=prior)
            for cid in prior:
                with self.assertRaisesRegex(ValueError,'observation only'):operator.require_unexecuted(context,cid)
            operator.require_unexecuted(context,'case-4')

    def test_prior_manifest_rejects_unclosed_claim_even_with_updated_hash_refs(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(queue.os,'fsync'):
            root=Path(folder);policy,config,manifest=self.prior_fixture(root)
            path=Path(manifest['cases'][0]['execution']['path']);value=queue.read(path)
            value['native_terminal']['status']='active';queue.save(path,value)
            manifest['cases'][0]['execution']=queue.ref(path)
            queue.save(root/'prior.json',manifest);policy['prior_executed_cases']=queue.ref(root/'prior.json')
            with self.assertRaisesRegex(ValueError,'closure not proved'):operator.prior_executed_cases(policy,config)

    def test_old_four_are_preserved_and_only_remaining196_are_dispatched(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);ids=['case-'+str(n) for n in range(200)];old={}
            for cid in ids[:4]:
                case=root/'cases'/cid
                for name,value in [('worker-process-intent.json',dict(case_id=cid,epoch='old')),
                    ('worker-exit.json',dict(exit_code=0)),('old-route-execution.json',dict(group_ref='old',status='agenterror'))]:
                    path=case/name;queue.once(path,value);old[path]=path.read_bytes()
            queue.once(root/'STOP_NEW_CLAIMS',dict(group_ref='old',reason='old_auth_failure'))
            old[root/'STOP_NEW_CLAIMS']=(root/'STOP_NEW_CLAIMS').read_bytes()
            calls=[]
            class Inert:
                pid=os.getpid();returncode=0
                def poll(self):return 0
            def popen(command,**kwargs):calls.append(command[1]);return Inert()
            with patch.object(queue.subprocess,'Popen',side_effect=popen),patch.object(queue.time,'sleep'),patch.object(queue.os,'fsync'):
                result=queue.dispatch(ids,root,lambda cid,case:['inert-no-model-fixture',cid],max_workers=4)
            self.assertEqual(calls,ids[4:]);self.assertEqual(result['worker_starts'],196)
            self.assertEqual(result['max_observed_workers'],4)
            for path,raw in old.items():self.assertEqual(path.read_bytes(),raw)

    @unittest.skipUnless(os.name=='posix','Linux worker module')
    def test_old_stop_is_untouched_and_only_current_control_stop_is_observed(self):
        worker=load('_continuation_worker','old_route_execute_worker.py')
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);old=root/'STOP_NEW_CLAIMS';queue.once(old,dict(group_ref='old'))
            original=old.read_bytes();control=root/'control/source-v2'
            context=SimpleNamespace(group_root=root,control_root=control,queue=queue,group_ref={'sha256':'new'},
                shared_stop_codes={'runner_account_authentication_failed'},policy={'authority_lock':str(root/'authority/authority.lock')})
            self.assertFalse(operator.group_stopped(context))
            failure=dict(phase='account_GET',exception=dict(code='runner_account_authentication_failed'))
            reference=worker._project_failure(context,failure,dict(case_id='case-4',group_ref=context.group_ref))
            self.assertEqual(Path(reference['path']),control/'STOP_NEW_CLAIMS')
            self.assertEqual(old.read_bytes(),original);self.assertTrue(operator.group_stopped(context))
            (control/'STOP_NEW_CLAIMS').unlink();(root/'authority').mkdir();(root/'authority/STOP').touch()
            self.assertTrue(operator.group_stopped(context))

    def test_source_continuation_binds_original_experiment_inputs_and_finance(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'old.json'
            old=dict(group_id='original',experiment_id='experiment',config={'sha256':'config'},freeze={'sha256':'freeze'},
                collection={'sha256':'collection'},agent_zip={'sha256':'agent'},model={'model':'frozen'},
                authority_id='authority',period_id='period',authority_lock='/original/authority.lock',
                native_authorization_sha256='auth',successor_grant_sha256='successor',budget_amendment={'sha256':'cap'},
                effective_combined_cap_cny='200',account_identity_sha256='account',fixed_denominator=200,
                max_workers=4,agent_total_seconds=1200)
            queue.once(path,old);current={**old,'group_id':'original-source-v2','continuation_of':queue.ref(path),
                'explicit_human_authorization':True}
            operator.validate_continuation(current)
            for key in ('experiment_id','config','freeze','period_id','effective_combined_cap_cny','account_identity_sha256'):
                with self.subTest(key=key),self.assertRaises(ValueError):
                    operator.validate_continuation({**current,key:'changed'})


if __name__=='__main__':unittest.main()
