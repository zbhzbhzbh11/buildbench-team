"""Temporary files and inert spawned workers only; no provider or production ledger."""
from contextlib import nullcontext
from pathlib import Path
import multiprocessing
import os
import tempfile
import unittest
from unittest.mock import patch

from tools.evident_eval import case_catalog as c, case_batch as b, validation_rounds as rounds
from tools.evident_eval.source import save
from tools.evident_eval.shared_admission import SharedAdmission, SharedAdmissionPause
from tools.evident_eval.tests.test_validation_rounds import config


def fingerprint(pid=None):
    pid = os.getpid() if pid is None else pid
    return dict(pid=pid, proc_start_ticks=pid, boot_id='fixture-boot')


def inert_worker(job):
    options = job['options']
    options['started'].set()
    if not options['release'].wait(15): raise RuntimeError('fixture_wait_elapsed')
    if options.get('shared'):
        raise SharedAdmissionPause(dict(gate=dict(allowed=False,reason='runner_same_account_balance_unavailable')))
    if options.get('fail'): raise ValueError('fixture_case_failure')
    request = job['request']
    return dict(state='completed', binding=c.digest(request), task_id=request['task_id'],
        actual_Agent_executed=False, model_request_states=[], delivery_status='agent_error', candidate=None)


def fixture_cleanup(job,worker_identity):
    Path(job['options']['cleanup_marker']).write_text(c.digest(job['request']))
    return dict(state='cleaned',worker=worker_identity,request_sha256=c.digest(job['request']))


def owner_probe(directory,collection,authorization,roots,queue):
    from tools.evident_eval.central_coordinator import CentralCoordinator
    native=NativeFixture(Path(directory).parent)
    coordinator=CentralCoordinator(directory,collection,authorization,roots,lambda:nullcontext(native),inert_worker,
        journal=SharedAdmission(Path(directory)/'shared'),process_resolver=fingerprint)
    try:
        with coordinator.owner():queue.put('unexpected_owner')
    except ValueError as error:queue.put(str(error))


class NativeFixture:
    def __init__(self, root):
        self.root = root
        self.claims = []
        self.closed = []
        self.registry={}
    def bind_parallel_claims(self, authorization, scheduler):
        if hasattr(self,'scheduler') and self.scheduler != scheduler:raise ValueError('parallel scheduler replacement requires explicit recovery')
        self.scheduler = scheduler
        self.authorization = authorization
    def observe_parallel_registration(self,authorization):
        self.authorization=authorization
        return dict(state='observed',snapshot=self.snapshot())
    def claim_runner_stage(self, slot, stage_request, worker_identity, *, scheduler_id):
        value = dict(schema='buildbench-runner-parallel-claim-v1',slot=slot,worker=worker_identity,
            scheduler_id=scheduler_id,authorization_sha256=self.authorization['sha256'],
            request_sha256=c.digest(stage_request),**{k:stage_request[k] for k in
                ('experiment_id','freeze_sha256','case_id','task_id')})
        value['claim_id'] = c.digest(value)
        path = self.root/(stage_request['task_id']+'.claim.json')
        save(path, value); self.claims.append(value)
        self.registry[value['claim_id']]=dict(claim=value,claim_ref=b.ref(path),status='active',stage_request=stage_request)
        return b.ref(path)
    def close_runner_stage(self, claim_id, terminal_evidence_ref):
        self.closed.append(claim_id)
        self.registry[claim_id].update(status='closed',terminal_evidence=terminal_evidence_ref)
    def snapshot(self):
        value=dict(parallel_authorization=self.authorization,parallel_scheduler=getattr(self,'scheduler',None),
            parallel_claims=self.registry,parallel_registration_sha256=c.digest(self.registry),
            parallel_dispatch_allowed=not getattr(self,'account_blocked',False),
            parallel_blocking_reasons=['account_wait'] if getattr(self,'account_blocked',False) else [])
        if hasattr(self,'account_wait'):value['parallel_account_wait']=self.account_wait
        return value
    def runner_records(self):return {}


