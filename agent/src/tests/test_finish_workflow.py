"""Recovery and independent finish regressions; no network or target builds."""
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.common import AgentError
from src.context_manager import ContextManager
from src.diagnosis import Diagnosis
from src.repair_workflow import RepairWorkflow
from src.tests import test_runtime as runtime_fixture
from src.tests.test_repair_workflow import diagnosis, gap, HASH, PATH


def current_context():
    return SimpleNamespace(diagnosis={'status':'hypothesis','source_versions':{PATH:HASH}},
        candidate={'modified_paths':[],'verification_status':'not_modified'},
        current_versions={PATH:HASH},workflow={})


def recorded(next_action='candidate', gaps=None):
    return {**diagnosis(next_action,gaps),'id':'D1','source_versions':{PATH:HASH}}


def observed_context():
    initial={'case':{'case_id':'synthetic'},'environment':{},
        'failure_summary':{'candidates':[{'line':1,'text':'unsupported option'}]},
        'log_windows':[{'line_start':1,'text':'1: unsupported option\n'}]}
    context=ContextManager(initial,'b'*64,{}, {'modified_paths':[],'verification_status':'not_modified'})
    context.sync({PATH:HASH})
    context.observe('read_file',{'path':PATH},{'ok':True,'path':PATH,'sha256':HASH,
        'offset':0,'content':'int value = 1;\n','total':15})
    context.rebuild(0,{})
    return context


