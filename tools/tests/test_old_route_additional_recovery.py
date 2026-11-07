"""Hash-bound additional recovery proofs; no Agent or model dispatch."""
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch
from tools.tests.test_old_route_zero_dispatch_recovery import RecoveryTests,m,q


class AdditionalRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.f=RecoveryTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        f=self.f;self.row={k:deepcopy(v) for k,v in f.rows[0].items() if k!='record'}
        self.row.update(schema='buildbench-old-route-zero-dispatch-case-recovery-v2',actual_Agent_started=True,
            original_group_authorization=f.original)
        old=Path(self.row['old_case_directory']);baseline=q.read(self.row['source_identity']['baseline_ref']['path'])
        baseline['preparation']=dict(case_id=self.row['case_id'],workspace=str(old/'workspace'),
            request_sha256=self.row['request_sha256'],input_candidate_sha256=None)
        self.row['source_identity']['baseline_ref']=f.record(old/'workspace/output/native-baseline.json',baseline)
        self.policy={**f.policy,'maintenance_continuation':True}
        self.publish()

    def publish(self):
        f=self.f;q.save(f.root/'additional-case.json',self.row)
        manifest=dict(schema='buildbench-old-route-zero-dispatch-recovery-v2',experiment_id='experiment',
            freeze_sha256='f'*64,authorization_evidence=f.evidence,
            predecessor_group_authorization=self.policy['continuation_of'],cases=[dict(**self.row,record=q.ref(f.root/'additional-case.json'))])
        q.save(f.root/'additional-manifest.json',manifest)
        self.policy['additional_zero_dispatch_recoveries']=q.ref(f.root/'additional-manifest.json')

    def bindings(self):
        self.assertTrue(callable(getattr(m,'additional_zero_dispatch_bindings',None)),'additional zero proof validation is missing')
        # Original synthetic fixture's authority root is an opaque /original.
        # Native financial integration and actual production preflight test its real path.
        with patch.object(m,'stage_storage',return_value=self.f.root/'cases/case-0',create=True),patch.object(m,'old_processes_finished',return_value=True):
            return m.additional_zero_dispatch_bindings(self.policy,self.f.config)

    def test_unchanged_zero_dispatch_stage_keeps_actual_remaining_time(self):
        directories,seconds,_=self.bindings()
        self.assertEqual(set(directories),{'case-0'});self.assertEqual(seconds['case-0'],1100)

    def test_any_settled_or_unknown_native_request_refuses_whole_case_restart(self):
        for status in ('settled','unknown'):
            self.f.snapshot['runner_intents']={'paid':dict(status=status,intent=dict(stage_sha256=self.row['request_sha256']))}
            q.save(self.f.root/'additional-snapshot.json',self.f.snapshot)
            self.row['native_snapshot']=q.ref(self.f.root/'additional-snapshot.json');self.publish()
            with self.assertRaisesRegex(ValueError,'native request history'):self.bindings()

    def test_transport_entry_is_not_hidden_by_final_no_intent_failure(self):
        q.once(self.f.root/'cases/case-0/request-old/transport-entry.json',dict(entered=True))
        with self.assertRaisesRegex(ValueError,'transport'):self.bindings()

    def test_cumulative_agent_time_cannot_be_reset(self):
        self.row.update(agent_seconds_used=0,remaining_seconds=1200);self.publish()
        with self.assertRaisesRegex(ValueError,'cumulative Agent time'):self.bindings()

    def test_another_baseline_with_identical_tree_is_not_this_case_evidence(self):
        body=q.read(self.row['source_identity']['baseline_ref']['path'])
        self.row['source_identity']['baseline_ref']=self.f.record(self.f.root/'other-case-baseline.json',body)
        self.publish()
        with self.assertRaisesRegex(ValueError,'source'):self.bindings()