class CentralCoordinatorTests(unittest.TestCase):
    def setUp(self):
        from tools.evident_eval import central_coordinator as m
        self.m = m
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.ctx = multiprocessing.get_context('spawn')
        self.batch = rounds.RoundBatch.create(self.root/'batch', config(self.root,n=3), simulation=True)
        ids = list(self.batch.specs)+['other-%03d'%i for i in range(197)]
        self.collection = self.root/'collection.json'
        save(self.collection, dict(fixed_denominator=200,fixed_case_ids=ids,single_dispatcher_lock=str(self.root/'dispatcher.lock'),partitions=[
            dict(root=str(self.batch.root),case_ids=list(self.batch.specs),freeze=b.ref(self.batch.root/'freeze.json')),
            dict(root=str(self.root/'other'),case_ids=ids[3:],freeze={})]))
        self.auth = self.root/'parallel.json'
        save(self.auth, dict(schema=m.PARALLEL_SCHEMA,scope=m.PARALLEL_SCOPE,
            explicit_human_authorization=True,max_slots=2,collection=b.ref(self.collection),
            scheduler_module=b.ref(Path(m.__file__).resolve()),worker_module=b.ref(Path(__file__).resolve()),
            worker_callable='inert_worker',account_identity_sha256='f'*64,model={'model':'fixture'}))
        self.native = NativeFixture(self.root)
        self.journal = SharedAdmission(self.root/'shared')
        self.coordinator = self.make()
        self.processes = []
        self.addCleanup(self.cleanup_workers)
    def make(self,*,cleanup=None):
        return self.m.CentralCoordinator(self.root/'coordinator', b.ref(self.collection), b.ref(self.auth),
            [str(self.root),str(Path(self.m.__file__).resolve().parent)],
            lambda:nullcontext(self.native), inert_worker, journal=self.journal,
            process_resolver=fingerprint,multiprocessing_context=self.ctx,cleanup=cleanup)
    def cleanup_workers(self):
        for process in self.processes:
            if process.is_alive(): process.terminate()
            process.join(5)
    def launch(self, cid, *, fail=False, **options):
        started, release = self.ctx.Event(), self.ctx.Event()
        outcome = self.coordinator.start(self.batch,cid,options=dict(started=started,release=release,fail=fail,**options))
        if outcome['state']=='started': self.processes.append(self.coordinator.children[outcome['task_id']]['process'])
        return outcome, started, release
    def collect_until(self, count):
        from time import monotonic, sleep
        rows=[]; deadline=monotonic()+10
        while len(rows)<count and monotonic()<deadline:
            rows.extend(self.coordinator.collect({str(self.batch.root):self.batch}))
            if len(rows)<count: sleep(.02)
        self.assertEqual(len(rows),count)
        return rows
    def test_two_real_workers_overlap_third_case_is_untouched(self):
        with self.coordinator.owner():
            first, a, release_a = self.launch('case-00')
            second, z, release_z = self.launch('case-01')
            self.assertTrue(a.wait(5)); self.assertTrue(z.wait(5))
            third, _, _ = self.launch('case-02')
            self.assertEqual(third['state'],'slots_full')
            self.assertEqual(self.batch.case('case-02')['rounds'],[])
            self.assertEqual(len(self.native.claims),2)
            release_a.set();release_z.set()
            self.collect_until(2)
            self.assertEqual(len(self.native.closed),2)
    def test_same_case_and_restarted_coordinator_never_relaunch_existing_request(self):
        with self.coordinator.owner():
            first, began, release = self.launch('case-00'); self.assertTrue(began.wait(5))
            again, _, _ = self.launch('case-00')
            self.assertEqual(again['state'],'observe_only')
            release.set();self.collect_until(1)
        restored=self.make()
        with restored.owner():
            result=restored.start(self.batch,'case-00')
            self.assertEqual(result['state'],'observe_only')
        self.assertEqual(len(self.native.claims),1)
    def test_owner_lock_rejects_another_scheduler(self):
        # Same-process host locks deliberately reenter; a second scheduler must
        # also be refused at the module's ownership boundary.
        with self.coordinator.owner():
            with self.assertRaisesRegex(ValueError,'coordinator_owner_active'):
                with self.make().owner(): pass

    def test_original_dispatcher_lock_also_excludes_a_different_process(self):
        queue=self.ctx.Queue()
        with self.coordinator.owner():
            process=self.ctx.Process(target=owner_probe,args=(self.root/'other-coordinator',b.ref(self.collection),
                b.ref(self.auth),self.coordinator.roots,queue))
            process.start();self.processes.append(process)
            self.assertEqual(queue.get(timeout=5),'host_writer_active')
            process.join(5);self.assertEqual(process.exitcode,0)
        queue.close()
    def test_shared_wait_prevents_roster_or_worker_mutation(self):
        self.journal.pause(dict(allowed=False,reason='runner_same_account_balance_unavailable'))
        before=[self.batch.case(cid) for cid in self.batch.specs]
        with self.coordinator.owner():
            with self.assertRaises(SharedAdmissionPause): self.launch('case-00')
        self.assertEqual([self.batch.case(cid) for cid in self.batch.specs],before)
        self.assertEqual(self.native.claims,[])
    def test_worker_failure_does_not_terminate_other_case_or_reclaim_failed_slot(self):
        with self.coordinator.owner():
            first,a,release_a=self.launch('case-00',fail=True)
            second,z,release_z=self.launch('case-01')
            self.assertTrue(a.wait(5));self.assertTrue(z.wait(5))
            release_a.set();result=self.collect_until(1)[0]
            self.assertEqual(result['state'],'unknown')
            self.assertTrue(self.processes[1].is_alive())
            third,_,_=self.launch('case-02');self.assertEqual(third['state'],'slots_full')
            release_z.set();self.collect_until(1)
            self.assertEqual(self.native.closed,[second['claim_id']])

    def test_outer_timeout_keeps_agent_1200_distinct_and_kills_only_its_worker(self):
        now=[0.0];self.coordinator.monotonic=lambda:now[0]
        with self.coordinator.owner():
            first,a,release_a=self.launch('case-00');self.assertTrue(a.wait(5))
            now[0]=2000
            second,z,release_z=self.launch('case-01');self.assertTrue(z.wait(5))
            self.assertEqual(self.coordinator.children[first['task_id']]['record']['request']['agent_total_seconds'],1200)
            now[0]=2400
            result=self.collect_until(1)[0]
            self.assertEqual(result['reason'],'runner_worker_outer_timeout')
            self.assertFalse(self.processes[0].is_alive());self.assertTrue(self.processes[1].is_alive())
            third,_,_=self.launch('case-02');self.assertEqual(third['state'],'slots_full')
            release_z.set();self.collect_until(1)

    def test_worker_shared_wait_is_hash_bound_and_stops_new_cases(self):
        began,release=self.ctx.Event(),self.ctx.Event()
        with self.coordinator.owner():
            outcome=self.coordinator.start(self.batch,'case-00',options=dict(started=began,release=release,shared=True))
            self.processes.append(self.coordinator.children[outcome['task_id']]['process'])
            self.assertTrue(began.wait(5));release.set()
            self.assertEqual(self.collect_until(1)[0]['state'],'shared_wait')
            row=self.batch.case('case-00')
            self.assertEqual(row['reason'],'shared_admission_wait')
            wait=c.read(c.check_ref(row['shared_admission_wait'],[str(self.root)]))
            self.assertEqual(wait['context']['task_id'],outcome['task_id'])
            with self.assertRaises(SharedAdmissionPause):self.launch('case-01')
            self.assertEqual(self.batch.case('case-01')['rounds'],[])

    def test_native_close_refusal_preserves_slot_but_does_not_drop_other_result(self):
        with self.coordinator.owner():
            first,a,release_a=self.launch('case-00')
            second,z,release_z=self.launch('case-01')
            self.assertTrue(a.wait(5));self.assertTrue(z.wait(5))
            close=self.native.close_runner_stage
            def fail_one(claim_id,terminal_evidence_ref):
                if claim_id==first['claim_id']:raise ValueError('native_stage_still_unconfirmed')
                return close(claim_id,terminal_evidence_ref)
            self.native.close_runner_stage=fail_one
            release_a.set();release_z.set()
            results=self.collect_until(2)
            self.assertEqual({r['case_id']:r['state'] for r in results},
                {'case-00':'unknown','case-01':'completed'})
            records=self.coordinator._records()
            self.assertEqual([r['status'] for r in records if r['case_id']=='case-00'],['unknown'])

    def test_restart_after_unknown_is_observation_only_without_another_worker(self):
        with self.coordinator.owner():
            outcome,began,release=self.launch('case-00',fail=True)
            self.assertTrue(began.wait(5));release.set()
            self.assertEqual(self.collect_until(1)[0]['state'],'unknown')
        restored=self.make()
        with restored.owner():
            self.assertEqual(restored.start(self.batch,'case-00')['state'],'observe_only')
            self.assertEqual(restored.collect({str(self.batch.root):self.batch}),[])
        self.assertEqual(len(self.native.claims),1)

    def test_unreviewed_worker_callable_is_rejected_before_starting_any_process(self):
        proof=c.read(self.auth);proof['worker_callable']='other_worker';save(self.auth,proof)
        with self.assertRaisesRegex(ValueError,'parallel_worker_source_not_bound'):self.make()
        self.assertEqual(self.native.claims,[])

    def test_worker_waits_for_native_terminal_close_before_exiting(self):
        with self.coordinator.owner():
            outcome,began,release=self.launch('case-00');self.assertTrue(began.wait(5))
            original_close=self.native.close_runner_stage
            def close_while_alive(claim_id,evidence):
                self.assertTrue(self.processes[0].is_alive(), 'active native claim lost its worker before close')
                return original_close(claim_id,evidence)
            self.native.close_runner_stage=close_while_alive
            release.set();self.collect_until(1)
            self.processes[0].join(5);self.assertFalse(self.processes[0].is_alive())

    def test_local_block_is_cleared_only_from_native_resume_projection(self):
        self.native.account_wait=dict(schema='buildbench-parallel-account-wait-v1',epoch=1,status='blocked',
            code='runner_account_authentication_failed',retryable=False)
        self.native.account_blocked=True
        with self.coordinator.owner():
            self.coordinator.refresh_account_projection()
            self.assertEqual(self.journal.current()['status'],'account_blocked')
            self.native.account_wait=dict(schema='buildbench-parallel-account-wait-v1',epoch=2,status='ready',
                resume_observation=dict(epoch=2,account_identity_sha256='f'*64,model={'model':'fixture'}))
            self.native.account_blocked=False
            projected=self.coordinator.refresh_account_projection()
            self.assertEqual(self.journal.current()['status'],'ready')
            self.assertEqual(c.read(c.check_ref(projected,[str(self.root)]))['parallel_account_wait']['epoch'],2)
        self.assertEqual(self.native.claims,[])

    def test_native_wait_stops_first_case_before_any_round_intent_or_plan(self):
        self.native.account_wait=dict(schema='buildbench-parallel-account-wait-v1',epoch=1,status='waiting',
            code='runner_account_network_unavailable',retryable=True)
        self.native.account_blocked=True
        with self.coordinator.owner():
            with self.assertRaises(SharedAdmissionPause):self.launch('case-00')
        self.assertEqual(self.batch.case('case-00')['rounds'],[])
        self.assertEqual(self.coordinator._records(),[])
        self.assertEqual(self.native.claims,[])

    def test_native_account_ready_never_clears_budget_exhaustion(self):
        self.journal.pause(dict(allowed=False,reason='incremental_period_exhausted'))
        before=self.journal.current()
        self.native.account_wait=dict(schema='buildbench-parallel-account-wait-v1',epoch=3,status='ready',
            resume_observation=dict(epoch=3,account_identity_sha256='f'*64,model={'model':'fixture'}))
        with self.coordinator.owner():
            self.coordinator.refresh_account_projection()
            self.assertEqual(self.journal.current(),before)
            with self.assertRaises(SharedAdmissionPause):self.launch('case-00')
        self.assertEqual(self.batch.case('case-00')['rounds'],[])

    def test_old_native_ready_epoch_cannot_clear_a_new_local_pause(self):
        self.native.account_wait=dict(schema='buildbench-parallel-account-wait-v1',epoch=2,status='waiting',
            code='runner_account_network_unavailable',retryable=True)
        self.native.account_blocked=True
        with self.coordinator.owner():
            self.coordinator.refresh_account_projection()
            before=self.journal.current()
            self.native.account_blocked=False
            self.native.account_wait=dict(schema='buildbench-parallel-account-wait-v1',epoch=1,status='ready',
                resume_observation=dict(epoch=1,account_identity_sha256='f'*64,model={'model':'fixture'}))
            self.coordinator.refresh_account_projection()
            self.assertEqual(self.journal.current(),before)
            # An unbound newer local failure also cannot borrow that old success.
            self.journal.pause(dict(allowed=False,reason='runner_account_network_unavailable',
                wait_scope='shared_account',retryable=True))
            latest=self.journal.current();self.coordinator.refresh_account_projection()
            self.assertEqual(self.journal.current(),latest)

    def test_pause_racing_native_claim_keeps_case_unstarted_and_can_resume(self):
        original=self.native.claim_runner_stage
        def paused(*args,**kwargs):
            self.native.account_wait=dict(schema='buildbench-parallel-account-wait-v1',epoch=1,status='waiting',
                code='runner_account_network_unavailable',retryable=True)
            self.native.account_blocked=True
            raise ValueError('parallel accounting remains unresolved')
        self.native.claim_runner_stage=paused
        with self.coordinator.owner():
            with self.assertRaises(SharedAdmissionPause):self.launch('case-00')
            self.assertEqual(self.batch.case('case-00')['rounds'],[])
            self.assertEqual(self.coordinator._records(),[])
            self.native.claim_runner_stage=original;self.native.account_blocked=False
            self.native.account_wait=dict(schema='buildbench-parallel-account-wait-v1',epoch=1,status='ready',
                resume_observation=dict(epoch=1,account_identity_sha256='f'*64,model={'model':'fixture'}))
            outcome,began,release=self.launch('case-00');self.assertTrue(began.wait(5))
            release.set();self.collect_until(1)
            self.assertEqual(len(self.native.claims),1)

    def test_worker_error_retains_full_traceback_and_hash_ref_without_payload_or_environment(self):
        sentinel='fixture-secret-must-not-be-dumped'
        with self.coordinator.owner(),patch.dict(os.environ,{'BB_ERROR_FIXTURE_SECRET':sentinel}):
            outcome,began,release=self.launch('case-00',fail=True,payload=sentinel)
            self.assertTrue(began.wait(5));release.set()
            observed=self.collect_until(1)[0]
            self.assertEqual(observed['state'],'unknown')
            self.assertIn('error_ref',observed)
            reference=observed['error_ref'];error=c.read(c.check_ref(reference,[str(self.root)]))
            self.assertEqual(reference,b.ref(Path(reference['path'])))
            self.assertEqual(Path(reference['path']).stem,c.digest(error))
            self.assertEqual(error['task_id'],outcome['task_id'])
            request=self.batch.case('case-00')['rounds'][0]['agent_request']
            self.assertEqual(error['request_sha256'],c.digest(request))
            self.assertEqual(error['claim_ref'],self.coordinator._records()[0]['claim_ref'])
            self.assertIn('Traceback (most recent call last)',error['traceback'])
            self.assertIn('in _worker_entry',error['traceback'])
            self.assertIn('in inert_worker',error['traceback'])
            self.assertIn('ValueError: fixture_case_failure',error['traceback'])
            self.assertNotIn(sentinel,Path(reference['path']).read_text())
            self.assertNotIn('options',error)
            self.assertEqual(self.native.runner_records(),{})
            self.assertEqual(self.native.closed,[])

    def test_outer_timeout_invokes_bound_case_cleanup_before_worker_exit(self):
        proof=c.read(self.auth);proof['cleanup_callable']='fixture_cleanup';save(self.auth,proof)
        self.coordinator=self.make(cleanup=fixture_cleanup)
        now=[0];self.coordinator.monotonic=lambda:now[0]
        marker=self.root/'cleanup.json'
        with self.coordinator.owner():
            result,began,release=self.launch('case-00',cleanup_marker=str(marker));self.assertTrue(began.wait(5))
            now[0]=2400;self.collect_until(1)
            self.assertTrue(marker.is_file())
            self.assertEqual(self.coordinator._records()[0]['cleanup']['state'],'cleaned')


if __name__=='__main__':unittest.main()
