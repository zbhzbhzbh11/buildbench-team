"""Goal/evidence state: mechanical provenance, never semantic proof."""
import importlib.util
import unittest
from src.common import AgentError, digest


class InquiryTests(unittest.TestCase):
    def test_probe_existing_id_and_question_are_compatible_read_metadata(self):
        s=self.state();before=s.export()
        probe=s.select_probe({'issue_id':'Q1','question':'Which command produced this failure?',
                              'purpose':'Inspect the current recipe'})
        self.assertEqual(probe['issue_id'],'Q1')
        self.assertEqual(probe['question'],'Which command produced this failure?')
        self.assertEqual(s.issues,before['issues'])
        receipt=s.observe('read_file',{'path':'input/component.spec'},
            {'path':'input/component.spec','sha256':'a'*64,'offset':0,'content':'make check\n'},probe)
        self.assertTrue(receipt['evidence_ids'])
        self.assertEqual(s.probe_history[-1]['question'],probe['question'])

    def test_probe_with_question_still_rejects_unknown_id_without_creating_issue(self):
        s=self.state();before=s.export()
        with self.assertRaisesRegex(AgentError,'unknown_inquiry_issue'):
            s.select_probe({'issue_id':'invented','question':'A new question','purpose':'Read recipe'})
        self.assertEqual(s.export(),before)

    def state(self, count=1):
        self.assertIsNotNone(importlib.util.find_spec('src.inquiry_state'))
        from src.inquiry_state import InquiryState
        return InquiryState([{'id':'E'+str(i+1),'key':'failure '+str(i),'kind':'compiler',
                              'log_lines':[i+1]} for i in range(count)],log_sha256='f'*64)

    def read(self, s, text='int value = 1;', issue=None, start=0):
        ctx=s.select_probe({'issue_id':issue or next(iter(s.issues)),
                            'purpose':'Check the observed value against the failure'})
        return s.observe('read_lines',{'path':'input/a.c','start':1},
            {'path':'input/a.c','sha256':digest(text.encode()),'offset':start,'content':text},ctx)

    def test_initial_issues_are_bounded_and_remaining_obligations_stay_addressable(self):
        s=self.state(180)
        self.assertEqual(len(s.issues),64)
        self.assertEqual(len(s.obligation_ids),180)
        self.assertEqual(s.summary()['deferred_initial_obligations'],116)
        offset=0;items=[]
        while True:
            page=s.inspect(offset=offset,limit=100);items+=page['items']
            if page['next_offset'] is None:break
            offset=page['next_offset']
        self.assertEqual(len(items),64)
        self.assertLessEqual(len(s.summary()['issues']),4)

    def test_supported_requires_actual_evidence_not_a_location_hint(self):
        s=self.state();q=next(iter(s.issues))
        ctx=s.select_probe({'issue_id':q,'purpose':'Locate the definition'})
        r=s.observe('locate_source',{'reference':'a.c:1'},
                    {'matches':[{'path':'input/a.c','line':1}],'source_observed':False},ctx)
        with self.assertRaisesRegex(AgentError,'observed'):
            s.update(q,status='supported',explanation='A location proves it',evidence_ids=r['evidence_ids'])
        real=self.read(s)['evidence_ids']
        x=s.update(q,status='supported',explanation='The value contradicts the declared constraint',evidence_ids=real)
        self.assertFalse(x['root_cause_verified'])
        self.assertEqual(s.issues[q]['judgment'],'model_reported')

    def test_invalid_update_is_atomic_and_hidden_source_needs_reread(self):
        s=self.state();q=next(iter(s.issues));ev=self.read(s)['evidence_ids']
        before=s.export()
        with self.assertRaises(AgentError):s.update(q,status='supported',explanation='x',evidence_ids=['invented'])
        self.assertEqual(s.export(),before)
        s.sync_visibility({},set())
        with self.assertRaisesRegex(AgentError,'visible'):
            s.update(q,status='supported',explanation='x',evidence_ids=ev)
        self.read(s)
        s.update(q,status='contradicted',explanation='Observed value rejects the hypothesis',evidence_ids=ev)

    def test_log_receipts_have_immutable_identity_and_truncated_lines_are_hints(self):
        s=self.state();q=next(iter(s.issues));ctx=s.select_probe({'issue_id':q,'purpose':'Check failing assertion'})
        r=s.observe('read_log_window',{'start':1},{'text':'1: error: mismatch\n2: cut [line truncated]\n'},ctx)
        refs=[s.evidence[e] for e in r['evidence_ids']]
        self.assertEqual({e['kind'] for e in refs},{'log','hint'})
        full=next(e for e in refs if e['kind']=='log')
        self.assertEqual(full['sha256'],'f'*64)
        s.update(q,status='supported',explanation='Observed failure',evidence_ids=[full['id']])

    def test_changed_source_invalidates_judgment_but_not_patch_audit(self):
        s=self.state();q=next(iter(s.issues));ids=self.read(s)['evidence_ids']
        s.update(q,status='supported',explanation='Observed mismatch',evidence_ids=ids)
        basis=s.validate_basis([{'issue_id':q,'evidence_ids':ids,'explanation':'Correct this observed mismatch'}])
        s.bind_patch('a'*64,['input/a.c'],basis)
        s.invalidate(['input/a.c'])
        self.assertEqual(s.issues[q]['status'],'needs_recheck')
        self.assertTrue(s.evidence[ids[0]]['stale'])
        self.assertFalse(s.patches[-1]['basis'][0]['evidence'][0]['stale'])
        s.review('a'*64,[{'issue_id':q,'disposition':'addressed','reason':'Diff changes that exact value',
                         'evidence_ids':ids}],ready=True)

    def test_repeated_read_lines_is_stagnation_without_terminating_exploration(self):
        s=self.state();first=self.read(s)
        for _ in range(12):r=self.read(s)
        self.assertEqual(r['new_evidence_ids'],[])
        self.assertGreaterEqual(r['repeated_probes'],12)
        self.assertIn('different',r['guidance'])
        self.assertTrue(first['new_evidence_ids'])

    def test_no_new_source_bytes_does_not_become_progress_by_rewording_goal(self):
        s=self.state();q=next(iter(s.issues));self.read(s)
        for i in range(5):
            ctx=s.select_probe({'issue_id':q,'purpose':'Same read phrased '+str(i)})
            r=s.observe('read_file',{}, {'path':'input/a.c','sha256':digest(b'int value = 1;'),
                                         'offset':0,'content':'int value = 1;'},ctx)
        self.assertGreaterEqual(r['reads_without_new_evidence'],5)

    def test_explicit_focus_and_exploration_are_not_confused(self):
        s=self.state(2)
        self.assertIsNone(s.select_probe(None,default_focus=None)['issue_id'])
        q=s.open('Which generator owns this missing output?',next_probe='Inspect build rule')['issue_id']
        self.assertEqual(s.select_probe(None)['issue_id'],q)
        with self.assertRaises(AgentError):s.select_probe({'issue_id':'invented','purpose':'read'})

    def test_ready_requires_each_issue_explanation_and_candidate_identity(self):
        s=self.state(2);ids=self.read(s)['evidence_ids'];q=next(iter(s.issues))
        s.bind_patch('a'*64,['input/a.c'],[])
        with self.assertRaisesRegex(AgentError,'unexplained'):
            s.review('a'*64,[],ready=True)
        s.review('a'*64,[{'issue_id':q,'disposition':'addressed','reason':'Observed diff fixes value',
                          'evidence_ids':ids}],ready=False)
        other=list(s.issues)[1]
        with self.assertRaisesRegex(AgentError,'unresolved'):
            s.review('a'*64,[{'issue_id':other,'disposition':'unresolved','reason':'Missing definition',
                              'evidence_ids':[]}],ready=True)
        with self.assertRaisesRegex(AgentError,'candidate'):
            s.review('b'*64,[],ready=False)

    def test_checkpoint_round_trip_preserves_full_state_and_rejects_wrong_schema(self):
        s=self.state();self.read(s)
        from src.inquiry_state import InquiryState
        restored=InquiryState.restore(s.export())
        self.assertEqual(restored.export(),s.export())
        bad=s.export();bad['schema_version']='older'
        with self.assertRaises(AgentError):InquiryState.restore(bad)

    def test_basis_metadata_errors_do_not_poison_the_actual_edit_rejection_memory(self):
        from src.failure_memory import FailureMemory
        m=FailureMemory();decision={'action':'apply_edits','edits':[{'kind':'edit','path':'input/a.c','old_text':'a','new_text':'b'}]}
        for _ in range(3):m.observe(decision,{'ok':False,'error':'unknown_inquiry_evidence: use inspect_inquiry'})
        m.guard_edit(decision)

    def test_rereading_a_previous_version_restores_evidence_without_reviving_old_judgment(self):
        s=self.state();q='Q1';ids=self.read(s)['evidence_ids']
        s.update(q,status='supported',explanation='Observed mismatch',evidence_ids=ids)
        s.invalidate(['input/a.c']);self.read(s)
        self.assertFalse(s.evidence[ids[0]]['stale'])
        self.assertEqual(s.issues[q]['status'],'needs_recheck')
        s.update(q,status='supported',explanation='Rechecked actual returned source',evidence_ids=ids)

    def test_external_version_change_marks_prior_judgments_for_recheck(self):
        s=self.state();ids=self.read(s)['evidence_ids']
        s.update('Q1',status='supported',explanation='Observed initializer',evidence_ids=ids)
        self.read(s,text='int value = 2;')
        self.assertTrue(s.evidence[ids[0]]['stale'])
        self.assertEqual(s.issues['Q1']['status'],'needs_recheck')

    def test_explicit_grouped_dispositions_cover_many_related_errors_without_repeated_prose(self):
        s=self.state(180);ids=self.read(s)['evidence_ids'];s.bind_patch('a'*64,['input/a.c'],[])
        s.open('Inspect all remaining related diagnostics',obligation_ids=sorted(s.obligation_ids-s._materialized_obligations))
        s.review('a'*64,[{'issue_ids':list(s.issues),'disposition':'downstream',
            'reason':'These explicitly selected diagnostics are consequences of the same observed type mismatch.',
            'evidence_ids':ids}],ready=True)
        self.assertTrue(s.ready('a'*64))


if __name__=='__main__':unittest.main()
