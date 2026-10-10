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
        self.assertTrue(request['planned_followup_reservation']['soft_only'])
        self.assertEqual(request['planned_followup_reservation']['estimated_calls'],2)
        self.assertGreater(request['planned_followup_reservation']['estimated_tokens'],35000)
        self.assertEqual(ledger.summary()['attempts'],1)
        self.assertEqual(report['http_attempts'],1)
        facts=json.loads(provider.histories[0][0]['content'])
        self.assertEqual(facts['budget']['phase'],facts['repair_workflow']['workflow_phase'])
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
        updated=diagnosis('finish',[dict(g,status='answered',resolution='Original caller found')])
        updated['source_evidence'][0]['sha256']=digest(b'int value = 2;\n')
        report,_,_=self.run_script([{'action':'read_file','path':PATH},
          {'action':'record_diagnosis','diagnosis':diagnosis('fill_gap',[g])},
          {'action':'search_text','query':'value','pattern':PATH,'evidence':{'gap_id':'G1','reason':'Find caller'}},
          self.fixture.edit,{'action':'read_file','path':PATH},
          {'action':'record_diagnosis','diagnosis':updated},{'action':'finish'}])
        self.assertIn('gap_resolution_requires_target_evidence',(self.fixture.output/'history.json').read_text())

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
        with patch.object(ContextManager,'rebuild',lambda manager,level,budget:original(manager,2 if len(manager.groups)>=4 else level,budget)):
            report,_,_=self.run_script(steps,checkpoint_rounds=30)
        self.assertEqual(report['progress'][4]['new_source_chars'],0)
        self.assertGreaterEqual(report['workflow']['rehydration_reads'],1)
