"""Native portable soft-forecast regressions; no model HTTP or builds."""
from copy import deepcopy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from src.budget import CaseBudget, Ledger
from src.common import BudgetError, digest
from src.context_manager import ContextManager
from src.controller import SYSTEM
from src.providers import Provider
from src.request_planner import RequestPlanner
from src.tests import test_runtime as runtime_fixture


def tools(body):
    return [t.get('name') or t['function']['name'] for t in json.loads(body)['tools']]


class GapSoftForecastPhaseTests(unittest.TestCase):
    def fixture(self, stem='portable_origin'):
        fixture=runtime_fixture.RuntimeTests('runTest')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.file.unlink()
        fixture.file=fixture.file.parent/(stem+'.c')
        original=b'int observed = 1;\n'
        fixture.file.write_bytes(original)
        (fixture.root/'input/initial-build.log').write_text(stem+'.c:1: error: observed interface unavailable\n',encoding='utf-8')
        origin='input/'+fixture.file.name
        gaps=[];reads=[]
        for number,suffix in enumerate(('peer.rules','renamed_driver.c'),1):
            path='input/'+stem+'_'+suffix
            (fixture.file.parent/Path(path).name).write_text('int discriminator_'+str(number)+' = 7;\n',encoding='utf-8')
            gap={'id':'G'+str(number),'question':'Which exact current declaration supplies the discriminator?',
                'target':{'tool':'read_file','path':path,'offset':0,'limit':100},
                'expected_discriminator':'The exact current original declaration.','status':'open'}
            gaps.append(gap)
            reads.append({'action':'read_file',**{k:v for k,v in gap['target'].items() if k!='tool'},
                'evidence':{'gap_id':gap['id'],'reason':'Read only this accepted exact current discriminator.'}})
        dx={'stage':'compile','log_lines':[1],'hypothesis':'The observed interface needs two current discriminators.',
            'supporting_evidence':['Log line 1 names the observed interface.'],'opposing_evidence':[],
            'missing_information':['Two exact current declarations.'],'next_step':'Read accepted gaps before revising judgment.',
            'source_evidence':[{'path':origin,'sha256':digest(original),'offset':0,'end_offset':len(original)}],
            'hypothesis_status':'suspected','next_action':'fill_gap','gaps':gaps}
        first={'action':'read_file','path':origin,'offset':0,'limit':len(original)}
        return fixture,origin,original,dx,first,reads

    def native(self, fixture, script, *, label, token_limit=80000):
        captures=[];envelopes=[]
        rebuild=ContextManager.rebuild;plan=RequestPlanner.plan;parse=Provider.parse
        def level2(context,level,budget):
            return rebuild(context,2,budget)
        def capture(planner,provider,prompt,context,budget,ledger,**options):
            result=plan(planner,provider,prompt,context,budget,ledger,**options)
            captures.append((deepcopy(context),deepcopy(options['workflow']),deepcopy(result)))
            return result
        def parsed(provider,envelope):
            result=parse(provider,envelope)
            envelopes.append({'envelope':deepcopy(envelope),'error':result.error,'pairable':result.pairable})
            return result
        budget=CaseBudget(token_limit=token_limit,state_path=fixture.root/'output/case-budget.json',
            clock=lambda:0,wall_clock=lambda:0)
        with patch.object(ContextManager,'rebuild',level2),patch.object(RequestPlanner,'plan',capture),patch.object(Provider,'parse',parsed):
            report,provider,ledger=fixture.run_script(script,protocol_profile='deepseek',max_attempts=None,
                case_budget_override=budget,max_output=4096,rag_enabled=False)
        history=json.loads((fixture.output/'history.json').read_text(encoding='utf-8'))
        receipts={x['call_id']:json.loads(x['output']) for x in history if x.get('type')=='function_call_output'}
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertEqual(ledger.summary()['attempts'],len(provider.bodies))
        self.assertEqual(budget.calls,len(provider.bodies))
        self.record(label,{'native_envelopes':envelopes,'wire':[json.loads(b) for b in provider.bodies],
            'metrics':[c[2].metrics for c in captures],'receipts':receipts,'report':report,'new_real_http':0,'target_full_builds':0})
        return report,provider,receipts,captures

    def record(self,label,data):
        out=os.environ.get('BUILD_BENCH_GAP_SOFT_EVIDENCE_DIR')
        if out:
            path=Path(out)/self._testMethodName
            path.mkdir(parents=True,exist_ok=True)
            (path/(label+'.json')).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')

    def accepted(self,stem='portable_origin',*,ready=False):
        f,path,body,dx,first,reads=self.fixture(stem)
        script=[first,{'action':'record_diagnosis','diagnosis':dx}]
        if ready:script.append(reads)
        script.append({'action':'finish','message':'Synthetic observations only; candidate and target remain unverified.'})
        report,provider,receipts,captures=self.native(f,script,label=stem+'-seed')
        self.assertTrue(receipts['call2_0']['ok'])
        self.assertEqual(report['candidate']['modified_paths'],[])
        context,workflow,_=captures[-1]
        return f,path,body,dx,first,reads,provider,context,workflow

    def probe(self,fixture,provider,context,workflow,budget,*,label,calls=None,fee=1,ledger=None):
        current,view=deepcopy(context),deepcopy(workflow)
        ledger=ledger or Ledger(fixture.root/'output'/('probe-'+label+'.json'),max_cny=fee,
            max_attempts=None,provider_limits=None,stage_limits=None)
        before=(budget.summary(),ledger.summary())
        pending={key:deepcopy(current.workflow[key]) for key in ('schema_correction','diagnosis_correction')
            if key in current.workflow}
        view.before_request(current,budget.summary(),calls)
        current.workflow.update(pending)  # Same private-marker reattachment as the formal controller.
        before_gap=deepcopy(view.gaps);before_reads=view.reads_since_diagnosis
        result=RequestPlanner(4096).plan(provider,SYSTEM,current,budget,ledger,stage='case1',
            input_price=2,output_price=8,pricing_basis='offline conservative fixture',remaining_calls=calls,workflow=view)
        after=(budget.summary(),ledger.summary())
        self.assertEqual(before,after,'Unsent drafts cannot reserve, charge or refund a request.')
        self.assertEqual(view.gaps,before_gap)
        self.assertEqual(view.reads_since_diagnosis,before_reads)
        if result.body is not None:
            facts=json.loads(result.history[0]['content'])
            self.assertEqual(result.metrics['body_sha256'],digest(result.body))
            self.assertEqual(result.metrics['reserved_tokens'],len(result.body)+512+result.max_output)
            self.assertEqual(tools(result.body),facts['budget'].get('allowed_tools') or facts['initial']['available_tools'])
            if result.allowed_tools:
                self.assertEqual(list(result.allowed_tools),facts['repair_workflow']['expected_next_actions'])
        self.record(label,{'body':json.loads(result.body) if result.body else None,'metrics':result.metrics,
            'workflow':view.state(),'budget_before':before[0],'budget_after':after[0],
            'ledger_before':before[1],'ledger_after':after[1],'new_real_http':0,'target_full_builds':0})
        return current,view,result

    @staticmethod
    def budget(limit=80000):
        return CaseBudget(token_limit=limit,clock=lambda:0)

    def pressure_limit(self,f,provider,context,workflow,label):
        _,_,plan=self.probe(f,provider,context,workflow,self.budget(),label=label+'-measure')
        return plan.metrics['planned_followup_reservation']['estimated_tokens']-128

    def test_soft_boundary_preserves_unread_registered_gap_stage_in_actual_wire(self):
        for stem in ('portable_lane','different_contract'):
            with self.subTest(stem=stem):
                f,path,body,dx,first,reads,p,c,w=self.accepted(stem)
                low=self.pressure_limit(f,p,c,w,stem)
                for label,limit in (('below',low),('above',low+256)):
                    current,workflow,plan=self.probe(f,p,c,w,self.budget(limit),label=stem+'-'+label)
                    future=plan.metrics['planned_followup_reservation']['estimated_tokens']
                    self.assertEqual(future>limit,label=='below')
                    self.assertIsNone(plan.code)
                    self.assertIsNone(plan.metrics['finalize_reason'])
                    self.assertEqual(plan.metrics['request_scope_reason'],'gap_evidence')
                    self.assertEqual(tools(plan.body),['read_file','record_diagnosis','finish'])
                    self.assertLessEqual(plan.metrics['finish_capacity']['normal_and_finish_reserved_tokens'],limit)
                    self.assertTrue(plan.metrics['finish_capacity']['normal_and_finish_fit_cost'])
                    self.assertEqual(current.diagnosis['next_action'],'fill_gap')
                    self.assertEqual(workflow.gap_observations,{})
                    self.assertEqual(workflow.pending_recovery,set())
                    self.assertEqual(workflow.phase,'fill_gap','Soft future prediction cannot replace a necessary accepted gap-read stage.')
                    facts=json.loads(plan.history[0]['content'])
                    self.assertEqual(facts['budget']['phase'],'fill_gap')
                    self.assertEqual(facts['repair_workflow']['workflow_phase'],'fill_gap')

    def test_pressure_native_read_executes_and_ready_judgment_remains_legal(self):
        f,path,body,dx,first,reads,p,c,w=self.accepted('native_current')
        low=self.pressure_limit(f,p,c,w,'native')
        # A new clean fixture uses the same portable paths and initial originals.
        f2,path2,body2,dx2,first2,reads2=self.fixture('native_current')
        report,p2,receipts,captures=self.native(f2,[first2,{'action':'record_diagnosis','diagnosis':dx2},reads2,
            {'action':'finish','message':'Independent native finish; no candidate or target-build claim.'}],
            label='actual-native-pressure',token_limit=low+100)
        self.assertTrue(receipts['call3_0']['ok'])
        self.assertTrue(receipts['call3_1']['ok'])
        self.assertTrue(receipts['call4_0']['finished'])
        self.assertEqual(captures[2][1].phase,'fill_gap')
        self.assertEqual(captures[2][2].metrics['request_scope_reason'],'gap_evidence')
        current,workflow,plan=captures[3]
        self.assertEqual(workflow.reads_since_diagnosis,1)
        self.assertEqual(set(workflow.gap_observations),{'G1','G2'})
        self.assertTrue(all(x['new_evidence'] for x in workflow.gap_observations.values()))
        self.assertEqual(plan.metrics['request_scope_reason'],'gap_judgment_ready')
        self.assertEqual(set(tools(plan.body)),{'record_diagnosis','apply_edits','finish'})
        for read in reads2:
            self.assertEqual(current.sources[read['path']]['sha256'],digest((f2.file.parent/Path(read['path']).name).read_bytes()))
            self.assertTrue(current.visible[read['path']])
        self.assertEqual(report['candidate']['modified_paths'],[])
        self.assertEqual(f2.file.read_bytes(),body2)

    def test_ready_or_exhausted_gap_keeps_checkpoint_convergence(self):
        f,path,body,dx,first,reads,p,c,w=self.accepted('ready_lane',ready=True)
        for status in ('ready','exhausted'):
            current,workflow=deepcopy(c),deepcopy(w)
            if status=='exhausted':workflow.reads_since_diagnosis=2
            low=self.pressure_limit(f,p,current,workflow,status)
            _,view,plan=self.probe(f,p,current,workflow,self.budget(low),label=status+'-pressure')
            self.assertIsNone(plan.code)
            self.assertEqual(view.phase,'diagnose')
            self.assertNotIn('read_file',tools(plan.body))
            self.assertEqual(plan.metrics['request_scope_reason'],'gap_judgment_'+('ready' if status=='ready' else 'required'))
            self.assertEqual(set(tools(plan.body)),{'record_diagnosis','apply_edits','finish'})
            self.assertEqual(view.reads_since_diagnosis,1 if status=='ready' else 2)

    def test_actual_missing_original_retains_read_stage_without_fake_visibility(self):
        f,path,body,dx,first,reads,p,c,w=self.accepted('missing_body',ready=True)
        missing=reads[1]['path']
        c.sources[missing]['fragments']=[]
        c.visible.pop(missing,None)
        c.groups=[]
        low=self.pressure_limit(f,p,c,w,'missing')
        current,view,plan=self.probe(f,p,c,w,self.budget(low),label='missing-pressure')
        self.assertEqual(plan.metrics['request_scope_reason'],'gap_evidence')
        self.assertIn('read_file',tools(plan.body))
        self.assertFalse(current.visible.get(missing))
        self.assertTrue(current.sources[missing]['observed_ranges'])
        self.assertEqual(view.phase,'fill_gap')
        self.assertEqual(view.gap_observations,w.gap_observations)

    def test_no_effective_gap_retains_original_soft_checkpoint(self):
        f,path,body,dx,first,reads=self.fixture('checkpoint_origin')
        report,p,receipts,captures=self.native(f,[first,{'action':'finish','message':'No accepted diagnosis or candidate.'}],label='locate-seed')
        c,w,_=captures[1]
        self.assertIsNone(w.active_diagnosis)
        low=self.pressure_limit(f,p,c,w,'locate')
        _,view,plan=self.probe(f,p,c,w,self.budget(low),label='locate-pressure')
        self.assertEqual(view.phase,'diagnose')
        self.assertEqual(plan.metrics['request_scope_reason'],'diagnosis_checkpoint')
        self.assertEqual(set(tools(plan.body)),{'record_diagnosis','apply_edits','finish'})
        self.assertFalse(report['candidate']['modified_paths'])

    def test_invalid_native_diagnosis_cannot_create_gap_or_bypass_three_tool_correction(self):
        f,path,body,dx,first,reads=self.fixture('invalid_contract')
        invalid=deepcopy(dx)
        invalid.update(next_action='candidate',gaps=[],candidate_plan={'changes':[{'path':path,'sha256':digest(body),
            'old_text':'observed = 1','mechanism':'Synthetic observed local value.'}],
            'behavior_change':'Change the local value.','expected_effect':'Use a new local value.',
            'risks':['invalid array type'],'unresolved':['Independent target validation']})
        report,p,receipts,captures=self.native(f,[first,{'action':'record_diagnosis','diagnosis':invalid},
            {'action':'finish','message':'Illegal schema refused; no candidate applied.'}],label='invalid-native')
        self.assertFalse(receipts['call2_0']['ok'])
        c,w,_=captures[2]
        self.assertFalse(w.gaps)
        self.assertFalse(w.pending_recovery)
        self.assertTrue(c.workflow['schema_correction'])
        _,view,plan=self.probe(f,p,c,w,self.budget(),label='invalid-correction')
        self.assertEqual(plan.metrics['request_scope_reason'],'diagnosis_schema_correction')
        self.assertEqual(set(tools(plan.body)),{'record_diagnosis','apply_edits','finish'})
        self.assertFalse(view.gaps)
        self.assertEqual(report['candidate']['modified_paths'],[])
        self.assertEqual(f.file.read_bytes(),body)

    def test_exact_capacity_last_call_unknown_fee_and_time_guards_remain(self):
        f,path,body,dx,first,reads,p,c,w=self.accepted('hard_budget')
        _,_,high=self.probe(f,p,c,w,self.budget(),label='hard-measure')
        small=high.metrics['finish_capacity']['finish_request_reserved_tokens']+2048
        b=self.budget(small+1512)
        unknown=b.reserve(300,700);b.settle(unknown,error='timeout')
        _,view,plan=self.probe(f,p,c,w,b,label='token-finish')
        self.assertEqual(plan.allowed_tools,('finish',))
        self.assertEqual(plan.metrics['finalize_reason'],'token_capacity')
        self.assertLessEqual(plan.metrics['reserved_tokens'],small)
        facts=json.loads(plan.history[0]['content'])
        self.assertEqual(facts['budget']['unknown_reserved_tokens'],1512)
        self.assertTrue(view.gaps)
        self.assertEqual(json.loads(plan.body)['tool_choice'],{'type':'function','name':'finish'})
        _,_,last=self.probe(f,p,c,w,self.budget(),label='last-call',calls=1)
        self.assertEqual(last.allowed_tools,('finish',))
        self.assertEqual(last.metrics['finalize_reason'],'last_call')
        _,_,unpaid=self.probe(f,p,c,w,self.budget(),label='unpaid',fee=.00001)
        self.assertIsNotNone(unpaid.code)
        self.assertIsNone(unpaid.body)
        clock=[0]
        expired=CaseBudget(seconds=1,clock=lambda:clock[0]);clock[0]=2
        with self.assertRaises(BudgetError):
            self.probe(f,p,c,w,expired,label='expired')

    def test_real_stale_source_recovery_is_not_replaced_by_gap_forecast(self):
        f,path,body,dx,first,reads=self.fixture('stale_source')
        stale={'action':'apply_edits','edits':[{'kind':'edit','path':path,'expected_sha256':'0'*64,
            'old_text':'observed = 1','new_text':'observed = 2','reason':'Current original hash must match.'}]}
        report,p,receipts,captures=self.native(f,[first,stale,{'action':'finish','message':'Stale source prevented editing.'}],label='stale-native')
        self.assertFalse(receipts['call2_0']['ok'])
        c,w,_=captures[2]
        self.assertIn(path,w.pending_recovery)
        self.assertTrue(w.edit_failures)
        _,view,plan=self.probe(f,p,c,w,self.budget(),label='stale-remaining')
        self.assertIn(path,view.pending_recovery)
        self.assertEqual(view.edit_failures,w.edit_failures)
        self.assertIn('read_file',tools(plan.body))
        self.assertNotEqual(plan.metrics['request_scope_reason'],'gap_evidence')
        _,final,last=self.probe(f,p,c,w,self.budget(),label='stale-last',calls=1)
        self.assertEqual(last.allowed_tools,('finish',))
        self.assertIn(path,final.pending_recovery)
        self.assertEqual(final.edit_failures,w.edit_failures)
        self.assertEqual(report['candidate']['modified_paths'],[])
        self.assertEqual(f.file.read_bytes(),body)


if __name__=='__main__':unittest.main()
