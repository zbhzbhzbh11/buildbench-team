"""Current candidate plans converge without manufacturing replacement source."""
from copy import deepcopy
import json
import unittest

from src.common import AgentError, digest
from src.context_manager import ContextManager
from src.diagnosis import Diagnosis
from src.repair_workflow import RepairWorkflow
from src.tests import test_runtime as runtime_fixture
from src.tests.test_repair_workflow import diagnosis, gap, PATH, HASH


class CandidateConvergenceTests(unittest.TestCase):
    def setUp(self):
        self.context = ContextManager({'allowed_prefix':'input',
            'failure_summary':{'total_lines':2,'candidates':[{'line':1,'text':'unsupported value'}]},
            'log_windows':[{'line_start':1,'text':'1: unsupported value\n2: stopping error\n'}]},
            digest(b'unsupported value\n'), {}, {'modified_paths':[]})
        self.context.sync({PATH:HASH})
        self.context.observe('read_file',{'path':PATH}, {'ok':True,'path':PATH,'sha256':HASH,
            'offset':0,'content':'int value = 1;\n','total':15})
        self.workflow = RepairWorkflow()
        self.record(diagnosis())

    def record(self, data):
        record = Diagnosis({'total_lines':2},{}).record(data,self.context.current_versions)
        self.context.diagnosis = record
        self.workflow.record(record,self.context)
        self.context.workflow = self.workflow.state()
        self.context.rebuild(0,{'remaining_calls':5})

    def scope(self):
        method = getattr(self.workflow,'request_action_scope',None)
        self.assertIsNotNone(method,'A current candidate needs a pure request action scope.')
        return method(self.context)

    def test_current_visible_plan_exposes_edit_revision_and_honest_finish(self):
        before = deepcopy((self.workflow.__dict__,self.context.__dict__))
        self.assertEqual(self.scope(),('apply_edits','record_diagnosis','finish'))
        self.assertEqual((self.workflow.__dict__,self.context.__dict__),before)

    def test_handoff_maps_plan_fields_without_generating_replacement_source(self):
        handoff = self.workflow.state().get('candidate_execution',{})
        self.assertEqual(handoff.get('action'),'apply_edits')
        self.assertTrue(handoff.get('submit_alone'))
        self.assertEqual(handoff.get('field_mapping',{}).get('sha256'),'expected_sha256')
        self.assertEqual(handoff.get('field_mapping',{}).get('mechanism'),'reason')
        self.assertIn('new_text',handoff.get('model_must_supply',{}).get('edit',[]))
        self.assertNotIn('edits',handoff)
        self.assertNotIn('new_text',handoff.get('changes',[{}])[0])
        self.assertEqual(self.context.candidate['modified_paths'],[])

    def test_already_visible_candidate_source_is_refused_before_a_read(self):
        with self.assertRaisesRegex(AgentError,'candidate_edit_or_finish_required') as rejected:
            self.workflow.guard({'action':'read_file','path':PATH},self.context)
        self.assertEqual(rejected.exception.refusal['error_code'],'candidate_edit_or_finish_required')
        self.assertEqual(rejected.exception.refusal['field'],'action')
        self.assertIn('apply_edits',rejected.exception.refusal['expected_next_actions'])
        self.assertEqual(self.workflow.read_rounds,0)

    def test_already_visible_candidate_log_is_refused_before_a_read(self):
        with self.assertRaisesRegex(AgentError,'candidate_edit_or_finish_required'):
            self.workflow.guard({'action':'read_log_window','start':1,'count':2},self.context)

    def test_unregistered_gap_cannot_authorize_candidate_repeat(self):
        with self.assertRaisesRegex(AgentError,'active_gap_required'):
            self.workflow.guard({'action':'read_file','path':PATH,
                'evidence':{'gap_id':'invented','reason':'Repeat current source'}},self.context)
        self.assertEqual(self.workflow.gaps,[])

    def test_omitted_original_source_keeps_read_scope_and_existing_window(self):
        self.context.visible = {}
        self.assertIsNone(self.scope())
        self.assertIsNotNone(self.workflow.guard({'action':'read_file','path':PATH},self.context))
        self.assertEqual(self.workflow.reads_since_diagnosis,0)

    def test_open_gap_and_matching_new_gap_are_not_forced_to_edit(self):
        self.record(diagnosis(gaps=[gap()]))
        self.assertEqual(self.scope(),('read_file','record_diagnosis','finish'))
        self.assertEqual(self.workflow.request_action_scope_reason(self.context),'gap_evidence')
        self.assertIsNone(self.workflow.guard({'action':'read_file','path':'input/other.c','limit':100,
            'evidence':{'gap_id':'G1','reason':'Check the caller'}},self.context))
        self.record(diagnosis())
        self.assertIsNone(self.workflow.guard({'action':'read_file','path':'input/other.c','limit':100,
            'evidence':{'gap_id':'G1','reason':'Check essential caller','new_gap':gap()}},self.context))
        self.assertEqual(self.scope(),('read_file','record_diagnosis','finish'))
        self.assertEqual(self.workflow.request_action_scope_reason(self.context),'gap_evidence')

    def test_stale_or_omitted_failure_citations_leave_evidence_tools_available(self):
        self.context.visible_log_lines = set()
        self.assertIsNone(self.scope())
        self.context.visible_log_lines = {1,2}
        self.context.sync({PATH:digest(b'int value = 3;\n')})
        self.assertIsNone(self.scope())

    def test_replace_requires_complete_current_visible_pages(self):
        data=diagnosis();data['candidate_plan']['changes'][0]['kind']='replace'
        self.record(data)
        self.context.visible[PATH]=[{'offset':0,'end_offset':14,'content':'int value = 1;'}]
        self.assertIsNone(self.scope())
        self.context.visible[PATH]=[{'offset':0,'end_offset':15,'content':'int value = 1;\n'}]
        self.assertEqual(self.scope(),('apply_edits','record_diagnosis','finish'))

    def test_create_requires_legal_absent_path_with_current_citations(self):
        data=diagnosis();data['candidate_plan']['changes']=[{'kind':'create','path':'input/helper.c',
            'mechanism':'Supply the missing supported helper.'}]
        self.record(data)
        self.assertEqual(self.scope(),('apply_edits','record_diagnosis','finish'))
        self.context.current_versions['input/helper.c']=digest(b'existing helper')
        self.assertIsNone(self.scope())
        self.context.current_versions.pop('input/helper.c')
        self.workflow.plan['changes'][0]['path']='input/../outside.c'
        self.assertIsNone(self.scope())

    def test_recovery_applied_and_final_phases_keep_their_existing_scope(self):
        self.workflow.pending_recovery.add(PATH)
        self.assertIsNone(self.scope())
        self.workflow.pending_recovery.clear()
        self.context.candidate['modified_paths']=[PATH]
        self.assertIsNone(self.scope())
        self.context.candidate['modified_paths']=[]
        self.workflow.before_request(self.context,{'known_actual_tokens':0,'token_limit':80000},1)
        self.assertIsNone(self.scope())
        self.assertNotIn('candidate_execution',self.workflow.state())