class WorkflowFinishTests(unittest.TestCase):
    def refusal(self, workflow, decision, context):
        with self.assertRaises(AgentError) as caught:
            workflow.guard(decision,context)
        return str(caught.exception),getattr(caught.exception,'refusal',{})

    def test_candidate_without_open_gaps_refusal_guides_apply_alone(self):
        workflow=RepairWorkflow();context=current_context()
        workflow.record(recorded(),context)
        code,receipt=self.refusal(workflow,{'action':'read_file','path':PATH,
            'evidence':{'gap_id':'invented_untrusted_id','reason':'UNTRUSTED_REQUEST_PROSE'}},context)
        self.assertEqual(code,'active_gap_required')
        self.assertEqual(receipt.get('expected_next_actions'),['apply_edits','finish'])
        self.assertEqual(receipt.get('workflow_phase'),'candidate')
        self.assertIn('apply_edits alone',receipt.get('suggested_next_action',''))
        self.assertNotIn('fill_gap',receipt.get('suggested_next_action',''))
        self.assertNotIn('invented_untrusted_id',json.dumps(receipt))
        self.assertNotIn('UNTRUSTED_REQUEST_PROSE',json.dumps(receipt))
        self.assertEqual(workflow.state()['expected_next_actions'],['apply_edits','finish'])
        self.assertEqual(workflow.round_progress,1)

    def test_open_gap_refusal_returns_only_registered_targets(self):
        workflow=RepairWorkflow();context=current_context()
        workflow.record(recorded('fill_gap',[gap()]),context)
        for decision,want in [
            ({'action':'read_file','path':'input/other.c','limit':100,
              'evidence':{'gap_id':'unregistered','reason':'UNTRUSTED_REASON'}},'active_gap_required'),
            ({'action':'read_file','path':'input/untrusted.c','limit':100,
              'evidence':{'gap_id':'G1','reason':'UNTRUSTED_REASON'}},'evidence_action_does_not_match_gap_target')]:
            with self.subTest(code=want):
                code,receipt=self.refusal(workflow,decision,context)
                self.assertEqual(code,want)
                self.assertEqual(receipt.get('evidence_recovery',{}).get('registered_open_gaps'),[
                    {'gap_id':'G1','target':{'tool':'read_file','path':'input/other.c','offset':0,'limit':100}}])
                self.assertNotIn('input/untrusted.c',json.dumps(receipt))
                self.assertNotIn('UNTRUSTED_REASON',json.dumps(receipt))
        self.assertFalse(workflow.gap_observations)

    def test_closed_gap_remains_rejected(self):
        workflow=RepairWorkflow();context=current_context()
        workflow.record(recorded('finish',[gap('answered')]),context)
        code,receipt=self.refusal(workflow,{'action':'read_file','path':'input/other.c','limit':100,
            'evidence':{'gap_id':'G1','reason':'Read a closed question again'}},context)
        self.assertEqual(code,'active_gap_required')
        self.assertEqual(receipt.get('evidence_recovery',{}).get('registered_open_gaps'),[])
        self.assertEqual(workflow.gaps[0]['status'],'answered')

    def test_same_target_problem_bound_survives_new_ids_and_prose(self):
        workflow=RepairWorkflow();context=current_context()
        workflow.record(recorded(),context)
        for number in range(1,4):
            decision={'action':'read_file','path':PATH,
                'evidence':{'gap_id':'new-id-'+str(number),'reason':'Reworded '+str(number)}}
            if number%2:decision.update(offset=0,limit=8192)
            code,receipt=self.refusal(workflow,decision,context)
            self.assertEqual(code,'active_gap_required')
            recovery=receipt.get('evidence_recovery',{})
            self.assertEqual(recovery.get('problem_code'),'active_gap_required')
            self.assertEqual(recovery.get('problem_attempts'),number)
            self.assertEqual(recovery.get('remaining_corrections'),max(0,2-number))
            if number==3:self.assertFalse(receipt.get('retryable',True))
        self.assertEqual(len(workflow.state()['evidence_failures']),1)
        self.assertEqual(workflow.round_progress,1)
        self.assertFalse(workflow.gap_observations)

    def test_valid_new_gap_preserves_existing_read_window(self):
        workflow=RepairWorkflow();context=current_context()
        workflow.record(recorded(),context)
        workflow.reads_since_diagnosis=1
        new=gap();new['id']='essential-caller'
        decision={'action':'read_file','path':'input/other.c','offset':0,'limit':100,
            'evidence':{'gap_id':new['id'],'reason':'Determine whether the caller requires a related change','new_gap':new}}
        self.assertIsNone(workflow.guard(decision,context))
        self.assertEqual(workflow.reads_since_diagnosis,1)
        self.assertEqual(workflow.gaps,[new])
        workflow.reads_since_diagnosis=2
        another=deepcopy(new);another['id']='essential-next';another['target']['path']='input/next.c'
        blocked={'action':'read_file','path':'input/next.c','offset':0,'limit':100,
            'evidence':{'gap_id':another['id'],'reason':'Next essential source','new_gap':another}}
        code,_=self.refusal(workflow,blocked,context)
        self.assertEqual(code,'gap_evidence_requires_judgment_update')
        self.assertEqual(workflow.gaps,[new])

    def test_equivalent_diagnosis_does_not_refresh_read_window(self):
        workflow=RepairWorkflow();context=current_context()
        first=recorded('fill_gap',[gap()]);workflow.record(first,context)
        workflow.round_progress=0;workflow.reads_since_diagnosis=2
        again=deepcopy(first);again['id']='D2';again['hypothesis']='Same evidence in different prose'
        again['gaps'][0]['id']='replacement-id';workflow.record(again,context)
        self.assertEqual(workflow.reads_since_diagnosis,2)
        self.assertEqual(workflow.round_progress,0)
        code,_=self.refusal(workflow,{'action':'read_file','path':'input/other.c','limit':100,
            'evidence':{'gap_id':'replacement-id','reason':'Same target'}},context)
        self.assertEqual(code,'gap_evidence_requires_judgment_update')

    def test_reordered_same_source_citations_do_not_refresh_read_window(self):
        workflow=RepairWorkflow();context=current_context()
        first=recorded('fill_gap',[gap()])
        first['source_versions']['input/other.c']='b'*64
        first['source_evidence'].append({'path':'input/other.c','sha256':'b'*64,'offset':0,'end_offset':12})
        workflow.record(first,context)
        workflow.round_progress=0;workflow.reads_since_diagnosis=2
        reordered=deepcopy(first);reordered['id']='D2'
        reordered['source_evidence'].reverse()
        reordered['source_versions']=dict(reversed(list(reordered['source_versions'].items())))
        workflow.record(reordered,context)
        self.assertEqual(workflow.reads_since_diagnosis,2)
        self.assertEqual(workflow.round_progress,0)
        self.assertEqual(len(workflow.signatures),1)

    def test_repeated_log_or_source_citations_do_not_create_new_progress(self):
        for field in ('log_lines','source_evidence'):
            with self.subTest(field=field):
                workflow=RepairWorkflow();context=current_context()
                first=recorded('fill_gap',[gap()]);workflow.record(first,context)
                workflow.round_progress=0;workflow.reads_since_diagnosis=2
                repeated=deepcopy(first);repeated['id']='D2'
                repeated[field].append(deepcopy(repeated[field][0]))
                original=deepcopy(repeated)
                workflow.record(repeated,context)
                self.assertEqual(workflow.reads_since_diagnosis,2)
                self.assertEqual(workflow.round_progress,0)
                self.assertEqual(len(workflow.signatures),1)
                self.assertEqual(repeated,original)

    def test_duplicate_resolved_gap_with_new_id_does_not_refresh_progress(self):
        for status in ('answered','contradicted'):
            with self.subTest(status=status):
                context=observed_context();validator=Diagnosis({'total_lines':1},{})
                workflow=RepairWorkflow()
                question=gap(status,path=PATH);question['resolution']='The current source answers this discriminator'
                first=diagnosis('finish',[question])
                context.require_visible_diagnosis(first)
                workflow.record(validator.record(first,context.current_versions),context)
                workflow.reads_since_diagnosis=2;workflow.round_progress=0
                repeated=deepcopy(first);duplicate=deepcopy(question);duplicate['id']='new-arbitrary-id'
                duplicate['target']=dict(reversed(list(duplicate['target'].items())))
                repeated['gaps'].append(duplicate)
                before=deepcopy(repeated)
                context.require_visible_diagnosis(repeated)
                workflow.record(validator.record(repeated,context.current_versions),context)
                self.assertEqual(workflow.reads_since_diagnosis,2)
                self.assertEqual(workflow.round_progress,0)
                self.assertEqual(len(workflow.signatures),1)
                self.assertEqual(repeated,before)
                self.assertEqual(workflow.gaps,repeated['gaps'])

    def test_resolved_gap_omitted_defaults_and_mapping_order_are_equivalent(self):
        context=observed_context();validator=Diagnosis({'total_lines':1},{})
        workflow=RepairWorkflow();question=gap('answered',path=PATH)
        question['target']={'tool':'read_file','path':PATH}
        first=diagnosis('finish',[question]);context.require_visible_diagnosis(first)
        workflow.record(validator.record(first,context.current_versions),context)
        workflow.reads_since_diagnosis=2;workflow.round_progress=0
        explicit=deepcopy(first)
        explicit['gaps'][0]['target']={'limit':8192,'offset':0,'path':PATH,'tool':'read_file'}
        explicit['gaps'][0]['id']='new-id'
        context.require_visible_diagnosis(explicit)
        workflow.record(validator.record(explicit,context.current_versions),context)
        self.assertEqual(workflow.reads_since_diagnosis,2)
        self.assertEqual(workflow.round_progress,0)
        self.assertEqual(len(workflow.signatures),1)

    def test_equivalent_source_range_splits_and_full_version_citations_are_stable(self):
        for initial_ranges,other_ranges in [
            ([(0,15)],[(0,7),(7,15)]),
            ([(0,15)],[(0,10),(5,15)]),
            ([(0,15)],[None]),
            ([None],[(0,15)]),
            ([None],[None,(0,7)])]:
            with self.subTest(ranges=other_ranges):
                context=observed_context();validator=Diagnosis({'total_lines':1},{})
                workflow=RepairWorkflow();first=diagnosis('finish')
                def citations(ranges):
                    return [{'path':PATH,'sha256':HASH,
                        **({'offset':item[0],'end_offset':item[1]} if item is not None else {})} for item in ranges]
                first['source_evidence']=citations(initial_ranges)
                context.require_visible_diagnosis(first)
                workflow.record(validator.record(first,context.current_versions),context)
                workflow.reads_since_diagnosis=2;workflow.round_progress=0
                equivalent=deepcopy(first);equivalent['source_evidence']=citations(other_ranges)
                original=deepcopy(equivalent)
                context.require_visible_diagnosis(equivalent)
                workflow.record(validator.record(equivalent,context.current_versions),context)
                self.assertEqual(workflow.reads_since_diagnosis,2)
                self.assertEqual(workflow.round_progress,0)
                self.assertEqual(len(workflow.signatures),1)
                self.assertEqual(equivalent,original)

    def test_create_plan_inapplicable_hash_and_original_do_not_refresh_progress(self):
        context=observed_context();validator=Diagnosis({'total_lines':1},{})
        workflow=RepairWorkflow();first=diagnosis()
        first['candidate_plan']['changes']=[{'kind':'create','path':'input/helper.c','mechanism':'Supply the required compatibility implementation'}]
        context.require_visible_diagnosis(first)
        workflow.record(validator.record(first,context.current_versions),context)
        workflow.reads_since_diagnosis=2;workflow.round_progress=0
        unused=deepcopy(first);unused['candidate_plan']['changes'][0].update(sha256='unused hash',old_text='unused original')
        original=deepcopy(unused)
        context.require_visible_diagnosis(unused)
        workflow.record(validator.record(unused,context.current_versions),context)
        self.assertEqual(workflow.reads_since_diagnosis,2)
        self.assertEqual(workflow.round_progress,0)
        self.assertEqual(len(workflow.signatures),1)
        self.assertEqual(workflow.plan,unused['candidate_plan'])
        self.assertEqual(unused,original)

    def test_last_request_prioritizes_finish_after_apply_and_stale_diagnosis(self):
        for applied,stale in [(False,False),(False,True),(True,False),(True,True)]:
            with self.subTest(applied=applied,stale=stale):
                workflow=RepairWorkflow();context=current_context();workflow.record(recorded(),context)
                if applied:
                    context.candidate={'modified_paths':[PATH],'verification_status':'unverified'}
                    workflow.candidate_state='unverified'
                if stale:context.diagnosis['status']='stale_after_source_change'
                before=deepcopy((context.diagnosis,context.current_versions,context.candidate))
                state=workflow.before_request(context,{'known_actual_tokens':0,'token_limit':80000},1)
                self.assertEqual(state['workflow_phase'],'finalize')
                self.assertEqual(state['expected_next_actions'],['finish'])
                self.assertEqual(context.workflow,state)
                self.assertEqual((context.diagnosis,context.current_versions,context.candidate),before)
                self.assertIsNone(workflow.first_applied)
                self.assertIsNone(workflow.guard({'action':'finish','message':'Candidate remains unverified'},context))
                if applied:self.assertEqual(state['candidate_state'],'unverified')


class FinishRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.fixture=runtime_fixture.RuntimeTests(methodName='runTest');self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def receipts(self):
        audit=json.loads((self.fixture.output/'history.json').read_text())
        return [json.loads(x['output']) for x in audit if x.get('type')=='function_call_output']

    def test_candidate_recovery_survives_compaction_and_finishes_independently(self):
        def refusal_seen(history):
            facts=json.loads(history[0]['content'])
            receipt=facts['latest_tool_receipts'][0]
            self.assertEqual(set(receipt.get('expected_next_actions',[])),{'apply_edits','record_diagnosis','finish'})
            self.assertEqual(receipt.get('error_code'),'tool_not_available_in_request')
            self.assertEqual(receipt.get('workflow_phase'),'candidate')
            self.assertEqual(receipt.get('request_scope_reason'),'candidate_execution')
            self.assertIn('apply_edits alone',receipt.get('suggested_next_action',''))
            return [{'action':'read_file','path':PATH,'evidence':{'gap_id':'changed-id','reason':'Changed prose'}},
                {'action':'read_log_window','start':1,'count':1,'evidence':{'gap_id':'changed-log-id','reason':'Changed log prose'}}]
        def finish(history):
            facts=json.loads(history[0]['content'])
            self.assertEqual(facts['repair_workflow']['workflow_phase'],'finalize')
            self.assertEqual(facts['repair_workflow']['expected_next_actions'],['finish'])
            self.assertEqual(facts['candidate']['verification_status'],'unverified')
            return {'action':'finish','message':'Candidate applied; independent target build remains unverified.'}
        original=ContextManager.rebuild
        script=[
            [{'action':'read_file','path':PATH},{'action':'read_log_window','start':1,'count':1}],
            {'action':'record_diagnosis','diagnosis':diagnosis()},
            [{'action':'read_file','path':PATH,'evidence':{'gap_id':'invented-id','reason':'First read'}},
             {'action':'read_log_window','start':1,'count':1,'evidence':{'gap_id':'invented-log','reason':'First log read'}}],
            refusal_seen,self.fixture.edit,finish]
        with patch.object(ContextManager,'rebuild',lambda manager,level,budget:original(manager,2,budget)):
            report,_,_=self.fixture.run_script(script,max_attempts=6)
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertEqual(report['http_attempts'],6)
        self.assertEqual(report['workflow']['first_applied']['attempt'],5)
        self.assertEqual(report['requests'][-1]['workflow_phase'],'finalize')
        self.assertEqual(report['candidate']['verification_status'],'unverified')
        self.assertEqual(self.fixture.file.read_bytes(),b'int value = 2;\n')
        refusals=[x for x in self.receipts() if x.get('error_code')=='tool_not_available_in_request']
        self.assertEqual(len(refusals),4)
        audit=json.loads((self.fixture.output/'history.json').read_text())
        calls=[x for x in audit if x.get('type')=='function_call']
        outputs={x['call_id']:json.loads(x['output']) for x in audit if x.get('type')=='function_call_output'}
        self.assertEqual(len(calls),len(outputs))
        self.assertEqual({x['call_id'] for x in calls},set(outputs))
        for tool in ('read_file','read_log_window'):
            self.assertEqual(sum(outputs[x['call_id']].get('ok',False) for x in calls if x['name']==tool),1)
        self.assertFalse(any(x.get('root_cause_confirmed') for x in report['diagnosis']))

    def test_no_candidate_finish_reports_limitations_without_writes(self):
        report,_,_=self.fixture.run_script([
            {'action':'read_log_window','start':1,'count':1},
            {'action':'finish','message':'Source location is missing; target build was not run.'}],max_attempts=2)
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertIn('Source location is missing',report['termination']['message'])
        self.assertEqual(report['http_attempts'],2)
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertEqual(self.fixture.file.read_bytes(),b'int value = 1;\n')
        self.assertEqual(self.receipts()[-1]['target_validation'],'not_run')


if __name__=='__main__':unittest.main()
