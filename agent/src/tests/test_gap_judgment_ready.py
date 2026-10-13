"""One real novel source discriminator may expose a lawful inline candidate.

Offline synthetic native actions only; never production repair instructions.
"""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from src.budget import CaseBudget, Ledger
from src.common import AgentError, digest
from src.context_manager import ContextManager
from src.controller import SYSTEM
from src.request_planner import RequestPlanner
from src.tests import test_gap_judgment_scope as gap_fixture


class GapJudgmentReadyTests(unittest.TestCase):
    def setUp(self):
        self.harness=gap_fixture.GapJudgmentScopeTests('runTest')
        self.addCleanup(self.harness.doCleanups)

    def source_gap(self,name,large=False,legacy_reference=False):
        fixture=self.harness.fixture()
        fixture.file.unlink()
        fixture.file=fixture.root/'work/repo/input'/name
        prefix=b'/* observed prefix */\n'.ljust(32,b' ')
        tail=(b'/* optional text */\n'+b'x'*11940+b'\n') if large else b''
        body=prefix+tail+b'int selected = 1;\n'
        fixture.file.write_bytes(body)
        (fixture.root/'input/initial-build.log').write_text(name+':1: error: selected declaration unavailable\n',encoding='utf-8')
        path='input/'+name
        diagnosis={'stage':'compile','log_lines':[1],'hypothesis':'The observed prefix requires the exact current tail.',
            'supporting_evidence':['Log line 1 identifies the current source.'],'opposing_evidence':[],
            'missing_information':['The current tail.'],'next_step':'Read this registered tail, then update the judgment.',
            'source_evidence':[{'path':path,'sha256':digest(body),'offset':0,'end_offset':32}],
            'hypothesis_status':'suspected','next_action':'fill_gap',
            'gaps':[{'id':'G-tail','question':'Which declaration occurs in the exact current tail?',
                'target':{'tool':'read_file','path':path,'offset':32,'limit':len(body)-32},
                'expected_discriminator':'The actual current original declaration.','status':'open'}]}
        if legacy_reference:
            diagnosis['source_evidence'][0].pop('offset')
            diagnosis['source_evidence'][0].pop('end_offset')
        first={'action':'read_file','path':path,'offset':0,'limit':32}
        read={'action':'read_file','path':path,'offset':32,'limit':len(body)-32,
            'evidence':{'gap_id':'G-tail','reason':'Read only the accepted exact current source target.'}}
        candidate=deepcopy(diagnosis)
        candidate.update(next_action='candidate',next_step='Apply the supported local candidate, then finish unverified.',
            missing_information=['Independent target validation.'])
        candidate['source_evidence']=[{'path':path,'sha256':digest(body),'offset':0,'end_offset':len(body)}]
        candidate['gaps'][0].update(status='answered',resolution='The exact observed tail contains selected = 1.')
        candidate['candidate_plan']={'changes':[{'path':path,'sha256':digest(body),'old_text':'selected = 1',
                'mechanism':'The observed local declaration selects the local value.'}],
            'behavior_change':'Change one local declaration.','expected_effect':'Use the proposed local value.',
            'risks':'Independent target validation is unverified.','unresolved':['Independent target build']}
        edit={'action':'apply_edits','diagnosis':candidate,'edits':[{'kind':'edit','path':path,
            'expected_sha256':digest(body),'old_text':'selected = 1','new_text':'selected = 2',
            'reason':'Synthetic bounded proposal from the actual observed original.'}]}
        return fixture,path,body,diagnosis,first,read,edit

    def native(self,fixture,script,label,**options):
        return self.harness.run_native(fixture,script,evidence_name=self._testMethodName+'-'+label,**options)

    def test_one_novel_complete_source_gap_allows_inline_edit_and_independent_finish(self):
        for name in ('portable_driver.c','renamed_contract.rules'):
            with self.subTest(name=name):
                fixture,path,body,diagnosis,first,read,edit=self.source_gap(name)
                report,provider,receipts,captures=self.native(fixture,[first,
                    {'action':'record_diagnosis','diagnosis':diagnosis},read,edit,
                    {'action':'finish','message':'Current candidate state is recorded; independent target validation remains unverified.'}],
                    name,max_attempts=5)
                context,workflow,plan=captures[3]
                self.assertEqual(workflow.reads_since_diagnosis,1)
                self.assertTrue(workflow.gap_observations['G-tail']['new_evidence'])
                self.assertEqual(workflow.gap_observations['G-tail']['source_versions'],{})
                self.assertEqual(workflow.gaps[0]['status'],'open')
                self.assertEqual(set(gap_fixture.names(provider.bodies[3])),{'record_diagnosis','apply_edits','finish'})
                facts=json.loads(provider.histories[3][0]['content'])
                self.assertEqual(facts['budget']['allowed_tools'],['record_diagnosis','apply_edits','finish'])
                self.assertEqual(facts['repair_workflow']['expected_next_actions'],facts['budget']['allowed_tools'])
                self.assertEqual(plan.metrics['request_scope_reason'],'gap_judgment_ready')
                self.assertEqual(facts['budget']['request_scope_reason'],'gap_judgment_ready')
                self.assertEqual(facts['sources'][path]['model_visible_ranges'],[[0,len(body)]])
                self.assertTrue(receipts['call4_0']['ok'])
                self.assertEqual(receipts['call4_0']['status'],'committed')
                self.assertEqual(fixture.file.read_bytes(),body.replace(b'selected = 1',b'selected = 2'))
                self.assertEqual(report['candidate']['modified_paths'],[path])
                self.assertTrue(receipts['call5_0']['finished'])
                self.assertEqual(gap_fixture.names(provider.bodies[-1]),['finish'])

    def test_cached_gap_does_not_become_novel_ready_judgment(self):
        fixture=self.harness.fixture()
        diagnosis=self.harness.diagnosis(fixture,8192)
        read={'action':'read_file','path':'input/main.c','offset':0,'limit':8192,
            'evidence':{'gap_id':'G-current','reason':'Read the accepted current source target.'}}
        _,provider,receipts,captures=self.native(fixture,[
            {'action':'read_file','path':'input/main.c'},
            {'action':'record_diagnosis','diagnosis':diagnosis},read,read,
            {'action':'finish','message':'Only repeated original observations; no candidate applied.'}],
            'cached-repeat',max_attempts=5)
        self.assertTrue(receipts['call3_0']['ok'])
        self.assertTrue(captures[3][0].last_receipts[0]['cached'])
        self.assertFalse(captures[3][1].gap_observations['G-current']['new_evidence'])
        self.assertEqual(gap_fixture.names(provider.bodies[3]),['read_file','record_diagnosis','finish'])
        self.assertEqual(captures[3][2].metrics['request_scope_reason'],'gap_evidence')
        self.assertTrue(receipts['call4_0']['ok'])

    def test_unread_other_gap_and_compressed_target_still_allow_real_reads(self):
        fixture,path,_,diagnosis,first,read,_=self.source_gap('peer_origin.c')
        second=fixture.root/'work/repo/input/other_origin.c'
        second.write_bytes(b'int peer = 1;\n')
        diagnosis['gaps'].append({'id':'G-peer','question':'Which current peer declaration appears?',
            'target':{'tool':'read_file','path':'input/other_origin.c','offset':0,'limit':14},
            'expected_discriminator':'The actual current peer declaration.','status':'open'})
        _,provider,receipts,captures=self.native(fixture,[first,
            {'action':'record_diagnosis','diagnosis':diagnosis},read,
            {'action':'read_file','path':'input/other_origin.c','offset':0,'limit':14,
                'evidence':{'gap_id':'G-peer','reason':'Read this unobserved exact accepted peer target.'}},
            {'action':'finish','message':'Registered source observations preserved; no candidate applied.'}],
            'unread-other-gap',max_attempts=5)
        self.assertEqual(captures[3][1].reads_since_diagnosis,1)
        self.assertIn('read_file',gap_fixture.names(provider.bodies[3]))
        self.assertEqual(captures[3][2].metrics['request_scope_reason'],'gap_evidence')
        self.assertTrue(receipts['call4_0']['ok'])
        fixture,path,body,diagnosis,first,read,edit=self.source_gap('omitted_original.c',large=True)
        original_rebuild=ContextManager.rebuild
        lost_original=[]
        def missing_private_original(context,level,budget):
            if not lost_original and context.workflow.get('gap_observations',{}).get('G-tail'):
                # Simulate actual private-cache loss, not optional compression.
                # Preserve true observation/SHA metadata and immutable audit;
                # remove both current original representations before planning.
                state=context.sources[path]
                lost_original.append(deepcopy(state))
                state['fragments']=[piece for piece in state['fragments'] if piece['offset']==0]
                context.groups=[]
                context.visible.pop(path,None)
            return original_rebuild(context,level,budget)
        with patch.object(ContextManager,'rebuild',missing_private_original):
            _,provider,receipts,captures=self.native(fixture,[first,
                {'action':'record_diagnosis','diagnosis':diagnosis},read,read,
                {'action':'finish','message':'Observed original ranges retained; no candidate applied.'}],
                'omitted-original',max_attempts=5,context_bytes=5200)
        self.assertEqual(len(lost_original),1)
        self.assertTrue(any(piece['offset']==32 and piece['content']==body[32:].decode()
            for piece in lost_original[0]['fragments']))
        context=captures[3][0]
        self.assertEqual(context.sources[path]['observed_ranges'],[[0,len(body)]])
        self.assertEqual(context.sources[path]['sha256'],digest(body))
        self.assertIn('read_file',gap_fixture.names(provider.bodies[3]))
        self.assertEqual(captures[3][2].metrics['request_scope_reason'],'gap_evidence')
        self.assertEqual(context.visible[path][0]['content'],body[:32].decode())
        missing_source=json.loads(provider.histories[3][0]['content'])['sources'][path]
        self.assertEqual(missing_source['observed_ranges'],[[0,len(body)]])
        self.assertEqual(missing_source['model_visible_ranges'],[[0,32]])
        self.assertTrue(all(piece['end_offset']<=32 for piece in missing_source['fragments']))
        self.assertFalse(captures[3][1].redundant_candidate_read(read,context))
        with self.assertRaises(AgentError):context.require_visible_edit(edit['edits'])
        self.assertTrue(receipts['call4_0']['ok'])
        self.assertEqual(receipts['call4_0']['content'],body[32:].decode())
        self.assertTrue(captures[4][0].last_receipts[0]['rehydration'])

    def test_observed_current_large_gap_original_survives_and_blocks_redundant_read(self):
        fixture,path,body,diagnosis,first,read,edit=self.source_gap('protected_original.c',large=True)
        report,provider,receipts,captures=self.native(fixture,[first,
            {'action':'record_diagnosis','diagnosis':diagnosis},read,read,
            {'action':'finish','message':'Observed original retained; no candidate applied.'}],
            'protected-original',max_attempts=5,context_bytes=5200)
        context,workflow,plan=captures[3]
        self.assertTrue(receipts['call3_0']['ok'])
        self.assertEqual(receipts['call3_0']['content'],body[32:].decode())
        self.assertEqual(context.sources[path]['sha256'],digest(body))
        self.assertEqual(context.sources[path]['observed_ranges'],[[0,len(body)]])
        self.assertEqual(context.visible[path],[{'offset':0,'end_offset':len(body),'content':body.decode()}])
        context.require_visible_edit(edit['edits'])
        self.assertEqual(gap_fixture.names(provider.bodies[3]),['record_diagnosis','apply_edits','finish'])
        self.assertEqual(plan.metrics['request_scope_reason'],'gap_judgment_ready')
        facts=json.loads(provider.histories[3][0]['content'])
        self.assertEqual(facts['sources'][path]['sha256'],digest(body))
        self.assertEqual(facts['sources'][path]['model_visible_ranges'],[[0,len(body)]])
        self.assertEqual(''.join(piece['content'] for piece in facts['sources'][path]['fragments']),body.decode())
        self.assertEqual(facts['budget']['allowed_tools'],gap_fixture.names(provider.bodies[3]))
        self.assertEqual(facts['repair_workflow']['expected_next_actions'],facts['budget']['allowed_tools'])
        self.assertTrue(workflow.redundant_candidate_read(read,context))
        self.assertFalse(receipts['call4_0']['ok'])
        self.assertEqual(receipts['call4_0']['error_code'],'tool_not_available_in_request')
        self.assertEqual(workflow.reads_since_diagnosis,1)
        self.assertEqual(workflow.gaps[0]['status'],'open')
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertEqual(fixture.file.read_bytes(),body)

    def test_hash_body_logs_recovery_latch_and_last_finish_are_not_bypassed(self):
        fixture,path,body,diagnosis,first,read,_=self.source_gap('safety_origin.c',legacy_reference=True)
        _,provider,_,captures=self.native(fixture,[first,
            {'action':'record_diagnosis','diagnosis':diagnosis},read,
            {'action':'finish','message':'Current observations retained; no candidate applied.'}],
            'safe-snapshot',max_attempts=8)
        original_context,original_workflow,_=captures[3]
        ledger=Ledger(fixture.root/'output/isolated-scope-controls.json')
        def plan(context,workflow,remaining=5):
            workflow.before_request(context,CaseBudget().summary(),remaining)
            return RequestPlanner(4096).plan(provider,SYSTEM,context,CaseBudget(),ledger,
                stage='case1',input_price=2,output_price=8,pricing_basis='offline synthetic controls',
                remaining_calls=remaining,workflow=workflow)
        def check(context,workflow):
            result=plan(context,workflow)
            self.assertIsNone(result.code)
            self.assertIn('read_file',gap_fixture.names(result.body))
            self.assertNotEqual(result.metrics.get('request_scope_reason'),'gap_judgment_ready')
            return result
        context,workflow=deepcopy(original_context),deepcopy(original_workflow)
        context.sync({path:digest(b'current source version changed\n')})
        check(context,workflow)
        self.assertEqual(context.diagnosis['status'],'stale_after_source_change')
        context,workflow=deepcopy(original_context),deepcopy(original_workflow)
        context.sources[path]['fragments']=[]
        context.visible.clear()
        context.groups=[]
        check(context,workflow)
        self.assertEqual(context.sources[path]['sha256'],digest(body))
        context,workflow=deepcopy(original_context),deepcopy(original_workflow)
        context.sources[path]['fragments']=[piece for piece in context.sources[path]['fragments'] if piece['offset']==32]
        context.visible.clear()
        context.groups=[]
        check(context,workflow)
        # The gap tail remains actually visible, but a legacy accepted file
        # reference cannot silently lose its previously observed prefix.
        self.assertTrue(workflow.redundant_candidate_read(workflow.gaps[0]['target'],context))
        context.require_visible_diagnosis(context.diagnosis)
        self.assertEqual(context.sources[path]['observed_ranges'],[[0,len(body)]])
        context,workflow=deepcopy(original_context),deepcopy(original_workflow)
        context.log_windows.clear()
        context.initial['failure_summary']['candidates']=[]
        context.groups=[]
        check(context,workflow)
        self.assertFalse(context.visible_log_lines)
        context,workflow=deepcopy(original_context),deepcopy(original_workflow)
        workflow.pending_recovery.add(path)
        check(context,workflow)
        self.assertEqual(workflow.pending_recovery,{path})
        context,workflow=deepcopy(original_context),deepcopy(original_workflow)
        workflow.edit_failures['retained-patch']={'attempts':2,'rejections':{'latched-transaction':2},
            'transaction_rejection':'latched-transaction'}
        check(context,workflow)
        self.assertEqual(workflow.edit_failures['retained-patch']['transaction_rejection'],'latched-transaction')
        context,workflow=deepcopy(original_context),deepcopy(original_workflow)
        result=plan(context,workflow,1)
        self.assertIsNone(result.code)
        self.assertEqual(gap_fixture.names(result.body),['finish'])
        self.assertEqual(result.allowed_tools,('finish',))
        facts=json.loads(result.history[0]['content'])
        self.assertEqual(facts['budget']['finalize_reason'],'last_call')
        self.assertEqual(facts['repair_workflow']['gaps'][0]['status'],'open')


if __name__=='__main__':unittest.main()
