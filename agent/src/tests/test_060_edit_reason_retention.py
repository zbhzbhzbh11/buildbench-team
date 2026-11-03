"""Successful edit reasons survive same-run compaction and checkpoint recovery."""
import json
import unittest
from src.evidence_context import EvidenceContext
from src.tests import test_direct_controller as fixture


class EditReasonControllerTests(unittest.TestCase):
    setUp=fixture.DirectTests.setUp
    run_script=fixture.DirectTests.run_script
    edit=fixture.DirectTests.edit

    def test_success_without_manual_hypothesis_retains_original_reason_in_projection(self):
        decision=self.edit()
        reason='Retain target architecture selection while fixing the observed constant.'
        decision['edits'][0]['reason']=reason
        report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},decision,{'action':'finish'}])
        self.assertEqual(report['hypothesis_ledger']['items'],[])
        link=report['hypothesis_ledger']['candidate_links'][0]
        self.assertIn('edits',link)
        self.assertEqual(link['edits'][0]['reason'],reason)
        state=json.loads((self.root/'output/runtime/checkpoint.json').read_text())['state']
        context=EvidenceContext.restore(state['context'])
        history,visible,_=context.project(12000,0,patch_history={'records':state['hypotheses']['links'],'omitted_records':0})
        data=json.loads(history[0]['content'])
        self.assertEqual(data['candidate_overview']['edit_history']['records'][0]['edits'][0]['reason'],reason)
        self.assertEqual(visible,[])

from unittest.mock import patch
from src.common import AgentError, digest, json_bytes
from src.providers import TransportError
from src.source_tools import SourceTools
from src.candidate_projection import candidate_overview, overview_bytes


