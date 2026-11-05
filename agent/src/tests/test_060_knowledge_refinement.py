"""Knowledge ranking, retrieval, and use provenance; no model/network calls."""
import json
import tempfile
import unittest
from pathlib import Path
from src.common import AgentError
from src.knowledge_context import KnowledgeContext
from src.retrieval import Retriever
from src.evidence_context import EvidenceContext
from src.tests import test_direct_controller as fixture
from src.tests.test_reasoning import entry


ENV={'ecosystem':'debian','target_arch':'arm64','build_system':'cmake'}


class RankingTests(unittest.TestCase):
    def test_highest_rank_survives_projection_not_last_inserted(self):
        k=KnowledgeContext(Retriever(),ENV)
        result=k.search('undefined reference __aarch64_cas4_acq_rel cannot find -l','compile',3)
        self.assertGreater(len(result['items']),1)
        best=result['items'][0]['id']
        self.assertEqual(k.packet()['items'][0]['id'],best)
        history,_,_=EvidenceContext({'knowledge_context':k.packet()}).project(10000,0)
        projected=json.loads(history[0]['content'])['knowledge_context']
        self.assertEqual(projected['items'][0]['id'],best)
        self.assertLessEqual(len(json.dumps(projected,ensure_ascii=False).encode()),2500)

    def test_repeated_low_score_query_does_not_reverse_same_query_rank(self):
        k=KnowledgeContext(Retriever(),ENV)
        result=k.search('undefined reference __atomic_load cannot find -l','compile',3)
        result['items'][0]['diagnostic']='caller mutation'
        expected=k.packet()['items'][0]['id']
        clone=KnowledgeContext(k.retriever,ENV);clone.restore(k.export())
        self.assertEqual(clone.packet()['items'][0]['id'],expected)
        self.assertNotIn('caller mutation',json.dumps(clone.packet()))

    def test_explicit_new_question_focus_is_not_blocked_by_old_high_scores(self):
        k=KnowledgeContext(Retriever(),ENV)
        k.search('undefined reference undefined symbol cannot find -l DSO missing from command line','link',3)
        result=k.search('help2man','unknown',1)
        self.assertEqual(k.packet()['items'][0]['id'],result['items'][0]['id'])
        self.assertEqual(k.packet()['items'][0]['id'],'history200-documentation-wrapper')


