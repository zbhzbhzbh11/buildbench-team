"""Real Linux parent death/orphan workers, with a temporary inert authority."""
from contextlib import nullcontext
from copy import deepcopy
import multiprocessing
import os
from pathlib import Path
import sys
import time
import unittest

from tools.evident_eval import case_catalog as c, case_batch as b, central_coordinator as m, validation_rounds as rounds
from tools.evident_eval.shared_admission import SharedAdmission
from tools.evident_eval.source import save
from tools.evident_eval.tests import test_central_coordinator as fixtures


def alive(identity):
    try:return m.process_identity(identity['pid']) == identity
    except ValueError:return False


class DurableAuthority(fixtures.NativeFixture):
    """Protocol fixture only. Native money/source invariants have their own suite."""
    def __init__(self,root):
        super().__init__(Path(root));self.root.mkdir(parents=True,exist_ok=True)
        self.path=self.root/'fixture-authority.json';self.epoch=0;self.history=[]
    def load(self):
        if self.path.exists():
            row=c.read(self.path)
            self.authorization=row['authorization'];self.scheduler=row['scheduler']
            self.registry=row['registry'];self.claims=row['claims'];self.closed=row['closed']
            self.epoch=row['epoch'];self.history=row['history']
    def write(self):
        save(self.path,dict(authorization=self.authorization,scheduler=self.scheduler,registry=self.registry,
            claims=self.claims,closed=self.closed,epoch=self.epoch,history=self.history))
    def observe_parallel_registration(self,authorization):
        self.load();self.authorization=authorization
        return self.snapshot()
    def snapshot(self):
        value=super().snapshot()
        value.update(parallel_owner_epoch=self.epoch,parallel_scheduler_history=deepcopy(self.history),
            parallel_registration_sha256=c.digest(dict(scheduler=getattr(self,'scheduler',None),claims=self.registry,epoch=self.epoch)))
        return value
    def bind_parallel_claims(self,authorization,scheduler):
        self.load();super().bind_parallel_claims(authorization,scheduler);self.write()
    def claim_runner_stage(self,*args,**kwargs):
        self.load();result=super().claim_runner_stage(*args,**kwargs);self.write();return result
    def close_runner_stage(self,claim_id,evidence):
        self.load();super().close_runner_stage(claim_id,evidence);self.write()
    def reconcile_parallel_owner(self,recovery_ref,new_scheduler):
        self.load();proof=c.read(c.check_ref(recovery_ref,[str(self.root.parent)]))
        policy=c.read(self.authorization['path'])
        c.need(policy['owner_recovery_allowed'] is True and proof['authorization'] == self.authorization
               and proof['old_scheduler'] == self.scheduler and proof['new_scheduler'] == new_scheduler
               and proof['prior_registration_sha256'] == self.snapshot()['parallel_registration_sha256']
               and m.process_identity() == {key:new_scheduler[key] for key in ('pid','proc_start_ticks','boot_id')},
               'fixture_owner_recovery_binding_changed')
        if alive(self.scheduler) or any(row['status'] == 'active' and alive(row['claim']['worker']) for row in self.registry.values()):
            return dict(state='observe_only',snapshot=self.snapshot())
        for claim_id,row in self.registry.items():
            if row['status'] == 'closed':continue
            reference=proof['terminal_evidence'].get(claim_id)
            if reference is None:return dict(state='observe_only',snapshot=self.snapshot())
            terminal=c.read(c.check_ref(reference,[str(self.root.parent)]))
            claim=row['claim']
            c.need(terminal['claim_ref'] == row['claim_ref']
                   and all(terminal[key] == claim[key] for key in ('case_id','task_id','request_sha256')),
                   'fixture_terminal_binding_changed')
            stage=self.root/'runner-stages'/claim['task_id']
            c.need(c.read(stage/'stage.json') == c.read(stage/'closed.json'), 'fixture_stage_not_closed')
            row.update(status='closed',terminal_evidence=reference);self.closed.append(claim_id)
        self.history.append(dict(epoch=self.epoch,scheduler=self.scheduler))
        self.scheduler=deepcopy(new_scheduler);self.epoch+=1;self.write()
        return dict(state='recovered',snapshot=self.snapshot())


def recovery_worker(job):
    root=Path(job['options']['native_root'])
    b.once(root/'invocations'/job['request']['case_id']/(str(os.getpid())+'.json'),
        dict(request_sha256=c.digest(job['request'])))
    result=fixtures.inert_worker(job)
    stage=dict(schema='fixture-closed-stage',task_id=job['request']['task_id'],request_sha256=c.digest(job['request']))
    directory=root/'runner-stages'/job['request']['task_id']
    b.once(directory/'stage.json',stage);b.once(directory/'closed.json',stage)
    return result


