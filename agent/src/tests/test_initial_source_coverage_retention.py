"""Real native initial originals, independent of path order or file names.

All requests are parsed synthetic envelopes with private temporary ledgers.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from src.common import AgentError, digest
from src.context_manager import ContextManager, merged
from src.request_planner import RequestPlanner
from src.tests import test_runtime as fixtures


class InitialSourceCoverageRetentionTests(unittest.TestCase):
    def fixture(self, size=8270, *, count=39, reverse=False, unicode=False):
        fixture=fixtures.RuntimeTests('runTest');fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.file.unlink()
        path='input/z_directory/renamed_contract.h' if reverse else 'input/a_directory/current_origin.c'
        fixture.file=fixture.root/'work/repo'/path
        fixture.file.parent.mkdir(parents=True,exist_ok=True)
        body=('/* observed current original */\n'+('界' if unicode else 'x')*size)[:size]
        fixture.file.write_bytes(body.encode())
        paths=[path]+[f'input/{"a" if reverse else "z"}_unrelated/{i:03}.c' for i in range(count-1)]
        for name in reversed(paths) if reverse else paths:
            if name==path:continue
            target=fixture.root/'work/repo'/name;target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(b'/* unrelated and never observed */\n')
        (fixture.root/'input/initial-build.log').write_bytes(('error: unresolved declaration in '+path+'\n').encode())
        diagnosis={'stage':'compile','log_lines':[1],
            'hypothesis':'The actual initial original needs one bounded external discriminator.',
            'hypothesis_status':'suspected','supporting_evidence':['Log line 1 names the observed declaration.'],
            'opposing_evidence':[],'missing_information':['The external discriminator is unverified.'],
            'source_evidence':[{'path':path,'sha256':digest(body.encode()),'offset':0,'end_offset':size}],
            'next_step':'Read the registered source discriminator, or finish with the limitation.',
            'next_action':'fill_gap','gaps':[{'id':'G-next','question':'What is the observed current discriminator?',
                'target':{'tool':'read_file','path':path,'offset':0,'limit':32},
                'expected_discriminator':'The exact current observed prefix.','status':'open'}]}
        return fixture,path,body,diagnosis

    def run_native(self,fixture,script,*,level=1,label='default'):
        captures=[]
        original_rebuild=ContextManager.rebuild;original_plan=RequestPlanner.plan
        def rebuilt(context,requested,budget):
            return original_rebuild(context,level,{**budget,'context_history_byte_limit':5000} if level==2 else budget)
        def planned(planner,provider,prompt,context,budget,ledger,**options):
            result=original_plan(planner,provider,prompt,context,budget,ledger,**options)
            captures.append((deepcopy(context),deepcopy(options['workflow']),deepcopy(result)))
            return result
        with patch.object(ContextManager,'rebuild',rebuilt),patch.object(RequestPlanner,'plan',planned):
            report,provider,ledger=fixture.run_script(script,protocol_profile='deepseek',max_attempts=10,
                max_output=4096,rag_enabled=False)
        audit=json.loads((fixture.output/'history.json').read_text(encoding='utf-8'))
        receipts={x['call_id']:json.loads(x['output']) for x in audit if x.get('type')=='function_call_output'}
        folder=os.environ.get('BUILD_BENCH_INITIAL_SOURCE_EVIDENCE_DIR')
        if folder:
            directory=Path(folder);directory.mkdir(parents=True,exist_ok=True)
            packet={'test':self.id(),'real_http':0,'target_full_builds':0,'receipts':receipts,
                'workflow':report['workflow'],'candidate':report['candidate'],'termination':report['termination'],
                'wire':[{'request':i+1,'body_sha256':digest(body),'body':json.loads(body),
                    'metrics':captures[i][2].metrics,'private_workflow':captures[i][1].state()}
                    for i,body in enumerate(provider.bodies)]}
            (directory/(self._testMethodName+'-'+label+'.json')).write_text(
                json.dumps(packet,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertTrue(all(x[2].code is None for x in captures))
        self.assertEqual(ledger.summary()['attempts'],len(provider.bodies))
        return report,provider,receipts,captures

    @staticmethod
    def actual_fragments(history,path,sha):
        facts=json.loads(history[0]['content'])
        pieces=deepcopy(facts.get('sources',{}).get(path,{}).get('fragments',[]))
        for message in history[1:]:
            if message.get('type')!='function_call_output':continue
            receipt=json.loads(message['output'])
            if (receipt.get('ok') and receipt.get('path')==path and receipt.get('sha256')==sha
                    and isinstance(receipt.get('content'),str)):
                pieces.append({'offset':receipt['offset'],'end_offset':receipt['offset']+len(receipt['content']),
                    'content':receipt['content']})
        return pieces

    def assert_original(self,provider,captures,index,path,body):
        sha=digest(body.encode())
        pieces=self.actual_fragments(provider.histories[index],path,sha)
        self.assertEqual(merged([[x['offset'],x['end_offset']] for x in pieces]),[[0,len(body)]],
            'Every actually observed character needed by the first diagnosis must be serialized, not merely claimed visible.')
        for piece in pieces:
            self.assertEqual(piece['content'],body[piece['offset']:piece['end_offset']])
        facts=json.loads(provider.histories[index][0]['content'])
        self.assertEqual(facts['sources'][path]['sha256'],sha)
        self.assertEqual(facts['sources'][path]['observed_ranges'],[[0,len(body)]])
        # A retained native tail is serialized once, outside the facts body.
        # Facts describe their own fragments; the controller's private visibility
        # must include that independently inspected native original too.
        self.assertEqual(facts['sources'][path]['model_visible_ranges'],merged(
            [[x['offset'],x['end_offset']] for x in facts['sources'][path]['fragments']]))
        self.assertEqual(merged([[x['offset'],x['end_offset']] for x in captures[index][0].visible[path]]),[[0,len(body)]])
        self.assertEqual(captures[index][2].metrics['reserved_tokens'],len(provider.bodies[index])+512+provider.output_limits[index])
        self.assertLessEqual(captures[index][2].metrics['reserved_tokens'],captures[index][2].metrics['remaining_tokens_before'])

    def test_large_first_read_small_tail_before_first_diagnosis_survives_native_wire(self):
        for level,size,count,reverse in ((1,8193,39,False),(1,8270,97,True),(2,8192,97,False),(2,8272,39,True)):
            with self.subTest(level=level,size=size,count=count,reverse=reverse):
                fixture,path,body,diagnosis=self.fixture(size,count=count,reverse=reverse)
                prefix=min(8192,size-1)
                report,provider,receipts,captures=self.run_native(fixture,[{'action':'list_files','limit':200},
                    {'action':'read_file','path':path,'offset':0,'limit':prefix},
                    {'action':'read_file','path':path,'offset':prefix,'limit':size-prefix},
                    {'action':'record_diagnosis','diagnosis':diagnosis},
                    {'action':'finish','message':'No candidate; the exact original is observed, external discriminator unverified.'}],
                    level=level,label=f'{level}-{size}-{count}-{reverse}')
                self.assertTrue(receipts['call2_0']['ok']);self.assertTrue(receipts['call3_0']['ok'])
                self.assert_original(provider,captures,3,path,body)
                self.assertTrue(receipts['call4_0']['ok'])
                self.assertEqual(report['workflow']['gaps'][0]['id'],'G-next')
                self.assertFalse(report['workflow']['pending_recovery'])
                self.assertFalse(report['candidate']['modified_paths'])
                self.assertEqual(fixture.file.read_bytes(),body.encode())
                self.assertTrue(receipts['call5_0']['finished'])

    def test_multiple_real_piece_union_and_utf8_before_first_diagnosis(self):
        for unicode in (False,True):
            with self.subTest(unicode=unicode):
                fixture,path,body,diagnosis=self.fixture(8270,count=97,reverse=True,unicode=unicode)
                reads=[{'action':'read_file','path':path,'offset':a,'limit':b-a}
                    for a,b in ((0,8100),(5000,8270))]
                _,provider,receipts,captures=self.run_native(fixture,[{'action':'list_files','limit':200},*reads,
                    {'action':'record_diagnosis','diagnosis':diagnosis},
                    {'action':'finish','message':'No candidate; exact character offsets and original observations retained.'}],
                    level=2,label=str(unicode))
                self.assert_original(provider,captures,3,path,body)
                self.assertTrue(receipts['call4_0']['ok'])
                if unicode:self.assertGreater(len(body.encode()),2*len(body))

    def test_private_initial_snapshot_cannot_supply_missing_body_stale_hash_or_unrelated_path(self):
        fixture,path,body,diagnosis=self.fixture()
        _,_,_,captures=self.run_native(fixture,[{'action':'list_files','limit':200},
            {'action':'read_file','path':path,'offset':0,'limit':8192},
            {'action':'read_file','path':path,'offset':8192,'limit':78},
            {'action':'record_diagnosis','diagnosis':diagnosis},
            {'action':'finish','message':'Only observed source; no candidate.'}],label='controls')
        original,workflow,_=captures[3]
        for control in ('missing_body','stale_hash','unrelated_new_path'):
            with self.subTest(control=control):
                context=deepcopy(original);context.groups=[]
                if control=='missing_body':context.sources[path]['fragments']=[]
                elif control=='stale_hash':context.sync({**context.current_versions,path:digest(b'new current source\n')})
                else:
                    extra='input/new_unrelated.h';text='unrelated never authorized source\n'*400
                    context.current_versions[extra]=digest(text.encode())
                    context.observe('read_file',{'path':extra},{'ok':True,'path':extra,'sha256':digest(text.encode()),
                        'offset':0,'total':len(text),'content':text,'complete':True})
                history,_=context.rebuild(2,{'remaining_calls':5,'context_history_byte_limit':5000})
                facts=json.loads(history[0]['content'])
                if control=='missing_body':
                    self.assertFalse(facts['sources'][path]['model_visible_ranges'])
                    with self.assertRaises(AgentError):context.require_visible_diagnosis(diagnosis)
                    self.assertFalse(workflow.pending_recovery)
                elif control=='stale_hash':self.assertNotIn(path,facts['sources'])
                else:self.assertFalse(any(a==0 and b==len(text) for a,b in facts['sources'].get(extra,{}).get('model_visible_ranges',[])))

    def test_accepted_diagnosis_retires_initial_original_authority(self):
        fixture,path,body,diagnosis=self.fixture()
        _,_,receipts,captures=self.run_native(fixture,[{'action':'list_files','limit':200},
            {'action':'read_file','path':path,'offset':0,'limit':8192},
            {'action':'read_file','path':path,'offset':8192,'limit':78},
            {'action':'record_diagnosis','diagnosis':diagnosis},
            {'action':'finish','message':'No candidate; diagnosis accepted and gap unresolved.'}],label='retirement')
        self.assertTrue(receipts['call4_0']['ok'])
        context=deepcopy(captures[4][0]);context.groups=[]
        context.diagnosis['source_evidence']=[{'path':path,'sha256':digest(body.encode()),'offset':0,'end_offset':32}]
        history,_=context.rebuild(2,{'remaining_calls':5,'context_history_byte_limit':5000})
        facts=json.loads(history[0]['content'])
        self.assertFalse(any(a==0 and b==len(body) for a,b in facts['sources'][path]['model_visible_ranges']))


if __name__=='__main__':unittest.main()
