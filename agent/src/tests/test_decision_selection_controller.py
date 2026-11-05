"""Only scripted Providers; no model transport, builds or external ledgers."""
import json
import unittest
from src.common import AgentError
from src.providers import TransportError
from src.tests import test_direct_controller as fixture


class DecisionControllerTests(unittest.TestCase):
    setUp = fixture.DirectTests.setUp
    run_script = fixture.DirectTests.run_script
    edit = fixture.DirectTests.edit

    def record(self, history):
        refs = [json.loads(x['output']) for x in history if x.get('type') == 'function_call_output']
        return {'action': 'record_hypothesis', 'claim': 'Constant may violate the contract',
                'status': 'investigating', 'explanation': 'An uncertain model judgment',
                'support_ids': refs[-1].get('evidence_ids', refs[-1].get('inquiry_probe', {}).get('evidence_ids', [])),
                'gaps': ['Need the condition']}

    def test_enabled_hosted_and_local_keep_tool_sets_and_current_edit_boundary(self):
        for hosted in (False, True):
            with self.subTest(hosted=hosted):
                self.file.write_bytes(b'int value = 1;\n')
                report, provider, _ = self.run_script([
                    {'action': 'read_file', 'path': 'input/value.c'}, self.record,
                    self.edit(), {'action': 'finish'}], decision_evidence_selection=True,
                    direct_delivery=hosted, context_bytes=14000, tokens=480000, resume=False)
                self.assertEqual(report['termination']['kind'], 'model_finished')
                self.assertEqual(report['target_validation'], 'not_run')
                self.assertGreater(report['context']['rebuilds'], 0)
                self.assertTrue(report['decision_evidence_selection']['enabled'])
                self.assertEqual(self.file.read_bytes(), b'int value = 2;\n')
                for body in provider.bodies:
                    data = json.loads(body)
                    names = {t['name'] for t in data['tools']}
                    self.assertNotIn('shell', names)
                    if hosted:
                        self.assertNotIn('review_candidate', names)
                    calls = [x['call_id'] for x in data['input'] if x.get('type') == 'function_call']
                    outputs = [x['call_id'] for x in data['input'] if x.get('type') == 'function_call_output']
                    self.assertCountEqual(calls, outputs)
                audit = json.loads((self.root / 'output/runtime/decision-selection.json').read_text())
                self.assertTrue(audit['requests'])
                self.assertTrue(any(r['projection_trials'] for r in audit['requests']))

    def test_same_configuration_resume_does_not_repeat_committed_edit(self):
        self.run_script([{'action': 'read_file', 'path': 'input/value.c'}, self.record,
                         self.edit(), TransportError('model_http_401', 'authentication', False)],
                        decision_evidence_selection=True, context_bytes=14000)
        report, provider, _ = self.run_script([{'action': 'finish'}], decision_evidence_selection=True,
                                            context_bytes=14000, resume=True)
        self.assertTrue(report['recovery']['resumed'])
        self.assertEqual(report['http_attempts'], 1)
        self.assertEqual(len(provider.bodies), 1)
        self.assertEqual(self.file.read_bytes(), b'int value = 2;\n')
        self.assertEqual(len(report['hypothesis_ledger']['candidate_links']), 1)

    def test_switch_or_enabled_budget_change_rejects_checkpoint_before_dispatch(self):
        self.run_script([{'action': 'finish'}], decision_evidence_selection=True, context_bytes=14000)
        for options in ({'decision_evidence_selection': False, 'context_bytes': 14000},
                        {'decision_evidence_selection': True, 'context_bytes': 15000}):
            with self.assertRaisesRegex(AgentError, 'checkpoint'):
                self.run_script([{'action': 'finish'}], resume=True, **options)

    def test_old_disabled_checkpoint_cannot_silently_enable_policy(self):
        self.run_script([{'action': 'finish'}], context_bytes=14000)
        with self.assertRaisesRegex(AgentError, 'checkpoint'):
            self.run_script([{'action': 'finish'}], decision_evidence_selection=True,
                            resume=True, context_bytes=14000)
