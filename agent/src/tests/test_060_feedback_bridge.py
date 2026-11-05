"""Latest external build evidence must reach the same direct repair path."""
import json
import unittest
from dataclasses import replace
from src.case_loader import Workspace
from src.common import digest, json_bytes
from src.tests import test_direct_controller as fixture


class FeedbackBridgeTests(unittest.TestCase):
    setUp = fixture.DirectTests.setUp
    run_script = fixture.DirectTests.run_script
    edit = fixture.DirectTests.edit

    def test_development_feedback_reconsiders_prior_prediction_and_keeps_effective_edit(self):
        from src.direct_controller import run, specs
        from src.budget import CaseBudget, Ledger
        from src.providers import Provider
        from src.source_tools import SourceTools
        self.file.write_bytes(b'int value = 2;\n')
        environment = {'target_arch': 'aarch64'}
        workspace = replace(Workspace.load(self.root, development=False), development=True)
        state = self.root/'output/shared-source'
        candidate = SourceTools(workspace, state).candidate()
        feedback = {'candidate_sha256':candidate['candidate_sha256'],
            'environment_sha256':digest(json_bytes(environment)), 'target_arch':'arm64',
            'status':'failed', 'exit_code':2, 'exit_reason':'new stage', 'log_summary':'new stage',
            'log_path':str(workspace.log), 'log_sha256':digest(workspace.log.read_bytes()), 'artifacts':[]}
        previous = {'candidate_sha256':candidate['candidate_sha256'],
            'repair_handoff':{'current_attempt':{
                'failure_signature':['earlier C generation error'], 'hypotheses':['The earlier change fixes generation.'],
                'diff':'-int value = 1;\n+int value = 2;\n',
                'causal_context':{'schema_version':'causal-handoff.1','hypotheses':[{
                    'id':'H1','claim':'The original generation error should disappear.',
                    'prediction':{'expected_absent':['earlier C generation error']},
                    'support_evidence':[], 'counter_evidence':[], 'gaps':[]}]}}}}
        context = {'candidate_sha256':candidate['candidate_sha256'], 'environment':environment,
            'environment_sha256':digest(json_bytes(environment)),
            'attempts':[{'candidate_sha256':candidate['candidate_sha256'],'feedback':feedback}],
            'previous_repairs':[previous]}
        parent = self
        class Scripted(Provider):
            def complete_prepared(provider, body):
                history = json.loads(body)['input']
                initial = json.loads(history[0]['content'])
                parent.assertTrue(initial['previous_attempt_context']['requires_reconsideration'])
                parent.assertEqual(initial['previous_attempt_context']['attempts'][-1]['diff'], previous['repair_handoff']['current_attempt']['diff'])
                parent.assertNotEqual(initial['feedback_comparison']['status'], 'unavailable')
                parent.assertEqual(parent.file.read_bytes(), b'int value = 2;\n')
                return provider.parse({'status':'completed','usage':{'input_tokens':20,'output_tokens':10},
                    'output':[{'type':'function_call','call_id':'feedback-finish','name':'finish','arguments':'{}'}]})
        provider = Scripted('https://example.org','synthetic-key','fixture',provider_id='deepseek',
            protocol='responses',mode='native',parameters={},tool_specs=specs())
        report = run(workspace,provider,Ledger(self.root/'output/ledger.json'),CaseBudget(token_limit=240000),
            self.root/'output/round2',development_context=context,source_state=state,
            direct_delivery=True,rag_enabled=False)
        self.assertFalse(report['attempt_context']['grants_source_observation'])
        self.assertEqual(report['hypothesis_ledger']['feedback_comparison']['status'], 'bound_log_compared')
