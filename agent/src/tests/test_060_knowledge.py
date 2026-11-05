"""Generic knowledge integration contracts; no package answers or real model."""
import json
import tempfile
import unittest
from pathlib import Path

from src.retrieval import Retriever
from src.evidence_context import EvidenceContext
from src.tests import test_direct_controller as fixture


class KnowledgeTests(unittest.TestCase):
    def test_reviewed_seed_has_eight_scoped_entries_and_sources(self):
        r=Retriever();r._load()
        reviewed=[e for e in r._entries if e['id'].startswith('history200-')]
        self.assertEqual(len(reviewed),8)
        self.assertTrue(all(e.get('references') and e.get('review_status')=='approved' for e in reviewed))
        result=r.search('help2man cannot get --help',{'ecosystem':'debian'},'unknown')
        hit=next(x for x in result['items'] if x['id']=='history200-documentation-wrapper')
        self.assertTrue(hit['references'])

    def test_disabled_and_pending_entries_never_retrieve(self):
        r=Retriever();r._load();entry=dict(r._entries[0])
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'entries.json'
            for fields in ({'enabled':False},{'review_status':'pending'},{'review_status':'deferred'}):
                p.write_text(json.dumps({'knowledge_version':'fixture','entries':[{**entry,**fields}]}))
                self.assertEqual(Retriever(entries_path=p).search(' '.join(entry['symptoms']),{},'unknown')['items'],[])

    def test_reviewed_hints_require_actual_symptom_and_environment(self):
        r=Retriever()
        for query,env in [('use --help to read usage',{'ecosystem':'debian'}),
                          ('help2man',{'ecosystem':'rpm'}),
                          ('ctest test failed',{'ecosystem':'debian','build_system':'unknown'})]:
            result=r.search(query,env,'test')
            self.assertFalse(any(x['id'].startswith('history200-') for x in result['items']))

    def test_knowledge_is_bounded_retained_after_projection_and_resume(self):
        from src.knowledge_context import KnowledgeContext
        k=KnowledgeContext(Retriever(),{'ecosystem':'debian'})
        k.search('help2man cannot get --help',stage='unknown',origin='initial')
        packet=k.packet()
        self.assertTrue(packet['items'])
        self.assertLessEqual(len(json.dumps(packet,ensure_ascii=False).encode()),6000)
        c=EvidenceContext({'case':{},'knowledge_context':packet})
        c.observe('read_file',{'path':'input/unrelated.c','sha256':'x','offset':0,'content':'x'*90000})
        restored=EvidenceContext.restore(c.export())
        history,visible,_=restored.project(16000,0)
        data=json.loads(history[0]['content'])
        self.assertTrue(data['knowledge_context']['items'])
        self.assertFalse(any('knowledge' in x.get('path','') for x in visible))
        tiny,_,_=restored.project(4096,0)
        self.assertLessEqual(len(json.dumps(json.loads(tiny[0]['content'])['knowledge_context']).encode()),1024)

    def test_exposure_tracks_retrieved_ids_even_after_active_hint_eviction(self):
        from src.knowledge_context import KnowledgeContext
        k=KnowledgeContext(Retriever(),{'ecosystem':'debian','build_system':'cmake'})
        k.search('help2man',stage='unknown',limit=1)
        first=k.packet();ident=first['items'][0]['id']
        for query in ('undefined reference','fatal error','ctest','dpkg-source','timeout','add_custom_command'):
            k.search(query,stage='unknown',limit=1)
        self.assertNotIn(ident,k.items)
        k.delivered(json.dumps({'input':[{'role':'user','content':json.dumps({'knowledge_context':first})}]}).encode(),1)
        self.assertTrue(k.request_exposures)
        self.assertIn(ident,k.request_exposures[0]['ids'])


class KnowledgeControllerTests(unittest.TestCase):
    setUp=fixture.DirectTests.setUp
    run_script=fixture.DirectTests.run_script
    edit=fixture.DirectTests.edit

    def test_auto_retrieval_is_on_real_request_and_audited_without_claiming_usage(self):
        (self.root/'input/initial-build.log').write_text('help2man: cannot get --help output\n')
        task=self.root/'input/task.json'
        meta=json.loads(task.read_text());meta['ecosystem']='debian';task.write_text(json.dumps(meta))
        report,provider,_=self.run_script([{'action':'finish'}],rag_enabled=True,direct_delivery=True)
        self.assertIn('history200-documentation-wrapper',json.dumps(json.loads(provider.bodies[0])))
        self.assertTrue(report['knowledge_context']['request_exposures'])
        self.assertEqual(report['knowledge_context']['edit_citations'],[])
        self.assertFalse(report['knowledge_context']['semantic_use_verified'])

    def test_explicit_knowledge_survives_compression_on_next_request(self):
        task=self.root/'input/task.json'
        metadata=json.loads(task.read_text());metadata['ecosystem']='debian';task.write_text(json.dumps(metadata))
        report,provider,_=self.run_script([
            {'action':'search_knowledge','query':'undefined reference symbol','stage':'compile'},
            {'action':'finish'}],rag_enabled=True,direct_delivery=True,context_bytes=10000,tokens=240000)
        self.assertTrue(report['knowledge_context']['searches'])
        self.assertTrue(report['knowledge_context']['request_exposures'][-1]['ids'])

    def test_rag_disabled_retains_no_knowledge_or_extra_tool_steps(self):
        report,provider,_=self.run_script([{'action':'finish'}],direct_delivery=True,rag_enabled=False)
        self.assertFalse(report['knowledge_context']['enabled'])
        self.assertEqual(report['knowledge_context']['request_exposures'],[])
        self.assertEqual(len(provider.bodies),1)

    def test_rag_toggle_rejects_incompatible_checkpoint(self):
        from src.common import AgentError
        self.run_script([{'action':'search_knowledge','query':'undefined reference symbol','stage':'compile'},
                         {'action':'finish'}],rag_enabled=True,direct_delivery=True)
        with self.assertRaises(AgentError):
            self.run_script([{'action':'finish'}],rag_enabled=False,direct_delivery=True,resume=True)

    def test_seed_change_rejects_resume_even_without_initial_error_candidates(self):
        from unittest.mock import patch
        from src.common import AgentError
        (self.root/'input/initial-build.log').write_text('ordinary build output\n')
        seed=self.root/'seed.json'
        seed.write_bytes(Retriever().entries_path.read_bytes())
        with patch('src.direct_controller.Retriever',side_effect=lambda enabled:Retriever(enabled,seed)):
            self.run_script([{'action':'search_knowledge','query':'undefined reference'},
                             {'action':'finish'}],rag_enabled=True,direct_delivery=True)
            document=json.loads(seed.read_text(encoding='utf-8'))
            document['knowledge_version']='changed-seed'
            seed.write_text(json.dumps(document))
            with self.assertRaises(AgentError):
                self.run_script([{'action':'finish'}],rag_enabled=True,direct_delivery=True,resume=True)