class CandidateConvergenceRuntimeTests(unittest.TestCase):
    def test_refused_repeat_can_be_followed_by_an_explicit_model_edit_and_finish(self):
        fixture=runtime_fixture.RuntimeTests(methodName='runTest')
        fixture.setUp();self.addCleanup(fixture.doCleanups)
        def submit(history):
            facts=json.loads(history[0]['content'])
            self.assertIn(facts['latest_tool_receipts'][0].get('error_code'),
                ('candidate_edit_or_finish_required','tool_not_available_in_request'))
            self.assertEqual(fixture.file.read_bytes(),b'int value = 1;\n')
            return fixture.edit(history)
        report,provider,ledger=fixture.run_script([
            {'action':'read_file','path':PATH},{'action':'record_diagnosis','diagnosis':diagnosis()},
            {'action':'read_file','path':PATH},submit,{'action':'finish','message':'Unverified candidate'}])
        self.assertEqual(fixture.file.read_bytes(),b'int value = 2;\n')
        self.assertEqual(report['workflow']['first_applied']['attempt'],4)
        self.assertEqual(report['workflow']['duplicate_reads'],0)
        self.assertEqual(report['target_validation'],'not_run')
        self.assertEqual(ledger.summary()['attempts'],5)


if __name__=='__main__':
    unittest.main()
