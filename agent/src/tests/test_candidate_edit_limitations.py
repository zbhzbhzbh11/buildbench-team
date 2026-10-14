"""Native candidate edits retain independent accepted limitations.

Temporary fixtures and ledgers only; no model HTTP or target builds.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from src.common import AgentError, digest
from src.source_tools import SourceTools
from src.tests import test_gap_judgment_scope as native_fixture


def strings(value):
    if isinstance(value,str):
        return [value]
    if isinstance(value,dict):
        return [s for item in value.values() for s in strings(item)]
    if isinstance(value,list):
        return [s for item in value for s in strings(item)]
    return []


class CandidateEditLimitationsTests(unittest.TestCase):
    def setUp(self):
        self.harness=native_fixture.GapJudgmentScopeTests('runTest')
        self.addCleanup(self.harness.doCleanups)

    def scenario(self, name='selection.c', *, boundary=False):
        fixture=self.harness.fixture()
        original=fixture.file.read_bytes()
        fixture.file.unlink()
        path='input/component/'+name
        fixture.file=fixture.root/'work/repo'/path
        fixture.file.parent.mkdir(parents=True)
        fixture.file.write_bytes(original)
        peer='input/component/options.h'
        (fixture.file.parent/'options.h').write_bytes(b'#define LOCAL_MODE 1\n')
        (fixture.root/'input/initial-build.log').write_text(path+':1: error: unsupported local value\n',encoding='utf-8')
        missing=(['Independent contract '+str(i)+' remains unverified.' for i in range(50)] if boundary else
            ['The external configuration value has not been observed.',
             'The optional runtime route has not been exercised.'])
        unresolved=(['A distinct retained proposal question: '+'u'*(4000-38)] if boundary else
            ['Whether the selected option affects another caller remains unknown.',
             missing[0]])
        if boundary:
            unresolved[0]=unresolved[0][:4000]
        diagnosis={'stage':'compile','log_lines':[1],
            'hypothesis':'Current source supports a bounded local candidate with independent unanswered questions.',
            'supporting_evidence':['Log line 1 identifies the selected declaration.'],
            'opposing_evidence':[],'missing_information':missing,
            'next_step':'Apply the local candidate and retain independent limitations.',
            'hypothesis_status':'supported','next_action':'candidate',
            'source_evidence':[{'path':path,'sha256':digest(original),'offset':0,'end_offset':len(original)}],
            'gaps':[{'id':'OPTION-QUESTION','question':'Which external option does the other caller select?',
                'target':{'tool':'read_file','path':peer,'offset':0,'limit':64},
                'expected_discriminator':'Actual source of the external option, not a guessed value.',
                'status':'unavailable','resolution':'This candidate retains the unresolved external-option question.'}],
            'candidate_plan':{'changes':[{'path':path,'sha256':digest(original),'old_text':'value = 1',
                    'mechanism':'The observed declaration selects the local value.'}],
                'behavior_change':'Select the proposed local interface value.',
                'expected_effect':'Avoid the local declaration mismatch.',
                'risks':'Other caller behavior and independent target validation remain unverified.',
                'unresolved':unresolved}}
        read={'action':'read_file','path':path}
        edit={'action':'apply_edits','edits':[{'kind':'edit','path':path,'expected_sha256':digest(original),
            'old_text':'value = 1','new_text':'value = 2','reason':'Bounded synthetic change from the actual current original.'}]}
        return fixture,path,original,diagnosis,read,edit

    def run_native(self,fixture,script,label, *, attempts=8):
        result=self.harness.run_native(fixture,script,max_attempts=attempts,context_bytes=9000)
        report,provider,receipts,captures=result
        folder=os.environ.get('BUILD_BENCH_CANDIDATE_LIMITATIONS_EVIDENCE_DIR')
        if folder:
            directory=Path(folder);directory.mkdir(parents=True,exist_ok=True)
            packet={'test':self.id(),'real_http':0,'target_full_builds':0,'candidate':report['candidate'],
                'diagnosis':report['diagnosis'],'workflow':report['workflow'],'receipts':receipts,
                'requests':[{'request':i+1,'body_sha256':digest(body),'body':json.loads(body),
                    'metrics':captures[i][2].metrics,'private_diagnosis':captures[i][0].diagnosis,
                    'private_workflow':captures[i][1].state()} for i,body in enumerate(provider.bodies)]}
            (directory/(self._testMethodName+'-'+label+'.json')).write_text(
                json.dumps(packet,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        return result

    def assert_committed_finish(self,fixture,path,original,diagnosis,result,edit_call,finish_call):
        report,provider,receipts,captures=result
        self.assertTrue(receipts[edit_call]['ok'])
        self.assertEqual(receipts[edit_call]['status'],'committed')
        self.assertTrue(receipts[finish_call]['finished'])
        self.assertEqual(fixture.file.read_bytes(),original.replace(b'value = 1',b'value = 2'))
        self.assertEqual(report['candidate']['modified_paths'],[path])
        self.assertEqual(native_fixture.names(provider.bodies[-1]),['finish'])
        facts=json.loads(provider.histories[-1][0]['content'])
        self.assertEqual(facts['budget']['allowed_tools'],['finish'])
        self.assertEqual(facts['repair_workflow']['expected_next_actions'],['finish'])
        self.assertEqual(facts['current_diagnosis']['status'],'stale_after_source_change')
        self.assertTrue(facts['current_diagnosis']['summary_not_evidence'])
        self.assertEqual(facts['candidate']['verification_status'],'unverified')
        self.assertIn('target_build_unverified',facts['final_call']['limitations'])
        self.assertEqual(facts['candidate']['committed_transaction']['transaction_id'],receipts[edit_call]['transaction_id'])
        self.assertFalse(captures[-1][0].visible)
        self.assertEqual(captures[-1][0].diagnosis.get('source_versions',{}),{})
        self.assertEqual(captures[-1][2].metrics['reserved_tokens'],len(provider.bodies[-1])+512+captures[-1][2].max_output)
        self.assertLessEqual(captures[-1][2].metrics['reserved_tokens'],captures[-1][2].metrics['remaining_tokens_before'])
        for value in diagnosis['missing_information']:
            self.assertIn(value,captures[-1][0].diagnosis['missing_information'])
            self.assertIn(value,facts['current_diagnosis']['missing_information'])
        for value in diagnosis['candidate_plan']['unresolved']:
            self.assertIn(value,strings(captures[-1][0].diagnosis))
            self.assertIn(value,strings(facts))

    def test_noninline_edit_preserves_accepted_independent_limits_in_actual_finish(self):
        for name in ('selection.c','renamed_interface.rules'):
            with self.subTest(name=name):
                fixture,path,original,diagnosis,read,edit=self.scenario(name)
                result=self.run_native(fixture,[read,{'action':'record_diagnosis','diagnosis':diagnosis},edit,
                    {'action':'finish','message':'Candidate applied; independent limitations and target validation remain unverified.'}],name,attempts=4)
                self.assertEqual(result[3][2][1].gaps[0]['status'],'unavailable')
                self.assert_committed_finish(fixture,path,original,diagnosis,result,'call3_0','call4_0')

    def test_legal_50_missing_and_4000_unresolved_boundaries_do_not_reject_or_truncate(self):
        fixture,path,original,diagnosis,read,edit=self.scenario(boundary=True)
        self.assertEqual(len(diagnosis['missing_information']),50)
        self.assertEqual(len(diagnosis['candidate_plan']['unresolved'][0]),4000)
        result=self.run_native(fixture,[read,{'action':'record_diagnosis','diagnosis':diagnosis},edit,
            {'action':'finish','message':'Candidate applied; all independent limitations remain unverified.'}],'bounds',attempts=4)
        self.assertTrue(result[2]['call2_0']['ok'])
        self.assert_committed_finish(fixture,path,original,diagnosis,result,'call3_0','call4_0')

    def test_legal_50_missing_boundary_survives_current_source_reread_and_second_transaction(self):
        fixture,path,original,diagnosis,read,edit=self.scenario(boundary=True)
        first=original.replace(b'value = 1',b'value = 2')
        again=deepcopy(edit)
        again['edits'][0].update(expected_sha256=digest(first),old_text='value = 2',new_text='value = 3')
        result=self.run_native(fixture,[read,{'action':'record_diagnosis','diagnosis':diagnosis},edit,read,again,
            {'action':'finish','message':'Both bounded transactions applied; independent limitations remain unverified.'}],
            'bounds-reread',attempts=6)
        report,provider,receipts,captures=result
        self.assertTrue(receipts['call3_0']['ok'])
        self.assertTrue(receipts['call4_0']['ok'])
        self.assertEqual(receipts['call4_0']['sha256'],digest(first))
        self.assertEqual(receipts['call4_0']['content'],first.decode())
        self.assertTrue(receipts['call5_0']['ok'])
        self.assertEqual(receipts['call5_0']['status'],'committed')
        self.assertEqual(fixture.file.read_bytes(),original.replace(b'value = 1',b'value = 3'))
        self.assertEqual(report['candidate']['modified_paths'],[path])
        self.assertEqual(len(report['diagnosis'][-1]['missing_information']),50)
        self.assertEqual(report['diagnosis'][-1]['missing_information'],diagnosis['missing_information'])
        facts=json.loads(provider.histories[-1][0]['content'])
        self.assertEqual(native_fixture.names(provider.bodies[-1]),['finish'])
        self.assertTrue(receipts['call6_0']['finished'])
        self.assertEqual(facts['current_diagnosis']['status'],'stale_after_source_change')
        self.assertTrue(facts['current_diagnosis']['summary_not_evidence'])
        self.assertFalse(captures[-1][0].visible)
        for value in diagnosis['missing_information']+diagnosis['candidate_plan']['unresolved']:
            self.assertIn(value,strings(facts))

    def test_schema_rejected_inline_data_never_replaces_accepted_limits_before_legacy_edit(self):
        fixture,path,original,diagnosis,read,edit=self.scenario()
        illegal=deepcopy(edit);illegal['diagnosis']=deepcopy(diagnosis)
        illegal['diagnosis']['candidate_plan']['risks']=[]
        illegal['diagnosis']['missing_information']=['REJECTED_LIMIT_SHOULD_NOT_BE_ACCEPTED']
        illegal['diagnosis']['gaps'][0]['id']='REJECTED-GAP'
        result=self.run_native(fixture,[read,{'action':'record_diagnosis','diagnosis':diagnosis},illegal,edit,
            {'action':'finish','message':'Candidate applied from current originals; rejected diagnosis was not accepted.'}],'schema',attempts=5)
        report,provider,receipts,captures=result
        self.assertFalse(receipts['call3_0']['ok'])
        self.assertEqual(receipts['call3_0']['field'],'diagnosis.candidate_plan.risks')
        self.assertEqual(captures[3][0].diagnosis['missing_information'],diagnosis['missing_information'])
        self.assertEqual(captures[3][1].gaps[0]['id'],'OPTION-QUESTION')
        self.assertFalse(captures[3][1].pending_recovery)
        self.assertNotIn('REJECTED_LIMIT_SHOULD_NOT_BE_ACCEPTED',strings(report['diagnosis']))
        self.assert_committed_finish(fixture,path,original,diagnosis,result,'call4_0','call5_0')

    def test_old_hash_then_schema_refusal_keep_recovery_and_accepted_limits_without_transaction(self):
        fixture,path,original,diagnosis,read,edit=self.scenario()
        stale=deepcopy(edit);stale['edits'][0]['expected_sha256']='0'*64
        invalid=deepcopy(edit);invalid['diagnosis']=deepcopy(diagnosis)
        invalid['diagnosis']['candidate_plan']['risks']=[]
        result=self.run_native(fixture,[read,{'action':'record_diagnosis','diagnosis':diagnosis},stale,invalid,
            {'action':'finish','message':'No candidate; stale edit hash and unresolved judgment remain.'}],'stale',attempts=5)
        report,_,receipts,captures=result
        self.assertFalse(receipts['call3_0']['ok'])
        self.assertFalse(receipts['call4_0']['ok'])
        self.assertIn(path,report['workflow']['pending_recovery'])
        self.assertEqual(captures[-1][0].diagnosis['missing_information'],diagnosis['missing_information'])
        self.assertEqual(len(report['diagnosis']),2)
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertEqual(fixture.file.read_bytes(),original)
        self.assertFalse(list((fixture.output/'source-state').rglob('journal.json')))

    def test_transaction_latch_survives_valid_new_judgment_and_inline_retry(self):
        fixture,path,original,diagnosis,read,edit=self.scenario()
        changed=deepcopy(diagnosis);changed['missing_information']=['The newly stated external condition remains unverified.']
        inline=deepcopy(edit);inline['diagnosis']=changed
        with patch.object(SourceTools,'apply_edits',side_effect=AgentError('injected_transaction_backend_failure')) as backend:
            result=self.run_native(fixture,[read,{'action':'record_diagnosis','diagnosis':diagnosis},edit,edit,
                {'action':'record_diagnosis','diagnosis':changed},inline,
                {'action':'finish','message':'No candidate; repeated transaction failure remains unresolved.'}],'lock')
        report,_,receipts,captures=result
        self.assertFalse(receipts['call3_0']['ok'])
        self.assertFalse(receipts['call4_0']['ok'])
        self.assertTrue(receipts['call5_0']['ok'])
        self.assertFalse(receipts['call6_0']['ok'])
        self.assertEqual(receipts['call6_0']['error_code'],'edit_correction_limit')
        self.assertEqual(backend.call_count,2)
        self.assertIn(path,report['workflow']['pending_recovery'])
        self.assertTrue(any(s.get('transaction_rejection') for s in report['workflow']['edit_failures'].values()))
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertEqual(fixture.file.read_bytes(),original)
        self.assertEqual(captures[-1][0].diagnosis['missing_information'],changed['missing_information'])

    def test_legal_inline_judgment_may_update_a_limit_after_real_registered_evidence(self):
        fixture,path,original,diagnosis,read,edit=self.scenario()
        question=deepcopy(diagnosis)
        question.pop('candidate_plan')
        question['next_action']='fill_gap'
        question['gaps'][0].update(status='open')
        question['gaps'][0].pop('resolution')
        target=question['gaps'][0]['target']
        observed={'action':'read_file',**{k:v for k,v in target.items() if k!='tool'},
            'evidence':{'gap_id':'OPTION-QUESTION','reason':'Read this exact accepted current option source.'}}
        current=deepcopy(diagnosis)
        current['gaps'][0].update(status='answered',resolution='Actual options source declares LOCAL_MODE 1.')
        current['missing_information']=[diagnosis['missing_information'][1],'Independent target validation remains unverified.']
        current['candidate_plan']['unresolved']=['The optional runtime route remains unverified.']
        current['source_evidence'].append({'path':target['path'],
            'sha256':digest(b'#define LOCAL_MODE 1\n'),'offset':0,'end_offset':21})
        inline=deepcopy(edit);inline['diagnosis']=current
        result=self.run_native(fixture,[read,{'action':'record_diagnosis','diagnosis':question},observed,inline,
            {'action':'finish','message':'Option source observed; runtime route and target validation remain unverified.'}],'inline',attempts=5)
        self.assertTrue(result[2]['call3_0']['ok'])
        self.assertEqual(result[2]['call3_0']['content'],'#define LOCAL_MODE 1\n')
        self.assert_committed_finish(fixture,path,original,current,result,'call4_0','call5_0')
        facts=json.loads(result[1].histories[-1][0]['content'])
        self.assertNotIn(diagnosis['missing_information'][0],facts['current_diagnosis']['missing_information'])


if __name__=='__main__':unittest.main()
