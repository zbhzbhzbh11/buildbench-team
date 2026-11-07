"""Unknown-case startup wiring: temporary evidence, five real locks, no execution."""
from contextlib import contextmanager
from copy import deepcopy
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.evident_eval import case_batch as b, case_catalog as c, central_production as m
from tools.evident_eval.source import save
from tools.evident_eval.vm_authority import host_lock


class FakeNative:
    """The documented five-key receipt API, deliberately without model methods."""
    def __init__(self, fixture, registration):
        self.f = fixture
        self.root = fixture.root/'native'
        self.root.mkdir()
        self.state_path = self.root/'authority.json'
        save(self.state_path, dict(parallel_admission=registration, runner_intents={
            fixture.target['intent_id']:dict(status='unknown', reserve_cny='2.225152',
                intent=dict(stage_sha256=fixture.target['request_sha256']))}))
        self.calls = []
        self.committed = None
        self.fail_before_commit = False
        self.corrupt = None
        self.change_before_cas = False

    def quarantine_parallel_unknown_case(self, approval_ref):
        f = self.f
        f.assert_five_locks_held()
        approval = c.read(c.check_ref(approval_ref, [str(f.root)]))
        self.calls.append(deepcopy(approval_ref))
        if self.committed is not None:
            f.assertEqual(approval_ref, self.committed['recovery_authorization'])
            return self.result('already_recovered')
        if self.fail_before_commit:
            self.fail_before_commit = False
            raise InterruptedError('inert interruption before native commit')
        if self.change_before_cas:
            state = c.read(self.state_path)
            state['fixture_concurrent_change'] = True
            save(self.state_path, state)
        c.need(approval['prior_state_sha256'] == b.ref(self.state_path)['sha256'], 'fixture_native_CAS_changed')
        f.assertEqual(approval['target'], f.target)
        f.assertEqual(approval['writer_locks'], [str(x/'writer.lock') for x in f.batch_roots])
        f.assertEqual(approval['model_intent_ids'], [f.target['intent_id']])
        f.assertEqual(c.read(approval['central_job']['path']), c.read(f.job['path']))
        for name in approval['expected_absent_paths']:
            f.assertFalse(Path(name).exists())
        iso = c.read(c.check_ref(approval['isolation_authorization'], [str(f.root)]))
        f.assertEqual(iso['schema'], 'buildbench-runner-unknown-isolation-authorization-v1')
        f.assertEqual(iso['scope'], 'isolate_unknown_case_preserve_reservation')
        f.assertEqual(iso['prior_state_sha256'], approval['prior_state_sha256'])
        for key, value in f.target.items():
            if key != 'claim_id': f.assertEqual(iso[key], value)
        state = c.read(self.state_path)
        original = deepcopy(state['parallel_admission']['claims'][f.target['claim_id']])
        standard = dict(schema='buildbench-runner-unknown-isolation-receipt-v1',
            authorization=approval['isolation_authorization'],
            **{key:value for key,value in f.target.items() if key != 'claim_id'})
        self.standard_path = self.root/'standard-isolation.json'
        b.once(self.standard_path, standard)
        receipt = dict(schema='buildbench-parallel-source-recovery-receipt-v2',
            disposition='quarantined_unknown', recovery=deepcopy(approval_ref), target=deepcopy(f.target),
            old_authorization=approval['old_authorization'], new_authorization=approval['new_authorization'],
            standard_isolation_receipt=b.ref(self.standard_path),
            quarantined_unknown={f.target['claim_id']:dict(status='quarantined_unknown',
                original=original, recovery_authorization=deepcopy(approval_ref),
                standard_isolation_receipt=b.ref(self.standard_path))})
        self.receipt_path = self.root/'formal-native.json'
        b.once(self.receipt_path, receipt)
        reference = b.ref(self.receipt_path)
        self.committed = dict(state='recovered', recovery_authorization=deepcopy(approval_ref),
            new_authorization=deepcopy(approval['new_authorization']), receipt=reference,
            snapshot=dict(parallel_source_history=[reference]))
        # A fake commit changes only local synthetic authority metadata.
        state['parallel_admission']['authorization'] = approval['new_authorization']
        state['parallel_admission']['scheduler'] = approval['new_scheduler']
        state['parallel_admission']['source_history'] = [reference]
        save(self.state_path, state)
        return self.result('recovered')

    def result(self, state):
        value = deepcopy(self.committed)
        value['state'] = state
        if self.corrupt is not None: self.corrupt(value)
        self.f.assertEqual(set(value), {'state','recovery_authorization','new_authorization','receipt','snapshot'})
        return value