class EditReasonIntegrationTests(unittest.TestCase):
    setUp=fixture.DirectTests.setUp
    run_script=fixture.DirectTests.run_script
    edit=fixture.DirectTests.edit

    def links(self,report):
        return report['hypothesis_ledger']['candidate_links']

    def test_failed_unread_edit_never_becomes_successful_history(self):
        report,_,_=self.run_script([self.edit(),{'action':'finish'}])
        self.assertFalse(report['tool_results'][0]['ok'])
        self.assertEqual(self.links(report),[])

    def test_committed_transaction_with_stale_checkpoint_remains_explicitly_rejected(self):
        from src.case_loader import Workspace
        self.run_script([{'action':'read_file','path':'input/value.c'},
                         TransportError('model_http_401','authentication',False)])
        tools=SourceTools(Workspace.load(self.root,development=False),self.root/'output/runtime/source-state')
        tools.read_file('input/value.c')
        committed=tools.apply_edits(self.edit()['edits'])
        self.assertEqual(committed['status'],'committed')
        with self.assertRaisesRegex(AgentError,'invalid_or_stale_checkpoint'):
            self.run_script([{'action':'finish'}],resume=True)
        self.assertEqual(self.file.read_bytes(),b'int value = 2;\n')

    def test_record_capacity_cannot_turn_a_committed_edit_into_tool_failure(self):
        from src.hypothesis_ledger import HypothesisLedger
        with patch.object(HypothesisLedger,'MAX_PATCH_BYTES',1):
            report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},self.edit(),{'action':'finish'}])
        self.assertTrue(report['tool_results'][1]['ok'])
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertEqual(self.links(report),[])
        self.assertEqual(report['hypothesis_ledger']['omitted_patch_records'],1)
        self.assertEqual(self.file.read_bytes(),b'int value = 2;\n')

    def test_atomic_rollback_never_becomes_successful_history(self):
        second=self.file.parent/'second.c';second.write_bytes(b'int other = 3;\n')
        edit=self.edit()
        edit['edits'].append({'kind':'edit','path':'input/second.c','expected_sha256':digest(second.read_bytes()),
            'old_text':'other = 3','new_text':'other = 4','reason':'Update paired constant.'})
        original=SourceTools._publish
        def publish(tools,directory,entry,side):
            if side=='after' and entry['path']=='input/second.c':raise AgentError('synthetic_publish_failure')
            return original(tools,directory,entry,side)
        with patch.object(SourceTools,'_publish',publish):
            report,_,_=self.run_script([[{'action':'read_file','path':'input/value.c'},
                {'action':'read_file','path':'input/second.c'}],edit,{'action':'finish'}])
        self.assertEqual(self.links(report),[])
        self.assertEqual(self.file.read_bytes(),b'int value = 1;\n')
        self.assertEqual(second.read_bytes(),b'int other = 3;\n')

    def test_sequential_transactions_use_this_edit_paths_instead_of_cumulative_paths(self):
        other=self.file.parent/'second.c';other.write_bytes(b'int other = 3;\n')
        second={'action':'apply_edits','edits':[{'kind':'edit','path':'input/second.c',
            'expected_sha256':digest(other.read_bytes()),'old_text':'other = 3','new_text':'other = 4',
            'reason':'Change only the second file in this transaction.'}]}
        report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},self.edit(),
            {'action':'read_file','path':'input/second.c'},second,{'action':'finish'}])
        first,last=self.links(report)
        self.assertEqual(first['paths'],['input/value.c'])
        self.assertEqual(last['paths'],['input/second.c'])
        self.assertEqual([row['path'] for row in last['edits']],['input/second.c'])
        self.assertEqual(last['before_candidate_sha256'],first['candidate_sha256'])
        self.assertEqual(last['candidate_sha256'],report['candidate']['candidate_sha256'])
        self.assertEqual(report['candidate']['modified_paths'],['input/second.c','input/value.c'])

    def test_same_path_multiple_edits_preserve_each_original_reason(self):
        self.file.write_bytes(b'int value = 1; int other = 3;\n')
        version=digest(self.file.read_bytes())
        edits=[{'kind':'edit','path':'input/value.c','expected_sha256':version,
            'old_text':'value = 1','new_text':'value = 2','reason':'First original rationale.'},
            {'kind':'edit','path':'input/value.c','expected_sha256':version,
            'old_text':'other = 3','new_text':'other = 4','reason':'Second original rationale.'}]
        report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},
                                   {'action':'apply_edits','edits':edits},{'action':'finish'}])
        link=self.links(report)[0]
        self.assertEqual(link['paths'],['input/value.c'])
        self.assertEqual([row['reason'] for row in link['edits']],['First original rationale.','Second original rationale.'])
        self.assertNotEqual(link['before_candidate_sha256'],link['candidate_sha256'])

    def test_net_reversion_keeps_distinct_transactions_and_shows_historical_reason(self):
        revert=self.edit(old='2',new='1',version=digest(b'int value = 2;\n'))
        revert['edits'][0]['reason']='Reverse the previous candidate; this reason is historical.'
        report,provider,_=self.run_script([{'action':'read_file','path':'input/value.c'},self.edit(),
            {'action':'read_file','path':'input/value.c'},revert,self.edit(),{'action':'finish'}],context_bytes=16000)
        links=self.links(report)
        self.assertEqual(len(links),2)
        self.assertNotEqual(links[0]['transaction_id'],links[1]['transaction_id'])
        self.assertEqual(links[0]['candidate_sha256'],links[1]['before_candidate_sha256'])
        self.assertEqual(links[0]['before_candidate_sha256'],links[1]['candidate_sha256'])
        self.assertEqual(report['candidate']['modified_paths'],[])
        self.assertFalse(report['tool_results'][-2]['ok'],'History cannot authorize editing a reverted file')
        data=[json.loads(row['content']) for row in json.loads(provider.bodies[-1])['input']
              if row.get('role')=='user' and 'versioned_projection' in row.get('content','')][0]
        overview=data['candidate_overview']
        self.assertEqual(overview['modified_paths_total'],0)
        self.assertEqual(overview['changes'],[])
        self.assertEqual(overview['edit_history']['records'][0]['transaction_id'],links[-1]['transaction_id'])
        self.assertEqual(overview['edit_history']['records'][0]['edits'][0]['reason'],revert['edits'][0]['reason'])

    def test_checkpoint_resume_preserves_before_after_chain_without_duplicates(self):
        first,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},self.edit(),
                                  TransportError('model_http_401','authentication',False)])
        saved=self.links(first)[0]
        report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},
            self.edit(old='2',new='3',version=digest(b'int value = 2;\n')),{'action':'finish'}],resume=True)
        self.assertTrue(report['recovery']['resumed'])
        self.assertEqual(len(self.links(report)),2)
        self.assertEqual(self.links(report)[0],saved)
        self.assertEqual(self.links(report)[1]['before_candidate_sha256'],saved['candidate_sha256'])
        self.assertEqual(self.links(report)[1]['candidate_sha256'],report['candidate']['candidate_sha256'])

    def test_compacted_real_request_shows_reason_and_no_hypothesis_is_invented(self):
        reason='Keep the existing architecture selection while correcting this literal.'
        edit=self.edit();edit['edits'][0]['reason']=reason
        (self.file.parent/'large.c').write_bytes(b'x'*16000+b'\n')
        report,provider,_=self.run_script([{'action':'read_file','path':'input/value.c'},edit,
            {'action':'read_file','path':'input/large.c','limit':16001},{'action':'finish'}],context_bytes=16000)
        self.assertEqual(report['hypothesis_ledger']['items'],[])
        data=[json.loads(row['content']) for row in json.loads(provider.bodies[-1])['input']
              if row.get('role')=='user' and 'versioned_projection' in row.get('content','')][0]
        history=data['candidate_overview']['edit_history']
        self.assertEqual(history['records'][0]['edits'][0]['reason'],reason)
        self.assertFalse(history['records'][0]['grants_source_observation'])
        self.assertEqual(history['records'][0]['target_validation'],'not_run')


