import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.evident_eval import case_acceptance as a, case_batch as b, case_catalog as c
from tools.evident_eval.tests.test_case_catalog import fixture,file_ref
from tools.evident_eval.tests.test_case_batch import SimulatedRuntime


def input_fixture(root,cid,original='0'*64,role='original'):
    dsc=file_ref(root/'fixture.dsc',b'original DSC')
    attachment=file_ref(root/'fixture.tar.xz',b'original source')
    value=dict(case_id=cid,round=1,original_tree_sha256=original,tree_sha256=original,
        modified_paths=[],net_modified=False,replay_verified=True,policy_status='clean',
        input_role=role,dsc=dsc,source_files=[attachment])
    admission=file_ref(root/'admission.json',c.encoded(dict(schema=b.ADMISSION,candidate=value)))
    return {**value,'admission':admission}


class AcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.catalog,self.policy=fixture(self.root/'materials',3)
        self.policy['allowed_roots']=[str(self.root)]
        self.inputs={r['case_id']:input_fixture(self.root/'inputs'/r['case_id'],r['case_id']) for r in self.catalog['cases']}
        self.material=file_ref(self.root/'material-final.json',b'{"publication_state":"final"}')
        self.batch=a.AcceptanceBatch.create(self.root/'run',self.catalog,self.policy,self.inputs,
            list(self.inputs)[:2],runner_sha='a'*40,material_snapshot=self.material)
        self.runtime=SimulatedRuntime(self.root/'external')

    def tearDown(self):self.tmp.cleanup()

    def test_only_two_selected_originals_built_and_no_Agent_or_fix_claim(self):
        result=self.batch.run(self.runtime)
        self.assertEqual(len(self.runtime.calls),2)
        self.assertEqual({r[2] for r in self.runtime.calls},{'build'})
        self.assertEqual(result['experiment_kind'],'environment_runner_acceptance')
        self.assertFalse(result['agent_executed'])
        self.assertEqual([r['state'] for r in result['cases']],['passed','passed','ready'])
        self.assertEqual([r['execution_status'] for r in result['cases']],['completed','completed','not_run'])
        for row in result['cases']:
            self.assertFalse(row['agent_executed'])
            self.assertEqual(row['agent_rounds_used'],0)
            self.assertFalse(row['counts_as_new_Agent_success'])
        selected=self.batch.select()
        self.assertEqual(selected['candidates'],{})
        self.assertEqual(len(selected['acceptance_inputs']),2)

    def test_source_failure_ends_acceptance_without_round_two(self):
        self.runtime.outcomes[('fixture-000',1,1)]='source_failure'
        result=self.batch.run(self.runtime)
        row=result['cases'][0]
        self.assertEqual(row['state'],'source_failure')
        self.assertEqual(row['reason'],'original_source_error_reproduced_no_Agent_failure')
        self.assertEqual(len(row['rounds']),1)
        self.assertEqual(len(self.runtime.calls),2)

    def test_build_intent_is_persisted_before_external_side_effect(self):
        original=self.runtime.perform
        def perform(request,directory):
            state=a.AcceptanceBatch(self.root/'run').case(request['case_id'])
            self.assertEqual(state['state'],'running')
            self.assertEqual(state['reason'],'awaiting_bound_build_observation')
            self.assertEqual(state['rounds'][0]['builds'][-1]['request'],request)
            return original(request,directory)
        self.runtime.perform=perform
        self.batch.run(self.runtime)

    def test_reconcile_never_starts_unstarted_cases_or_restarts_saved_intents(self):
        self.assertEqual(self.batch.reconcile(self.runtime)['cases'][0]['execution_status'],'not_run')
        self.assertEqual(self.runtime.calls,[])
        self.runtime.crash_after='build'
        with self.assertRaises(KeyboardInterrupt):self.batch.run(self.runtime)
        result=self.batch.reconcile(self.runtime)
        self.assertEqual(result['cases'][0]['state'],'passed')
        self.assertEqual(result['cases'][1]['execution_status'],'not_run')
        self.assertEqual(len(self.runtime.calls),1)
        self.batch.reconcile(self.runtime)
        self.assertEqual(len(self.runtime.calls),1)

    def test_reconcile_transport_failure_keeps_stage_unknown_without_model_or_build_replay(self):
        self.runtime.crash_after='build'
        with self.assertRaises(KeyboardInterrupt):self.batch.run(self.runtime)
        tid=next(iter(self.runtime.results));self.runtime.results.pop(tid)
        # A previous intent exists but the isolated external runtime reports
        # not_started. Reconciliation alone has no launch authority.
        result=self.batch.reconcile(self.runtime)
        self.assertEqual(result['cases'][0]['state'],'undetermined')
        self.assertEqual(len(self.runtime.calls),1)
        def unavailable(request,directory):
            return dict(task_id=request['task_id'],state='unknown',failure_code='transfer_failed',
                reason='transport_recovery_unavailable',processes=None,ledger_requests=[])
        self.runtime.observe=unavailable
        result=self.batch.reconcile(self.runtime)
        self.assertEqual(result['cases'][0]['state'],'runner_blocked')
        self.assertEqual(result['cases'][0]['runner_diagnosis']['category'],'runner_blocked')
        self.assertEqual(result['cases'][0]['rounds'][0]['builds'][0]['observation']['state'],'unknown')
        self.assertEqual(result['cases'][0]['agent_rounds_used'],0)
        self.assertEqual(len(self.runtime.calls),1)

    def test_saved_real_shape_reload_and_repeated_resume_never_relaunches(self):
        self.batch.run(self.runtime)
        for _ in range(2):a.AcceptanceBatch(self.root/'run').run(self.runtime)
        self.assertEqual(len(self.runtime.calls),2)
        self.assertEqual(self.batch.export()['schema'],'buildbench-runner-export-v1')

    def test_interruption_after_build_before_host_receipt_recovers_same_task(self):
        self.runtime.crash_after='build'
        with self.assertRaises(KeyboardInterrupt):self.batch.run(self.runtime)
        self.batch=a.AcceptanceBatch(self.root/'run');self.batch.run(self.runtime)
        self.assertEqual(len(self.runtime.calls),2)

    def test_running_unknown_and_saved_terminal_missing_do_not_duplicate(self):
        self.runtime.crash_after='build'
        with self.assertRaises(KeyboardInterrupt):self.batch.run(self.runtime)
        tid=next(iter(self.runtime.results));self.runtime.running.add(tid)
        result=self.batch.run(self.runtime)
        self.assertEqual(result['cases'][0]['state'],'running')
        self.runtime.running.clear();self.runtime.unknown.add(tid)
        self.assertEqual(self.batch.run(self.runtime)['cases'][0]['state'],'undetermined')
        self.assertEqual(sum(x[0]=='fixture-000' for x in self.runtime.calls),1)
        self.runtime.unknown.clear();self.batch.run(self.runtime)
        self.runtime.results.pop(tid)
        self.batch.run(self.runtime)
        self.assertEqual(len(self.runtime.calls),2)

    def test_environment_blocks_only_that_case_and_repair_keeps_input_and_zero_Agent_rounds(self):
        self.runtime.outcomes[('fixture-000',1,1)]='environment_blocked'
        result=self.batch.run(self.runtime)
        self.assertEqual([r['state'] for r in result['cases']],['environment_blocked','passed','ready'])
        evidence=file_ref(self.root/'repair.json',c.encoded(dict(schema=b.REPAIR,
            freeze_sha256=self.batch.freeze_sha256,case_id='fixture-000',candidate_sha256='0'*64,
            expected_environment=self.catalog['cases'][0]['build'],infrastructure_restored=True,reason='isolated fixture')))
        self.batch.retry_build('fixture-000',evidence)
        self.batch.run(self.runtime)
        row=self.batch.export()['cases'][0]
        self.assertEqual(row['state'],'passed')
        self.assertEqual(len(row['rounds'][0]['builds']),2)
        self.assertEqual(row['agent_rounds_used'],0)
        self.assertEqual(len(self.runtime.calls),3)

    def test_archive_interruption_preserves_partial_without_executing_build(self):
        original=self.batch.archive_candidate
        def interrupt(candidate):
            partial=self.batch.folder(candidate['case_id'])/'candidates/fixture.partial-interrupted'
            partial.mkdir(parents=True);(partial/'bytes').write_bytes(b'partial')
            raise KeyboardInterrupt('offline archive fault')
        with patch.object(self.batch,'archive_candidate',side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):self.batch.run(self.runtime)
        self.assertEqual(self.runtime.calls,[])
        self.batch.run(self.runtime)
        self.assertTrue(next(self.batch.folder('fixture-000').glob('candidates/*.partial-*')).exists())
        self.assertEqual(len(self.runtime.calls),2)

    def test_final_export_is_atomic_and_references_verified_bytes(self):
        self.batch.run(self.runtime)
        destination=self.root/'published'
        marker=self.batch.publish(destination)
        handoff=c.read(destination/'handoff.json')
        self.assertEqual(marker['sha256'],c.sha(destination/'handoff.json'))
        self.assertEqual(handoff['schema'],'buildbench-runner-acceptance-handoff-v1')
        c.check_ref(handoff['export'],[str(self.root)])
        self.assertFalse(list(destination.glob('*.tmp')))
        self.assertEqual(c.read(handoff['export']['path'])['agent_executed'],False)

    def test_selection_with_input_saved_but_build_not_created_is_pending(self):
        with patch.object(self.batch,'archive_candidate',side_effect=KeyboardInterrupt('offline archive interruption')):
            with self.assertRaises(KeyboardInterrupt):self.batch.run(self.runtime)
        selected=self.batch.select()
        self.assertEqual(selected['candidates'],{})
        self.assertEqual(selected['acceptance_inputs'],{})
        self.assertEqual(selected['pending_cases'],['fixture-000'])

    def test_archived_input_without_a_build_intent_is_not_a_completed_selection(self):
        candidate=self.inputs['fixture-000'];archive=self.batch.archive_candidate(candidate)
        state=self.batch.case('fixture-000')
        state['rounds']=[dict(round=1,agent=dict(executed=False,status='not_run',receipt=None),
            candidate=candidate,archive=archive,builds=[])]
        self.batch.persist(state)
        self.assertEqual(self.batch.select()['pending_cases'],['fixture-000'])

    def test_archive_OS_error_is_Runner_block_and_other_case_continues(self):
        original=self.batch.archive_candidate
        def fail(candidate):
            if candidate['case_id']=='fixture-000':raise OSError('offline archive I/O fault')
            return original(candidate)
        with patch.object(self.batch,'archive_candidate',side_effect=fail):result=self.batch.run(self.runtime)
        self.assertEqual([r['state'] for r in result['cases']],['runner_blocked','passed','ready'])
        self.assertEqual(len(self.runtime.calls),1)

    def test_changed_input_or_frozen_spec_blocks_without_build(self):
        self.inputs['fixture-000']['tree_sha256']='f'*64
        self.assertNotEqual(self.inputs,self.batch.acceptance['inputs'])
        Path(self.batch.acceptance['inputs']['fixture-000']['dsc']['path']).write_bytes(b'drift')
        result=self.batch.run(self.runtime)
        self.assertEqual(result['cases'][0]['state'],'runner_blocked')
        self.assertEqual([x[0] for x in self.runtime.calls],['fixture-001'])

    def test_acceptance_rejects_Agent_stage_more_than_two_or_unbound_selection(self):
        for selected in (list(self.inputs),['unknown']):
            with self.subTest(selected=selected),self.assertRaises(ValueError):
                a.AcceptanceBatch.create(self.root/('invalid-'+str(len(selected))),self.catalog,self.policy,self.inputs,
                    selected,runner_sha='a'*40,material_snapshot=self.material)


if __name__=='__main__':unittest.main()
