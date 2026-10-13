"""Offline regressions only: never loaded by a production Agent run."""
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from src.budget import CaseBudget, Ledger
from src.common import AgentError, digest
from src.context_manager import ContextManager
from src.controller import SYSTEM
from src.diagnosis import Diagnosis
from src.policy_guard import inventory
from src.providers import Provider
from src.repair_workflow import RepairWorkflow
from src.request_planner import RequestPlanner
from src.case_loader import Workspace
from src.source_tools import SourceTools
from src.tests import test_runtime as runtime_fixture
from src.tool_registry import specs

FIXTURE = Path(__file__).parent / 'fixtures/postcommit-native-actions.json'


def objects(value):
    if isinstance(value, dict):
        yield value
        for nested in value.values():
            yield from objects(nested)
    elif isinstance(value, list):
        for nested in value:
            yield from objects(nested)


def tool_names(body):
    return [tool.get('name') or tool.get('function', {}).get('name')
            for tool in json.loads(body)['tools']]


class PostCommitContextTests(unittest.TestCase):
    def setUp(self):
        self.fixture = runtime_fixture.RuntimeTests('runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.file.unlink()  # Owned disposable fixture only.
        self.fixture.file = self.fixture.root/'work/repo/input/probe.txt'
        self.fixture.file.write_bytes(b'before\n')
        (self.fixture.root/'input/initial-build.log').write_text(
            'probe.txt:1: error: migration label before is obsolete; use after. '
            'Synthetic communication only, no build.\n', encoding='utf-8')
        self.original = json.loads(FIXTURE.read_text(encoding='utf-8'))
        self.assertTrue(self.original['test_only'])
        self.assertEqual(len(self.original['actions']), 6)
        self.contexts = []

    def replay(self):
        script = []
        for item in self.original['actions']:
            envelope = deepcopy(item['native_response'])
            # Known fixture usage avoids unknown reservations changing this
            # deterministic regression. These are not real model usage records.
            envelope['usage'] = {'input_tokens':30, 'output_tokens':20}
            script.append({'raw_envelope':envelope})
        original_rebuild = ContextManager.rebuild
        original_plan = RequestPlanner.plan
        def level2(context, level, budget):
            return original_rebuild(context, 2, budget)
        def capture(planner, provider, prompt, context, budget, ledger, **kwargs):
            plan = original_plan(planner, provider, prompt, context, budget, ledger, **kwargs)
            self.contexts.append((deepcopy(context), deepcopy(kwargs['workflow']), deepcopy(budget)))
            return plan
        with patch.object(ContextManager, 'rebuild', level2), patch.object(RequestPlanner, 'plan', capture):
            report, provider, ledger = self.fixture.run_script(script,
                protocol_profile='deepseek', max_attempts=6, max_output=4096, rag_enabled=False)
        self.assertEqual(len(provider.bodies), 6)
        self.assertEqual(ledger.summary()['attempts'], 6)
        self.assertEqual(self.fixture.file.read_bytes(), b'after\n')
        self.assertEqual(report['termination']['kind'], 'model_finished')
        audit = json.loads((self.fixture.output/'history.json').read_text(encoding='utf-8'))
        paired = [json.loads(item['output']) for item in audit if item.get('type')=='function_call_output']
        commits = [receipt for receipt in paired if receipt.get('status')=='committed']
        self.assertEqual(len(commits), 1)
        self.assertEqual(report['candidate']['modified_paths'], ['input/probe.txt'])
        self.assertEqual(report['candidate']['verification_status'], 'unverified')
        return report, provider, commits[0], paired

    def test_finish_preserves_current_committed_proof_and_rejection_tool_provenance(self):
        report, provider, committed, paired = self.replay()
        final = json.loads(provider.histories[-1][0]['content'])
        self.assertEqual(tool_names(provider.bodies[-1]), ['finish'])
        self.assertEqual(final['budget']['allowed_tools'], ['finish'])
        self.assertEqual(report['requests'][-1]['reserved_tokens'], len(provider.bodies[-1])+512+provider.output_limits[-1])
        self.assertLessEqual(report['requests'][-1]['reserved_tokens'], report['requests'][-1]['remaining_tokens_before'])
        self.assertTrue(any(x.get('error_code')=='candidate_original_not_model_visible' for x in paired))
        self.assertFalse(self.contexts[-1][1].pending_recovery)
        missing = []
        if not any(x.get('transaction_id')==committed['transaction_id'] and x.get('status')=='committed'
                and x.get('candidate_sha256')==report['candidate']['candidate_sha256'] for x in objects(final)):
            missing.append('Current finish wire discarded the actual committed transaction proof')
        refusals = [x for x in objects(final) if x.get('error_code')=='candidate_original_not_model_visible']
        if not any(x.get('tool',x.get('action',x.get('tool_name')))=='record_diagnosis' for x in refusals):
            missing.append('Current finish refusal does not identify record_diagnosis as its tool')
        self.assertFalse(missing, '; '.join(missing))

    def test_postcommit_wire_closes_unnecessary_evidence_tools_and_keeps_consistency_read(self):
        _, provider, _, paired = self.replay()
        context, workflow, _ = self.contexts[3]
        self.assertFalse(workflow.pending_recovery)
        self.assertFalse(any(gap.get('status') in ('open','still_open') for gap in workflow.gaps))
        self.assertEqual(context.candidate['modified_paths'], ['input/probe.txt'])
        scope = tool_names(provider.bodies[3])
        self.assertIn('read_file', scope)
        self.assertIn('finish', scope)
        self.assertTrue(any(x.get('ok') and x.get('path')=='input/probe.txt'
            and x.get('sha256')==digest(b'after\n') for x in paired))
        self.assertNotIn('read_log_window', scope,
            'No open log gap or real source recovery exists, yet postcommit wire restores unnecessary log reads')
        self.assertTrue(set(scope).issubset({'read_file','record_diagnosis','apply_edits','finish'}))

    def test_recovery_missing_original_partial_plan_and_last_call_remain_safe(self):
        _, provider, _, _ = self.replay()
        captured_context, captured_workflow, _ = self.contexts[4]
        # The current after bytes were actually read through the controller.
        self.assertEqual(captured_context.sources['input/probe.txt']['sha256'], digest(b'after\n'))
        plain = Provider('https://offline.invalid/v1','offline-key','offline-model',provider_id='deepseek',
            protocol='responses',mode='native',parameters={},tool_specs=specs())
        ledger = Ledger(self.fixture.root/'output/safe-control-ledger.json')
        def plan(context,workflow,remaining=5):
            workflow.before_request(context,CaseBudget().summary(),remaining)
            return RequestPlanner(4096).plan(plain,SYSTEM,context,CaseBudget(),ledger,
                stage='case1',input_price=2,output_price=8,
                pricing_basis='offline fixture',remaining_calls=remaining,workflow=workflow)
        # Introduce a true source recovery receipt through native parsing and
        # observe; it is a fixture source-version failure, not a rejected schema.
        context, workflow = deepcopy(captured_context), deepcopy(captured_workflow)
        decision = {'action':'apply_edits','edits':[{'kind':'edit','path':'input/probe.txt',
            'expected_sha256':digest(b'before\n'),'old_text':'before','new_text':'after','reason':'Observed old source'}]}
        batch = plain.parse({'status':'completed','output':[{'type':'function_call','call_id':'control-recovery',
            'name':'apply_edits','arguments':json.dumps({k:v for k,v in decision.items() if k!='action'})}]})
        self.assertIsNone(batch.error)
        receipt = {'ok':False,'error':'tool_failure','error_code':'source_version_mismatch',
            'reason':'source_version_mismatch','source_recovery_required':True,'rejection_category':'source'}
        shown, novelty = context.observe('apply_edits',batch.calls[0].decision,receipt)
        workflow.observe(batch.calls[0].decision,shown,novelty,7,CaseBudget().summary(),context)
        context.append(plain,batch,[receipt],[shown])
        self.assertIn('input/probe.txt',workflow.pending_recovery)
        safe = plan(context,workflow)
        self.assertIn('read_file', tool_names(safe.body))
        # Last request overrides even genuine pending source recovery.
        final = plan(context,workflow,1)
        self.assertEqual(tool_names(final.body), ['finish'])
        self.assertEqual(final.allowed_tools, ('finish',))
        self.assertIsNone(final.code)
        final_facts = json.loads(final.history[0]['content'])
        self.assertEqual(final_facts['repair_workflow']['pending_recovery'], ['input/probe.txt'])
        self.assertFalse(context.visible)
        pressure = CaseBudget(max_calls=2)
        required = final.metrics['reserved_tokens'] + 256
        spent = pressure.reserve(1,1)
        pressure.settle(spent,usage={'input_tokens':80000-required,'output_tokens':0})
        tight = RequestPlanner(4096).plan(plain,SYSTEM,deepcopy(context),pressure,ledger,
            stage='case1',input_price=2,output_price=8,pricing_basis='offline fixture',
            remaining_calls=1,workflow=deepcopy(workflow))
        self.assertIsNone(tight.code)
        self.assertEqual(tool_names(tight.body),['finish'])
        self.assertEqual(tight.max_output,512)
        self.assertEqual(tight.metrics['reserved_tokens'],len(tight.body)+512+tight.max_output)
        self.assertLessEqual(tight.metrics['reserved_tokens'],pressure.summary()['remaining_tokens'])
        self.assertEqual(pressure.summary()['token_limit'],80000)
        # A two-target plan is future work, not a completed transaction. Dropping
        # necessary current original text must reopen read_file, never an edit.
        context, workflow = deepcopy(captured_context), deepcopy(captured_workflow)
        second = self.fixture.root/'work/repo/input/peer.txt'
        second.write_bytes(b'partner\n')
        context.sync({p:x['sha256'] for p,x in inventory(self.fixture.root/'work/repo','input').items()})
        sources = SourceTools(Workspace.load(self.fixture.root,development=False),
            self.fixture.root/'output/safe-source-state')
        def observe(name,args,receipt):
            batch = plain.parse({'status':'completed','output':[{'type':'function_call',
                'call_id':'control-'+name,'name':name,'arguments':json.dumps(args)}]})
            self.assertIsNone(batch.error)
            decision = batch.calls[0].decision
            shown,novelty = context.observe(name,decision,receipt)
            workflow.observe(decision,shown,novelty,8,CaseBudget().summary(),context)
            context.append(plain,batch,[receipt],[shown])
        observe('read_file',{'path':'input/peer.txt'}, {'ok':True,**sources.read_file('input/peer.txt')})
        data = {'stage':'compile','log_lines':[1],'hypothesis':'Observed labels require a coordinated local candidate.',
            'hypothesis_status':'supported','supporting_evidence':['Line 1 rejects the obsolete label.'],
            'opposing_evidence':[],'missing_information':['Independent target validation'],
            'source_evidence':[{'path':'input/probe.txt','sha256':digest(b'after\n')},
                {'path':'input/peer.txt','sha256':digest(b'partner\n')}],
            'next_step':'Apply a justified two-file candidate or finish unverified.','next_action':'candidate',
            'candidate_plan':{'changes':[{'path':'input/probe.txt','sha256':digest(b'after\n'),
                    'old_text':'after','mechanism':'The observed label participates in the selected interface.'},
                {'path':'input/peer.txt','sha256':digest(b'partner\n'),'old_text':'partner',
                    'mechanism':'The current peer must use the same selected interface.'}],
                'behavior_change':'Coordinate the current labels.','expected_effect':'Preserve a consistent interface.',
                'risks':'Unverified independent build.','unresolved':['Independent target build']}}
        parsed = plain.parse({'status':'completed','output':[{'type':'function_call','call_id':'control-plan',
            'name':'record_diagnosis','arguments':json.dumps({'diagnosis':data})}]})
        self.assertIsNone(parsed.error)
        context.rebuild(2,{'remaining_calls':5,'context_history_byte_limit':12000})
        context.require_visible_diagnosis(data)
        record = Diagnosis({'total_lines':1},{}).record(parsed.calls[0].decision['diagnosis'],context.current_versions)
        workflow.record(record,context)
        observe('record_diagnosis',{'diagnosis':data},{'ok':True,**record})
        self.assertEqual(len(workflow.plan['changes']),2)
        context.sources['input/peer.txt']['fragments'] = []
        context.visible.pop('input/peer.txt',None)
        context.groups = []  # Omitted native history; the full audit is intact.
        safe = plan(context,workflow)
        self.assertIn('read_file',tool_names(safe.body))
        with self.assertRaises(AgentError):
            context.require_visible_edit([{'kind':'edit','path':'input/peer.txt',
                'expected_sha256':digest(b'partner\n'),'old_text':'partner'}])
        # An actual temporary disk version change is another future read need.
        second.write_bytes(b'new partner\n')
        context.sync({p:x['sha256'] for p,x in inventory(self.fixture.root/'work/repo','input').items()})
        safe = plan(context,workflow)
        self.assertIn('read_file',tool_names(safe.body))
        self.assertEqual(context.current_versions['input/peer.txt'],digest(b'new partner\n'))
        self.assertEqual(context.diagnosis['status'],'stale_after_source_change')
        self.assertEqual(tool_names(plan(context,workflow,1).body),['finish'])


if __name__=='__main__':
    unittest.main()
