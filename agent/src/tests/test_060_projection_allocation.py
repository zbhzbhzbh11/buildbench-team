"""Projection reservations retain facts under source pressure without extra authority."""
import json
import unittest
from src.common import AgentError, digest, json_bytes
from src.evidence_context import EvidenceContext
from src.source_navigation import page


class ProjectionAllocationTests(unittest.TestCase):
    def context(self):
        context=EvidenceContext({})
        context.set_candidate({'candidate_sha256':'a'*64,'modified_paths':['input/edit.c'],
            'changes':[{'path':'input/edit.c','kind':'modify','before':{'sha256':'b'*64,'mode':420},
                        'after':{'sha256':'c'*64,'mode':420}}],
            'diff':'--- a/input/edit.c\n+++ b/input/edit.c\n@@ -1 +1 @@\n-old\n+new\n'})
        return context

    def source_pressure(self, context):
        for index in range(10):
            text=('source '+str(index)+' 中文 ')*1000
            context.observe('read_file',{'path':f'input/source{index}.c','sha256':digest(text.encode()),
                                        'offset':0,'content':text})

    def data(self,context,budget):
        history,visible,stats=context.project(budget,0)
        self.assertLessEqual(len(json_bytes(history)),budget)
        self.assertEqual(stats['body_history_bytes'],len(json_bytes(history)))
        return json.loads(history[0]['content']),visible

    def test_sources_cannot_evict_both_analysis_and_current_change_overview(self):
        context=self.context()
        context.observe('inspect_impact',page({'related_sites':[{'path':'input/edit.c','line':1}],
            'warnings':[{'kind':'unreadable_source','path':'input/other.c'}],
            'scan_complete':False,'repair_verified':False},['related_sites','warnings']),{})
        self.source_pressure(context)
        data,visible=self.data(context,9000)
        self.assertIn('inspect_impact',data['recent_findings'])
        self.assertEqual(data['candidate_overview']['changes'][0]['path'],'input/edit.c')
        self.assertTrue(data['candidate_overview']['diff_fragments'])
        self.assertTrue(visible)

    def test_large_group_shows_complete_subset_and_separate_display_coverage(self):
        context=self.context()
        items=[{'path':f'input/site{i}.c','text':'完整条目'*50} for i in range(45)]
        result={'related_sites':items,'warnings':[],'scan_complete':True}
        for offset in [0,15,30]:
            context.observe('inspect_impact',page(result,['related_sites','warnings'],offset,15),{})
        data,_=self.data(context,12000)
        self.assertIn('inspect_impact',data['recent_findings'])
        scan=data['recent_findings']['inspect_impact']['scans'][0]
        self.assertGreater(len(scan['related_sites']),0)
        self.assertLess(len(scan['related_sites']),len(items))
        self.assertTrue(all(item in items for item in scan['related_sites']))
        self.assertTrue(scan['coverage']['all_pages_observed'])
        self.assertFalse(scan['display']['complete'])
        self.assertGreater(scan['display']['omitted_entries'],0)

    def test_impossible_base_fails_instead_of_emitting_over_budget_history(self):
        with self.assertRaisesRegex(AgentError,'evidence_projection_base_exceeds_limit'):
            self.context().project(100,0)

from src.tests import test_direct_controller as fixture
from src.providers import TransportError
from src.common import write_json


class ProjectionControllerTests(unittest.TestCase):
    setUp=fixture.DirectTests.setUp
    run_script=fixture.DirectTests.run_script
    edit=fixture.DirectTests.edit

    def pressure_file(self):
        (self.file.parent/'large.c').write_bytes(b'/* '+b'x'*15000+b' */\n')

    def projection(self,provider):
        data=[json.loads(item['content']) for item in json.loads(provider.bodies[-1])['input']
              if item.get('role')=='user' and 'versioned_projection' in item.get('content','')]
        self.assertTrue(data)
        return data[0]

    def test_real_controller_retains_analysis_and_change_facts_after_compaction(self):
        self.pressure_file()
        report,provider,_=self.run_script([
            {'action':'read_file','path':'input/value.c'},self.edit(),
            {'action':'inspect_relations','query':'value'},
            {'action':'read_file','path':'input/large.c','limit':15010},
            {'action':'finish'}],context_bytes=14000)
        self.assertEqual(report['termination']['kind'],'model_finished')
        data=self.projection(provider)
        overview=data['candidate_overview']
        self.assertEqual(overview['candidate_sha256'],report['candidate']['candidate_sha256'])
        self.assertEqual(overview['changes'][0]['path'],'input/value.c')
        self.assertEqual(overview['changes'][0]['kind'],'modify')
        self.assertIn('value = 2',overview['diff_fragments'][0]['text'])
        self.assertEqual(overview['target_build'],'unverified')
        self.assertFalse(overview['grants_source_observation'])
        scan=data['recent_findings']['inspect_relations']['scans'][0]
        self.assertEqual(scan['candidate_sha256'],overview['candidate_sha256'])
        self.assertEqual(scan['sites'][0]['path'],'input/value.c')
        self.assertEqual(report['target_validation'],'not_run')

    def test_controller_checkpoint_restores_projected_change_and_analysis(self):
        self.pressure_file()
        self.run_script([{'action':'read_file','path':'input/value.c'},self.edit(),
            {'action':'inspect_relations','query':'value'},
            TransportError('model_http_401','authentication',False)],context_bytes=14000)
        report,provider,_=self.run_script([{'action':'read_file','path':'input/large.c','limit':15010},
                                         {'action':'finish'}],context_bytes=14000,resume=True)
        self.assertTrue(report['recovery']['resumed'])
        data=self.projection(provider)
        self.assertTrue(data['candidate_overview']['diff_fragments'])
        self.assertEqual(data['recent_findings']['inspect_relations']['scans'][0]['sites'][0]['path'],'input/value.c')

    def test_controller_reports_impossible_base_before_dispatch(self):
        path=self.root/'input/task.json'
        metadata=json.loads(path.read_text())
        metadata['synthetic_large_metadata']='不可省略身份'*3000
        write_json(path,metadata)
        report,provider,_=self.run_script([{'action':'finish'}],context_bytes=2048)
        self.assertEqual(provider.bodies,[])
        self.assertEqual(report['termination']['kind'],'controller_error')
        self.assertEqual(report['termination']['code'],'evidence_projection_base_exceeds_limit')
        self.assertEqual(report['target_validation'],'not_run')


