"""Hash-bound proof fixtures and a temporary in-memory transaction, no network."""
from copy import deepcopy
from pathlib import Path
import os
import tempfile
import unittest

from tools.evident_eval import case_catalog as c, case_batch as b, hosted_budget_period as budget
from tools.evident_eval.source import save
from tools.evident_eval.tests import test_hosted_budget_amendment as amendment_tests
from tools.evident_eval.tests import test_hosted_budget_period as period_tests


class ParallelBudgetAdmissionTests(unittest.TestCase):
    setUp = period_tests.IncrementalBudgetTests.setUp

    def fixture(self):
        from tools.evident_eval import central_coordinator as m
        self.m=m
        self.config['agent']={'zip':{'sha256':'a'*64}}
        self.config['cases']=[{'case_id':'case-%03d'%i} for i in range(100)]
        amendment=amendment_tests.AmendedPeriodTests.amendment(self)
        root=Path(self.authorization['budget_amendment']['path']).parent
        own_freeze=b.ref(root/'batch/freeze.json')
        other=deepcopy(self.config);other['experiment_id']='other'
        other['cases']=[{'case_id':'case-%03d'%i} for i in range(100,200)]
        other['hosted_rounds']['batch_root']=str(root/'other')
        save(root/'other/freeze.json',{'config':other,'simulation':False})
        collection=dict(fixed_denominator=200,fixed_case_ids=['case-%03d'%i for i in range(200)],partitions=[
            dict(root=str(root/'batch'),case_ids=[r['case_id'] for r in self.config['cases']],freeze=own_freeze),
            dict(root=str(root/'other'),case_ids=[r['case_id'] for r in other['cases']],freeze=b.ref(root/'other/freeze.json'))])
        save(root/'collection.json',collection)
        cap=c.read(self.authorization['budget_amendment']['path'])
        proof=dict(schema=m.PARALLEL_SCHEMA,scope=m.PARALLEL_SCOPE,explicit_human_authorization=True,max_slots=2,
            effective_combined_cap_cny='200',budget_amendment=amendment.reference,model=self.config['model'],
            account_identity_sha256=self.period['account_identity_sha256'],
            agent_zip_sha256='a'*64,native_authorization_sha256='4'*64,scheduler_module=b.ref(Path(m.__file__).resolve()),
            collection=b.ref(root/'collection.json'),freeze_set=[p['freeze'] for p in collection['partitions']],
            gateway=cap['effective_gateway'],native_writer=cap['native_writer'],
            code_review=cap['authorization_evidence'],authorization_evidence=cap['authorization_evidence'],
            **{k:self.period[k] for k in ('authority_id','period_id','authority_lock','successor_grant_sha256')})
        save(root/'parallel.json',proof);self.authorization['parallel_admission']=b.ref(root/'parallel.json')
        self.root=root;self.proof=proof
        def identity(pid=None):
            return dict(pid=os.getpid() if pid is None else pid,proc_start_ticks=11,boot_id='fixture-boot')
        self.identity=identity
        self.policy=m.ParallelAdmission(self.config,self.authorization,self.period,process_resolver=identity)
        self.live.update(effective_combined_cap_cny='200',budget_cap_amendment=amendment.reference,
            parallel_authorization=self.policy.reference,parallel_claims={},parallel_dispatch_allowed=True,
            parallel_blocking_reasons=[],active_claimed_intent_ids=[],unowned_open_intent_ids=[],blocking_unknown_intent_ids=[])
        self.live['parallel_scheduler']=dict(**identity(),scheduler_id=c.digest(dict(
            authorization_sha256=self.policy.reference['sha256'],**identity())))
        self.stage=dict(experiment_id='runner-new',freeze_sha256=own_freeze['sha256'],case_id='case-000',round=1)
        self.stage['task_id']=c.digest(self.stage)[:32]
        self.own=self.claim(self.stage,0,identity())
        other_stage=dict(experiment_id='other',freeze_sha256=collection['partitions'][1]['freeze']['sha256'],case_id='case-100',round=1)
        other_stage['task_id']=c.digest(other_stage)[:32]
        self.other=self.claim(other_stage,1,identity(9876))
        self.live['requests'].append(dict(id='other-intent',period_id='period-a',scope='runner200',status='sending',
            reservation_cny='2.225152',cost_cny=None,stage_sha256=c.digest(other_stage),payload_sha256='e'*64))
        self.refresh()
        self.gate=budget.IncrementalRequestGate(self.config,self.authorization,self.period,self.old,self.closing,
            clock=lambda:self.now,budget_amendment=amendment,parallel_admission=self.policy)

    def claim(self,stage,slot,worker):
        claim=dict(schema=self.m.CLAIM_SCHEMA,slot=slot,scheduler_id=self.live['parallel_scheduler']['scheduler_id'],
            authorization_sha256=self.policy.reference['sha256'],worker=worker,request_sha256=c.digest(stage),
            **{key:stage[key] for key in ('experiment_id','freeze_sha256','case_id','task_id')})
        claim['claim_id']=c.digest(claim);path=self.root/(str(slot)+'.claim.json');save(path,claim)
        reference=b.ref(path)
        self.live['parallel_claims'][claim['claim_id']]=dict(claim=claim,claim_ref=reference,status='active',stage_request=stage)
        return reference

    def refresh(self):
        self.live['active_claimed_intent_ids']=[row['id'] for row in self.live['requests']
            if row['scope']=='runner200' and row['status'] in ('reserved','sending')]
        self.live['halted']=bool(self.live['active_claimed_intent_ids'])

    def transaction(self):
        fixture=self
        class Tx(period_tests.Transaction):
            parallel_claim=fixture.own
            def __enter__(self): fixture.in_transaction=True;return self
            def __exit__(self,*args):fixture.in_transaction=False
            def snapshot(self):fixture.refresh();return fixture.live
            def reserve(self,intent):self.fixture.live['requests'].append(dict(intent))
        return Tx(self)

    def test_other_claimed_inflight_is_allowed_and_transport_runs_after_transaction(self):
        self.fixture();self.in_transaction=False
        def send():
            self.assertFalse(self.in_transaction)
            return 'one-response'
        answer=self.gate.dispatch(self.stage,1,'f'*64,self.transaction(),send,input_token_upper_bound=1000,output_token_limit=16000)
        self.assertEqual(answer,'one-response')
        self.assertEqual(len(self.live['requests']),3)
        self.assertEqual(str(self.gate.totals(self.live)['committed']),'7.450304')

    def test_unknown_unowned_or_native_stop_never_get_parallel_exception(self):
        self.fixture()
        for changes in [dict(parallel_dispatch_allowed=False,parallel_blocking_reasons=['STOP']),
                        dict(blocking_unknown_intent_ids=['invented']),
                        dict(unowned_open_intent_ids=['other-intent'])]:
            with self.subTest(changes=changes):
                snapshot=deepcopy(self.live);snapshot.update(changes)
                with self.assertRaises(ValueError):self.policy.check_snapshot(snapshot,self.stage,self.own)

    def test_forged_claim_source_or_worker_is_rejected(self):
        self.fixture()
        for field,value in [('parallel_authorization',{}),('parallel_claims',{}),('parallel_scheduler',{})]:
            with self.subTest(field=field):
                snapshot=deepcopy(self.live);snapshot[field]=value
                with self.assertRaises(ValueError):self.policy.check_snapshot(snapshot,self.stage,self.own)
        Path(self.other['path']).write_text('{}')
        with self.assertRaises(ValueError):self.policy.check_snapshot(self.live,self.stage,self.own)

    def test_full_proof_cannot_change_model_cap_source_or_freeze(self):
        self.fixture()
        for field,value in [('model',{}),('budget_amendment',{}),('max_slots',3),('freeze_set',[]),('scheduler_module',{})]:
            with self.subTest(field=field):
                path=self.root/'parallel.json';save(path,dict(self.proof,**{field:value}))
                self.authorization['parallel_admission']=b.ref(path)
                with self.assertRaises(ValueError):self.m.ParallelAdmission(self.config,self.authorization,self.period,process_resolver=self.identity)

    def test_native_registry_must_include_bound_stage_and_unique_slot(self):
        self.fixture()
        snapshot=deepcopy(self.live)
        entry=next(iter(snapshot['parallel_claims'].values()))
        entry['stage_request']['case_id']='different'
        with self.assertRaises(ValueError):self.policy.check_snapshot(snapshot,self.stage,self.own)

    def test_real_unknown_keeps_its_reservation_and_blocks_transport(self):
        self.fixture();row=self.live['requests'][-1];row['status']='unknown'
        self.live.update(active_claimed_intent_ids=[],blocking_unknown_intent_ids=['other-intent'],
            parallel_dispatch_allowed=False,parallel_blocking_reasons=['unknown'])
        before=deepcopy(self.live['requests'])
        with self.assertRaises(ValueError):
            self.gate.dispatch(self.stage,1,'f'*64,self.transaction(),lambda:self.fail('must not send'),
                input_token_upper_bound=1000,output_token_limit=16000)
        self.assertEqual(self.live['requests'],before)
        self.assertEqual(row['reservation_cny'],'2.225152')

    def test_same_stage_inflight_and_serial_mode_still_refuse_a_second_send(self):
        self.fixture()
        self.live['requests'][-1]['stage_sha256']=c.digest(self.stage)
        with self.assertRaisesRegex(ValueError,'incremental_same_stage_intent_unresolved'):
            self.gate.dispatch(self.stage,1,'f'*64,self.transaction(),lambda:self.fail('must not send'),
                input_token_upper_bound=1000,output_token_limit=16000)
        self.gate.parallel_admission=None
        with self.assertRaisesRegex(ValueError,'incremental_authority_paused'):
            self.gate.dispatch(self.stage,1,'f'*64,self.transaction(),lambda:self.fail('must not send'),
                input_token_upper_bound=1000,output_token_limit=16000)

    def test_native_account_wait_blocks_even_if_an_old_projection_claims_allowed(self):
        self.fixture()
        self.live['parallel_account_wait']=dict(schema='buildbench-parallel-account-wait-v1',epoch=1,status='waiting')
        with self.assertRaisesRegex(ValueError,'parallel_shared_account_not_ready'):
            self.policy.check_snapshot(self.live,self.stage,self.own)

    def split_partition_metadata(self):
        self.fixture()
        outside=tempfile.TemporaryDirectory();self.addCleanup(outside.cleanup)
        outside_root=Path(outside.name).resolve()
        collection=c.read(self.proof['collection']['path'])
        other=c.read(collection['partitions'][1]['freeze']['path'])
        batch=outside_root/'batch';other['config']['hosted_rounds']['batch_root']=str(batch)
        other['config']['allowed_roots']=[str(outside_root)]
        save(batch/'freeze.json',other)
        collection['partitions'][1].update(root=str(batch),freeze=b.ref(batch/'freeze.json'))
        save(self.root/'collection.json',collection)
        self.proof.update(collection=b.ref(self.root/'collection.json'),freeze_set=[p['freeze'] for p in collection['partitions']])
        save(self.root/'parallel.json',self.proof)
        self.authorization['parallel_admission']=b.ref(self.root/'parallel.json')
        return outside_root

    def test_explicit_other_partition_freeze_metadata_does_not_expand_material_roots(self):
        outside=self.split_partition_metadata();roots=deepcopy(self.config['allowed_roots'])
        self.assertFalse(any(outside.is_relative_to(Path(root)) for root in roots))
        policy=self.m.ParallelAdmission(self.config,self.authorization,self.period,process_resolver=self.identity)
        self.assertEqual(policy.roots,roots)
        self.live['parallel_authorization']=policy.reference
        # Metadata hashes are rechecked through the narrow allowance as well.
        for reference in policy.freeze_refs:policy._check_freeze(reference)
        save(outside/'unlisted.json',{'unlisted':True})
        with self.assertRaises(ValueError):policy._check_freeze(b.ref(outside/'unlisted.json'))
        other=Path(self.proof['freeze_set'][1]['path']);other.write_bytes(other.read_bytes()+b' ')
        with self.assertRaisesRegex(ValueError,'material_identity_mismatch'):
            policy.check_snapshot(self.live,self.stage,self.own)

    def test_metadata_allowance_does_not_authorize_external_review_or_unlisted_freeze(self):
        outside=self.split_partition_metadata()
        save(outside/'review.json',{'unlisted':True})
        changed=dict(self.proof,code_review=b.ref(outside/'review.json'))
        save(self.root/'parallel.json',changed);self.authorization['parallel_admission']=b.ref(self.root/'parallel.json')
        with self.assertRaises(ValueError):self.m.ParallelAdmission(self.config,self.authorization,self.period,process_resolver=self.identity)

        changed=deepcopy(self.proof);changed['freeze_set'].append(b.ref(outside/'review.json'))
        save(self.root/'parallel.json',changed);self.authorization['parallel_admission']=b.ref(self.root/'parallel.json')
        with self.assertRaises(ValueError):self.m.ParallelAdmission(self.config,self.authorization,self.period,process_resolver=self.identity)

    def test_integrated_parallel_source_amendment_and_policy_bind_one_proof(self):
        self.fixture()
        from tools.evident_eval import hosted_budget_amendment as amendment_module
        cap=c.read(self.authorization['budget_amendment']['path'])
        native=self.root/'parallel-native.py';native.write_text('# reviewed fixture native')
        gateway=self.root/'parallel-gateway.py';gateway.write_text('# reviewed fixture gateway')
        worker=self.root/'parallel-worker.py';worker.write_text('# reviewed fixture worker')
        self.proof.update(agent_total_seconds=1200,owner_recovery_allowed=True,
            predecessor_native_writer=cap['native_writer'],predecessor_gateway=cap['effective_gateway'],
            native_writer=b.ref(native),gateway=b.ref(gateway),worker_module=b.ref(worker),
            runner_module=b.ref(Path(amendment_module.__file__).resolve()))
        save(self.root/'parallel.json',self.proof);self.authorization['parallel_admission']=b.ref(self.root/'parallel.json')
        amendment=amendment_module.BudgetAmendment(self.config,self.authorization,self.period)
        policy=self.m.ParallelAdmission(self.config,self.authorization,self.period,process_resolver=self.identity)
        gate=budget.IncrementalRequestGate(self.config,self.authorization,self.period,self.old,self.closing,
            clock=lambda:self.now,budget_amendment=amendment,parallel_admission=policy)
        self.assertEqual(gate.parallel_admission.reference,self.authorization['parallel_admission'])
        self.assertEqual(amendment.reference,self.authorization['budget_amendment'])
        self.assertEqual(amendment.native_writer,b.ref(native))
        self.assertEqual(amendment.effective_gateway,b.ref(gateway))
        self.assertIn(dict(native_writer=cap['native_writer'],effective_gateway=cap['effective_gateway']),
            amendment.receipt_source_bindings)


if __name__=='__main__':unittest.main()
