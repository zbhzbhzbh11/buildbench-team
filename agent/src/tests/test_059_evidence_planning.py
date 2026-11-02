import json
import unittest
from decimal import Decimal
from src.common import digest
from src.evidence_context import EvidenceContext
from src.tests import test_direct_controller as fixture


class EvidencePriorityTests(unittest.TestCase):
    def test_initial_multiline_cause_survives_large_later_source_reads(self):
        initial={'failure_summary':{'total_lines':100,'candidates':[
            {'line':10,'text':'Imported target includes a non-existent path'}]},
            'log_windows':[{'line_start':8,'text':
                '8: CMake configuration\n9: current target\n10: Imported target includes a non-existent path\n'
                '11:   /opt/target/fortran/include\n12: Check imported target dependency installation\n'}]}
        context=EvidenceContext(initial)
        for index in range(12):
            content='long source read '+str(index)+'\n'+('x'*12000)
            context.observe('read_file', {'ok':True,'path':f'input/file{index}.c',
                'sha256':digest(content.encode()),'offset':0,'content':content})
        for line in range(50,90):
            context.observe('read_log_window',{'text':f'{line}: later wrapper error {line}\n'})
        history,visible,stats=context.project(6000,0)
        data=json.loads(history[0]['content'])
        lines={v['line']:v['text'] for v in data['log_evidence']}
        self.assertEqual(lines.get(11),'  /opt/target/fortran/include')
        self.assertEqual(lines.get(12),'Check imported target dependency installation')
        self.assertLessEqual(stats['body_history_bytes'],6000)
        self.assertTrue(visible)
        self.assertTrue(stats['omitted_source_ranges'])
        self.assertEqual(context.visible_log_lines(history) & {10,11,12},{10,11,12})

    def test_projection_never_claims_unseen_or_stale_source_from_saved_reasoning(self):
        context=EvidenceContext({'failure_summary':{'candidates':[]},'log_windows':[]})
        context.observe('read_file',{'path':'input/a.c','sha256':'a'*64,'offset':0,'content':'old source'})
        context.invalidate(['input/a.c'])
        history, visible, _=context.project(4000,0)
        self.assertEqual(visible,[])
        self.assertNotIn('old source',json.dumps(history))


class ResourceNoticeTests(unittest.TestCase):
    setUp=fixture.DirectTests.setUp
    run_script=fixture.DirectTests.run_script

    def test_actual_paid_request_tells_model_remaining_money_and_reservation(self):
        report,provider,ledger=self.run_script([{'action':'finish'}],direct_delivery=True)
        payload=json.loads(provider.bodies[0])
        notices=[json.loads(v['content'])['budget'] for v in payload['input']
                 if v.get('role')=='user' and isinstance(v.get('content'),str)
                 and 'budget' in json.loads(v['content'])]
        self.assertTrue(notices)
        notice=notices[-1]
        self.assertEqual(notice['money']['remaining_cny'],1.0)
        self.assertGreater(Decimal(str(notice['money']['reserved_cny'])),0)
        self.assertEqual(notice['money']['accounting'],'estimated_cost')
        self.assertEqual(ledger.summary()['attempts'],1)
        self.assertEqual(report['target_validation'],'not_run')

