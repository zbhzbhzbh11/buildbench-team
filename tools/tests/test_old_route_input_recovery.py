"""Isolated0Agent/0Native recovery proofs; no financial writer or runtime."""
from copy import deepcopy
import json,tempfile,unittest
from pathlib import Path
from tools.evident_eval import case_batch as b,case_catalog as c
from tools import old_route_worker as worker
try:
    from tools import old_route_input_recovery as recovery
except ImportError:recovery=None

class PreparedInputRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(recovery,'missing explicit prepared input recovery')
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.authority=self.root/'budget'
        self.cid='fixture-case';self.old=self.root/'batch/cases'/self.cid;self.old.mkdir(parents=True)
        self.config=dict(experiment_id='new-independent',agent_total_seconds=1200,allowed_roots=[str(self.root)],hosted_rounds=dict(batch_root=str(self.root/'batch')),cases=[dict(case_id=cid,original_sha256='a'*64,input_materials={}) for cid in (self.cid,'second-case')])
        self.cfgref=self.save(self.root/'config.json',self.config);self.freeze=self.save(self.root/'freeze.json',{'config':self.config})
        self.original=dict(experiment_id='new-independent',config=self.cfgref,freeze=self.freeze,authority_id='same-authority',authority_lock=str(self.authority/'authority.lock'),group_id='old',native_authorization_sha256='3'*64,successor_grant_sha256='4'*64)
        self.groupref=self.save(self.root/'old-group.json',self.original)
        self.auth=self.save(self.root/'approval.json',{'scope':'free_fixture'})
        self.policy=dict(self.original,group_id='new',continuation_of=self.groupref,preparation_overlay=None,authorization_evidence=self.auth,explicit_human_authorization=True)
        self.request=worker._request(self.config,self.cid,self.freeze['sha256']);self.requestref=self.save(self.root/'request.json',self.request)
        self.error=self.save(self.old/'error.json',dict(schema='buildbench-old-route-worker-error-v1',case_id=self.cid,phase='prepare',error_type='ReadError'))
        self.execution=self.save(self.old/'old-route-execution.json',dict(schema='buildbench-old-route-execution-v1',case_id=self.cid,status='inputblocked',actual_Agent_executed=False,config_sha256=c.digest(self.config),freeze_sha256=self.freeze['sha256'],group_ref=self.groupref,error=self.error))
        self.intent=self.save(self.old/'worker-process-intent.json',dict(schema='buildbench-old-route-worker-process-intent-v1',case_id=self.cid,automatic_replay=False))
        self.process=self.save(self.old/'worker-process.json',dict(schema='buildbench-old-route-worker-process-v1',case_id=self.cid,pid=99999999,proc_start_ticks=1,boot_id='old'))
        self.exit=self.save(self.old/'worker-exit.json',dict(schema='buildbench-old-route-worker-exit-v1',case_id=self.cid,exit_code=0))
        self.state=dict(schema='evidence-release-budget-state-v2',authority_id='same-authority',authorization_sha256='3'*64,
            owner='runner200',legacy_project_policy='frozen_opening_no_active_cap',handoff=dict(successor_authorization_sha256='4'*64),runner_intents={},old_route_groups={})
        self.snapshot=self.save(self.root/'snapshot.json',self.state);self.save(self.authority/'authority.json',self.state)
        self.proof=dict(schema='buildbench-old-route-prepared-input-case-recovery-v1',case_id=self.cid,experiment_id=self.config['experiment_id'],config_sha256=c.digest(self.config),freeze_sha256=self.freeze['sha256'],original_group_authorization=self.groupref,old_case_directory=str(self.old),recovery_id='input-v1',recovery_directory=str(self.old/'zero-dispatch-recovery/input-v1'),stage_request=self.requestref,task_id=self.request['task_id'],request_sha256=c.digest(self.request),original_execution=self.execution,original_error=self.error,worker_intent=self.intent,worker_process=self.process,worker_exit=self.exit,original_preparation=None,baseline=None,native_snapshot=self.snapshot,actual_Agent_started=False,agent_seconds_used=0,remaining_seconds=1200,model_requests=0)
        self.proofpath=self.root/'proof.json';self.manifestpath=self.root/'manifest.json';self.additional_items=[]
    def save(self,path,value):
        path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(value,ensure_ascii=False));return b.ref(path)
    def binding(self):
        p=self.save(self.proofpath,self.proof)
        return self.save(self.manifestpath,dict(schema='buildbench-old-route-prepared-input-recoveries-v1',experiment_id=self.config['experiment_id'],config=self.cfgref,freeze=self.freeze,predecessor_group_authorization=self.groupref,preparation_overlay=None,authorization_evidence=self.auth,explicit_human_authorization=True,cases=[dict(case_id=self.cid,record=p),*self.additional_items]))
    def validate(self):return recovery.validate(self.policy,self.config,self.binding())
    def test_valid_preclaim_failure_maps_new_directory_without_writing_original(self):
        before={p:p.read_bytes() for p in self.old.rglob('*') if p.is_file()}
        directories,seconds,proofs=self.validate()
        self.assertEqual(directories[self.cid],Path(self.proof['recovery_directory']));self.assertEqual(seconds[self.cid],1200)
        self.assertEqual(proofs[self.cid],b.ref(self.proofpath));self.assertFalse(Path(self.proof['recovery_directory']).exists())
        self.assertEqual(before,{p:p.read_bytes() for p in before});self.assertEqual(self.validate(),(directories,seconds,proofs))
    def test_paid_unknown_same_case_or_stage_in_live_native_refuses(self):
        for status in ('settled','unknown','sending','reserved'):
            with self.subTest(status=status):
                live=deepcopy(self.state);live['runner_intents']['id']=dict(status=status,intent=dict(stage_sha256=c.digest(self.request)))
                self.save(self.authority/'authority.json',live)
                with self.assertRaisesRegex(ValueError,'Native|native'):self.validate()
    def test_wrong_identity_original_error_and_agent_intent_refuse(self):
        self.proof['task_id']='wrong'
        with self.assertRaises(ValueError):self.validate()
        self.proof['task_id']=self.request['task_id'];output=self.old/'workspace/output';output.mkdir(parents=True);(output/'process-intent.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'Agent|agent'):self.validate()
    def test_active_claim_even_without_native_intent_refuses(self):
        live=deepcopy(self.state);live['old_route_groups']['group']=dict(claims={'c':dict(status='active',claim=dict(case_id=self.cid,stage_request=self.request))})
        self.save(self.authority/'authority.json',live)
        with self.assertRaisesRegex(ValueError,'claim'):self.validate()
    def test_existing_partial_recovery_is_not_replayed(self):
        target=Path(self.proof['recovery_directory']);(target/'workspace').mkdir(parents=True)
        with self.assertRaisesRegex(ValueError,'partial|existing'):self.validate()
    def test_destination_worker_envelope_allowed_but_unknown_file_rejected(self):
        target=Path(self.proof['recovery_directory']);target.mkdir(parents=True)
        self.save(target/'worker-process-intent.json',dict(schema='buildbench-old-route-worker-process-intent-v1',case_id=self.cid,automatic_replay=False))
        self.validate();(target/'mystery').write_text('x')
        with self.assertRaisesRegex(ValueError,'partial|existing'):self.validate()
    def test_old_worker_must_be_proven_dead_and_legacy_unrelated_unknown_is_preserved(self):
        import os
        raw=(Path('/proc')/str(os.getpid())/'stat').read_text().rsplit(')',1)[1].split()
        self.proof['worker_process']=self.save(self.old/'worker-process.json',dict(schema='buildbench-old-route-worker-process-v1',case_id=self.cid,pid=os.getpid(),proc_start_ticks=int(raw[19]),boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip()))
        with self.assertRaisesRegex(ValueError,'worker'):self.validate()
    def test_duplicate_case_and_different_freeze_refuse(self):
        self.policy['freeze']=dict(self.freeze,sha256='b'*64)
        with self.assertRaises(ValueError):self.validate()
    def test_no_explicit_scope_authorization_is_never_inferred_from_zero_cost(self):
        self.policy['explicit_human_authorization']=False
        with self.assertRaisesRegex(ValueError,'authorization'):self.validate()
    def test_unrelated_legacy_unknown_is_preserved_and_not_a_replay_gate(self):
        live=deepcopy(self.state);live['runner_intents']['legacy']=dict(status='unknown',reserve_cny='2.225152',intent=dict(stage_sha256='unrelated'))
        self.save(self.authority/'authority.json',live);before=(self.authority/'authority.json').read_bytes();self.validate()
        self.assertEqual((self.authority/'authority.json').read_bytes(),before)
    def test_claimed_same_case_different_task_in_old_epoch_is_still_history(self):
        live=deepcopy(self.state);claim=dict(case_id=self.cid,stage_request=dict(self.request,task_id='other'))
        live['old_route_groups']['old']=dict(claims={'c':dict(status='closed',claim=claim,claim_ref={'sha256':'claim'})})
        live['runner_intents']['old']=dict(status='settled',old_route_claim={'sha256':'claim'},intent=dict(stage_sha256='different'))
        self.save(self.authority/'authority.json',live)
        with self.assertRaisesRegex(ValueError,'Native_history'):self.validate()
    def test_claim_reference_without_matching_closed_native_entry_is_not_proof(self):
        value=json.loads(Path(self.execution['path']).read_text());value['claim_ref']=self.save(self.root/'claim.json',dict(stage_request=self.request))
        self.proof['original_execution']=self.save(Path(self.execution['path']),value)
        with self.assertRaisesRegex(ValueError,'claim|terminal'):self.validate()
    def test_unknown_native_schema_is_not_guessed(self):
        live=deepcopy(self.state);live['schema']='unknown-v9';self.save(self.authority/'authority.json',live)
        with self.assertRaisesRegex(ValueError,'snapshot_identity'):self.validate()
    def test_real_native75_v2_snapshot_matches_its_bound_authority_and_refuses_v1(self):
        import hashlib
        base=Path('/mnt/d/竞赛/build-bench/测试结果/runner200-old-route061-20261107')
        snapshot=base/'tariff-maintenance-v1/sealed-plan-v1/native-input-proof-snapshot.json'
        if not snapshot.is_file():self.skipTest('published real Native75 snapshot unavailable')
        raw=snapshot.read_bytes();state=json.loads(raw);policy=json.loads((base/'production-v9/group-authorization.json').read_bytes())
        writer=Path(policy['native_writer']['path'])
        self.assertEqual(hashlib.sha256(writer.read_bytes()).hexdigest(),'75ed807500c795db0163abdd0e71c11569dd6d3bf5756a0f92313a25ba183375')
        config=json.loads(Path(policy['config']['path']).read_bytes())
        request=worker._request(config,'launchpad-kinetic-arm64-amd64-mathcomp-finmap-06543f59cc91',policy['freeze']['sha256'])
        self.assertEqual(state['schema'],'evidence-release-budget-state-v2')
        try:recovery._native_zero(state,policy,request)
        except ValueError as e:self.fail('real frozen Native75 v2 rejected: '+str(e))
        state['schema']='evidence-release-budget-state-v1'
        with self.assertRaisesRegex(ValueError,'snapshot_identity'):recovery._native_zero(state,policy,request)
        self.assertEqual(snapshot.read_bytes(),raw)
    def test_v2_authorization_owner_and_successor_mismatch_refuse(self):
        variants=[dict(authorization_sha256='0'*64),dict(owner='release061'),
            dict(legacy_project_policy='active_project_cap'),dict(handoff=dict(successor_authorization_sha256='0'*64))]
        for fields in variants:
            with self.subTest(fields=fields):
                live=dict(self.state,**fields);self.save(self.authority/'authority.json',live)
                with self.assertRaisesRegex(ValueError,'snapshot_identity'):self.validate()
    def test_manifest_builder_only_publishes_new_output_and_repeated_plan_is_readonly(self):
        self.assertTrue(callable(getattr(recovery,'prepare_manifest',None)))
        before={p:p.read_bytes() for p in self.old.rglob('*') if p.is_file()}
        out=self.root/'proof-publication'
        reference=recovery.prepare_manifest(self.policy,self.config,[self.cid],native_snapshot_ref=self.snapshot,
            recovery_id='input-new',output_directory=out)
        self.assertEqual(recovery.validate(self.policy,self.config,reference)[1],{self.cid:1200})
        frozen={p:p.read_bytes() for p in out.iterdir()}
        self.assertEqual(recovery.prepare_manifest(self.policy,self.config,[self.cid],native_snapshot_ref=self.snapshot,
            recovery_id='input-new',output_directory=out),reference)
        self.assertEqual(frozen,{p:p.read_bytes() for p in frozen})
        self.assertEqual(before,{p:p.read_bytes() for p in before})
    def second_case_item(self):
        cid2='second-case';p2=json.loads(json.dumps(self.proof).replace(self.cid,cid2))
        req2=worker._request(self.config,cid2,self.freeze['sha256'])
        p2['stage_request']=self.save(self.root/'second-request.json',req2);p2['task_id']=req2['task_id'];p2['request_sha256']=c.digest(req2)
        for key in ('original_error','worker_intent','worker_process','worker_exit'):
            doc=json.loads(Path(self.proof[key]['path']).read_text().replace(self.cid,cid2));p2[key]=self.save(Path(p2[key]['path']),doc)
        doc=json.loads(Path(self.execution['path']).read_text().replace(self.cid,cid2));doc['error']=p2['original_error'];p2['original_execution']=self.save(Path(p2['original_execution']['path']),doc)
        return dict(case_id=cid2,record=self.save(self.root/'proof-second.json',p2))
    def test_live_exact_claim_sibling_console_without_intent_is_observation_only(self):
        # Fault injection: _run normally fsyncs intent before opening console.
        # Use the real worker fingerprint/receipt shape, never a paid process.
        import os
        from tools import old_route_execute_worker as execution
        self.additional_items=[self.second_case_item()];manifest=self.binding()
        declaring=dict(self.policy,prepared_input_recoveries=manifest);groupref=self.save(self.root/'new-group.json',declaring)
        target=Path(self.proof['recovery_directory']);output=target/'workspace/output';output.mkdir(parents=True);(output/'console.log').write_text('fixture partial')
        process=execution._identity(os.getpid())
        self.save(target/'worker-process.json',dict(schema='buildbench-old-route-worker-process-v1',case_id=self.cid,**process))
        claim=dict(case_id=self.cid,stage_request=self.request,worker=process)
        claimref=self.save(self.root/'live-claim.json',claim)
        live=deepcopy(self.state);live['old_route_groups']['new']=dict(group_authorization=groupref,claims={'c':dict(status='active',claim=claim,claim_ref=claimref)})
        self.save(self.authority/'authority.json',live)
        try:directories,_,_=recovery.validate(declaring,self.config,manifest,current_group_ref=groupref)
        except (ValueError,FileNotFoundError) as e:self.fail('legitimate live sibling blocked another case: '+str(e))
        self.assertEqual(set(directories),{self.cid,'second-case'})
        with self.assertRaises(ValueError):recovery.destination_state(target,dict(self.proof,_reference=b.ref(self.proofpath)),groupref,for_execute=True)
        partial=target/'old-route-execution.json';partial.write_text('')
        try:self.assertEqual(set(recovery.validate(declaring,self.config,manifest,current_group_ref=groupref)[0]),{self.cid,'second-case'})
        except ValueError as e:self.fail('verified live sibling partial publication blocked another case: '+str(e))
        with self.assertRaises(ValueError):recovery.destination_state(target,dict(self.proof,_reference=b.ref(self.proofpath)),groupref,for_execute=True)
        partial.unlink()
        self.save(self.authority/'authority.json',self.state)
        with self.assertRaisesRegex(ValueError,'partial|unconfirmed|existing'):
            recovery.validate(declaring,self.config,manifest,current_group_ref=groupref)
    def test_real_preparation_failure_result_without_task_does_not_block_sibling(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from tools import old_route_execute_worker as execution
        self.additional_items=[self.second_case_item()];manifest=self.binding()
        declaring=dict(self.policy,prepared_input_recoveries=manifest);groupref=self.save(self.root/'new-group.json',declaring)
        maps=recovery.validate(declaring,self.config,manifest,current_group_ref=groupref)
        def fail_prepare(*a,**k):raise ValueError('isolated prepare failure')
        ctx=SimpleNamespace(config=self.config,queue=SimpleNamespace(read=c.read,ref=b.ref,once=b.once,digest=c.digest),
            group_ref=groupref,freeze_sha256=self.freeze['sha256'],case_root=self.old.parent,
            recovery_directories=maps[0],recovery_remaining_seconds=maps[1],recovery_proofs=maps[2],input_recovery_module=recovery,
            worker_module=SimpleNamespace(prepare=fail_prepare),shared_stop_codes=set(),group_root=self.root/'batch')
        with patch.object(execution.subprocess,'Popen',side_effect=AssertionError('no Agent')):result=execution.execute(ctx,self.cid)
        self.assertEqual(result['status'],'inputblocked');self.assertEqual(result['failed_phase'],'prepare');self.assertFalse(result['actual_Agent_executed'])
        self.assertNotIn('task_id',result);self.assertNotIn('request_sha256',result)
        saved=Path(self.proof['recovery_directory'])/'old-route-execution.json';before=saved.read_bytes()
        try:again=recovery.bindings(declaring,self.config,current_group_ref=groupref)
        except ValueError as e:self.fail('saved0Agent prepare failure blocked sibling: '+str(e))
        self.assertEqual(set(again[0]),{self.cid,'second-case'});self.assertEqual(saved.read_bytes(),before)
        with patch.object(execution.subprocess,'Popen',side_effect=AssertionError('no replay')):self.assertEqual(execution.execute(ctx,self.cid),result)
        live=deepcopy(self.state);live['runner_intents']['unexpected']=dict(status='unknown',intent=dict(stage_sha256=c.digest(self.request)))
        self.save(self.authority/'authority.json',live)
        with self.assertRaises(ValueError):recovery.bindings(declaring,self.config,current_group_ref=groupref)
    def test_authorized_recovery_ancestor_is_observed_while_second_case_stays_eligible(self):
        cid2='second-case';p2=json.loads(json.dumps(self.proof).replace(self.cid,cid2))
        req2=worker._request(self.config,cid2,self.freeze['sha256'])
        p2['stage_request']=self.save(self.root/'second-request.json',req2);p2['task_id']=req2['task_id'];p2['request_sha256']=c.digest(req2)
        for key in ('original_error','worker_intent','worker_process','worker_exit'):
            oldref=self.proof[key];doc=json.loads(Path(oldref['path']).read_text().replace(self.cid,cid2));p2[key]=self.save(Path(p2[key]['path']),doc)
        doc=json.loads(Path(self.execution['path']).read_text().replace(self.cid,cid2));doc['error']=p2['original_error'];p2['original_execution']=self.save(Path(p2['original_execution']['path']),doc)
        self.additional_items=[dict(case_id=cid2,record=self.save(self.root/'proof-second.json',p2))]
        manifest=self.binding();declaring=dict(self.policy,prepared_input_recoveries=manifest)
        g10ref=self.save(self.root/'g10.json',declaring);g11ref=self.save(self.root/'g11.json',dict(declaring,group_id='g11',continuation_of=g10ref))
        target=Path(self.proof['recovery_directory']);target.mkdir(parents=True)
        fingerprint=dict(pid=99999998,proc_start_ticks=2,boot_id='old')
        self.save(target/'worker-process.json',dict(schema='buildbench-old-route-worker-process-v1',case_id=self.cid,**fingerprint))
        self.save(target/'old-route-execution.json',dict(schema='buildbench-old-route-execution-v1',case_id=self.cid,recovery_proof=b.ref(self.proofpath),group_ref=g10ref,task_id=self.request['task_id'],request_sha256=c.digest(self.request),config_sha256=c.digest(self.config),freeze_sha256=self.freeze['sha256'],status='modified'))
        claim=dict(case_id=self.cid,stage_request=self.request,worker=fingerprint)
        claimref=self.save(self.root/'new-claim.json',claim)
        live=deepcopy(self.state);live['old_route_groups']['g10']=dict(group_authorization=g10ref,claims={'c':dict(status='closed',claim=claim,claim_ref=claimref)})
        live['runner_intents']['paid']=dict(status='settled',old_route_claim=claimref,old_route_group=g10ref,intent=dict(stage_sha256=c.digest(self.request)))
        self.save(self.authority/'authority.json',live)
        directories,seconds,proofs=recovery.validate(declaring,self.config,manifest,current_group_ref=g11ref)
        self.assertEqual(set(directories),{self.cid,cid2});self.assertFalse(directories[cid2].exists())
        inherited=json.loads(Path(g11ref['path']).read_text())
        self.assertEqual(recovery.bindings(inherited,self.config,current_group_ref=g11ref),(directories,seconds,proofs))
        self.assertEqual(recovery.destination_state(target,dict(self.proof,_reference=proofs[self.cid]),g10ref,for_execute=True),'completed_observe_only')
        live['runner_intents']['paid']['status']='unknown';self.save(self.authority/'authority.json',live)
        before=(self.authority/'authority.json').read_bytes()
        self.assertEqual(recovery.bindings(inherited,self.config,current_group_ref=g11ref),(directories,seconds,proofs))
        self.assertEqual((self.authority/'authority.json').read_bytes(),before)
        live['old_route_groups']['g10']['group_authorization']=self.groupref;self.save(self.authority/'authority.json',live)
        with self.assertRaises(ValueError):recovery.validate(declaring,self.config,manifest,current_group_ref=g11ref)

if __name__=='__main__':unittest.main()
