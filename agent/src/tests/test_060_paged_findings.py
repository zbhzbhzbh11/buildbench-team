import json, unittest
from src.evidence_context import EvidenceContext
from src.source_navigation import page

class PaginationRegression(unittest.TestCase):
    def test_earlier_page_survives_projection(self):
        context=EvidenceContext({})
        context.set_candidate({'candidate_sha256':'candidate-a'})
        result={'related_sites':[{'path':'input/first.c'}, {'path':'input/second.c'}],
                'warnings':[], 'scan_complete':True,'source_observed':False}
        context.observe('inspect_impact',page(result,['related_sites','warnings'],0,1))
        context.observe('inspect_impact',page(result,['related_sites','warnings'],1,1))
        history,visible,_=context.project(16000,0)
        findings=json.loads(history[0]['content'])['recent_findings']
        self.assertIn('input/first.c',json.dumps(findings))
        self.assertIn('input/second.c',json.dumps(findings))
        self.assertEqual(visible,[])

from src.tests import test_direct_controller as fixture
from src.providers import TransportError
from src.common import AgentError


class PagedFindingsControllerTests(unittest.TestCase):
    setUp = fixture.DirectTests.setUp
    run_script = fixture.DirectTests.run_script
    edit = fixture.DirectTests.edit

    def relations_fixture(self):
        self.file.write_bytes(b'int alpha(void) { return 1; }\nint beta(void) { return 2; }\n')
        (self.file.parent / 'second.c').write_bytes(b'int alpha(void);\n')

    def saved_findings(self):
        saved=json.loads((self.root/'output/runtime/checkpoint.json').read_text(encoding='utf-8'))
        restored=EvidenceContext.restore(saved['state']['context'])
        history,visible,_=restored.project(30000,0)
        self.assertEqual(visible,[])
        return json.loads(history[0]['content'])['recent_findings']

    def test_controller_passes_semantic_identity_and_projects_both_pages(self):
        self.relations_fixture()
        report,provider,_=self.run_script([
            {'action':'inspect_relations','query':'alpha','limit':1},
            {'action':'inspect_relations','query':'beta','limit':1},
            {'action':'inspect_relations','query':'alpha','offset':1,'limit':2},
            {'action':'finish'}],context_bytes=30000)
        self.assertTrue(all(row['ok'] for row in report['tool_results']))
        self.assertGreater(report['context']['rebuilds'],0)
        projected=[json.loads(item['content']) for item in json.loads(provider.bodies[-1])['input']
                   if item.get('role')=='user' and 'versioned_projection' in item.get('content','')]
        self.assertTrue(projected)
        scans=projected[0]['recent_findings']['inspect_relations']['scans']
        by_query={scan['arguments']['query']:scan for scan in scans}
        self.assertEqual([site['path'] for site in by_query['alpha']['sites']],
                         ['input/second.c','input/value.c'])
        self.assertEqual(len(by_query['beta']['sites']),1)
        self.assertTrue(by_query['alpha']['coverage']['all_pages_observed'])
        self.assertEqual(report['target_validation'],'not_run')

    def test_controller_resume_merges_old_and_new_page(self):
        self.relations_fixture()
        self.run_script([{'action':'inspect_relations','query':'alpha','limit':1},
                         TransportError('model_http_401','authentication',False)])
        report,_,_=self.run_script([
            {'action':'inspect_relations','query':'alpha','offset':1,'limit':1},
            {'action':'finish'}],resume=True)
        self.assertTrue(report['recovery']['resumed'])
        scan=self.saved_findings()['inspect_relations']['scans'][0]
        self.assertEqual(len(scan['sites']),2)
        self.assertTrue(scan['coverage']['all_pages_observed'])

    def test_controller_analysis_does_not_allow_unread_edit(self):
        report,_,_=self.run_script([
            {'action':'inspect_relations','query':'value'},self.edit(),{'action':'finish'}],context_bytes=30000)
        self.assertFalse(report['tool_results'][1]['ok'])
        self.assertEqual(self.file.read_bytes(),b'int value = 1;\n')

    def test_controller_explicitly_rejects_pre_schema_checkpoint(self):
        self.run_script([{'action':'finish'}])
        checkpoint=self.root/'output/runtime/checkpoint.json'
        state=json.loads(checkpoint.read_text(encoding='utf-8'))
        state.pop('context_schema_version')
        checkpoint.write_text(json.dumps(state),encoding='utf-8')
        with self.assertRaisesRegex(AgentError,'invalid_or_stale_checkpoint'):
            self.run_script([{'action':'finish'}],resume=True)
