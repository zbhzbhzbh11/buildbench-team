"""Real controller recovery from the last DeepSeek discovery deadlock."""
import json
import unittest
from copy import deepcopy
from types import SimpleNamespace

from src.common import AgentError
from src.repair_workflow import RepairWorkflow, validate_workflow
from src.tests.test_repair_workflow import diagnosis, gap, PATH
from src.tests import test_runtime as runtime_fixture


def discovery(target=None):
    data=diagnosis('fill_gap',[gap(path=PATH)])
    data['source_evidence']=[]
    data['hypothesis_status']='suspected'
    if target is not None:data['gaps'][0]['target']=target
    return data


class DiagnosticRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.fixture=runtime_fixture.RuntimeTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def receipts(self):
        history=json.loads((self.fixture.output/'history.json').read_text())
        return [json.loads(x['output']) for x in history if x.get('type')=='function_call_output']

    def candidate(self,history):
        action=self.fixture.edit(history)
        action['diagnosis']=diagnosis()
        return action

    def test_log_only_gap_allows_bounded_source_discovery_then_real_edit(self):
        report,_,_=self.fixture.run_script([
            {'action':'read_log_window','start':1},
            {'action':'read_log_window','start':2},
            {'action':'record_diagnosis','diagnosis':discovery()},
            {'action':'read_file','path':PATH,'offset':0,'limit':100,
             'evidence':{'gap_id':'G1','reason':'Locate current implementation for the observed error'}},
            self.candidate,{'action':'finish'}])
        self.assertEqual(self.fixture.file.read_bytes(),b'int value = 2;\n')
        self.assertEqual(report['workflow']['first_effective_diagnosis']['attempt'],5)
        self.assertEqual(report['workflow']['first_applied']['attempt'],5)
        self.assertEqual(report['progress'][2]['reasoning_progress'],0)
        self.assertFalse(report['diagnosis'][1]['source_versions'])
        self.assertFalse(report['diagnosis'][1]['root_cause_confirmed'])
        self.assertEqual(report['candidate']['verification_status'],'unverified')

    def test_list_gap_uses_real_default_prefix_and_pagination(self):
        data=discovery({'tool':'list_files','prefix':'','offset':0,'limit':200})
        validate_workflow(data)
        report,_,_=self.fixture.run_script([
            {'action':'read_log_window','start':1}, {'action':'read_log_window','start':2},
            {'action':'record_diagnosis','diagnosis':data},
            {'action':'list_files','evidence':{'gap_id':'G1','reason':'Find legal relative source names'}},
            {'action':'finish'}])
        listing=self.receipts()[3]
        self.assertTrue(listing['ok'])
        self.assertIn('G1',report['workflow']['gap_observations'])
        self.assertEqual(report['workflow']['gap_observations']['G1']['target'],
                         {'tool':'list_files','prefix':'','offset':0,'limit':200})
        self.assertIsNone(report['workflow']['first_effective_diagnosis'])

    def test_seed_ids_prose_and_targets_cannot_refresh_read_or_progress_allowance(self):
        workflow=RepairWorkflow()
        context=SimpleNamespace()
        first={**discovery(),'id':'D2','source_versions':{}}
        workflow.record(first,context)
        self.assertEqual(workflow.active_diagnosis,'D2')
        self.assertEqual(workflow.round_progress,0)
        workflow.reads_since_diagnosis=2
        for n in range(4):
            restated=deepcopy(first)
            restated['id']='D'+str(n+3)
            restated['hypothesis']='Rewording '+str(n)
            restated['gaps'][0]['id']='G'+str(n+2)
            restated['gaps'][0]['target']['offset']=n+1
            workflow.record(restated,context)
            self.assertEqual(workflow.reads_since_diagnosis,2)
            self.assertEqual(workflow.round_progress,0)
            with self.assertRaisesRegex(AgentError,'gap_evidence_requires_judgment_update'):
                workflow.guard({'action':'read_file','path':PATH,'offset':n+1,'limit':100,
                    'evidence':{'gap_id':'G'+str(n+2),'reason':'Restated question'}},context)

    def test_mixed_diagnosis_batch_is_paired_and_guides_standalone_retry(self):
        report,provider,_=self.fixture.run_script([
            {'action':'read_file','path':PATH},
            [{'action':'record_diagnosis','diagnosis':diagnosis()}, {'action':'list_files'}],
            {'action':'record_diagnosis','diagnosis':diagnosis()},
            self.fixture.edit,{'action':'finish'}])
        receipts=self.receipts()
        for receipt in receipts[1:3]:
            self.assertFalse(receipt['ok'])
            self.assertEqual(receipt['error_code'],'conflicting_tool_batch')
            self.assertEqual(receipt['field'],'tool_batch')
            self.assertTrue(receipt['retryable'])
            self.assertIn('alone',receipt['suggested_next_action'])
        self.assertEqual(report['workflow']['first_candidate_plan']['attempt'],3)
        self.assertIn('conflicting_tool_batch',json.dumps(provider.histories[2]))
        self.assertEqual(self.fixture.file.read_bytes(),b'int value = 2;\n')

    def test_path_feedback_is_visible_and_recovers_without_remapping(self):
        report,provider,_=self.fixture.run_script([
            {'action':'read_file','path':'work/repo/input/main.c'},
            {'action':'list_files'}, {'action':'read_file','path':PATH},
            self.candidate, {'action':'finish'}])
        receipt=self.receipts()[0]
        self.assertEqual(receipt['field'],'path')
        self.assertEqual(receipt['allowed_prefix'],'input')
        self.assertEqual(receipt['recovery'],{'tool':'list_files','arguments':{}})
        self.assertNotIn('work/repo/input/main.c',json.dumps(receipt))
        self.assertIn('allowed_prefix',json.dumps(provider.histories[1]))
        self.assertEqual(report['candidate']['modified_paths'],[PATH])

    def test_workflow_refusals_name_the_evidence_field(self):
        from src.diagnosis_contract import diagnosis_refusal
        for code in ('active_gap_required','gap_id_mismatch','new_gap_must_be_open',
                     'evidence_action_does_not_match_gap_target','gap_evidence_requires_judgment_update'):
            receipt=diagnosis_refusal(code)
            self.assertTrue(receipt['field'].startswith('evidence'))
            self.assertEqual(receipt['error_code'],code)
            self.assertIn('diagnosis',receipt['suggested_next_action'])

    def test_listing_target_mismatch_is_rejected_before_enumeration(self):
        workflow=RepairWorkflow()
        workflow.record({**discovery({'tool':'list_files','prefix':'','limit':200}),
                         'id':'D2','source_versions':{}},SimpleNamespace())
        with self.assertRaisesRegex(AgentError,'evidence_action_does_not_match_gap_target'):
            workflow.guard({'action':'list_files','prefix':'input/',
                'evidence':{'gap_id':'G1','reason':'Different actual target'}},SimpleNamespace())

    def test_omitted_gap_parameters_bind_to_defaults_not_arbitrary_reads(self):
        workflow=RepairWorkflow()
        workflow.record({**discovery({'tool':'list_files'}),'id':'D2','source_versions':{}},SimpleNamespace())
        with self.assertRaisesRegex(AgentError,'evidence_action_does_not_match_gap_target'):
            workflow.guard({'action':'list_files','prefix':'input/unrelated/','offset':9,'limit':1,
                'evidence':{'gap_id':'G1','reason':'Arbitrary changed scope'}},SimpleNamespace())

    def test_edit_preflight_preserves_specific_path_refusal_and_recovery(self):
        self.fixture.run_script([{'action':'apply_edits','edits':[{'kind':'create',
            'path':'work/repo/bad.py','content':'print(1)\n','reason':'Bad path'}]}, {'action':'finish'}])
        receipt=self.receipts()[0]
        self.assertEqual(receipt['error_code'],'source_path_outside_prefix')
        self.assertEqual(receipt['field'],'edits.path')
        self.assertEqual(receipt['rejection_category'],'policy')
        self.assertEqual(receipt['recovery']['tool'],'list_files')
        self.assertEqual(receipt['recovery']['arguments'],{})

    def test_log_only_checkpoint_does_not_authorize_a_source_free_candidate(self):
        invalid=diagnosis()
        invalid['source_evidence']=[]
        report,_,_=self.fixture.run_script([
            {'action':'read_log_window','start':1},
            {'action':'record_diagnosis','diagnosis':discovery()},
            {'action':'apply_edits','diagnosis':invalid,'edits':[{
                'kind':'edit','path':PATH,'expected_sha256':invalid['candidate_plan']['changes'][0]['sha256'],
                'old_text':'value = 1','new_text':'value = 2','reason':'No source observed'}]},
            {'action':'finish'}])
        self.assertFalse(self.receipts()[2]['ok'])
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertIsNone(report['workflow']['first_effective_diagnosis'])
        self.assertEqual(self.fixture.file.read_bytes(),b'int value = 1;\n')


if __name__=='__main__':unittest.main()
