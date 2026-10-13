"""Public prose compression must preserve the native evidence and internal state."""
from copy import deepcopy
import json
import unittest

from src.common import digest, json_bytes
from src.context_manager import encoded
from src.diagnosis import Diagnosis
from src.tests import test_round5_context as context_fixture


class CompactDiagnosisTests(unittest.TestCase):
    def setUp(self):
        self.fixture = context_fixture.Round5ContextTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.context = self.fixture.context
        self.path, self.text = 'input/contracts/portable.map', 'CURRENT_EXACT_DECLARATION\n' * 90
        self.fixture.source(self.path, self.text)
        self.fixture.log('125: fatal error: interface unavailable\n817: unrelated warning retained by the opposing citation\n', 125)
        self.fixture.accepted(self.path, digest(self.text.encode()))
        self.context.diagnosis['source_evidence'][0].update(offset=0, end_offset=len(self.text))
        self.context.diagnosis.update(
            hypothesis='Current observed interface mismatch. ' + '\u6e90\u8bc1\u636e' * 900,
            supporting_evidence=['Line 125 binds the declaration. ' + 'details ' * 300],
            opposing_evidence=['Alternative explanation. ' + 'context ' * 200 + ' log line 817'],
            missing_information=['Independent target build remains unverified.'],
            next_step='Use the declared exact discriminator. ' + 'explanation ' * 200)

    def test_pressure_projection_is_honest_and_keeps_all_originals_and_typed_gaps(self):
        internal, audit, workflow = deepcopy(self.context.diagnosis), deepcopy(self.context.audit), deepcopy(self.context.workflow)
        history, _ = self.context.rebuild(2, {'remaining_calls': 7, 'context_history_byte_limit': 2100})
        facts = json.loads(history[0]['content'])
        diagnosis = facts['current_diagnosis']
        marker = diagnosis['prose_projection']
        prose = {key:internal[key] for key in (
            'hypothesis','supporting_evidence','opposing_evidence','next_step')}
        self.assertEqual(marker['original_prose_sha256'], digest(json_bytes(prose)))
        self.assertTrue(marker['excerpts_not_evidence'])
        self.assertEqual(set(marker['omitted_characters']), set(prose))
        self.assertLess(len(encoded(diagnosis).encode()), 2100)
        for key in ('id','status','hypothesis_status','next_action','source_evidence','log_lines','gaps'):
            self.assertEqual(diagnosis[key], internal[key])
        self.assertEqual(diagnosis['missing_information'], internal['missing_information'])
        self.assertEqual(''.join(p['content'] for p in facts['sources'][self.path]['fragments']), self.text)
        self.assertIn('817: unrelated warning retained by the opposing citation',
            ''.join(w['text'] for w in facts['initial']['log_windows']))
        self.assertEqual((self.context.diagnosis,self.context.audit,self.context.workflow), (internal,audit,workflow))

    def test_candidate_plan_exact_original_and_risks_are_never_projected(self):
        plan = {'changes':[{'path':self.path,'sha256':digest(self.text.encode()),
                'old_text':self.text,'mechanism':'Local interface compatibility'}],
            'behavior_change':'Preserve the interface','expected_effect':'Compile compatible declaration',
            'risks':'Independent target verification required','unresolved':['Real target build']}
        self.context.diagnosis.update(next_action='candidate', gaps=[], candidate_plan=deepcopy(plan))
        self.context.workflow.update(gaps=[], candidate_plan=deepcopy(plan))
        history, _ = self.context.rebuild(2, {'remaining_calls': 7, 'context_history_byte_limit': 2100})
        facts = json.loads(history[0]['content'])
        self.assertIn('prose_projection', facts['current_diagnosis'])
        self.assertEqual(facts['current_diagnosis']['candidate_plan'], plan)
        self.assertEqual(self.context.diagnosis['candidate_plan'], plan)
        self.assertEqual(self.context.workflow['candidate_plan'], plan)

    def test_roomy_context_does_not_project_accepted_prose(self):
        history, _ = self.context.rebuild(2, {'remaining_calls': 7, 'context_history_byte_limit': 80000})
        diagnosis = json.loads(history[0]['content'])['current_diagnosis']
        self.assertNotIn('prose_projection', diagnosis)
        self.assertEqual(diagnosis['hypothesis'], self.context.diagnosis['hypothesis'])

    def test_finish_keeps_observed_receipts_recovery_and_honest_stale_state(self):
        self.context.diagnosis['status'] = 'stale_after_source_change'
        self.context.workflow.update(pending_recovery=[self.path], transaction={'state':'rollback_required'},
            diagnosis_correction={'action':'record_diagnosis','field':'diagnosis.source_evidence[0].path'})
        history, _ = self.context.rebuild(2, {'remaining_calls':1,'allowed_tools':['finish'],
            'context_history_byte_limit':2100})
        facts = json.loads(history[0]['content'])
        self.assertLess(len(encoded(facts['current_diagnosis']).encode()), 1300)
        self.assertEqual(facts['current_diagnosis']['status'], 'stale_after_source_change')
        self.assertIn('finish', facts['current_diagnosis']['next_step'])
        self.assertEqual(facts['sources'][self.path]['observed_ranges'], [[0,len(self.text)]])
        self.assertEqual(facts['sources'][self.path]['model_visible_ranges'], [])
        self.assertEqual(facts['repair_workflow']['pending_recovery'], [self.path])
        self.assertEqual(facts['repair_workflow']['transaction']['state'], 'rollback_required')
        self.assertIn('unresolved_diagnosis_source', facts['final_call']['limitations'])

    def test_legacy_unresolved_information_remains_complete_after_native_acceptance(self):
        missing = ['Independent target verification remains unavailable. ' + 'current limitation ' * 20,
                   'A distinct external declaration is still unknown and must be reported.']
        data = {key:deepcopy(self.context.diagnosis[key]) for key in (
            'stage','log_lines','hypothesis','supporting_evidence','opposing_evidence',
            'missing_information','next_step','source_evidence','hypothesis_status','next_action','gaps')}
        data.update(missing_information=missing, gaps=[], next_action='finish',
            supporting_evidence=['Log line 125 identifies the unavailable declaration.'], opposing_evidence=[])
        record = Diagnosis({'total_lines':400}, {}).record(data, self.context.current_versions)
        self.fixture.workflow.record(record, self.context)
        self.fixture.observe('record_diagnosis', {'diagnosis':data}, {'ok':True, **record})
        internal, audit, workflow = deepcopy(self.context.diagnosis), deepcopy(self.context.audit), deepcopy(self.context.workflow)
        history, _ = self.context.rebuild(2, {'remaining_calls':1,'allowed_tools':['finish'],
            'context_history_byte_limit':2100})
        facts = json.loads(history[0]['content'])
        self.assertEqual(facts['current_diagnosis']['missing_information'], missing)
        self.assertNotIn('missing_information',
            facts['current_diagnosis'].get('prose_projection', {}).get('omitted_characters', {}))
        wire = json.loads(self.fixture.provider.prepare('Offline finalization fixture', history, 512,
            allowed_tools=('finish',)))
        public = json.loads(wire['input'][0]['content'])
        self.assertEqual(public['current_diagnosis']['missing_information'], missing)
        self.assertEqual([tool['name'] for tool in wire['tools']], ['finish'])
        self.assertEqual((self.context.diagnosis,self.context.audit,self.context.workflow), (internal,audit,workflow))


if __name__ == '__main__':
    unittest.main()
