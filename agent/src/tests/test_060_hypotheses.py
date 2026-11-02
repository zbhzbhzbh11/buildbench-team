"""Causal judgments require real receipts; no package-specific repair rules."""
import json
import tempfile
import unittest
from pathlib import Path
from src.common import AgentError
from src.inquiry_state import InquiryState
from src.tests import test_direct_controller as fixture
from src.tests import test_attempt_context as history_fixture


class LedgerTests(unittest.TestCase):
    def ledger(self):
        from src.hypothesis_ledger import HypothesisLedger
        state=InquiryState(log_sha256='a'*64)
        source={'path':'input/example.c','sha256':'b'*64,'offset':0,'content':'int x;'}
        source_id=state.observe('read_file',{},source)['evidence_ids'][0]
        log_id=state.observe('search_log',{}, {'lines':[{'line':1,'text':'undefined reference'}]})['evidence_ids'][0]
        return HypothesisLedger(state),state,source_id,log_id

    def test_support_counter_prediction_and_gaps_are_kept_separately(self):
        ledger,state,source,log=self.ledger()
        row=ledger.record(claim='The implementation may not participate in linking.',status='investigating',
            support_ids=[log],counter_ids=[source],explanation='The diagnostic suggests linkage, but the declaration alone is insufficient.',
            gaps=['Need to inspect the actual link rule.'],next_probe='Read the link command.',
            prediction={'expected_absent':['undefined reference'],'expected_present':[]})
        result=ledger.inspect()['items'][0]
        self.assertEqual(result['support_ids'],[log]);self.assertEqual(result['counter_ids'],[source])
        self.assertFalse(result['root_cause_verified']);self.assertTrue(result['gaps'])
        state.invalidate(['input/example.c'])
        self.assertEqual(ledger.inspect()['items'][0]['status'],'needs_recheck')
        self.assertEqual(result['id'],row['id'])

    def test_invalid_hidden_stale_or_knowledge_ids_cannot_support_judgment(self):
        ledger,state,source,log=self.ledger()
        for ident in ('invented','history200-link-symbol'):
            with self.assertRaises(AgentError):
                ledger.record(claim='A claim',status='supported',support_ids=[ident],explanation='some evidence')
        state.sync_visibility({},[])
        with self.assertRaises(AgentError):
            ledger.record(claim='A claim',status='supported',support_ids=[source],explanation='some evidence')
        self.assertEqual(ledger.inspect()['items'],[])

    def test_checkpoint_preserves_counters_and_bounded_request_summary(self):
        from src.hypothesis_ledger import HypothesisLedger
        ledger,state,source,log=self.ledger()
        for n in range(32):
            ledger.record(claim='hypothesis '+str(n),status='investigating',explanation='Unknown cause.',
                          gaps=['Need actual build evidence.'])
        clone=HypothesisLedger(state);clone.restore(ledger.export())
        self.assertEqual(clone.inspect()['total'],32)
        self.assertLessEqual(len(json.dumps(clone.packet(),ensure_ascii=False).encode()),6000)
        with self.assertRaises(AgentError):clone.record(claim='extra',status='investigating',explanation='Unknown.')

    def test_long_predictions_retain_hypothesis_identity_in_request(self):
        ledger,_,_,_=self.ledger()
        predicted={key:[chr(65+i)*499+str(i) for i in range(4)] for key in ('expected_absent','expected_present')}
        row=ledger.record(claim='c'*1600,status='investigating',explanation='e'*1600,
                          next_probe='n'*1600,prediction=predicted)
        self.assertEqual(ledger.packet()['items'][0]['id'],row['id'])

    def test_overlarge_multibyte_record_is_refused_with_actionable_bound(self):
        ledger,_,_,_=self.ledger()
        with self.assertRaisesRegex(AgentError,'12000'):
            ledger.record(claim='因'*1600,status='investigating',explanation='据'*1600,
                          next_probe='查'*1600,gaps=['缺'*1600]*8)
        self.assertEqual(ledger.inspect()['total'],0)

    def test_revision_and_patch_snapshot_keep_original_causal_explanation(self):
        ledger,_,source,_=self.ledger()
        original=ledger.record(claim='Original cause at edit',status='supported',support_ids=[source],explanation='Original observed evidence.')
        ledger.bind_patch('c'*64,['input/example.c'])
        ledger.record(id=original['id'],claim='Changed explanation',status='investigating',explanation='A new interpretation.')
        self.assertIn('Original cause at edit',json.dumps(ledger.inspect(view='history')))
        self.assertIn('Original cause at edit',json.dumps(ledger.inspect(view='patches')))