class QueryTests(unittest.TestCase):
    def test_whitespace_quotes_and_plural_diagnostics_match_reviewed_phrase(self):
        r=Retriever()
        for query in ('undefined\nreferences to `missing_fn`','undefined\t reference  to missing_fn'):
            self.assertIn('history200-link-symbol',[x['id'] for x in r.search(query,ENV,'link')['items']])

    def test_unknown_stage_is_not_silently_confirmed(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'kb.json';p.write_text(json.dumps({'knowledge_version':'fixture','entries':[entry('compile-only')]}))
            result=Retriever(entries_path=p).search('__atomic_load_16',ENV)
            self.assertEqual(result['items'],[])
            self.assertEqual(result['deferred'][0]['id'],'compile-only')
            self.assertIn('stage',result['deferred'][0]['missing_conditions'])

    def test_explicit_question_cannot_promote_its_own_stage(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'kb.json';p.write_text(json.dumps({'knowledge_version':'fixture','entries':[entry('link-only',stage='link')]}))
            result=Retriever(entries_path=p).search('undefined reference __atomic_load_16',ENV)
            self.assertEqual(result['items'],[])
            self.assertEqual(result['deferred'][0]['id'],'link-only')

    def test_known_direction_endpoint_mismatch_is_not_merely_deferred(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'kb.json';p.write_text(json.dumps({'knowledge_version':'fixture','entries':[
                entry('wrong-target',direction='x86_64->x86_64'),entry('unknown-source',direction='x86_64->aarch64')]}))
            result=Retriever(entries_path=p).search('__atomic_load_16',ENV,'compile')
            self.assertEqual(result['items'],[])
            self.assertEqual([x['id'] for x in result['deferred']],['unknown-source'])

    def test_known_wrong_backend_stays_rejected_and_unknown_is_only_deferred(self):
        r=Retriever()
        wrong=r.search('ctest FAILED',{'ecosystem':'debian','build_system':'python'},'test')
        self.assertNotIn('history200-tests-and-numerics',[x['id'] for x in wrong['items']])
        self.assertNotIn('history200-tests-and-numerics',[x['id'] for x in wrong.get('deferred',[])])
        unknown=r.search('ctest FAILED',{'ecosystem':'debian','build_system':'unknown'},'test')
        self.assertIn('history200-tests-and-numerics',[x['id'] for x in unknown['deferred']])

    def test_equivalent_automatic_log_queries_share_probe_without_inventing_symbols(self):
        k=KnowledgeContext(Retriever(),ENV)
        first=k.automatic_search('12: foo.c:24: undefined reference to `missing_fn`')
        second=k.automatic_search('88: foo.c:55: undefined  references to “missing_fn”')
        self.assertIsNotNone(first);self.assertIsNone(second)
        self.assertEqual(len(k.automatic),1)
        self.assertIn('history200-link-symbol',[x['id'] for x in first['items']])


class ExposureTests(unittest.TestCase):
    def context(self):
        k=KnowledgeContext(Retriever(),ENV)
        k.search('undefined reference','link',1)
        return k,k.packet()['items'][0]['id']

    def test_id_mention_does_not_count_as_complete_knowledge_delivery(self):
        k,ident=self.context()
        k.delivered(json.dumps({'messages':[{'role':'user','content':ident}]}).encode(),1)
        self.assertEqual(k.request_exposures,[])

    def test_modified_guidance_or_partial_entry_does_not_count_as_complete(self):
        k,ident=self.context();packet=k.packet()
        packet['items'][0]['diagnostic']='changed advice'
        k.delivered(json.dumps({'input':[{'role':'user','content':json.dumps({'knowledge_context':packet})}]}).encode(),1)
        self.assertEqual(k.request_exposures,[])

    def test_source_copy_is_not_a_knowledge_delivery_carrier(self):
        k,ident=self.context()
        receipt={'path':'input/README.json','sha256':'v','offset':0,'content':json.dumps(k.packet()['items'][0])}
        body={'messages':[{'role':'assistant','tool_calls':[{'id':'read1','type':'function','function':{'name':'read_file','arguments':'{}'}}]},
                          {'role':'tool','tool_call_id':'read1','content':json.dumps(receipt)}]}
        k.delivered(json.dumps(body).encode(),1)
        self.assertEqual(k.request_exposures,[])
        self.assertNotIn(ident,k.fully_delivered)

    def test_refused_json_action_shape_cannot_crash_exposure_accounting(self):
        k,_=self.context()
        body={'messages':[{'role':'assistant','content':'{"action":[]}'},{'role':'user','content':'{}'}]}
        k.delivered(json.dumps(body).encode(),1)
        self.assertEqual(k.request_exposures,[])

    def test_complete_delivery_allows_checked_refs_and_survives_resume(self):
        k,ident=self.context()
        refs=[{'id':ident,'relation':'supports','reason':'Use as a diagnostic lead, then inspect actual linkage.'}]
        with self.assertRaises(AgentError):k.validate_refs(refs)
        k.delivered(json.dumps({'input':[{'role':'user','content':json.dumps({'knowledge_context':k.packet()})}]}).encode(),1)
        self.assertEqual(k.request_exposures[0]['ids'],[ident])
        self.assertEqual(k.validate_refs(refs),refs)
        restored=KnowledgeContext(k.retriever,ENV);restored.restore(k.export())
        self.assertEqual(restored.validate_refs(refs),refs)
        with self.assertRaises(AgentError):restored.validate_refs([{**refs[0],'id':'invented'}])

    def test_malformed_relation_is_a_controlled_refusal(self):
        k,ident=self.context()
        k.delivered(json.dumps({'input':[{'role':'user','content':json.dumps({'knowledge_context':k.packet()})}]}).encode(),1)
        with self.assertRaises(AgentError):k.validate_refs([{'id':ident,'relation':[],'reason':'invalid shape'}])


class ControllerTests(unittest.TestCase):
    setUp=fixture.DirectTests.setUp
    run_script=fixture.DirectTests.run_script
    edit=fixture.DirectTests.edit

    def prepare(self):
        (self.root/'input/initial-build.log').write_text('fatal error: invalid constant\n')
        p=self.root/'input/task.json';m=json.loads(p.read_text());m['ecosystem']='debian';p.write_text(json.dumps(m))

    def test_explicit_knowledge_link_connects_hypothesis_and_committed_candidate(self):
        self.prepare()
        def hypothesis(history):
            initial=json.loads(history[0]['content'])
            ident=initial['knowledge_context']['items'][0]['id']
            receipt=next(json.loads(x['output']) for x in reversed(history) if x.get('type')=='function_call_output')
            return {'action':'record_hypothesis','claim':'The current constant may violate the source contract.',
                'status':'supported','support_ids':receipt['evidence_ids'],'explanation':'Observed current constant; guidance is only a lead.',
                'knowledge_refs':[{'id':ident,'relation':'supports','reason':'The guide recommends checking the actual interface and source.'}]}
        report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},hypothesis,self.edit(),
                                    {'action':'finish'}],direct_delivery=True,rag_enabled=True,tokens=240000)
        self.assertEqual(report['termination']['kind'],'model_finished')
        audit=report['knowledge_context']
        self.assertTrue(audit['hypothesis_links'])
        self.assertEqual(audit['candidate_links'][-1]['candidate_sha256'],report['candidate']['candidate_sha256'])
        self.assertFalse(audit['semantic_use_verified'])
        self.assertEqual(self.file.read_bytes(),b'int value = 2;\n')

    def test_forged_reference_does_not_create_hypothesis_or_authorize_edit(self):
        self.prepare()
        report,_,_=self.run_script([{'action':'record_hypothesis','claim':'unsupported guess','status':'investigating',
            'explanation':'No source read','knowledge_refs':[{'id':'invented','relation':'supports','reason':'unsupported'}]},
            self.edit(),{'action':'finish'}],direct_delivery=True,rag_enabled=True,tokens=240000)
        self.assertEqual(report['hypothesis_ledger']['total'],0)
        self.assertEqual(self.file.read_bytes(),b'int value = 1;\n')

    def test_checked_refs_can_link_a_direct_edit_without_extra_hypothesis_tool(self):
        self.prepare()
        def edit(history):
            ident=json.loads(history[0]['content'])['knowledge_context']['items'][0]['id']
            return {**self.edit(),'knowledge_refs':[{'id':ident,'relation':'background','reason':'Source remains the actual edit basis.'}]}
        report,p,_=self.run_script([{'action':'read_file','path':'input/value.c'},edit,{'action':'finish'}],
                                  direct_delivery=True,rag_enabled=True,tokens=240000)
        self.assertEqual(len(p.bodies),3)
        self.assertEqual(report['knowledge_context']['hypothesis_links'],[])
        self.assertEqual(report['knowledge_context']['candidate_links'][-1]['explicit_refs'][0]['relation'],'background')

    def test_unknown_refs_do_not_mutate_even_previously_read_source(self):
        self.prepare()
        bad={**self.edit(),'knowledge_refs':[{'id':'invented','relation':'supports','reason':'Unknown reference.'}]}
        report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},bad,{'action':'finish'}],
                                  direct_delivery=True,rag_enabled=True,tokens=240000)
        self.assertFalse(report['tool_results'][1]['ok'])
        self.assertEqual(self.file.read_bytes(),b'int value = 1;\n')
