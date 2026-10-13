"""Actual native open-gap originals survive compression without new authority."""
from copy import deepcopy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from src.budget import CaseBudget, Ledger
from src.common import AgentError, digest
from src.controller import SYSTEM
from src.request_planner import RequestPlanner
from src.source_tools import SourceTools
from src.tests import test_gap_judgment_scope as native_fixture


class OpenGapSourceRetentionTests(unittest.TestCase):
    def setUp(self):
        self.harness = native_fixture.GapJudgmentScopeTests('runTest')
        self.addCleanup(self.harness.doCleanups)

    def scenario(self, size=2200, *, renamed=False, count=39, status='open', unicode=False):
        fixture = self.harness.fixture()
        fixture.file.unlink()
        path = 'input/z_directory/renamed_contract.h' if renamed else 'input/a_directory/current_origin.c'
        fixture.file = fixture.root/'work/repo'/path
        fixture.file.parent.mkdir(parents=True,exist_ok=True)
        prefix = ('/* genuine prefix */\n'*50).ljust(1200,' ')[:1200]
        filler = '界' if unicode else 'x'
        marker = '\nint retained_slot = 1;\n'
        chunk = ('/* current discriminator */\n'+filler*size)[:size-len(marker)]+marker
        body = prefix+chunk+'\n/* never observed suffix */\n'+'q'*5000
        fixture.file.write_bytes(body.encode())
        paths = [path]+[f'input/{"a" if renamed else "z"}_unrelated/{i:03}.c' for i in range(count-1)]
        for name in reversed(paths) if renamed else paths:
            if name==path:continue
            target=fixture.root/'work/repo'/name;target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(b'/* unrelated source */\n')
        (fixture.root/'input/initial-build.log').write_bytes((path+':1: error: unresolved current declaration\n').encode())
        diagnosis = {'stage':'compile','log_lines':[1],'hypothesis':'The observed prefix needs one exact current source discriminator.',
            'supporting_evidence':['Log line 1 identifies the current source.'],'opposing_evidence':[],
            'missing_information':['The accepted original target range.'],'next_step':'Read the registered target and update the judgment.',
            'source_evidence':[{'path':path,'sha256':digest(body.encode()),'offset':0,'end_offset':1200}],
            'hypothesis_status':'suspected','next_action':'fill_gap','gaps':[{'id':'G-original',
                'question':'Which actual declaration is in this exact current range?',
                'target':{'tool':'read_file','path':path,'offset':1200,'limit':size},
                'expected_discriminator':'The actual current original declaration.','status':status}]}
        first={'action':'read_file','path':path,'offset':0,'limit':1200}
        read={'action':'read_file','path':path,'offset':1200,'limit':size,
            'evidence':{'gap_id':'G-original','reason':'Read only the exact accepted original target.'}}
        return fixture,path,body,chunk,diagnosis,first,read

    def run_native(self, fixture, script, label, *, attempts=8):
        result=self.harness.run_native(fixture,script,max_attempts=attempts,context_bytes=5000)
        report,provider,receipts,captures=result
        folder=os.environ.get('BUILD_BENCH_OPEN_GAP_EVIDENCE_DIR')
        if folder:
            directory=Path(folder);directory.mkdir(parents=True,exist_ok=True)
            packet={'test':self.id(),'real_http':0,'target_full_builds':0,'receipts':receipts,
                'workflow':report['workflow'],'candidate':report['candidate'],
                'wire':[{'request':i+1,'body_sha256':digest(body),'body':json.loads(body),
                    'metrics':captures[i][2].metrics,'private_workflow':captures[i][1].state()}
                    for i,body in enumerate(provider.bodies)]}
            (directory/(self._testMethodName+'-'+label+'.json')).write_text(json.dumps(packet,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        return result

    def test_1999_2000_2001_2200_current_gap_chunks_survive_native_wire(self):
        for size in (1999,2000,2001,2200):
            for renamed in (False,True):
                with self.subTest(bytes=size,renamed=renamed):
                    fixture,path,body,chunk,diagnosis,first,read=self.scenario(size,renamed=renamed,
                        count=97 if renamed else 39,status='still_open' if renamed else 'open')
                    report,provider,receipts,captures=self.run_native(fixture,[
                        {'action':'list_files','limit':200},first,
                        {'action':'record_diagnosis','diagnosis':diagnosis},read,
                        {'action':'finish','message':'No candidate; actual observations need a model judgment and independent target validation.'}],
                        f'{size}-{renamed}')
                    self.assertTrue(receipts['call3_0']['ok'])
                    self.assertTrue(receipts['call4_0']['ok'])
                    self.assertEqual(receipts['call4_0']['content'],chunk)
                    self.assertEqual(receipts['call4_0']['sha256'],digest(body.encode()))
                    context,workflow,plan=captures[4]
                    self.assertEqual(plan.metrics['level'],2)
                    self.assertEqual(workflow.reads_since_diagnosis,1)
                    self.assertEqual(workflow.gaps[0]['status'],diagnosis['gaps'][0]['status'])
                    self.assertEqual(workflow.gap_observations['G-original']['target'],diagnosis['gaps'][0]['target'])
                    self.assertTrue(workflow.gap_observations['G-original']['new_evidence'])
                    facts=json.loads(provider.histories[4][0]['content']);source=facts['sources'][path]
                    self.assertEqual(source['sha256'],digest(body.encode()))
                    self.assertEqual(source['observed_ranges'],[[0,1200+size]])
                    self.assertTrue(any(x['offset']<=1200 and x['end_offset']>=1200+size
                        and chunk in x['content'] for x in source['fragments']),
                        'Actual successful registered gap original must remain in the next serialized model request.')
                    self.assertEqual(source['model_visible_ranges'],[[0,1200+size]])
                    self.assertTrue(workflow.redundant_candidate_read(read,context))
                    self.assertEqual(plan.metrics['request_scope_reason'],'gap_judgment_ready')
                    self.assertEqual(native_fixture.names(provider.bodies[4]),['record_diagnosis','apply_edits','finish'])
                    self.assertEqual(facts['budget']['allowed_tools'],native_fixture.names(provider.bodies[4]))
                    self.assertEqual(facts['repair_workflow']['expected_next_actions'],facts['budget']['allowed_tools'])
                    self.assertEqual(plan.metrics['reserved_tokens'],len(provider.bodies[4])+512+plan.max_output)
                    self.assertLessEqual(plan.metrics['reserved_tokens'],plan.metrics['remaining_tokens_before'])
                    self.assertFalse(report['candidate']['modified_paths'])
                    self.assertEqual(fixture.file.read_bytes(),body.encode())

    def test_multibyte_current_original_and_never_read_suffix_have_honest_offsets(self):
        fixture,path,body,chunk,diagnosis,first,read=self.scenario(3200,renamed=True,count=97,unicode=True)
        _,provider,receipts,captures=self.run_native(fixture,[{'action':'list_files'},first,
            {'action':'record_diagnosis','diagnosis':diagnosis},read,
            {'action':'finish','message':'No candidate; only real original source observations.'}],'utf8')
        self.assertGreater(len(chunk.encode()),2000)
        self.assertEqual(receipts['call4_0']['content'],chunk)
        context,workflow,_=captures[4]
        source=json.loads(provider.histories[4][0]['content'])['sources'][path]
        self.assertEqual(source['model_visible_ranges'],[[0,4400]])
        self.assertEqual(''.join(x['content'] for x in source['fragments']),body[:4400])
        self.assertNotIn('never observed suffix',''.join(x['content'] for x in source['fragments']))
        self.assertFalse(workflow.redundant_candidate_read({'action':'read_file','path':path,'offset':4400,'limit':128},context))

    def test_unregistered_or_mismatched_gap_never_registers_or_supplies_originals(self):
        for kind in ('fake_id','mismatched_target'):
            with self.subTest(kind=kind):
                fixture,path,body,_,diagnosis,first,read=self.scenario()
                refused=deepcopy(read)
                if kind=='fake_id':refused['evidence']['gap_id']='not-registered'
                else:refused['limit']+=1
                report,provider,receipts,captures=self.run_native(fixture,[{'action':'list_files'},first,
                    {'action':'record_diagnosis','diagnosis':diagnosis},refused,
                    {'action':'finish','message':'The refused target was not observed; no candidate applied.'}],kind)
                self.assertFalse(receipts['call4_0']['ok'])
                self.assertFalse(report['workflow']['gap_observations'])
                source=json.loads(provider.histories[4][0]['content'])['sources'][path]
                self.assertEqual(source['observed_ranges'],[[0,1200]])
                self.assertTrue(all(x['end_offset']<=1200 for x in source['fragments']))
                self.assertIn('read_file',native_fixture.names(provider.bodies[4]))
                self.assertEqual(captures[4][2].metrics['request_scope_reason'],'gap_evidence')
                self.assertFalse(report['candidate']['modified_paths'])
                self.assertEqual(fixture.file.read_bytes(),body.encode())

    def test_stale_receipt_and_changed_version_do_not_authorize_original_visibility(self):
        fixture,path,body,_,diagnosis,first,read=self.scenario()
        _,provider,_,captures=self.run_native(fixture,[{'action':'list_files'},first,
            {'action':'record_diagnosis','diagnosis':diagnosis},read,
            {'action':'finish','message':'Real current original read; no candidate.'}],'snapshots')
        original_context,original_workflow,_=captures[4]
        ledger=Ledger(fixture.root/'output/private-safety-ledger.json')
        for control in ('changed_version','stale_receipt','unregistered_observation','missing_receipt',
                        'mismatched_observation','missing_original'):
            with self.subTest(control=control):
                context,workflow=deepcopy(original_context),deepcopy(original_workflow)
                if control=='changed_version':context.sync({**context.current_versions,path:digest(b'changed current source\n')})
                elif control=='stale_receipt':workflow.gap_observations['G-original']['sha256']='0'*64
                elif control=='unregistered_observation':workflow.gap_observations={'not-registered':workflow.gap_observations['G-original']}
                elif control=='missing_receipt':workflow.gap_observations['G-original'].pop('receipt_sha256')
                elif control=='mismatched_observation':workflow.gap_observations['G-original']['target']['offset']+=1
                else:context.sources[path]['fragments']=[piece for piece in context.sources[path]['fragments'] if piece['offset']==0]
                context.workflow=workflow.state()
                context.groups=[]
                history,_=context.rebuild(2,{'remaining_calls':5,'context_history_byte_limit':5000})
                source=json.loads(history[0]['content']).get('sources',{}).get(path,{})
                if control=='changed_version':
                    self.assertFalse(source)
                    self.assertEqual(context.diagnosis['status'],'stale_after_source_change')
                else:
                    self.assertFalse(any(a<=1200 and b>=3400 for a,b in source.get('model_visible_ranges',[])))
                self.assertFalse(workflow.redundant_candidate_read(read,context))
        context,workflow=deepcopy(original_context),deepcopy(original_workflow)
        result=RequestPlanner(4096).plan(provider,SYSTEM,context,CaseBudget(),ledger,
            stage='case1',input_price=2,output_price=8,pricing_basis='offline',remaining_calls=1,workflow=workflow)
        self.assertEqual(result.allowed_tools,('finish',))
        self.assertEqual(native_fixture.names(result.body),['finish'])
        self.assertFalse(context.visible)
        self.assertEqual(workflow.gaps[0]['status'],'open')

    def test_real_transaction_failure_and_later_schema_error_keep_recovery_and_lock(self):
        fixture,path,body,_,diagnosis,first,read=self.scenario()
        edit={'action':'apply_edits','edits':[{'kind':'edit','path':path,'expected_sha256':digest(body.encode()),
            'old_text':'retained_slot = 1','new_text':'retained_slot = 2','reason':'A bounded synthetic edit from the observed original.'}]}
        invalid=deepcopy(edit);invalid['diagnosis']=deepcopy(diagnosis)
        invalid['diagnosis']['candidate_plan']={'changes':[],'behavior_change':'local proposal','expected_effect':'local proposal',
            'risks':[],'unresolved':[]}
        with patch.object(SourceTools,'apply_edits',side_effect=AgentError('injected_backend_transaction_failure')):
            report,provider,receipts,captures=self.run_native(fixture,[{'action':'list_files'},first,
                {'action':'record_diagnosis','diagnosis':diagnosis},read,edit,invalid,
                read,
                {'action':'finish','message':'Transaction failed; current source and unresolved recovery retained.'}],
                'true-transaction',attempts=10)
        self.assertFalse(receipts['call5_0']['ok'])
        self.assertEqual(receipts['call5_0']['error_code'],'edit_transaction_failed')
        self.assertFalse(receipts['call6_0']['ok'])
        self.assertTrue(receipts['call7_0']['ok'])
        self.assertIn(path,report['workflow']['pending_recovery'])
        self.assertTrue(any(state.get('transaction_rejection') for state in report['workflow']['edit_failures'].values()))
        self.assertIn('read_file',native_fixture.names(provider.bodies[6]))
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertEqual(fixture.file.read_bytes(),body.encode())


if __name__=='__main__':unittest.main()
