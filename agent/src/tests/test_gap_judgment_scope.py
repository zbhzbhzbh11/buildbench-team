"""Generic native gap-window, finish metadata and source recovery regressions.

Fixtures are offline only and never become production task instructions.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from src.common import digest
from src.context_manager import ContextManager
from src.request_planner import RequestPlanner
from src.tests import test_runtime as fixtures


def names(body):
    return [t.get('name') or t.get('function',{}).get('name') for t in json.loads(body)['tools']]


class GapJudgmentScopeTests(unittest.TestCase):
    def fixture(self):
        obj = fixtures.RuntimeTests('runTest')
        obj.setUp()
        self.addCleanup(obj.doCleanups)
        return obj

    @staticmethod
    def diagnosis(fixture,limit,offset=0):
        return {'stage':'compile','log_lines':[1],
            'hypothesis':'Observed current source needs a bounded discriminator before a candidate.',
            'hypothesis_status':'suspected','supporting_evidence':['Log line 1 names the source interface.'],
            'opposing_evidence':[],'missing_information':['The registered exact current range.'],
            'source_evidence':[{'path':'input/main.c','sha256':digest(fixture.file.read_bytes())}],
            'next_step':'Read the registered range, then update the judgment.','next_action':'fill_gap',
            'gaps':[{'id':'G-current','question':'What does the exact registered source range contain?',
                'target':{'tool':'read_file','path':'input/main.c','offset':offset,'limit':limit},
                'expected_discriminator':'Actual original text from this exact current source range.',
                'status':'open'}]}

    def run_native(self,fixture,script,*,max_attempts=8,context_bytes=None,evidence_name=None):
        captures=[]
        original_rebuild=ContextManager.rebuild
        original_plan=RequestPlanner.plan
        def rebuilt(context,level,budget):
            if context_bytes is not None:
                budget={**budget,'context_history_byte_limit':context_bytes}
            return original_rebuild(context,2,budget)
        def planned(planner,provider,prompt,context,budget,ledger,**options):
            result=original_plan(planner,provider,prompt,context,budget,ledger,**options)
            captures.append((deepcopy(context),deepcopy(options['workflow']),deepcopy(result)))
            return result
        with patch.object(ContextManager,'rebuild',rebuilt),patch.object(RequestPlanner,'plan',planned):
            report,provider,ledger=fixture.run_script(script,protocol_profile='deepseek',
                max_attempts=max_attempts,max_output=4096,rag_enabled=False)
        audit=json.loads((fixture.output/'history.json').read_text(encoding='utf-8'))
        receipts={x['call_id']:json.loads(x['output']) for x in audit if x.get('type')=='function_call_output'}
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertTrue(all(c[2].code is None for c in captures))
        self.assertEqual(ledger.summary()['attempts'],len(provider.bodies))
        evidence = os.environ.get('BUILD_BENCH_GAP_JUDGMENT_EVIDENCE_DIR')
        if evidence:
            evidence = Path(evidence)
            evidence.mkdir(parents=True,exist_ok=True)
            packet={'test':self.id(),'synthetic_requests_not_real_http':len(provider.bodies),
                'real_http':0,'target_full_builds':0,'candidate':report['candidate'],
                'workflow':report['workflow'],'receipts':receipts,
                'wire':[{'request':i+1,'body_sha256':digest(body),'body':json.loads(body),
                    'scope':names(body),'reads_since_diagnosis':captures[i][1].reads_since_diagnosis,
                    'metrics':captures[i][2].metrics} for i,body in enumerate(provider.bodies)]}
            (evidence/((evidence_name or self._testMethodName)+'.json')).write_text(json.dumps(packet,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        return report,provider,receipts,captures

    def test_exhausted_registered_read_window_closes_actual_wire_to_judgment_edit_finish(self):
        fixture=self.fixture()
        diagnosis=self.diagnosis(fixture,4)
        read={'action':'read_file','path':'input/main.c','offset':0,'limit':4,
            'evidence':{'gap_id':'G-current','reason':'Read the accepted current discriminator.'}}
        report,provider,receipts,captures=self.run_native(fixture,[
            {'action':'read_file','path':'input/main.c'},
            {'action':'record_diagnosis','diagnosis':diagnosis},read,read,read,
            {'action':'finish','message':'No candidate; exact source and window state retained.'}])
        self.assertTrue(receipts['call2_0']['ok'])
        self.assertTrue(receipts['call3_0']['ok'])
        self.assertTrue(receipts['call4_0']['ok'])
        # Actual native third exact target is refused both before and after a
        # future wire fix; refusal ownership may change to request-level gate.
        self.assertFalse(receipts['call5_0']['ok'])
        self.assertEqual(report['workflow']['read_only_rounds'],3)
        context,workflow,_=captures[4]
        self.assertEqual(workflow.reads_since_diagnosis,2)
        self.assertFalse(workflow.pending_recovery)
        self.assertEqual(context.sources['input/main.c']['observed_ranges'],[[0,len(fixture.file.read_text())]])
        self.assertTrue(context.visible['input/main.c'])
        self.assertEqual(workflow.gaps[0]['target'],diagnosis['gaps'][0]['target'])
        self.assertFalse(report['candidate']['modified_paths'])
        packet=json.loads(provider.histories[4][0]['content'])
        self.assertEqual(names(provider.bodies[4]),packet['budget']['allowed_tools'])
        self.assertEqual(names(provider.bodies[4]),packet['repair_workflow']['expected_next_actions'])
        self.assertEqual(set(names(provider.bodies[4])),{'record_diagnosis','apply_edits','finish'},
            'The window is exhausted: existing exact gap reads are guard-rejected; wire must close to legal judgment/inline edit/finish.')
        self.assertEqual(packet['budget']['request_scope_reason'],'gap_judgment_required')
        self.assertEqual(captures[4][2].metrics['request_scope_reason'],'gap_judgment_required')

    def test_exhausted_window_allows_legal_inline_candidate_and_independent_finish(self):
        fixture=self.fixture()
        original=fixture.file.read_bytes()
        diagnosis=self.diagnosis(fixture,4)
        read={'action':'read_file','path':'input/main.c','offset':0,'limit':4,
            'evidence':{'gap_id':'G-current','reason':'Read the accepted current discriminator.'}}
        candidate=deepcopy(diagnosis)
        candidate.update(next_action='candidate',next_step='Apply this bounded synthetic candidate, then finish unverified.',
            missing_information=['Independent target validation'])
        candidate['gaps'][0].update(status='answered',resolution='The requested prefix is observed current source.')
        candidate['candidate_plan']={'changes':[{'path':'input/main.c','sha256':digest(original),
                'old_text':'value = 1','mechanism':'The observed selected value controls the local interface.'}],
            'behavior_change':'Change the local selected value.','expected_effect':'Use the proposed local interface value.',
            'risks':'Independent target validation is unverified.','unresolved':['Independent target build']}
        edit={'action':'apply_edits','diagnosis':candidate,'edits':[{'kind':'edit','path':'input/main.c',
            'expected_sha256':digest(original),'old_text':'value = 1','new_text':'value = 2',
            'reason':'Bounded synthetic proposal from the actual observed original.'}]}
        report,provider,receipts,captures=self.run_native(fixture,[
            {'action':'read_file','path':'input/main.c'},
            {'action':'record_diagnosis','diagnosis':diagnosis},read,read,edit,
            {'action':'finish','message':'Synthetic candidate applied; target build remains unverified.'}],max_attempts=6)
        self.assertEqual(captures[4][1].reads_since_diagnosis,2)
        self.assertEqual(set(names(provider.bodies[4])),{'record_diagnosis','apply_edits','finish'})
        self.assertTrue(receipts['call5_0']['ok'])
        self.assertEqual(receipts['call5_0']['status'],'committed')
        self.assertEqual(fixture.file.read_bytes(),b'int value = 2;\n')
        self.assertEqual(report['candidate']['modified_paths'],['input/main.c'])
        self.assertEqual(report['candidate']['verification_status'],'unverified')
        self.assertTrue(receipts['call6_0']['finished'])
        self.assertEqual(names(provider.bodies[-1]),['finish'])
        self.assertFalse(report['workflow']['pending_recovery'])

    def test_finish_reports_successful_prefix_and_honest_gap_observation_omission(self):
        fixture=self.fixture()
        body=b'int value = 1;\n'+b'/* original body; synthetic protocol test only */\n'+b'x'*4096
        fixture.file.write_bytes(body)
        diagnosis=self.diagnosis(fixture,64)
        read={'action':'read_file','path':'input/main.c','offset':0,'limit':64,
            'evidence':{'gap_id':'G-current','reason':'Read the accepted current discriminator.'}}
        report,provider,receipts,captures=self.run_native(fixture,[
            {'action':'read_file','path':'input/main.c','offset':0,'limit':64},
            {'action':'record_diagnosis','diagnosis':diagnosis},read,read,
            {'action':'finish','message':'Only the observed prefix was read; no candidate or build claim.'}],max_attempts=5)
        self.assertTrue(receipts['call3_0']['ok'])
        self.assertTrue(receipts['call4_0']['ok'])
        self.assertEqual(receipts['call4_0']['content'],body[:64].decode())
        self.assertEqual(names(provider.bodies[-1]),['finish'])
        packet=json.loads(provider.histories[-1][0]['content'])
        source=packet['sources']['input/main.c']
        self.assertEqual(source['sha256'],digest(body))
        self.assertEqual(source['total'],len(body))
        self.assertEqual(source['observed_ranges'],[[0,64]])
        self.assertEqual(source['model_visible_ranges'],[])
        self.assertEqual(source['fragments'],[])
        self.assertFalse(report['candidate']['modified_paths'])
        final=packet['repair_workflow']
        observed=report['workflow']['gap_observations']
        self.assertEqual(set(observed),{'G-current'})
        self.assertEqual(observed['G-current']['attempt'],4)
        preserved=final.get('gap_observations',{})
        omitted=final.get('omitted_gap_observations',0)
        self.assertEqual(len(preserved)+omitted,len(observed),
            'Removing actual successful gap observations cannot claim omitted_gap_observations=0.')
        if preserved:
            self.assertEqual(preserved['G-current']['receipt_sha256'],observed['G-current']['receipt_sha256'])
            if 'target' in preserved['G-current']:
                target=preserved['G-current']['target']
            else:
                self.assertEqual(preserved['G-current']['target_ref'],'repair_workflow.gaps:G-current')
                target=next(gap['target'] for gap in final['gaps'] if gap['id']=='G-current')
            self.assertEqual(target,diagnosis['gaps'][0]['target'])
        request=report['requests'][-1]
        self.assertEqual(request['reserved_tokens'],len(provider.bodies[-1])+512+provider.output_limits[-1])
        self.assertLessEqual(request['reserved_tokens'],request['remaining_tokens_before'])

    def test_needed_tail_true_source_recovery_and_last_finish_still_work(self):
        partial=self.fixture()
        body=(b'/* prefix observed, tail not observed */\n'+b'a'*8270)[:8270]
        partial.file.write_bytes(body)
        diagnosis=self.diagnosis(partial,78,8192)
        report,provider,receipts,captures=self.run_native(partial,[
            {'action':'read_file','path':'input/main.c','offset':0,'limit':8192},
            {'action':'record_diagnosis','diagnosis':diagnosis},
            {'action':'read_file','path':'input/main.c','offset':8192,'limit':78,
                'evidence':{'gap_id':'G-current','reason':'Only the unobserved original tail is needed.'}},
            {'action':'finish','message':'Observed current source; no candidate.'}],max_attempts=6,context_bytes=9000,
            evidence_name=self._testMethodName+'-needed-tail')
        self.assertEqual(captures[2][1].reads_since_diagnosis,0)
        self.assertIn('read_file',names(provider.bodies[2]))
        self.assertTrue(receipts['call3_0']['ok'])
        self.assertEqual(receipts['call3_0']['content'],body[8192:].decode())
        self.assertFalse(report['candidate']['modified_paths'])
        recovery=self.fixture()
        edit={'action':'apply_edits','edits':[{'kind':'edit','path':'input/main.c',
            'expected_sha256':'0'*64,'old_text':'value = 1','new_text':'value = 2',
            'reason':'The recorded original hash must match the current source.'}]}
        report,provider,receipts,captures=self.run_native(recovery,[
            {'action':'read_file','path':'input/main.c'},edit,
            {'action':'read_file','path':'input/main.c'},
            {'action':'finish','message':'Stale hash prevented editing; current source recovery retained.'}],max_attempts=4,
            evidence_name=self._testMethodName+'-true-recovery')
        self.assertFalse(receipts['call2_0']['ok'])
        self.assertIn('input/main.c',captures[2][1].pending_recovery)
        self.assertIn('read_file',names(provider.bodies[2]))
        self.assertTrue(receipts['call3_0']['ok'])
        self.assertEqual(names(provider.bodies[-1]),['finish'])
        packet=json.loads(provider.histories[-1][0]['content'])
        self.assertEqual(packet['repair_workflow']['pending_recovery'],['input/main.c'])
        self.assertTrue(packet['repair_workflow']['edit_failures'])
        self.assertEqual(packet['budget']['finalize_reason'],'last_call')
        self.assertFalse(report['candidate']['modified_paths'])


if __name__=='__main__':
    unittest.main()
