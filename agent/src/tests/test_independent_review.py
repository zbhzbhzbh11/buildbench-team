"""Fresh reviewer request integration, accounting and capability boundaries."""
import json
import unittest
from src.tests import test_guarded_controller as guarded
from src.providers import TransportError

class IndependentTests(unittest.TestCase):
    setUp=guarded.GuardedTests.setUp
    run_script=guarded.GuardedTests.run_script
    edit=guarded.GuardedTests.edit
    analysis=guarded.GuardedTests.analysis
    guarded_edit=guarded.GuardedTests.guarded_edit
    review=guarded.GuardedTests.review

    def reviewer(self,history,decision='ready'):
        packet=json.loads(history[0]['content'])['independent_review']
        self.assertNotIn('author-secret-conclusion',json.dumps(history))
        self.assertNotIn('decision',packet)
        quote=packet['source_documents'][0]
        return {'action':'review_candidate','candidate_sha256':packet['candidate_sha256'],'decision':decision,
            'reason':'Independent read of actual source and root diagnostic.',
            'source_claims':[{'path':quote['path'],'sha256':quote['sha256'],'offset':quote['offset'],'quote':quote['content']}],
            'behavior_checks':[{'kind':kind,'input':arg,'expected':'2','predicted':'2','reason':'Declared constant.'} for kind,arg in [('normal','default'),('compatibility','alternate')]]}

    def script(self,last):
        return [{'action':'read_file','path':'input/value.c'},self.guarded_edit(),
            {'action':'read_file','path':'input/value.c'},self.review,last]

    def test_author_ready_needs_fresh_independent_review_and_all_calls_are_charged(self):
        report,p,l=self.run_script(self.script(self.reviewer)+[{'action':'finish'}],repair_guards_enabled=True,candidate_review_enabled=True,max_calls=6)
        self.assertEqual(report['http_attempts'],6);self.assertEqual(l.summary()['attempts'],6)
        self.assertEqual(report['independent_reviews'][-1]['decision'],'ready')
        payload=json.loads(p.bodies[4]);self.assertEqual([x['name'] for x in payload['tools']],['review_candidate'])
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertFalse(report['independent_reviews'][-1]['execution_verified'])

    def test_author_ready_is_not_approval_when_budget_ends_before_reviewer(self):
        report,_,l=self.run_script(self.script(self.reviewer)[:4],repair_guards_enabled=True,candidate_review_enabled=True,max_calls=4)
        self.assertNotEqual(report['termination']['kind'],'model_finished')
        self.assertEqual(report['independent_reviews'],[]);self.assertEqual(l.summary()['attempts'],4)
        self.assertEqual(json.loads((self.root/'output/agent-result.json').read_text())['status'],'failed')

    def test_reviewer_cannot_edit_even_when_returning_a_valid_edit_call(self):
        def attack(history):
            self.reviewer(history);return self.edit(old='2',new='9',version=None)
        report,_,_=self.run_script(self.script(attack),repair_guards_enabled=True,candidate_review_enabled=True,max_calls=5)
        self.assertEqual(self.file.read_bytes(),b'int value = 2;\n')
        self.assertNotEqual(report['termination']['kind'],'model_finished')
        self.assertIn('reviewer_tool_forbidden',str(report['independent_reviews']))

    def test_reviewer_rejection_is_not_overridden_by_author_finish(self):
        report,_,_=self.run_script(self.script(lambda h:self.reviewer(h,'revise'))+[{'action':'finish'}],
            repair_guards_enabled=True,candidate_review_enabled=True,max_calls=6)
        self.assertEqual(report['independent_reviews'][-1]['decision'],'revise')
        self.assertEqual(report['termination']['kind'],'candidate_not_approved')
        self.assertEqual(json.loads((self.root/'output/agent-result.json').read_text())['status'],'failed')

    def test_reviewer_unknown_usage_is_not_automatically_retried(self):
        report,_,l=self.run_script(self.script(TransportError('synthetic_timeout','timeout',True)),
            repair_guards_enabled=True,candidate_review_enabled=True,max_calls=9,transport_retries=3)
        self.assertEqual(report['http_attempts'],5);self.assertEqual(l.summary()['attempts'],5)
        self.assertGreater(report['case_budget']['unknown_reserved_tokens'],0)
        self.assertNotEqual(report['termination']['kind'],'model_finished')

    def test_independent_computation_of_a_counterexample_blocks_delivery(self):
        def counterexample(history):
            verdict=self.reviewer(history);verdict['behavior_checks'][0]['predicted']='0';return verdict
        report,_,_=self.run_script(self.script(counterexample),repair_guards_enabled=True,candidate_review_enabled=True,max_calls=5)
        self.assertEqual(report['termination']['kind'],'review_failure')
        self.assertIn('behavior_counterexample',str(report['independent_reviews']))

    def test_edit_after_independent_approval_invalidates_that_approval(self):
        def again(history):
            action=self.edit(old='2',new='3',version=__import__('src.common',fromlist=['digest']).digest(self.file.read_bytes()))
            action['analysis']=self.analysis();return action
        report,_,_=self.run_script(self.script(self.reviewer)+[{'action':'read_file','path':'input/value.c'},again,{'action':'finish'}],
            repair_guards_enabled=True,candidate_review_enabled=True,max_calls=8)
        self.assertEqual(self.file.read_bytes(),b'int value = 3;\n')
        self.assertNotEqual(report['termination']['kind'],'model_finished')
        self.assertNotEqual(report['independent_reviews'][0]['candidate_sha256'],report['candidate']['candidate_sha256'])

    def test_unresolved_reviewer_dispatch_cannot_replay_after_checkpoint_finalization(self):
        from src.budget import CaseBudget,Ledger
        from src.common import AgentError
        budget=CaseBudget(max_calls=9,token_limit=120000,state_path=self.root/'output/persistent-case.json')
        report,_,_=self.run_script(self.script(TransportError('synthetic_timeout','timeout',True)),
            repair_guards_enabled=True,candidate_review_enabled=True,case_budget_override=budget)
        self.assertEqual(report['http_attempts'],5)
        with self.assertRaises(AgentError):
            self.run_script([{'action':'finish'}],repair_guards_enabled=True,candidate_review_enabled=True,
                case_budget_override=budget,resume=True)
        self.assertEqual(Ledger(self.root/'output/ledger.json',max_cny=1).summary()['attempts'],5)

    def test_fresh_reviewer_receives_actual_log_and_environment_context(self):
        def observe(history):
            packet=json.loads(history[0]['content'])['independent_review']
            self.assertIn('environment',packet);self.assertTrue(packet['environment']['target_arch'])
            self.assertIn('invalid constant',str(packet['log_evidence']))
            return self.reviewer(history)
        self.run_script(self.script(observe)+[{'action':'finish'}],repair_guards_enabled=True,candidate_review_enabled=True,max_calls=6)

class ReviewerPromptTests(unittest.TestCase):
    def test_json_mode_schema_is_visible_for_chat_and_responses(self):
        from src.independent_review import review_prompt
        from src.providers import Provider
        from src.direct_controller import specs
        for protocol in ('responses','chat_completions'):
            provider=Provider('https://api.deepseek.com','synthetic','synthetic',provider_id='deepseek',
                protocol=protocol,mode='json',parameters={},tool_specs=specs())
            prompt=review_prompt('json',specs())
            payload=json.loads(provider.prepare(prompt,[{'role':'user','content':'review data'}],1024,allowed_tools=['review_candidate']))
            system=payload.get('instructions') or payload['messages'][0]['content']
            self.assertIn('"action"',system);self.assertIn('"candidate_sha256"',system)
            self.assertIn('"behavior_checks"',system)
            self.assertNotIn('"name": "apply_edits"',system)