class RationaleProjectionTests(unittest.TestCase):
    def row(self,ident='tx-small',reason='Original complete rationale.'):
        return {'transaction_id':ident,'before_candidate_sha256':'a'*64,'candidate_sha256':'b'*64,
            'status':'committed','edits':[{'path':'input/a.c','kind':'edit','reason':reason}],
            'paths':['input/a.c'],'basis':[],'knowledge_refs':[], 'hypothesis_ids':[],
            'hypothesis_snapshots':[],'association':'source_overlap_not_causal_proof',
            'judgment':'model_reported','evidence_scope':'historical_pre_edit',
            'target_validation':'not_run','root_cause_verified':False,'grants_source_observation':False}

    def test_restoring_oversized_history_preserves_other_complete_transactions(self):
        from src.hypothesis_ledger import HypothesisLedger
        from src.inquiry_state import InquiryState
        ledger=HypothesisLedger(InquiryState(log_sha256='a'*64))
        state=ledger.export()
        state['links']=[self.row(),self.row('legacy-large','大'*30000)]
        ledger.restore(state)
        self.assertEqual([row['transaction_id'] for row in ledger.patch_history()['records']],['tx-small'])
        self.assertEqual(ledger.patch_history()['omitted_records'],1)

    def test_huge_recent_record_does_not_hide_older_complete_record(self):
        small=self.row()
        history={'records':[small,self.row('tx-large','中文理由'*1500)],'omitted_records':2}
        result=candidate_overview({'candidate_sha256':'b'*64,'modified_paths':[],'changes':[],'diff':''},2400,history)
        self.assertLessEqual(overview_bytes(result),2400)
        self.assertEqual(result['edit_history']['records'][0]['edits'],small['edits'])
        self.assertEqual(result['edit_history']['omitted_records'],1)
        self.assertEqual(result['edit_history']['storage_omitted_records'],2)

    def test_history_respects_existing_slot_and_actual_wire_size_at_multibyte_limits(self):
        context=EvidenceContext({})
        context.set_candidate({'candidate_sha256':'b'*64,'modified_paths':[],'changes':[],'diff':''})
        history={'records':[self.row(reason='原始完整理由')],'omitted_records':0}
        for limit in (600,1200,2048,3000,6000,12000,50000):
            with self.subTest(limit=limit):
                try:messages,visible,stats=context.project(limit,0,patch_history=history)
                except AgentError as exc:
                    self.assertEqual(str(exc),'evidence_projection_base_exceeds_limit');continue
                self.assertLessEqual(len(json_bytes(messages)),limit)
                self.assertLessEqual(stats['candidate_slot_bytes'],4096)
                self.assertEqual(visible,[])
                data=json.loads(messages[0]['content'])
                if data['candidate_overview'] is None:self.assertTrue(data['candidate_overview_omitted'])
                else:
                    for row in data['candidate_overview']['edit_history']['records']:
                        self.assertEqual(row['edits'][0]['reason'],'原始完整理由')