@unittest.skipUnless(os.name == 'posix', 'real POSIX host locks')
class UnknownCaseStartupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for name in ('socket.create_connection','subprocess.Popen'):
            guard = patch(name, side_effect=AssertionError('model/Agent/network forbidden'))
            guard.start(); self.addCleanup(guard.stop)
        self.identity = dict(pid=101, proc_start_ticks=11, boot_id='fixture-parent-A')
        guard = patch.object(m, 'process_identity', side_effect=lambda:deepcopy(self.identity))
        guard.start(); self.addCleanup(guard.stop)
        self.old_authorization = self.write('old-policy.json', dict(old=True))
        self.new_authorization = self.write('new-policy.json', dict(new=True))
        self.target = dict(claim_id='c'*64, case_id='fixture-bio-unknown', task_id='a'*32,
            intent_id='b'*64, request_sha256='d'*64, freeze_sha256='e'*64, reservation_cny='2.225152')
        self.old = SimpleNamespace(root=self.root/'old')
        self.old.root.mkdir()
        self.parts = {}
        for name in ('adopted81','extension119'):
            directory = self.root/name; directory.mkdir()
            folder = directory/'cases'/c.digest(self.target['case_id'])[:16]
            task = folder/'tasks'/self.target['task_id']
            batch = SimpleNamespace(root=directory, specs={self.target['case_id']:{} } if name=='adopted81' else {},
                folder=lambda cid, folder=folder:folder, task_directory=lambda req, task=task:task)
            self.parts[name] = dict(batch=batch)
        self.task = self.parts['adopted81']['batch'].task_directory({})
        request = dict(case_id=self.target['case_id'], task_id=self.target['task_id'], round=1)
        b.once(self.task/'intent.json', request)
        b.once(self.task.parent.parent/'state.json', dict(case_id=self.target['case_id'], state='waiting',
            reason='Agent_running_or_unknown', rounds=[dict(round=1, agent_request=request, candidate=None)]))
        identity = dict(task_id=self.target['task_id'], request_sha256=self.target['request_sha256'])
        for name, value in {
            'process-intent.json':identity,
            'process-start-v2.json':dict(identity, pid=201, proc_start_ticks=22, boot_id='fixture-worker'),
            'process-exit.json':dict(identity, exit_code=1, timed_out=False),
            'process-cleanup-v1.json':dict(identity, state='closed'),
            'agent-result.json':dict(status='completed', modified_paths=[]),
        }.items(): b.once(self.task/'workspace/output'/name, value)
        self.claim_ref = self.write('original-claim.json', dict(original=True))
        self.original_claim = dict(status='active', claim_ref=self.claim_ref, stage_request=request,
            claim={key:self.target[key] for key in ('case_id','task_id','request_sha256')})
        self.native = FakeNative(self, dict(authorization=self.old_authorization, scheduler=dict(pid=99),
            claims={self.target['claim_id']:deepcopy(self.original_claim)}))
        stage = self.native.root/'runner-stages'/self.target['task_id']
        b.once(stage/'stage.json', identity); b.once(stage/'closed.json', identity)
        b.once(stage/self.target['intent_id']/'upstream-request.json', dict(model='inert', messages=[]))
        self.terminal = self.root/'coordinator/results'/ (self.target['task_id']+'.json')
        self.job = self.write('original-job.json', dict(terminal_result_path=str(self.terminal), status='unknown'))
        self.collection = self.write('collection.json', dict(single_dispatcher_lock=str(self.root/'global.lock')))
        audit = self.write('audit.json', dict(**{key:self.target[key] for key in ('case_id','task_id','intent_id')},
            assessment=dict(Agent_executed=True, trusted_settlement_recoverable=False)))
        self.mirror = self.root/'mirror.json'; self.pointer = self.root/'approval-pointer.json'
        self.run = dict(control_roots=[str(self.root)], collection=self.collection,
            parallel_authorization=self.new_authorization, runtime_review=self.write('review.json', dict(inert=True)),
            quarantine_recovery=dict(result_path=str(self.mirror), approval_pointer=str(self.pointer), audit=audit,
                approval_directory=str(self.root/'approvals'), old_authorization=self.old_authorization,
                target=deepcopy(self.target), original_job=self.job))
        self.policy = {key:self.write(key+'.json', dict(source=key)) for key in
            ('native_writer','scheduler_module','gateway','code_review','authorization_evidence')}
        self.policy.update(authority_id='fixture-authority', period_id='fixture-period',
            authority_lock=str(self.native.root/'authority.lock'), successor_grant_sha256='f'*64)
        self.batch_roots = [self.old.root, *[item['batch'].root for item in self.parts.values()]]
        self.lock_paths = [self.root/'global.lock', *[root/'writer.lock' for root in self.batch_roots],
            self.native.root/'authority.lock']
        self.original = {path:path.read_bytes() for path in self.task.rglob('*') if path.is_file()}
        self.original[self.task.parent.parent/'state.json'] = (self.task.parent.parent/'state.json').read_bytes()
        self.original[Path(self.job['path'])] = Path(self.job['path']).read_bytes()

    def write(self, name, value):
        path = self.root/name; save(path, value); return b.ref(path)

    @contextmanager
    def transaction(self, *, reconcile=False):
        self.assertTrue(reconcile)
        with host_lock(self.native.root/'authority.lock'): yield self.native

    def assert_five_locks_held(self):
        observed = []
        def probe(path):
            try:
                with host_lock(path): observed.append((path, 'unexpected-acquire'))
            except ValueError as error: observed.append((path, str(error)))
        for path in self.lock_paths:
            thread = threading.Thread(target=probe, args=(path,)); thread.start(); thread.join(2)
            self.assertFalse(thread.is_alive())
        self.assertEqual(observed, [(path,'host_writer_active') for path in self.lock_paths])

    def recover(self):
        return m._quarantine_unknown(self.run, self.old, self.parts, self.native, self.transaction, self.policy)

    def assert_no_execution_or_case_changes(self):
        for path, raw in self.original.items(): self.assertEqual(path.read_bytes(), raw)
        for path in (self.task/'receipt.json', self.task/'hosted-result.json', self.terminal):
            self.assertFalse(path.exists())
        row = c.read(self.native.state_path)['runner_intents'][self.target['intent_id']]
        self.assertEqual(row['status'], 'unknown'); self.assertEqual(row['reserve_cny'], '2.225152')

    def test_normal_exact_approval_cas_original_claim_and_formal_receipts(self):
        before = b.ref(self.native.state_path)['sha256']
        self.assertEqual(self.recover(), b.ref(self.mirror))
        saved = c.read(self.mirror); approval = c.read(saved['recovery_authorization']['path'])
        self.assertEqual(approval['prior_state_sha256'], before)
        self.assertEqual(approval['target'], self.target)
        self.assertEqual(approval['new_scheduler']['pid'], 101)
        receipt = c.read(saved['native_result']['receipt']['path'])
        self.assertEqual(receipt['quarantined_unknown'][self.target['claim_id']]['original'], self.original_claim)
        self.assert_no_execution_or_case_changes()

    def test_commit_without_mirror_new_parent_collects_same_native_receipt(self):
        once = b.once
        def interrupted(path, value):
            if Path(path) == self.mirror: raise OSError('inert mirror interruption')
            return once(path, value)
        with patch.object(b, 'once', side_effect=interrupted), self.assertRaises(OSError): self.recover()
        original = self.native.committed['recovery_authorization']
        raw = Path(original['path']).read_bytes(); pointer = self.pointer.read_bytes()
        self.identity = dict(pid=202, proc_start_ticks=33, boot_id='fixture-parent-B')
        self.recover()
        self.assertEqual(self.native.calls, [original, original])
        self.assertEqual(Path(original['path']).read_bytes(), raw)
        self.assertEqual(self.pointer.read_bytes(), pointer)
        self.assert_no_execution_or_case_changes()

    def test_uncommitted_old_approval_is_preserved_and_current_parent_gets_new_proof(self):
        self.native.fail_before_commit = True
        with self.assertRaises(InterruptedError): self.recover()
        first = self.native.calls[0]; raw = Path(first['path']).read_bytes()
        self.identity = dict(pid=202, proc_start_ticks=33, boot_id='fixture-parent-B')
        self.recover(); second = self.native.calls[1]
        self.assertNotEqual(first, second); self.assertEqual(Path(first['path']).read_bytes(), raw)
        self.assertEqual(c.read(second['path'])['new_scheduler']['pid'], 202)
        self.assertEqual(c.read(self.pointer)['approval'], second)
        self.assert_no_execution_or_case_changes()

    def test_native_cas_refusal_never_creates_local_success_mirror(self):
        self.native.change_before_cas = True
        with self.assertRaisesRegex(ValueError, 'fixture_native_CAS_changed'): self.recover()
        self.assertFalse(self.mirror.exists()); self.assert_no_execution_or_case_changes()

    def test_wrong_native_history_and_source_binding_never_create_mirror(self):
        for label, corrupt in (
            ('history', lambda result:result['snapshot'].update(parallel_source_history=[])),
            ('source', lambda result:result.update(new_authorization=self.old_authorization)),
        ):
            with self.subTest(field=label):
                self.native.corrupt = corrupt
                with self.assertRaises(ValueError): self.recover()
                self.assertFalse(self.mirror.exists())
        self.assert_no_execution_or_case_changes()

    def test_saved_mirror_history_and_source_binding_are_rejected_before_native_api(self):
        self.recover(); original = c.read(self.mirror); calls = len(self.native.calls)
        for label, corrupt in (
            ('history', lambda result:result['native_result']['snapshot'].update(parallel_source_history=[])),
            ('source', lambda result:result['native_result'].update(new_authorization=self.old_authorization)),
        ):
            with self.subTest(field=label):
                value = deepcopy(original); corrupt(value); save(self.mirror, value)
                with self.assertRaises(ValueError): self.recover()
                self.assertEqual(len(self.native.calls), calls)
        self.assert_no_execution_or_case_changes()

    def test_wrong_standard_isolation_and_original_status_are_rejected(self):
        self.recover(); self.mirror.unlink()
        original_standard = c.read(self.native.standard_path)
        original_receipt = c.read(self.native.receipt_path)
        for label in ('standard-target', 'standard-authorization', 'original-status', 'original-claim'):
            with self.subTest(field=label):
                standard = deepcopy(original_standard); receipt = deepcopy(original_receipt)
                if label == 'standard-target': standard['intent_id'] = '0'*64
                if label == 'standard-authorization': standard['authorization'] = self.new_authorization
                save(self.native.standard_path, standard)
                reference = b.ref(self.native.standard_path); receipt['standard_isolation_receipt'] = reference
                archived = receipt['quarantined_unknown'][self.target['claim_id']]
                archived['standard_isolation_receipt'] = reference
                if label == 'original-status': archived['original']['status'] = 'closed'
                if label == 'original-claim': archived['original']['claim_ref'] = self.new_authorization
                save(self.native.receipt_path, receipt)
                reference = b.ref(self.native.receipt_path)
                self.native.committed.update(receipt=reference, snapshot=dict(parallel_source_history=[reference]))
                with self.assertRaisesRegex(ValueError, 'unknown_recovery_standard_isolation_binding_changed'): self.recover()
                self.assertFalse(self.mirror.exists())
        self.assert_no_execution_or_case_changes()


if __name__ == '__main__': unittest.main()
