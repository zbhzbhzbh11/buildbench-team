"""Behavioral scripted-provider regressions; no network or builds."""
import json
import unittest

from src.common import digest
from src.tests import test_runtime as runtime_fixture


PATH = 'input/main.c'
HASH = digest(b'int value = 1;\n')


def gap(status='open', path='input/other.c'):
    return {'id':'G1','question':'Does the caller pass the unsupported option?',
            'target':{'tool':'read_file','path':path,'offset':0,'limit':100},
            'expected_discriminator':'The current call either includes the option or rules it out.',
            'status':status, 'resolution':'Current caller observed' if status=='answered' else ''}


def diagnosis(next_action='candidate', gaps=None):
    data={'stage':'compile','log_lines':[1], 'hypothesis':'The observed value selects the unsupported interface.',
          'supporting_evidence':['The compiler rejects the interface at log line 1.'], 'opposing_evidence':[],
          'source_evidence':[{'path':PATH,'sha256':HASH}], 'missing_information':['Target build remains unverified'],
          'next_step':'Proceed from the recorded state.', 'hypothesis_status':'supported',
          'next_action':next_action,'gaps':gaps or []}
    if next_action=='candidate':
        data['candidate_plan']={'changes':[{'path':PATH,'sha256':HASH,'old_text':'int value = 1;',
                                           'mechanism':'Value one selects the unsupported interface.'}],
             'behavior_change':'Select the supported interface value.', 'expected_effect':'The call uses the compatible interface.',
             'risks':'Keep the call, assertions and feature coverage.', 'unresolved':['Independent target build']}
    return data


class WorkflowRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.fixture=runtime_fixture.RuntimeTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root=self.fixture.root
        self.file=self.fixture.file
        self.run_script=self.fixture.run_script

    def test_diagnosis_stage_schema_matches_runtime_enum(self):
        from src.tool_registry import specs, diagnosis_schema
        from src.diagnosis import Diagnosis
        from src.providers import _validate
        values={'unknown','environment','dependency','configure','compile','link','test','package'}
        contract=diagnosis_schema()
        self.assertEqual(set(contract['properties']['stage']['enum']),values)
        for tool in specs():
            if tool['name'] in ('record_diagnosis','apply_edits'):
                self.assertEqual(tool['parameters']['properties']['diagnosis'],contract)
        recorder=Diagnosis({'total_lines':2},{})
        for stage in values:
            data=diagnosis('finish');data['stage']=stage
            _validate(data,contract)
            self.assertEqual(recorder.record(data,{PATH:HASH})['stage'],stage)
        data=diagnosis();data['stage']='locate'
        with self.assertRaises(ValueError):_validate(data,contract)
        from src.common import AgentError
        with self.assertRaises(AgentError):recorder.record(data,{PATH:HASH})

    def test_candidate_plan_requirement_is_action_specific(self):
        from src.diagnosis import Diagnosis
        from src.common import AgentError
        recorder=Diagnosis({'total_lines':2},{})
        data=diagnosis();data.pop('candidate_plan')
        with self.assertRaisesRegex(AgentError,'candidate_plan_required'):
            recorder.record(data,{PATH:HASH})
        self.assertEqual(recorder.records,[])
        for data in (diagnosis('fill_gap',[gap()]),diagnosis('finish')):
            recorder.record(data,{PATH:HASH})
        legacy=diagnosis('finish');legacy.pop('next_action');legacy.pop('hypothesis_status')
        recorder.record(legacy,{PATH:HASH})
        self.assertEqual(len(recorder.records),3)
        self.assertEqual(self.file.read_bytes(),b'int value = 1;\n')

    def test_provider_parameter_feedback_is_paired_and_survives_compression(self):
        from src.context_manager import ContextManager
        from unittest.mock import patch
        invalid=diagnosis();invalid['stage']='locate'
        original=ContextManager.rebuild
        with patch.object(ContextManager,'rebuild',lambda c,level,b:original(c,2,b)):
            report,provider,_=self.run_script([{'action':'record_diagnosis','diagnosis':invalid},{'action':'finish'}])
        facts=json.loads(provider.histories[1][0]['content'])
        receipt=facts['latest_tool_receipts'][0]
        self.assertEqual(receipt['error_code'],'unknown_diagnosis_stage')
        self.assertEqual(receipt['field'],'diagnosis.stage')
        self.assertIn('compile',receipt['allowed_values'])
        self.assertTrue(receipt['retryable'])
        audit=json.loads((self.fixture.output/'history.json').read_text())
        paired=[x for x in audit if x.get('type')=='function_call_output']
        self.assertEqual(paired[0]['call_id'],'call1_0')
        self.assertIn('unknown_diagnosis_stage',paired[0]['output'])

    def test_corrected_inline_diagnosis_can_apply_same_edit(self):
        from pathlib import Path
        from copy import deepcopy
        fixture=json.loads((Path(__file__).parent/'fixtures/diagnosis-rejection-chain.json').read_text())
        self.file.unlink();self.file=self.file.parent/'probe.txt';self.file.write_bytes(fixture['source'].encode())
        observed=[]
        def revision(item):
            def step(history):
                observed.append(self.file.read_text())
                data=diagnosis();data['stage']=item['stage']
                data['source_evidence']=[{'path':fixture['path'],'sha256':digest(fixture['source'].encode())}]
                data['candidate_plan']['changes']=[{'path':fixture['path'],'sha256':digest(fixture['source'].encode()),
                    'old_text':'before','mechanism':'Use the observed required label'}]
                if not item['candidate_plan']:data.pop('candidate_plan')
                return {'action':'apply_edits','diagnosis':data,'edits':[{'kind':'edit','path':fixture['path'],
                    'expected_sha256':digest(fixture['source'].encode()),'old_text':'before','new_text':'after','reason':'Observed required label'}]}
            return step
        report,provider,_=self.run_script([{'action':'read_file','path':fixture['path']}]+
            [revision(x) for x in fixture['revisions']]+[{'action':'finish'}],max_attempts=6)
        self.assertEqual(observed,['before\n']*3)
        self.assertEqual(self.file.read_text(),'after\n')
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertEqual(report['workflow']['first_applied']['attempt'],4)
        self.assertEqual(len(report['diagnosis']),2)
        recovery=list(report['workflow']['edit_failures'].values())[0]
        self.assertEqual(recovery['attempts'],3)
        self.assertTrue(recovery['previous_rejection_removed'])
        self.assertEqual(recovery['remaining_corrections'],1)

    def test_same_unresolved_rejection_stays_bounded(self):
        def invalid(history):
            result=self.fixture.edit(history);result['diagnosis']=diagnosis();result['diagnosis']['stage']='locate'
            return result
        report,_,_=self.run_script([{'action':'read_file','path':PATH},invalid,invalid,invalid,{'action':'finish'}])
        self.assertIn('edit_correction_limit',(self.fixture.output/'history.json').read_text())
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertEqual(sum(x['reasoning_progress'] for x in report['progress']),0)
        self.assertEqual(len(report['diagnosis']),1)

    def test_prose_ids_and_json_order_cannot_reset_recovery_budget(self):
        def invalid(n):
            def step(history):
                result=self.fixture.edit(history);result['edits'][0]['reason']='Changed prose '+str(n)
                data=diagnosis();data['hypothesis']='Reworded '+str(n)
                if n%2:data.pop('candidate_plan')
                else:data['stage']='locate'
                result['diagnosis']=dict(reversed(list(data.items())))
                return dict(reversed(list(result.items())))
            return step
        report,_,_=self.run_script([{'action':'read_file','path':PATH}]+[invalid(n) for n in range(5)]+[{'action':'finish'}])
        states=list(report['workflow']['edit_failures'].values())
        self.assertEqual(len(states),1)
        self.assertEqual(states[0]['attempts'],4)
        self.assertEqual(states[0]['submissions'],5)
        self.assertEqual(states[0]['remaining_corrections'],0)
        self.assertIn('edit_recovery_budget_exhausted',(self.fixture.output/'history.json').read_text())
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertEqual(sum(x['reasoning_progress'] for x in report['progress']),0)

    def test_valid_diagnosis_cannot_bypass_stale_source_or_policy(self):
        def unsafe(history):
            result=self.fixture.edit(history);result['diagnosis']=diagnosis()
            result['edits'][0]['new_text']='value = 2; // skip_tests'
            return result
        report,_,_=self.run_script([{'action':'read_file','path':PATH},unsafe,{'action':'finish'}])
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertEqual(len(report['diagnosis']),1)
        self.assertIsNone(report['workflow']['active_hypothesis_id'])

    def test_kind_inapplicable_fields_cannot_reset_edit_budget(self):
        def invalid(n):
            def step(history):
                result=self.fixture.edit(history)
                result['edits'][0]['content']='Unused content '+str(n)
                result['diagnosis']=diagnosis();result['diagnosis']['stage']='locate'
                return result
            return step
        report,_,_=self.run_script([{'action':'read_file','path':PATH}]+[invalid(n) for n in range(5)]+[{'action':'finish'}])
        states=list(report['workflow']['edit_failures'].values())
        self.assertEqual(len(states),1)
        self.assertEqual((states[0]['attempts'],states[0]['submissions']),(4,5))
        self.assertEqual(self.file.read_bytes(),b'int value = 1;\n')
        self.assertEqual(sum(x['reasoning_progress'] for x in report['progress']),0)

    def test_default_create_mode_cannot_refresh_exhausted_budget(self):
        from src.repair_workflow import RepairWorkflow
        from src.common import AgentError
        from copy import deepcopy
        workflow=RepairWorkflow()
        decision={'action':'apply_edits','edits':[{'kind':'create','path':'input/new.c','content':'int value;\n','reason':'observed intent'}]}
        for code in ('stage','plan','visibility','policy'):
            workflow.observe(decision,{'ok':False,'error_code':code},{},1,{'known_actual_tokens':0},None)
        explicit=deepcopy(decision);explicit['edits'][0]['executable']=False
        with self.assertRaisesRegex(AgentError,'edit_recovery_budget_exhausted'):workflow.guard(explicit,None)
        changed=deepcopy(explicit);changed['edits'][0]['executable']=True
        workflow.guard(changed,None)

    def test_distinct_missing_fields_allow_corrected_fourth_edit(self):
        def revision(missing=None):
            def step(history):
                result=self.fixture.edit(history);result['diagnosis']=diagnosis()
                if missing:result['diagnosis'].pop(missing)
                return result
            return step
        report,_,_=self.run_script([{'action':'read_file','path':PATH}]+[
            revision(field) for field in ('hypothesis','next_step','supporting_evidence')]+[revision(),{'action':'finish'}])
        self.assertEqual(self.file.read_bytes(),b'int value = 2;\n')
        self.assertEqual(report['termination']['kind'],'model_finished')
        state=list(report['workflow']['edit_failures'].values())[0]
        self.assertEqual(len(state['rejections']),3)
        self.assertEqual(state['attempts'],4)
        self.assertTrue(state['previous_rejection_removed'])
        self.assertNotIn('edit_correction_limit',(self.fixture.output/'history.json').read_text())

    def test_runtime_transaction_failure_is_not_cleared_by_valid_diagnosis(self):
        from src.source_tools import SourceTools
        from unittest.mock import patch
        def edit(history):
            result=self.fixture.edit(history);result['diagnosis']=diagnosis()
            return result
        with patch.object(SourceTools,'apply_edits',side_effect=OSError('private runtime path')) as apply:
            report,_,_=self.run_script([{'action':'read_file','path':PATH},edit,edit,edit,{'action':'finish'}])
        self.assertEqual(apply.call_count,2)
        receipts=[json.loads(x['output']) for x in json.loads((self.fixture.output/'history.json').read_text())
                  if x.get('type')=='function_call_output']
        self.assertEqual([r['rejection_category'] for r in receipts[1:3]],['transaction']*2)
        self.assertEqual(receipts[1]['error_code'],'edit_transaction_failed')
        self.assertEqual(receipts[3]['error_code'],'edit_correction_limit')
        self.assertFalse(list(report['workflow']['edit_failures'].values())[0]['previous_rejection_removed'])
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertEqual(len(report['diagnosis']),1)
        self.assertEqual(sum(x['reasoning_progress'] for x in report['progress']),0)
        self.assertNotIn('private runtime path',json.dumps(receipts))

    def test_pure_retry_validation_does_not_mutate_diagnosis_or_source(self):
        from src.diagnosis import Diagnosis
        from src.source_tools import SourceTools
        from src.case_loader import Workspace
        from copy import deepcopy
        recorder=Diagnosis({'total_lines':2},{})
        record=recorder.validate(diagnosis(),{PATH:HASH})
        self.assertEqual(record['status'],'hypothesis')
        self.assertEqual(recorder.records,[])
        tools=SourceTools(Workspace.load(self.root,development=False),self.fixture.output/'pure')
        tools.read_file(PATH)
        before=(deepcopy(tools._observed),deepcopy(tools._cache),list(tools.output.rglob('*')))
        edits=self.fixture.edit([{'content':'int value = 1;'}])['edits']
        tools.validate_edits(edits)
        self.assertEqual((tools._observed,tools._cache,list(tools.output.rglob('*'))),before)
        self.assertEqual(self.file.read_bytes(),b'int value = 1;\n')

    def test_valid_revision_after_four_attempts_cannot_execute(self):
        from src.repair_workflow import RepairWorkflow
        from src.common import AgentError
        workflow=RepairWorkflow()
        decision=self.fixture.edit([{'content':'int value = 1;'}])
        for code in ('stage','plan','visibility','policy'):
            rejection={'ok':False,'error_code':code,'field':'diagnosis','rejection_category':'request'}
            workflow.guard(decision,None,rejection)
            workflow.observe(decision,rejection,{},1,{'known_actual_tokens':0},None)
        decision['diagnosis']=diagnosis()
        decision['edits'][0]['reason']='new prose'
        with self.assertRaisesRegex(AgentError,'edit_recovery_budget_exhausted'):
            workflow.guard(decision,None)
        self.assertEqual(len(workflow.edit_failures),1)

    def test_stale_hash_and_protected_or_invisible_edits_remain_pure(self):
        from src.source_tools import SourceTools
        from src.case_loader import Workspace
        from src.common import AgentError
        from copy import deepcopy
        tools=SourceTools(Workspace.load(self.root,development=False),self.fixture.output/'pure-negatives')
        tools.read_file(PATH,limit=3)
        valid=self.fixture.edit([{'content':'int value = 1;'}])['edits'][0]
        stale=dict(valid,expected_sha256='0'*64)
        protected=dict(valid,path='input/.git/config')
        replacement={'kind':'replace','path':PATH,'expected_sha256':HASH,'content':'int value = 2;\n','reason':'observed intent'}
        for edit in (stale,protected,valid,replacement):
            with self.subTest(edit=edit['path']),self.assertRaises(AgentError):tools.validate_edits([edit])
            self.assertEqual(self.file.read_bytes(),b'int value = 1;\n')

    def test_new_characters_do_not_avoid_diagnosis_checkpoint(self):
        self.file.write_text('int value = 1;\n'+'x'*3000)
        script=[{'action':'read_file','path':PATH,'offset':n*20,'limit':20} for n in range(9)]
        script.append({'action':'finish','message':'no judgment'})
        report,provider,_=self.run_script(script,soft_stagnation=2)
        receipts=json.loads((self.fixture.output/'history.json').read_text())
        self.assertIn('diagnosis_checkpoint_required',json.dumps(receipts))
        self.assertTrue(any(x.get('workflow_phase')=='diagnose' for x in report['requests'][2:]))
        self.assertLessEqual(report['http_attempts'],7)
        self.assertFalse(report['candidate']['modified_paths'])

    def test_explicit_candidate_phase_does_not_depend_on_free_text_keywords(self):
        report,provider,_=self.run_script([{'action':'read_file','path':PATH},
            {'action':'record_diagnosis','diagnosis':diagnosis()}, self.fixture.edit, {'action':'finish','message':'candidate'}])
        self.assertTrue(report['candidate']['modified_paths'])
        self.assertEqual(report['requests'][2]['workflow_phase'],'candidate')
        self.assertEqual(report['workflow']['first_effective_diagnosis']['attempt'],2)
        self.assertEqual(report['workflow']['first_candidate_plan']['attempt'],2)
        self.assertEqual(report['workflow']['first_applied']['attempt'],3)
        self.assertFalse(any(x['root_cause_confirmed'] for x in report['diagnosis']))

    def test_targeted_gap_can_continue_past_checkpoint_and_update_judgment(self):
        other=self.root/'work/repo/input/other.c'
        other.write_text('call(value);\n')
        updated=diagnosis('fill_gap',[gap('answered')])
        updated['source_evidence'].append({'path':'input/other.c','sha256':digest(other.read_bytes())})
        updated['next_action']='finish'
        report,_,_=self.run_script([{'action':'read_file','path':PATH},
           {'action':'record_diagnosis','diagnosis':diagnosis('fill_gap',[gap()])},
           {'action':'read_file','path':'input/other.c','limit':100,'evidence':{'gap_id':'G1','reason':'Check actual caller option'}},
           {'action':'record_diagnosis','diagnosis':updated}, {'action':'finish','message':'need build context'}])
        self.assertEqual(report['workflow']['gaps'][0]['status'],'answered')
        self.assertGreaterEqual(sum(x['reasoning_progress'] for x in report['progress']),2)
        self.assertFalse(report['candidate']['modified_paths'])

    def test_typed_inline_candidate_keeps_simple_three_request_flow(self):
        def edit(history):
            result=self.fixture.edit(history)
            result['diagnosis']=diagnosis()
            return result
        report,_,_=self.run_script([{'action':'read_file','path':PATH},edit,{'action':'finish'}])
        self.assertEqual(report['http_attempts'],3)
        self.assertTrue(report['candidate']['modified_paths'])
        self.assertEqual(report['workflow']['first_effective_diagnosis']['attempt'],2)

    def test_plan_without_transaction_is_not_actual_edit(self):
        report,_,_=self.run_script([{'action':'read_file','path':PATH},
            {'action':'record_diagnosis','diagnosis':diagnosis()},{'action':'finish'}])
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertEqual(report['workflow']['candidate_state'],'proposed')
        self.assertIsNone(report['workflow']['first_applied'])

    def test_unseen_log_citation_is_rejected_even_inside_log_bounds(self):
        log=self.root/'input/initial-build.log'
        log.write_text('src/main.c:1: error: unsupported flag\n'+'unrelated\n'*500+'make: *** Error 1\n')
        data=diagnosis('finish')
        data['log_lines']=[250]
        report,_,_=self.run_script([{'action':'read_file','path':PATH},
                {'action':'record_diagnosis','diagnosis':data},{'action':'finish'}])
        audit=(self.fixture.output/'history.json').read_text()
        self.assertIn('log_reference_not_model_visible',audit)
        self.assertEqual(len(report['diagnosis']),1)

    def test_same_evidence_wording_and_new_gap_id_do_not_create_progress(self):
        def record(n):
            data=diagnosis('fill_gap',[gap()])
            data['hypothesis']+=' wording '+str(n)
            data['gaps'][0]['id']='G'+str(n+1)
            return {'action':'record_diagnosis','diagnosis':data}
        report,_,_=self.run_script([{'action':'read_file','path':PATH}]+[record(n) for n in range(7)]+[{'action':'finish'}],soft_stagnation=2)
        self.assertEqual(report['termination']['kind'],'no_progress')
        self.assertEqual(sum(x['reasoning_progress'] for x in report['progress']),1)

    def test_invalid_inline_plan_never_applies_transaction(self):
        def invalid(history):
            result=self.fixture.edit(history)
            result['diagnosis']=diagnosis()
            result['diagnosis']['candidate_plan']['changes'][0]['old_text']='unseen original'
            return result
        report,_,_=self.run_script([{'action':'read_file','path':PATH},invalid,{'action':'finish'}])
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertIsNone(report['workflow']['first_applied'])
        self.assertIn('candidate_original_not_model_visible',(self.fixture.output/'history.json').read_text())

    def test_answered_gap_requires_its_target_to_have_been_observed(self):
        report,_,_=self.run_script([{'action':'read_file','path':PATH},
            {'action':'record_diagnosis','diagnosis':diagnosis('fill_gap',[gap()])},
            {'action':'record_diagnosis','diagnosis':diagnosis('finish',[gap('answered')])}, {'action':'finish'}])
        self.assertIn('gap_resolution_requires_target_evidence',(self.fixture.output/'history.json').read_text())
        self.assertEqual(report['workflow']['gaps'][0]['status'],'open')

    def test_new_opposition_prose_without_new_citations_does_not_refresh_progress(self):
        steps=[{'action':'read_file','path':PATH}]
        for n in range(7):
            data=diagnosis('finish')
            data['hypothesis_status']='contradicted'
            data['opposing_evidence']=['Reworded contrary claim '+str(n)]
            steps.append({'action':'record_diagnosis','diagnosis':data})
        report,_,_=self.run_script(steps+[{'action':'finish'}],soft_stagnation=2)
        self.assertEqual(sum(x['reasoning_progress'] for x in report['progress']),1)
        self.assertEqual(report['termination']['kind'],'no_progress')

    def test_gap_target_prevents_broad_range_substitution(self):
        (self.root/'work/repo/input/other.c').write_bytes(b'call(value);\n')
        report,_,_=self.run_script([{'action':'read_file','path':PATH},
          {'action':'record_diagnosis','diagnosis':diagnosis('fill_gap',[gap()])},
          {'action':'read_file','path':'input/other.c','limit':8192,'evidence':{'gap_id':'G1','reason':'check'}},
          {'action':'finish'}])
        self.assertIn('evidence_action_does_not_match_gap_target',(self.fixture.output/'history.json').read_text())
        self.assertNotIn('input/other.c',report['evidence_state']['sources'])

    def test_planning_pressure_is_soft_and_creates_no_extra_paid_records(self):
        from src.budget import CaseBudget
        report,provider,ledger=self.run_script([{'action':'finish','message':'insufficient editing room'}],
                                         case_budget_override=CaseBudget(token_limit=35000))
        request=report['requests'][0]
        self.assertEqual(request['workflow_phase'],'diagnose')
        self.assertIsNone(request['allowed_tools'])
        self.assertIsNone(request['finalize_reason'])
        self.assertTrue(request['planned_followup_reservation']['soft_only'])
        self.assertFalse(request['planned_followup_reservation']['fits_remaining_tokens'])
        self.assertEqual(request['planned_followup_reservation']['estimated_calls'],2)
        self.assertGreater(request['planned_followup_reservation']['estimated_tokens'],35000)
        # Soft edit/finalization pressure cannot reject a legal normal request.
        # Its actual compact finish must still fit both the Token and cost limits.
        capacity=request['finish_capacity']
        probe=capacity['finish_probe_adjustments'][0]
        self.assertEqual(probe['level'],2)
        self.assertTrue(capacity['normal_and_finish_fit_tokens'])
        self.assertTrue(capacity['normal_and_finish_fit_cost'])
        self.assertEqual(capacity['normal_and_finish_reserved_tokens'],
            len(provider.bodies[0])+probe['input_bytes']+2*512+request['max_output']+probe['max_output'])
        self.assertEqual(capacity['normal_and_finish_reserved_cny'],
            ((len(provider.bodies[0])+probe['input_bytes']+2*512)*2+(request['max_output']+probe['max_output'])*10)/1000000)
        self.assertLessEqual(capacity['normal_and_finish_reserved_tokens'],35000)
        self.assertEqual(request['reserved_tokens'],len(provider.bodies[0])+512+request['max_output'])
        self.assertLessEqual(request['reserved_tokens'],35000)
        self.assertEqual(ledger.summary()['attempts'],1)
        self.assertEqual(report['http_attempts'],1)
        facts=json.loads(provider.histories[0][0]['content'])
        self.assertEqual(facts['budget']['phase'],facts['repair_workflow']['workflow_phase'])
        self.assertIn('record_diagnosis',facts['repair_workflow']['expected_next_actions'])
        self.assertIn('finish',facts['repair_workflow']['expected_next_actions'])
        self.assertNotIn('Inspect a concrete missing',facts['budget']['recommendation'])

    def test_unread_gap_parameter_changes_do_not_refresh_progress(self):
        steps=[{'action':'read_file','path':PATH}]
        for n in range(7):
            data=diagnosis('fill_gap',[gap()])
            data['gaps'][0]['target'].update(offset=n,limit=100+n)
            steps.append({'action':'record_diagnosis','diagnosis':data})
        report,_,_=self.run_script(steps+[{'action':'finish'}],soft_stagnation=2)
        self.assertEqual(sum(x['reasoning_progress'] for x in report['progress']),1)
        self.assertEqual(report['termination']['kind'],'no_progress')

    def test_search_resolution_is_bound_to_query_and_scope(self):
        g=gap();g['target']={'tool':'search_text','query':'value','pattern':PATH}
        changed=dict(g,target={'tool':'search_text','query':'never searched','pattern':PATH},
                     status='answered',resolution='No matching call')
        report,_,_=self.run_script([{'action':'read_file','path':PATH},
          {'action':'record_diagnosis','diagnosis':diagnosis('fill_gap',[g])},
          {'action':'search_text','query':'value','pattern':PATH,'evidence':{'gap_id':'G1','reason':'Find caller'}},
          {'action':'record_diagnosis','diagnosis':diagnosis('finish',[changed])},{'action':'finish'}])
        self.assertIn('gap_resolution_requires_target_evidence',(self.fixture.output/'history.json').read_text())
        self.assertEqual(report['workflow']['gaps'][0]['status'],'open')

    def test_search_resolution_expires_after_source_change(self):
        g=gap();g['target']={'tool':'search_text','query':'value','pattern':PATH}
        answered=dict(g,status='answered',resolution='Original caller found')
        updated=diagnosis('finish',[answered])
        updated['source_evidence'][0]['sha256']=digest(b'int value = 2;\n')
        # Answer the real observed gap and accept a candidate before editing.
        # An open search gap now correctly exposes only its evidence tools.
        report,provider,ledger=self.run_script([{'action':'read_file','path':PATH},
          {'action':'record_diagnosis','diagnosis':diagnosis('fill_gap',[g])},
          {'action':'search_text','query':'value','pattern':PATH,'evidence':{'gap_id':'G1','reason':'Find caller'}},
          {'action':'record_diagnosis','diagnosis':diagnosis('candidate',[answered])},
          self.fixture.edit,{'action':'read_file','path':PATH},
          {'action':'record_diagnosis','diagnosis':updated},{'action':'finish'}],max_attempts=9)
        audit=json.loads((self.fixture.output/'history.json').read_text())
        receipts=[json.loads(item['output']) for item in audit if item.get('type')=='function_call_output']
        self.assertTrue(all(item['ok'] for item in receipts[:6]))
        self.assertEqual(self.file.read_bytes(),b'int value = 2;\n')
        self.assertEqual(receipts[5]['content'],'int value = 2;\n')
        self.assertEqual(receipts[5]['sha256'],digest(b'int value = 2;\n'))
        self.assertFalse(receipts[6]['ok'])
        self.assertEqual(receipts[6]['reason'],'gap_resolution_requires_target_evidence')
        self.assertTrue(receipts[7]['finished'])
        self.assertEqual(report['workflow']['first_applied']['attempt'],5)
        self.assertEqual(ledger.summary()['attempts'],8)
        wire=json.loads(provider.bodies[5])
        self.assertIn('read_file',[tool['name'] for tool in wire['tools']])

    def test_empty_search_can_resolve_its_exact_question(self):
        g=gap();g['target']={'tool':'search_text','query':'not present','pattern':PATH}
        report,_,_=self.run_script([{'action':'read_file','path':PATH},
          {'action':'record_diagnosis','diagnosis':diagnosis('fill_gap',[g])},
          {'action':'search_text','query':'not present','pattern':PATH,'evidence':{'gap_id':'G1','reason':'Rule out obsolete call'}},
          {'action':'record_diagnosis','diagnosis':diagnosis('finish',[dict(g,status='answered',resolution='No obsolete call found')])},
          {'action':'finish'}])
        self.assertEqual(report['workflow']['gaps'][0]['status'],'answered')

    def test_corrected_replacement_content_after_two_policy_rejections_can_apply(self):
        for kind in ('edit','replace'):
            with self.subTest(kind=kind):
                if kind=='replace':
                    bad={'kind':kind,'path':PATH,'expected_sha256':HASH,'content':'int value = 2; // skip_tests\n','reason':'bad bypass'}
                    good=dict(bad,content='int value = 2;\n',reason='Preserve checks')
                else:
                    bad={'kind':kind,'path':PATH,'expected_sha256':HASH,'old_text':'value = 1','new_text':'value = 2; // skip_tests','reason':'bad bypass'}
                    good=dict(bad,new_text='value = 2',reason='Preserve checks')
                self.file.write_bytes(b'int value = 1;\n')
                # Independent audit/budget paths for each concrete transaction shape.
                if kind=='replace':
                    import shutil
                    shutil.rmtree(self.fixture.output);self.fixture.output.mkdir()
                    (self.root/'output/ledger.json').unlink()
                report,_,_=self.run_script([{'action':'read_file','path':PATH},
                  {'action':'apply_edits','edits':[bad]},{'action':'apply_edits','edits':[bad]},
                  {'action':'apply_edits','edits':[good]},{'action':'finish'}])
                self.assertEqual(report['workflow']['first_applied']['attempt'],4)
                self.assertEqual(self.file.read_bytes(),b'int value = 2;\n')

    def test_rejected_edit_recovery_is_bounded_and_not_marked_applied(self):
        bad={'action':'apply_edits','edits':[{'kind':'edit','path':PATH,'expected_sha256':HASH,
               'old_text':'missing text','new_text':'replacement','reason':'attempt wrong range'}]}
        report,_,_=self.run_script([{'action':'read_file','path':PATH},bad,bad,bad,{'action':'finish'}])
        self.assertIn('edit_correction_limit',(self.fixture.output/'history.json').read_text())
        self.assertIsNone(report['workflow']['first_applied'])
        self.assertFalse(report['candidate']['modified_paths'])

    def test_corrected_original_after_two_rejections_can_still_apply(self):
        bad={'action':'apply_edits','edits':[{'kind':'edit','path':PATH,'expected_sha256':HASH,
               'old_text':'missing text','new_text':'replacement','reason':'wrong original'}]}
        report,_,_=self.run_script([{'action':'read_file','path':PATH},bad,bad,self.fixture.edit,{'action':'finish'}])
        self.assertTrue(report['candidate']['modified_paths'])
        self.assertEqual(report['workflow']['first_applied']['attempt'],4)

    def test_rehydration_is_reported_separately_from_new_coverage(self):
        from src.context_manager import ContextManager
        from unittest.mock import patch
        text='int head = 1;\n'+'a'*12000+'\nint tail = 1;\n'
        self.file.write_bytes(text.encode())
        (self.file.parent/'long.c').write_bytes(('界'*10000).encode())
        steps=[{'action':'read_file','path':PATH,'offset':len(text)-14,'limit':14},
               {'action':'read_file','path':PATH,'offset':0,'limit':8192},
               {'action':'read_file','path':'input/long.c','offset':0,'limit':8192},
               {'action':'read_file','path':'input/long.c','offset':8192,'limit':1808},
               {'action':'read_file','path':PATH,'offset':len(text)-14,'limit':14},{'action':'finish'}]
        original=ContextManager.rebuild
        losses=[]
        def tight(manager,level,budget):
            if len(manager.groups)>=4 and not losses:
                losses.append(runtime_fixture.evict_model_original(manager,PATH,len(text)-14,len(text)))
            return original(manager,2,{**budget,'context_history_byte_limit':5000}) if len(manager.groups)>=4 else original(manager,level,budget)
        def reread(history):
            facts=json.loads(history[0]['content'])
            self.assertNotIn('int tail = 1;',json.dumps(history))
            self.assertFalse(any(a<=len(text)-14 and b>=len(text)
                for a,b in facts['sources'][PATH]['model_visible_ranges']))
            return {'action':'read_file','path':PATH,'offset':len(text)-14,'limit':14}
        steps[4]=reread
        with patch.object(ContextManager,'rebuild',tight):
            report,provider,_=self.run_script(steps,checkpoint_rounds=30)
        runtime_fixture.save_body_loss_evidence(self._testMethodName,provider,report,losses)
        self.assertEqual(len(losses),1)
        self.assertEqual(losses[0]['before']['observed_ranges'],losses[0]['after']['observed_ranges'])
        self.assertEqual(losses[0]['after']['sha256'],digest(text.encode()))
        self.assertEqual(report['progress'][4]['new_source_chars'],0)
        self.assertEqual(report['workflow']['rehydration_reads'],1)
        receipts=[json.loads(item['output']) for item in json.loads((self.fixture.output/'history.json').read_text())
            if item.get('type')=='function_call_output']
        self.assertTrue(receipts[4]['ok'])
        self.assertEqual(receipts[4]['content'],text[-14:])
        self.assertEqual(receipts[4]['sha256'],digest(text.encode()))
        self.assertEqual(receipts[4]['offset'],len(text)-14)
        self.assertTrue(receipts[5]['finished'])

    def test_known_listing_redirects_first_source_without_registering_gap(self):
        received=[]
        def read_suggested(history):
            receipt=json.loads(history[-1]['output'])
            self.assertFalse(receipt['ok'])
            self.assertEqual(receipt['error_code'],'first_source_evidence_required')
            recovery=receipt['evidence_recovery']
            self.assertEqual(recovery['registered_open_gaps'],[])
            self.assertEqual(recovery['known_read_targets'],[
                {'tool':'read_file','path':PATH,'offset':0,'limit':8192}])
            received.append(receipt)
            return {'action':'read_file','path':PATH}
        report,_,_=self.run_script([
            {'action':'list_files','evidence':{'gap_id':'G1','reason':'Locate source'}},
            {'action':'list_files','prefix':'input'},read_suggested,{'action':'finish'}],
            checkpoint_rounds=30)
        self.assertEqual(len(received),1)
        self.assertEqual(report['progress'][1]['new_files'],0)
        self.assertEqual(report['progress'][1]['reasoning_progress'],0)
        self.assertEqual(report['workflow']['read_only_rounds'],2)
        self.assertEqual(report['workflow']['gap_observations'],{})
        self.assertEqual(report['workflow']['gaps'],[])
        self.assertIn(PATH,report['evidence_state']['sources'])
        self.assertFalse(report['candidate']['modified_paths'])

    def test_completed_listing_pages_do_not_reopen_first_source_budget(self):
        (self.file.parent/'other.c').write_bytes(b'call(value);\n')
        report,_,_=self.run_script([
            {'action':'list_files','limit':1},
            {'action':'list_files','offset':1,'limit':1},
            {'action':'list_files','limit':1},{'action':'finish'}],checkpoint_rounds=30)
        receipts=[json.loads(x['output']) for x in json.loads((self.fixture.output/'history.json').read_text())
                  if x.get('type')=='function_call_output']
        self.assertTrue(receipts[0]['ok'])
        self.assertTrue(receipts[1]['ok'])
        self.assertFalse(receipts[2]['ok'])
        self.assertEqual(receipts[2]['error_code'],'first_source_evidence_required')
        self.assertEqual([x['new_files'] for x in report['progress'][:3]],[1,1,0])
        self.assertEqual(report['workflow']['read_only_rounds'],2)
        self.assertEqual(report['evidence_state']['sources'],{})

    def test_observed_log_replay_redirects_to_known_first_source(self):
        report,_,_=self.run_script([
            {'action':'list_files'}, {'action':'read_log_window','start':1,'count':2},
            {'action':'finish'}],checkpoint_rounds=30)
        receipts=[json.loads(x['output']) for x in json.loads((self.fixture.output/'history.json').read_text())
                  if x.get('type')=='function_call_output']
        self.assertFalse(receipts[1]['ok'])
        self.assertEqual(receipts[1]['error_code'],'first_source_evidence_required')
        self.assertEqual(report['progress'][1]['new_log_lines'],0)
        self.assertEqual(report['workflow']['read_only_rounds'],1)
        self.assertEqual(report['evidence_state']['sources'],{})

    def test_locate_evidence_label_never_creates_registered_observation(self):
        report,_,_=self.run_script([
            {'action':'list_files','evidence':{'gap_id':'G1','reason':'Locate source'}},
            {'action':'finish'}])
        self.assertEqual(report['workflow']['gap_observations'],{})
        self.assertEqual(report['workflow']['open_gap_ids'],[])
        self.assertIsNone(report['workflow']['first_effective_diagnosis'])

    def test_reused_gap_id_discards_observation_for_previous_target(self):
        initial=gap();initial['target']={'tool':'list_files','prefix':''}
        replacement=gap();replacement['target']={'tool':'search_text','query':'value','pattern':PATH}
        report,_,_=self.run_script([
            {'action':'read_file','path':PATH},
            {'action':'record_diagnosis','diagnosis':diagnosis('fill_gap',[initial])},
            {'action':'list_files','evidence':{'gap_id':'G1','reason':'Observe directory'}},
            {'action':'record_diagnosis','diagnosis':diagnosis('fill_gap',[replacement])},
            {'action':'finish'}])
        self.assertIn('G1',report['progress'][2]['workflow']['gap_observations'])
        self.assertEqual(report['workflow']['gap_observations'],{})
        self.assertEqual(report['workflow']['open_gap_ids'],['G1'])

    def test_first_source_hint_does_not_extend_registered_gap_read_window(self):
        first=diagnosis('fill_gap',[gap(path=PATH)])
        first['source_evidence']=[]
        restated=diagnosis('fill_gap',[gap(path=PATH)])
        restated['source_evidence']=[]
        restated['gaps'][0]['id']='G2'
        read={'action':'read_file','path':PATH,'limit':100,
              'evidence':{'gap_id':'G1','reason':'Observe current implementation'}}
        report,_,_=self.run_script([
            {'action':'list_files'}, {'action':'list_files'},
            {'action':'record_diagnosis','diagnosis':first},read,read,
            {'action':'record_diagnosis','diagnosis':restated},
            {**read,'evidence':{'gap_id':'G2','reason':'Same source question'}},
            {'action':'finish'}])
        receipts=[json.loads(x['output']) for x in json.loads((self.fixture.output/'history.json').read_text())
                  if x.get('type')=='function_call_output']
        self.assertEqual(receipts[1]['error_code'],'first_source_evidence_required')
        self.assertTrue(receipts[3]['ok'])
        self.assertTrue(receipts[4]['ok'])
        self.assertEqual(receipts[6]['error_code'],'gap_evidence_requires_judgment_update')
        self.assertEqual(report['workflow']['read_only_rounds'],3)
        self.assertEqual(sum(x['reasoning_progress'] for x in report['progress']),0)
        self.assertIsNone(report['workflow']['first_effective_diagnosis'])

    def test_observed_source_omitted_from_context_allows_rehydration(self):
        from src.case_loader import Workspace
        from src.context_manager import ContextManager
        from src.repair_workflow import RepairWorkflow
        from src.source_tools import SourceTools
        tools=SourceTools(Workspace.load(self.root,development=False),self.fixture.output/'rehydration')
        context=ContextManager({'failure_summary':{'candidates':[]}},'',{},tools.candidate())
        context.sync({PATH:HASH})
        listing=tools.list_files();listing['ok']=True
        context.observe('list_files',{},listing)
        read=tools.read_file(PATH);read['ok']=True
        context.observe('read_file',{'path':PATH},read)
        context.visible={}
        workflow=RepairWorkflow()
        self.assertIsNone(workflow.guard({'action':'list_files'},context))
        self.assertEqual(workflow.known_first_source_targets(context),[])
        self.assertIsNone(workflow.guard({'action':'read_file','path':PATH},context))
        shown,novelty=context.observe('read_file',{'path':PATH},read)
        self.assertTrue(shown['rehydration'])
        self.assertEqual(shown['content'],'int value = 1;\n')
        self.assertEqual(novelty['new_source_chars'],0)

    def test_first_source_hints_are_bounded_current_observed_paths(self):
        from src.case_loader import Workspace
        from src.context_manager import ContextManager
        from src.repair_workflow import RepairWorkflow
        from src.source_tools import SourceTools
        from src.common import AgentError
        for n in range(12):(self.file.parent/('a'+str(n)+'.c')).write_bytes(b'call();\n')
        tools=SourceTools(Workspace.load(self.root,development=False),self.fixture.output/'bounded-hints')
        context=ContextManager({'failure_summary':{'candidates':[{'text':'src/main.c:1: error'}]}},'',{},tools.candidate())
        listing=tools.list_files();listing['ok']=True
        versions={x['path']:x['sha256'] for x in listing['files']}
        versions['input/unlisted.c']=HASH
        context.sync(versions)
        context.observe('list_files',{},listing)
        context.current_versions['input/a0.c']='0'*64
        workflow=RepairWorkflow()
        targets=workflow.known_first_source_targets(context)
        self.assertEqual(len(targets),8)
        self.assertEqual(targets[0]['path'],PATH)
        self.assertNotIn('input/unlisted.c',[x['path'] for x in targets])
        self.assertNotIn('input/a0.c',[x['path'] for x in targets])
        workflow.transition('diagnose','Current judgment is due')
        with self.assertRaisesRegex(AgentError,'active_gap_required') as rejected:
            workflow.guard({'action':'read_file','path':PATH,
                'evidence':{'gap_id':'unregistered','reason':'Hint is not permission'}},context)
        self.assertEqual(rejected.exception.refusal['evidence_recovery']['registered_open_gaps'],[])
        self.assertEqual(context.sources,{})
        self.assertEqual(workflow.gaps,[])

    def test_same_gap_target_keeps_observation_across_judgment_update(self):
        question=gap();question['target']={'tool':'list_files','prefix':''}
        updated=gap('answered');updated['target']={'tool':'list_files','offset':0,'limit':200}
        report,_,_=self.run_script([
            {'action':'read_file','path':PATH},
            {'action':'record_diagnosis','diagnosis':diagnosis('fill_gap',[question])},
            {'action':'list_files','evidence':{'gap_id':'G1','reason':'Observe directory'}},
            {'action':'record_diagnosis','diagnosis':diagnosis('finish',[updated])},
            {'action':'finish'}])
        self.assertEqual(report['workflow']['gaps'][0]['status'],'answered')
        self.assertIn('G1',report['workflow']['gap_observations'])

    def test_omitted_log_window_can_rehydrate_before_first_source_within_same_read_budget(self):
        from src.case_loader import Workspace
        from src.context_manager import ContextManager
        from src.repair_workflow import RepairWorkflow
        from src.source_tools import SourceTools
        from src.common import AgentError
        text=''.join(str(n)+': observed log line\n' for n in range(1,6))
        initial={'failure_summary':{'total_lines':5,'candidates':[{'line':1,'text':'Observed failure'}]},
                 'log_windows':[{'line_start':1,'text':text}]}
        tools=SourceTools(Workspace.load(self.root,development=False),self.fixture.output/'log-rehydration')
        context=ContextManager(initial,'',{},tools.candidate())
        context.sync({PATH:HASH})
        listing=tools.list_files();listing['ok']=True
        context.observe('list_files',{},listing)
        workflow=RepairWorkflow()
        context.workflow=workflow.state()
        history,_=context.rebuild(2,{'context_history_byte_limit':0})
        self.assertNotIn(5,context.visible_log_lines)
        self.assertEqual(context.log_ranges,[[1,6]])
        self.assertNotIn('5: observed log line',history[0]['content'])
        action={'action':'read_log_window','start':5,'count':1,
                'evidence':{'gap_id':'unregistered','reason':'Recover omitted original line'}}
        rejection=None
        try:workflow.guard(action,context)
        except AgentError as exc:rejection=str(exc)
        self.assertIsNone(rejection,'An omitted observed log line must remain available for bounded rehydration.')
        receipt={'ok':True,'kind':'log','line_start':5,'text':'5: observed log line\n'}
        shown,novelty=context.observe('read_log_window',action,receipt)
        self.assertTrue(shown['rehydration'])
        self.assertEqual(novelty['new_log_lines'],0)
        workflow.observe(action,shown,novelty,1,{'known_actual_tokens':0},context)
        workflow.end_round([action],[shown],1)
        self.assertEqual(workflow.gap_observations,{})
        question=gap();question['target']={'tool':'read_log_window','start':5,'count':1}
        record=diagnosis('fill_gap',[question]);record.update(id='D2',source_versions={},source_evidence=[])
        workflow.record(record,context)
        action['evidence']['gap_id']='G1'
        for attempt in (2,3):
            workflow.guard(action,context)
            workflow.observe(action,shown,novelty,attempt,{'known_actual_tokens':0},context)
            workflow.end_round([action],[shown],attempt)
        with self.assertRaisesRegex(AgentError,'gap_evidence_requires_judgment_update'):
            workflow.guard(action,context)
        self.assertEqual(workflow.read_rounds,3)
        self.assertEqual(workflow.round_progress,0)
        self.assertEqual(context.sources,{})
