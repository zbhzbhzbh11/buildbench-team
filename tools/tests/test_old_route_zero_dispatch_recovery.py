"""Complete temporary zero-dispatch proofs. No real Agent/model/ledger mutation."""
from copy import deepcopy
import importlib.util
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).parents[2]
def load(name,file):
    spec=importlib.util.spec_from_file_location(name,ROOT/'tools'/file)
    value=importlib.util.module_from_spec(spec);spec.loader.exec_module(value);return value
m=load('_zero_recovery_operator','old_route_execute.py')
q=load('_zero_recovery_queue','old_route_runner.py')


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.sync=patch.object(q.os,'fsync');self.sync.start();self.addCleanup(self.sync.stop)
        self.evidence=self.record(self.root/'authorization.json',dict(explicit_human_authorization=True))
        old=dict(group_id='g1',experiment_id='experiment',config={'sha256':'config'},freeze={'sha256':'f'*64},
            collection={'sha256':'collection'},agent_zip={'sha256':'agent'},model={'model':'frozen'},
            authority_id='authority',period_id='period',authority_lock='/original/authority.lock',
            native_authorization_sha256='auth',successor_grant_sha256='successor',budget_amendment={'sha256':'cap'},
            effective_combined_cap_cny='200',account_identity_sha256='account',fixed_denominator=200,
            max_workers=4,agent_total_seconds=1200)
        self.original=self.record(self.root/'g1.json',old);rows=[];prior=[];claims={}
        for n in range(4):
            cid='case-'+str(n);case=self.root/'cases'/cid;output=case/'workspace/output'
            request=dict(case_id=cid,task_id='task-'+str(n),experiment_id='experiment',freeze_sha256='f'*64)
            sha=m.digest(request);bind=dict(case_id=cid,task_id=request['task_id'],request_sha256=sha)
            prep=self.record(case/'old-route-preparation.json',dict(request=request))
            request_ref=self.record(self.root/(cid+'-request.json'),request)
            claim=dict(schema='buildbench-old-route-claim-v1',group_id='g1',group_sha256=self.original['sha256'],
                **bind,stage_request=request);claim['claim_id']=m.digest(claim)
            claim_ref=self.record(case/'claim.json',claim);claims[claim['claim_id']]=dict(claim=claim,claim_ref=claim_ref,status='closed')
            start=self.record(output/'process-start-v2.json',dict(**bind,started_at='2026-11-07T00:00:00+00:00'))
            cleanup=self.record(output/'process-cleanup-v1.json',dict(**bind,state='closed'))
            exit=self.record(output/'process-exit.json',dict(**bind,process_start=start,cleanup=cleanup,
                exit_code=1,timed_out=False,finished_at='2026-11-07T00:01:40+00:00'))
            stage_body=dict(schema='buildbench-old-route-stage-v1',group=self.original,claim=claim_ref,request=request,request_sha256=sha)
            stage=self.record(case/'stage.json',stage_body);closed=self.record(case/'closed.json',stage_body)
            terminal=self.record(case/'terminal.json',dict(schema='buildbench-old-route-case-terminal-v1',**bind,
                claim_ref=claim_ref,execution_state='exited',process_exit=exit,stage=stage,closed_stage=closed))
            failure_body=dict(phase='account_GET',entered_transport=False,intent_id=None,billing='no_native_intent_confirmed',
                group=self.original,claim=claim_ref,task_id=request['task_id'],request_sha256=sha,
                exception=dict(code='old_route_credential_identity_changed'))
            failure=self.record(case/'failure.json',failure_body)
            tree=[];tree_sha=m.digest(tree)
            baseline=self.record(case/'baseline.json',dict(schema='generic-hosted-native-baseline-v1',source=tree))
            tree_ref=self.record(case/'tree.json',tree)
            source_body=dict(schema='buildbench-old-route-source-result-v1',source_state='unchanged',delivery_status='agent_error',
                candidate=None,request=request,process_exit=q.read(exit['path']),source_tree_sha256=tree_sha)
            archive=self.record(case/'archive.json',source_body)
            execution=self.record(case/'old-route-execution.json',dict(schema='buildbench-old-route-execution-v1',**bind,
                group_ref=self.original,freeze_sha256='f'*64,actual_Agent_executed=True,status='agenterror',claim_ref=claim_ref,
                process_exit=exit,stage=stage,closed_stage=closed,terminal=terminal,source=dict(record=archive),
                gateway_failure=dict(**failure_body,diagnostic_ref=failure),
                native_terminal=dict(schema='buildbench-old-route-claim-finished-v1',status='closed',claim_ref=claim_ref,terminal=terminal)))
            worker_intent=self.record(case/'worker-process-intent.json',dict(case_id=cid))
            prior.append(dict(case_id=cid,execution=execution,worker_intent=worker_intent,process_start=start,process_exit=exit))
            rows.append(dict(schema='buildbench-old-route-zero-dispatch-case-recovery-v1',case_id=cid,recovery_id='zero-recovery',
                old_case_directory=str(case),recovery_directory=str(case/'zero-dispatch-recovery/zero-recovery'),
                stage_request=request_ref,stage_request_extracted_from=prep,request_sha256=sha,original_execution=execution,
                process_start=start,process_exit=exit,process_cleanup=cleanup,claim_ref=claim_ref,stage=stage,closed_stage=closed,
                gateway_failure=failure,original_source_unchanged=True,native_model_requests=0,entered_transport=False,
                explicit_reentry_authorized=True,agent_seconds_used=100,remaining_seconds=1100,
                source_identity=dict(archive_ref=archive,baseline_ref=baseline,tree_ref=tree_ref,source_tree_sha256=tree_sha)))
        self.snapshot=dict(runner_intents={},old_route_groups={'g1':dict(group_authorization=self.original,claims=claims)})
        snapshot=self.record(self.root/'native-snapshot.json',self.snapshot)
        prior_ref=self.record(self.root/'prior.json',dict(schema='buildbench-old-route-prior-executed-cases-v1',
            experiment_id='experiment',group_authorization=self.original,cases=prior))
        previous={**old,'group_id':'g1-source-v2','continuation_of':self.original,
            'prior_executed_cases':prior_ref,'explicit_human_authorization':True}
        self.predecessor=self.record(self.root/'g2.json',previous)
        self.rows=[]
        for index,row in enumerate(rows):
            row.update(native_snapshot=snapshot)
            ref=self.record(self.root/('proof-'+str(index)+'.json'),row)
            self.rows.append({**row,'record':ref})
        self.manifest=dict(schema='buildbench-old-route-zero-dispatch-recovery-v1',experiment_id='experiment',freeze_sha256='f'*64,
            original_group_authorization=self.original,predecessor_group_authorization=self.predecessor,
            authorization_evidence=self.evidence,cases=self.rows)
        self.policy={**previous,'group_id':'g1-source-v2-source-v3','continuation_of':self.predecessor,
            'authorization_evidence':self.evidence,'zero_dispatch_recoveries':self.record(self.root/'manifest.json',self.manifest)}
        self.config=dict(cases=[dict(case_id='case-'+str(n)) for n in range(200)],hosted_rounds=dict(batch_root=str(self.root)))

    def record(self,path,value):q.once(path,value);return q.ref(path)

    def bindings(self):return m.recovery_bindings(self.policy,self.config,m.prior_executed_cases(self.policy,self.config))

    def rewrite_case(self,change):
        row={k:v for k,v in self.rows[0].items() if k!='record'};change(row)
        q.save(Path(self.rows[0]['record']['path']),row);self.rows[0]={**row,'record':q.ref(self.rows[0]['record']['path'])}
        self.manifest['cases']=self.rows;q.save(self.root/'manifest.json',self.manifest)
        self.policy['zero_dispatch_recoveries']=q.ref(self.root/'manifest.json')

    def test_exact_zero_proofs_enable_four_mapped_recoveries_with1100_remaining(self):
        directories,seconds,proofs=self.bindings()
        self.assertEqual(set(directories),{'case-0','case-1','case-2','case-3'})
        self.assertEqual(set(seconds.values()),{1100})
        context=SimpleNamespace(prior_executed_cases=frozenset(directories),recovery_directories=directories)
        for cid in directories:m.require_unexecuted(context,cid)
        self.assertEqual(proofs['case-0'],self.rows[0]['record'])

    def test_any_native_unknown_for_same_request_refuses_recovery(self):
        self.snapshot['runner_intents']['unknown']=dict(status='unknown',intent=dict(stage_sha256=self.rows[0]['request_sha256']))
        q.save(self.root/'native-snapshot.json',self.snapshot)
        new=q.ref(self.root/'native-snapshot.json')
        self.rewrite_case(lambda row:row.update(native_snapshot=new))
        with self.assertRaisesRegex(ValueError,'native request history'):self.bindings()

    def test_authorized_numbers_cannot_reset_actual_cumulative_time(self):
        self.rewrite_case(lambda row:row.update(agent_seconds_used=0,remaining_seconds=1200))
        with self.assertRaisesRegex(ValueError,'cumulative Agent time'):self.bindings()

    def test_unknown_transport_flag_cannot_be_re_admitted(self):
        self.rewrite_case(lambda row:row.update(entered_transport=True))
        with self.assertRaisesRegex(ValueError,'Case identity changed'):self.bindings()

    def test_earlier_transport_entry_cannot_be_hidden_by_final_failure(self):
        bad=self.record(self.root/'earlier-failure.json',dict(entered_transport=True,intent_id=None))
        self.rewrite_case(lambda row:row.update(gateway_failures=[row['gateway_failure'],bad]))
        with self.assertRaisesRegex(ValueError,'transport history'):self.bindings()

    def test_maintenance_source_inherits_prior_recovery_directories(self):
        predecessor=self.record(self.root/'maintenance-predecessor.json',self.policy)
        self.policy={**self.policy,'group_id':self.policy['group_id']+'-maintenance',
            'continuation_of':predecessor,'maintenance_continuation':True}
        self.policy.pop('zero_dispatch_recoveries')
        directories,seconds,_=self.bindings()
        self.assertEqual(set(directories),{'case-0','case-1','case-2','case-3'})
        self.assertEqual(set(seconds.values()),{1100})


if __name__=='__main__':unittest.main()
