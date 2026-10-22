import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from src.source_tools import SourceTools
from src.common import digest
from src.tests import test_direct_controller as fixture


class Context058Tests(unittest.TestCase):
    setUp=fixture.DirectTests.setUp
    run_script=fixture.DirectTests.run_script
    edit=fixture.DirectTests.edit

    def context(self):
        self.assertIsNotNone(importlib.util.find_spec('src.evidence_context'),'evidence projection missing')
        from src.evidence_context import EvidenceContext
        return EvidenceContext({'allowed_prefix':'input','failure_summary':{'candidates':[{'line':1,'text':'error: wrong value'}]}})

    def test_repeated_overlapping_pages_merge_without_losing_exact_source(self):
        c=self.context();h=digest(b'abcdefghij')
        for start,text in [(0,'abcdef'),(2,'cdefgh'),(5,'fghij')]:
            c.observe('read_file',{'ok':True,'path':'input/a.c','sha256':h,'offset':start,'content':text})
        history,visible,stats=c.project(10000,recent_groups=0)
        data=json.loads(history[0]['content'])
        self.assertEqual(data['source_evidence'][0]['content'],'abcdefghij')
        self.assertEqual(len(visible),1)

    def test_new_version_does_not_expose_old_source_as_current(self):
        c=self.context()
        c.observe('read_file',{'ok':True,'path':'input/a.c','sha256':digest(b'old'),'offset':0,'content':'old'})
        c.invalidate(['input/a.c'])
        c.observe('read_lines',{'ok':True,'path':'input/a.c','sha256':digest(b'new'),'offset':0,'content':'new'})
        history,visible,stats=c.project(10000,recent_groups=0)
        self.assertNotIn('old',json.dumps(json.loads(history[0]['content'])['source_evidence']))
        self.assertEqual(visible[0]['sha256'],digest(b'new'))

    def test_projection_keeps_complete_tool_groups_and_omitted_ranges_lose_authority(self):
        c=self.context()
        tools=SourceTools(self.root/'work/repo',self.root/'output/state')
        r=tools.read_file('input/value.c')
        c.observe('read_file',{'ok':True,**r})
        group=[{'type':'function_call','call_id':'a','name':'read_file','arguments':'{}'},
               {'type':'function_call_output','call_id':'a','output':json.dumps(r)}]
        c.append_group(group,[r])
        history,visible,stats=c.project(10000,recent_groups=1)
        self.assertEqual([x['call_id'] for x in history if x.get('type')=='function_call'],['a'])
        self.assertEqual([x['call_id'] for x in history if x.get('type')=='function_call_output'],['a'])
        c.restrict_observations(tools,[])
        self.assertFalse(tools._observed)

    def test_formal_run_compacts_history_retains_full_audit_and_applies_current_read_edit(self):
        self.file.write_bytes(b'/* '+'x'.encode()*8000+b' */\nint value = 1;\n')
        # Repeated independent source reads would otherwise resend the entire transcript.
        script=[{'action':'read_file','path':'input/value.c','limit':12000} for _ in range(4)]
        script += [{'action':'read_lines','path':'input/value.c','start':2,'count':1},
                   self.edit(version=digest(self.file.read_bytes())),{'action':'finish'}]
        report,p,_=self.run_script(script,context_bytes=12000)
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertIn(b'value = 2',self.file.read_bytes())
        self.assertGreater(report['context']['rebuilds'],0)
        self.assertGreater(len(json.loads((self.root/'output/runtime/history.json').read_text(encoding='utf-8'))),len(json.loads(p.bodies[-1])['input']))

    def test_new_tools_reachable_and_build_feedback_remains_unavailable(self):
        report,_,_=self.run_script([{'action':'locate_source','reference':'value.c:1'},
            {'action':'inspect_build'},{'action':'inspect_impact'},{'action':'inspect_errors','offset':0,'limit':5},
            {'action':'finish'}])
        self.assertTrue(all(r['ok'] for r in report['tool_results']))
        self.assertFalse(report['build_feedback_available'])

    def test_checkpoint_resumes_observed_evidence_after_transport_failure(self):
        from src.providers import TransportError
        report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},
            TransportError('model_http_401','authentication',False)])
        self.assertEqual(report['termination']['kind'],'transport_error')
        report,_,_=self.run_script([self.edit(),{'action':'finish'}],resume=True)
        self.assertTrue(report['recovery']['resumed'])
        self.assertIn(b'value = 2',self.file.read_bytes())

    def test_checkpoint_rejects_changed_audit(self):
        from src.common import AgentError
        self.run_script([{'action':'read_file','path':'input/value.c'},{'action':'finish'}])
        p=self.root/'output/runtime/history.json';p.write_text('[]')
        with self.assertRaisesRegex(AgentError,'checkpoint'):
            self.run_script([{'action':'finish'}],resume=True)

    def test_omitted_log_lines_can_be_read_again_after_projection(self):
        c=self.context()
        c.observe('read_log_window',{'text':'8: old detail\n9: next detail\n'})
        history,_,_=c.project(10000,recent_groups=0)
        self.assertTrue(hasattr(c,'visible_log_lines'),'projection log visibility missing')
        self.assertEqual(c.visible_log_lines(history),{8,9})
        # If raw lines are absent from this request, previous dedup must not hide them.
        self.assertEqual(c.visible_log_lines([{'role':'user','content':'{}'}]),set())

    def test_low_remaining_budget_reduces_output_reservation_before_stopping(self):
        from src.direct_controller import _prepare_with_budget_guidance,SYSTEM
        from src.providers import Provider
        from src.budget import CaseBudget
        # Small output is enough to finish; oversized fixed output must not stop it.
        p=Provider('https://api.deepseek.com','fixture','fixture',provider_id='deepseek',
            protocol='responses',mode='native',parameters={},tool_specs=[{'name':'finish','description':'Finish',
                'parameters':{'type':'object','properties':{},'additionalProperties':False}}])
        status={'remaining_tokens':2500,'remaining_calls':2,'remaining_seconds':100}
        b=CaseBudget(token_limit=2500,max_calls=2)
        from src.direct_controller import prepare_fitting_request
        body,output=prepare_fitting_request(p,'Repair current evidence.',[],status,4096,b,None)
        self.assertLess(output,4096)
        self.assertTrue(b.preview(len(body),output)['fits'])

    def test_reread_after_projection_recovers_from_unobserved_edit_rejections(self):
        from src.failure_memory import FailureMemory
        tools=SourceTools(self.root/'work/repo',self.root/'output/state')
        m=FailureMemory();receipt={'ok':True,**tools.read_file('input/value.c')}
        m.observe({'action':'read_file'},receipt)
        self.assertTrue(hasattr(m,'sync_visible'),'memory visibility synchronization missing')
        c=self.context();c.restrict_observations(tools,[]);m.sync_visible(tools._observed)
        decision=self.edit()
        for _ in range(2):m.observe(decision,{'ok':False,'error_code':'source_edit_range_unobserved','error':'unobserved'})
        receipt={'ok':True,**tools.read_file('input/value.c')}
        m.observe({'action':'read_file'},receipt)
        m.guard_edit(decision)

    def test_large_observed_range_is_projected_in_pieces_instead_of_all_or_nothing(self):
        c=self.context();text='abcdefghij'*4000
        c.observe('read_file',{'path':'input/a.c','sha256':digest(text.encode()),'offset':0,'content':text})
        history,visible,stats=c.project(10000,recent_groups=0)
        self.assertTrue(visible,'Large merged ranges must not make all previously read source disappear')
        self.assertLess(len(json.dumps(history).encode()),14000)

    def test_candidate_identity_survives_projection_and_stale_analysis_is_removed(self):
        c=self.context()
        c.observe('inspect_build',{'ok':True,'warnings':[{'kind':'old warning'}]})
        c.invalidate(['input/a.c'])
        self.assertTrue(hasattr(c,'set_candidate'))
        c.set_candidate({'candidate_sha256':'a'*64,'modified_paths':['input/a.c'],'diff':'-one\n+two'})
        history,_,_=c.project(10000,recent_groups=0)
        data=json.loads(history[0]['content'])
        self.assertEqual(data['candidate_state']['candidate_sha256'],'a'*64)
        self.assertNotIn('inspect_build',data['recent_findings'])

    def test_scalar_match_counts_are_not_search_hit_lists(self):
        for count in (0,1,2,None,False,'1',{'count':1}):
            with self.subTest(count=count):
                c=self.context()
                receipt={'ok':True,'path':'input/value.c','matches':count,'sha256':digest(b'new')}
                group=[{'type':'function_call','call_id':'edit','name':'edit_source','arguments':'{}'},
                       {'type':'function_call_output','call_id':'edit','output':json.dumps(receipt)}]
                c.append_group(group,[receipt])
                history,visible,_=c.project(10000,recent_groups=1)
                self.assertEqual(visible,[],'Match counts must not authorize unseen source')
                self.assertEqual([x['call_id'] for x in history if x.get('type')=='function_call_output'],['edit'])

    def test_projection_keeps_search_snippets_and_ignores_non_source_match_entries(self):
        c=self.context();version=digest(b'int value = 1;\n')
        ref={'path':'input/value.c','sha256':version,'offset':0,'text':'int value = 1;\n'}
        receipt={'ok':True,'matches':[ref,None,2,'metadata',{'ok':False,**ref}]}
        c.append_group([{'role':'tool','content':json.dumps(receipt)}],[receipt])
        _,visible,_=c.project(10000,recent_groups=1)
        self.assertEqual(len(visible),1)
        self.assertEqual(visible[0]['content'],'int value = 1;\n')

    def test_read_context_projection_retains_exact_source_for_following_edit(self):
        report,p,_=self.run_script([{'action':'read_context','path':'input/value.c','query':'value = 1'},
            self.edit(),{'action':'finish'}],context_bytes=30000)
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertGreater(report['context']['rebuilds'],0)
        self.assertIn(b'value = 2',self.file.read_bytes())
        outputs=[json.loads(item['output']) for item in json.loads(p.bodies[-1])['input']
                 if item.get('type')=='function_call_output']
        self.assertTrue(any(type(item.get('matches')) is int for item in outputs))


if __name__=='__main__':unittest.main()
