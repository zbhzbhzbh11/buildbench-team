"""Raw-first indexing and mixed selection use only synthetic observed bytes."""
from copy import deepcopy
import json
import unittest
from src.common import json_bytes
from src.common import digest
from src.evidence_context import EvidenceContext
from src.decision_projection import source_covered, native_log_keys
from src.tests.test_decision_evidence_selection import fixture, state


class ProjectionV2Tests(unittest.TestCase):
    def test_isolated_priority_without_joint_capacity_falls_back_to_raw_order(self):
        c,q,h,ids=self.active()
        observed=[]
        for path in ('input/early.c','input/counter.c'):
            text='a large observed definition '*100
            ref={'path':path,'sha256':digest(text.encode()),'offset':0,'content':text}
            c.observe('read_file',ref)
            observed.extend(q.observe('read_file',{},ref,
                {'issue_id':q.focus,'purpose':'Inspect actual full definition','association':'explicit'})['evidence_ids'])
        h.record(id=next(iter(h.items)),claim='A new interpretation',status='investigating',explanation='Uncertain',
                 support_ids=[observed[0],ids[-1]],counter_ids=[observed[1]])
        _,_,_,stats=self.project(c,q,h,2048)
        audit=stats['decision_selection']
        self.assertEqual(audit['priority_raw_bytes'],0)
        self.assertEqual(audit['fallback_reason'],'insufficient_joint_priority_capacity')

    def test_native_chat_log_pair_deduplicates_only_this_attempt_and_exact_text(self):
        scope='a'*64
        items=[{'role':'assistant','tool_calls':[{'id':'chatlog','type':'function',
            'function':{'name':'search_log','arguments':'{}'}}]},
            {'role':'tool','tool_call_id':'chatlog','content':json.dumps({'lines':[{'line':9,'text':'current error'}]})}]
        self.assertIn((scope,9,'current error',False),native_log_keys(items,scope))
        items[-1]['content']=json.dumps({'failure_log_sha256':scope,'sha256':'b'*64,
                                       'lines':[{'line':9,'text':'current error'}]})
        self.assertEqual(native_log_keys(items,scope),set())

    def test_json_log_action_receipt_inherits_only_known_attempt_identity(self):
        scope='a'*64
        items=[{'role':'assistant','content':json.dumps({'action':'search_log','query':'error'})},
               {'role':'user','content':json.dumps({'lines':[{'line':9,'text':'exact error'}]})}]
        self.assertIn((scope,9,'exact error',False),native_log_keys(items,scope))
        self.assertEqual(native_log_keys(items,None),set())
        self.assertEqual(native_log_keys(items[1:],scope),set())

    def test_selected_json_receipt_source_remains_visible_without_hypotheses(self):
        c=EvidenceContext({})
        text='observed old source '*18
        ref={'path':'input/old.c','sha256':digest(text.encode()),'offset':0,'content':text}
        c.observe('read_file',ref)
        group=[{'role':'assistant','content':json.dumps({'action':'read_file','path':'input/old.c'})},
               {'role':'user','content':json.dumps(ref)}]
        c.append_group(group,[ref])
        noise='unrelated new source '*100
        c.observe('read_file',{'path':'input/new.c','sha256':digest(noise.encode()),'offset':0,'content':noise})
        history,visible,stats=c.project(3050,1,decision_evidence_selection=True)
        self.assertTrue(all(item in history for item in group))
        self.assertTrue(source_covered(ref,visible))

    def active(self):
        context, inquiry, ledger, ids=fixture()
        issue=inquiry.open('Current synthetic failure')['issue_id']
        inquiry.update(issue,status='evidence_needed',explanation='Check both observations',evidence_ids=ids)
        return context,inquiry,ledger,ids

    def project(self,context,inquiry,ledger,budget=4500,**kwargs):
        history,visible,stats=context.project(budget,0,decision_evidence_selection=True,
            decision_state={**state(inquiry,ledger),'probe_history':inquiry.probe_history},**kwargs)
        self.assertLessEqual(len(json_bytes(history)),budget)
        return history,json.loads(history[0]['content']),visible,stats

    def test_fully_visible_references_do_not_duplicate_index_locators(self):
        c,q,h,ids=self.active()
        _,data,_,stats=self.project(c,q,h,10000)
        visible={r['id'] for r in stats['decision_selection']['references'] if r['visibility']=='visible'}
        self.assertTrue(visible)
        indexed={r['id'] for r in data.get('decision_evidence',{}).get('references',[])}
        self.assertFalse(visible & indexed)

    def test_small_budget_index_never_evicts_preselected_raw(self):
        c,q,h,ids=self.active()
        old,_,_=c.project(2048,0)
        _,data,visible,stats=self.project(c,q,h,2048)
        # A fresh fixture with no reliable focus cannot spend an index budget.
        q.focus=None
        _,fallback,_,fallback_stats=self.project(c,q,h,2048)
        self.assertNotIn('decision_evidence',fallback)
        self.assertLessEqual(stats['decision_selection']['index_bytes'],128)
        self.assertEqual(stats['decision_selection']['projection_passes'],1)

    def test_wrong_focus_keeps_a_bounded_priority_share_and_legacy_filler(self):
        c,q,h,ids=self.active()
        # Long priority evidence must leave the original recent context a turn.
        path='input/early.c';version=q.evidence[ids[0]]['sha256']
        c.sources[path,version]=[(0,'p'*30000)]
        q.evidence[ids[0]]['end_offset']=30000
        _,data,visible,stats=self.project(c,q,h,6500)
        self.assertTrue(any(r['path'].startswith('input/recent') for r in visible))
        audit=stats['decision_selection']
        self.assertLessEqual(audit['priority_raw_bytes'],audit['priority_raw_cap_bytes'])
        self.assertEqual(audit['projection_passes'],1)

    def test_missing_only_index_long_paths_and_tiny_budgets_are_exact(self):
        c,q,h,ids=self.active()
        for budget in (1100,1200,1600,2048,4500,6500,10000):
            with self.subTest(budget=budget):
                history,data,visible,stats=self.project(c,q,h,budget)
                a=stats['decision_selection']
                self.assertLessEqual(a['index_bytes'],min(512,budget//16))
                self.assertEqual(stats['body_history_bytes'],len(json_bytes(history)))
                self.assertTrue(all(r['visibility']!='visible' for r in data.get('decision_evidence',{}).get('references',[])))

    def test_no_focus_ordinary_read_paths_never_trigger_priority(self):
        c,q,h,_=fixture()
        q.focus=None
        _,_,_,stats=self.project(c,q,h)
        a=stats['decision_selection']
        self.assertEqual(a['fallback_reason'],'no_active_association')
        self.assertEqual(a['priority_raw_bytes'],0)
        self.assertEqual(a['index_bytes'],0)