class ProjectionWireStress(unittest.TestCase):
    def test_multibyte_markers_and_long_records_stay_inside_actual_wire_limit(self):
        context=EvidenceContext({'case':{'case_id':'合成压力材料'}})
        paths=['input/'+('很长文件名'*70)+'.c','input/短.c']
        context.set_candidate({'candidate_sha256':'f'*64,'modified_paths':paths,'changes':[
            {'path':paths[0],'kind':'create'},{'path':paths[1],'kind':'delete'}],
            'diff':'Binary difference: '+paths[0]+'\n'})
        result={'related_sites':[{'path':'input/短.c','text':'\\"中文\\n'*i} for i in range(1,40)],
                'warnings':[{'kind':'unreadable_source','path':'input/告警.c','reason':'完整警告'}],
                'scan_complete':False}
        for offset in (0,20):
            context.observe('inspect_impact',page(result,['related_sites','warnings'],offset,20),{})
        for budget in (100,700,1200,1600,2048,3000,4096,6000,9000,14000,26000):
            with self.subTest(budget=budget):
                try:history,visible,stats=context.project(budget,0)
                except AgentError as exc:
                    self.assertEqual(str(exc),'evidence_projection_base_exceeds_limit')
                    continue
                self.assertLessEqual(len(json_bytes(history)),budget)
                self.assertEqual(stats['body_history_bytes'],len(json_bytes(history)))
                self.assertEqual(visible,[])

    def test_current_focus_path_precedes_other_complete_facts(self):
        context=EvidenceContext({})
        context.set_candidate({'candidate_sha256':'f'*64,'modified_paths':[]})
        text='current observed source'
        context.observe('read_file',{'path':'input/focus.c','sha256':digest(text.encode()),'offset':0,'content':text})
        sites=[{'path':f'input/other{i}.c','text':'complete '*30} for i in range(15)]
        sites.append({'path':'input/focus.c','text':'complete '*30})
        context.observe('inspect_impact',page({'related_sites':sites,'warnings':[]},['related_sites','warnings']),{})
        history,_,_=context.project(8000,0)
        scan=json.loads(history[0]['content'])['recent_findings']['inspect_impact']['scans'][0]
        self.assertEqual(scan['related_sites'][0],sites[-1])

class StringPathPriorityTests(unittest.TestCase):
    def test_artifact_path_strings_receive_current_path_priority(self):
        context=EvidenceContext({})
        context.set_candidate({'candidate_sha256':'f'*64,'modified_paths':['input/focus.so'],
                               'changes':[],'diff':''})
        paths=[f'input/unrelated{i}.so' for i in range(20)]+['input/focus.so']
        context.observe('inspect_relations',page({'sites':[],'artifact_paths':paths,'warnings':[]},
            ['sites','artifact_paths','warnings'],0,200),{'query':'focus.so'})
        history,_,_=context.project(6500,0)
        scan=json.loads(history[0]['content'])['recent_findings']['inspect_relations']['scans'][0]
        self.assertEqual(scan['artifact_paths'][0],'input/focus.so')

class WarningFairnessTests(unittest.TestCase):
    def test_large_warning_bundle_cannot_monopolize_analysis_slot(self):
        context=EvidenceContext({})
        context.set_candidate({'candidate_sha256':'f'*64,'modified_paths':[]})
        context.observe('inspect_relations',page({'sites':[{'path':'input/small.c'}],
            'artifact_paths':[],'warnings':[]},['sites','artifact_paths','warnings']),{'query':'small'})
        context.observe('inspect_impact',page({'related_sites':[{'path':'input/a.c'}],
            'warnings':[{'kind':'unreadable_source','reason':'x'*5500}]},['related_sites','warnings']),{})
        history,_,_=context.project(40000,0)
        data=json.loads(history[0]['content'])
        self.assertNotIn('inspect_impact',data['recent_findings'])
        self.assertTrue(data['recent_findings']['inspect_relations']['scans'][0]['sites'])
        self.assertEqual(data['analysis_display']['omitted_scans'],1)