class FeedbackTests(unittest.TestCase):
    def test_full_actual_log_is_checked_without_automatic_causal_verdict(self):
        from src.feedback_comparison import compare_feedback
        with tempfile.TemporaryDirectory() as d:
            log=Path(d)/'build.log';log.write_text('prefix\nundefined reference\nnew diagnostic\n')
            history={'status':'bound_untrusted_history','attempts':[{'causal_context':{'hypotheses':[
                {'id':'H1','claim':'link rule is incomplete','prediction':{
                    'expected_absent':['undefined reference'],'expected_present':['link completed']}}]}}]}
            result=compare_feedback(history,log)
            self.assertEqual(result['items'][0]['expectation'],'not_met')
            self.assertFalse(result['items'][0]['hypothesis_disproved'])
            self.assertEqual(result['items'][0]['observations'][0]['found'],True)

    def test_no_history_never_fabricates_feedback(self):
        from src.feedback_comparison import compare_feedback
        self.assertEqual(compare_feedback({'status':'absent'},None)['status'],'unavailable')


class HandoffTests(unittest.TestCase):
    setUp=history_fixture.AttemptContextTests.setUp
    write=history_fixture.AttemptContextTests.write
    load=history_fixture.AttemptContextTests.load

    def test_compact_edit_history_is_retained_without_old_complete_logs(self):
        older={**self.packet['attempts'][0],'hypotheses':['Previous unsuccessful assumption.'],'full_log':'Do not copy raw old logs.'}
        self.packet['attempts'].insert(0,older);self.write()
        result=self.load()
        self.assertEqual(len(result['attempts']),2)
        self.assertIn('Previous unsuccessful assumption.',json.dumps(result))
        self.assertNotIn('Do not copy raw old logs.',json.dumps(result))

    def test_nested_optional_evidence_is_ignored_without_crashing_history(self):
        nested=[]
        for _ in range(600):nested=[nested]
        self.packet['attempts'][0]['causal_context']={'schema_version':'causal-handoff.1','hypotheses':[
            {'id':'H1','claim':'Untrusted shape','support_evidence':nested}]}
        self.write();result=self.load()
        self.assertEqual(result['status'],'bound_untrusted_history')
        self.assertNotIn('causal_context',result['attempts'][0])

    def test_new_context_survives_legacy_handoff_without_read_permissions(self):
        self.packet['attempts'][0]['causal_context']={'schema_version':'causal-handoff.1','hypotheses':[
            {'id':'H1','claim':'An earlier assumption needs checking','status':'supported',
             'prediction':{'expected_absent':['original assertion failed'],'expected_present':[]},
             'gaps':['Inspect new call sites.'],'support_evidence':[],'counter_evidence':[]}]}
        self.write();result=self.load()
        self.assertIn('causal_context',result['attempts'][0])
        self.assertEqual(result['attempts'][0]['causal_context']['hypotheses'][0]['status'],'historical_needs_recheck')
        self.assertFalse(result['grants_source_observation'])


class HostedCausalTests(unittest.TestCase):
    setUp=fixture.DirectTests.setUp
    run_script=fixture.DirectTests.run_script
    edit=fixture.DirectTests.edit

    def test_rewording_empty_hypotheses_does_not_evade_stagnation(self):
        records=[{'action':'record_hypothesis','claim':'possible cause '+str(i),
                  'status':'investigating','explanation':'Need evidence.'} for i in range(3)]
        report,p,_=self.run_script([*records,{'action':'finish'}],direct_delivery=True,
                                   repeated_action_limit=2,tokens=480000)
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertEqual([t['name'] for t in json.loads(p.bodies[-1])['tools']],['finish'])

    def test_hosted_exposes_two_tools_and_current_read_ids(self):
        from src.direct_controller import specs
        from src.hosted_delivery import delivery_specs
        names={s['name'] for s in delivery_specs(specs())}
        self.assertTrue({'record_hypothesis','inspect_hypotheses'}<=names)
        def record(history):
            receipts=[json.loads(row['output']) for row in history if row.get('type')=='function_call_output']
            return {'action':'record_hypothesis','claim':'The constant violates the observed contract.',
                    'status':'supported','support_ids':receipts[-1]['evidence_ids'],
                    'explanation':'The current implementation contains the observed constant.',
                    'prediction':{'expected_absent':['invalid constant'],'expected_present':[]}}
        report,p,_=self.run_script([{'action':'read_file','path':'input/value.c'},record,self.edit(),
                                   {'action':'inspect_hypotheses'},{'action':'finish'}],
                                  direct_delivery=True,tokens=480000,context_bytes=16000)
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertEqual(report['hypothesis_ledger']['items'][0]['status'],'needs_recheck')
        self.assertTrue(report['repair_handoff']['current_attempt']['causal_context']['hypotheses'])
        self.assertIn('hypothesis_context',json.dumps(json.loads(p.bodies[-1])))
        self.assertFalse(report['hypothesis_ledger']['root_cause_verified'])