def crash_parent(root,collection,authorization,roots,started,release,queue):
    root=Path(root);native=DurableAuthority(root/'native')
    coordinator=m.CentralCoordinator(root/'coordinator',collection,authorization,roots,
        lambda:nullcontext(native),recovery_worker,journal=SharedAdmission(root/'shared'))
    batch=rounds.RoundBatch(root/'batch')
    with coordinator.owner():
        result=coordinator.start(batch,'case-00',options=dict(started=started,release=release,native_root=str(native.root)))
        queue.put(dict(result=result,scheduler=coordinator.scheduler,
            worker=coordinator.children[result['task_id']]['record']['worker']))
        queue.close();queue.join_thread()
        os._exit(0)


@unittest.skipUnless(sys.platform.startswith('linux'),'real /proc and orphan lifecycle require Linux')
class CentralOwnerRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.helper=fixtures.CentralCoordinatorTests(methodName='runTest');self.helper.setUp()
        self.addCleanup(self.helper.doCleanups)
        self.root=self.helper.root;self.ctx=multiprocessing.get_context('spawn')
        policy=c.read(self.helper.auth)
        writer=self.root/'native-writer.py';writer.write_text('# inert native fixture')
        review=self.root/'review.json';save(review,{'fixture':True})
        policy.update(owner_recovery_allowed=True,worker_module=b.ref(Path(__file__).resolve()),
            worker_callable='recovery_worker',native_writer=b.ref(writer),code_review=b.ref(review))
        save(self.helper.auth,policy)
        self.native=DurableAuthority(self.root/'native')
    def coordinator(self):
        return m.CentralCoordinator(self.root/'coordinator',b.ref(self.helper.collection),b.ref(self.helper.auth),
            self.helper.coordinator.roots,lambda:nullcontext(self.native),recovery_worker,
            journal=self.helper.journal,multiprocessing_context=self.ctx)
    def orphan(self):
        began,release=self.ctx.Event(),self.ctx.Event();queue=self.ctx.Queue()
        parent=self.ctx.Process(target=crash_parent,args=(str(self.root),b.ref(self.helper.collection),b.ref(self.helper.auth),
            self.helper.coordinator.roots,began,release,queue))
        parent.start();info=queue.get(timeout=10);parent.join(10)
        self.assertEqual(parent.exitcode,0);self.assertTrue(began.wait(10));queue.close()
        self.addCleanup(release.set)
        return info,release
    def wait_dead(self,identity):
        end=time.monotonic()+10
        while alive(identity) and time.monotonic()<end:time.sleep(.02)
        self.assertFalse(alive(identity))
    def test_running_orphan_is_observed_without_a_second_dispatch(self):
        info,release=self.orphan();coordinator=self.coordinator()
        with coordinator.owner():
            self.assertEqual(coordinator.mode,'observe_only')
            before=self.native.path.read_bytes()
            self.assertEqual(coordinator.start(self.helper.batch,'case-01')['state'],'observe_only')
            report=coordinator.recover_owner({str(self.helper.batch.root):self.helper.batch})
            self.assertEqual(report['state'],'observe_only')
            self.assertEqual(self.native.path.read_bytes(),before)
            self.assertEqual(self.helper.batch.case('case-01')['rounds'],[])
        release.set();self.wait_dead(info['worker'])
        self.assertEqual(len(list((self.native.root/'invocations/case-00').glob('*.json'))),1)
    def test_durable_orphan_terminal_is_collected_once_then_queue_can_continue(self):
        info,release=self.orphan();release.set();self.wait_dead(info['worker'])
        coordinator=self.coordinator();batches={str(self.helper.batch.root):self.helper.batch}
        with coordinator.owner():
            self.assertEqual(coordinator.mode,'observe_only')
            report=coordinator.recover_owner(batches)
            self.assertEqual(report['state'],'recovered')
            self.assertEqual(len(report['collected']),1)
            self.assertEqual(coordinator.collect(batches),[])
            began,finish=self.ctx.Event(),self.ctx.Event()
            outcome=coordinator.start(self.helper.batch,'case-01',options=dict(started=began,release=finish,native_root=str(self.native.root)))
            process=coordinator.children[outcome['task_id']]['process'];self.helper.processes.append(process)
            self.assertTrue(began.wait(5));finish.set()
            end=time.monotonic()+10;collected=[]
            while not collected and time.monotonic()<end:
                collected=coordinator.collect(batches)
                if not collected:time.sleep(.02)
            self.assertEqual(len(collected),1);self.assertEqual(collected[0]['state'],'completed')
        self.assertEqual(len(list((self.native.root/'invocations/case-00').glob('*.json'))),1)
        self.assertEqual(len(self.helper.batch.case('case-00')['rounds']),1)
        self.native.load();self.assertEqual(self.native.epoch,1);self.assertEqual(len(self.native.history),1)


if __name__=='__main__':unittest.main()
