"""Generic native checkpoint, evidence visibility and recovery contracts."""
from copy import deepcopy
import ast
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from src.common import AgentError,digest
from src.context_manager import ContextManager
from src.providers import Provider
from src.request_planner import RequestPlanner
from src.source_tools import SourceTools
from src.tool_registry import specs,gap_schema
from src.tests import test_runtime as fixtures


def names(body):
    return [tool.get('name') or tool.get('function',{}).get('name') for tool in json.loads(body)['tools']]


class DiagnosisCheckpointScopeTests(unittest.TestCase):
    def test_accepted_open_or_still_open_gap_cannot_be_bypassed_by_an_omitted_observed_read(self):
        for status in ('open','still_open'):
            with self.subTest(status=status):
                fixture=fixtures.RuntimeTests('runTest');fixture.setUp();self.addCleanup(fixture.doCleanups)
                extra='input/other/original.fragment';body=('unrelated observed original\n'+'z'*8192)[:8192]
                target=fixture.root/'work/repo'/extra;target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes(body.encode())
                (fixture.root/'input/initial-build.log').write_bytes(b'input/main.c:1: error: unsupported current flag\n')
                diagnosis={'stage':'compile','log_lines':[1],'hypothesis':'The current interface needs an exact discriminator.',
                    'hypothesis_status':'suspected','supporting_evidence':['Log line 1 identifies the source flag.'],
                    'opposing_evidence':[],'missing_information':['The accepted source character.'],
                    'source_evidence':[{'path':'input/main.c','sha256':digest(fixture.file.read_bytes())}],
                    'next_step':'Read the accepted discriminator.','next_action':'fill_gap',
                    'gaps':[{'id':'G-current','question':'Which exact flag occurs in this discriminator?',
                        'target':{'tool':'read_file','path':'input/main.c','offset':1,'limit':1},
                        'expected_discriminator':'The actual selected current character.','status':status}]}
                contexts=[];original_rebuild=ContextManager.rebuild;original_plan=RequestPlanner.plan
                def rebuilt(context,level,budget):
                    if any(gap.get('status') in ('open','still_open') for gap in context.workflow.get('gaps',[])):
                        return original_rebuild(context,2,{**budget,'context_history_byte_limit':9000})
                    return original_rebuild(context,level,budget)
                def plan(planner,provider,prompt,context,budget,ledger,**options):
                    result=original_plan(planner,provider,prompt,context,budget,ledger,**options)
                    contexts.append(deepcopy(context));return result
                with patch.object(ContextManager,'rebuild',rebuilt),patch.object(RequestPlanner,'plan',plan):
                    report,provider,_=fixture.run_script([{'action':'list_files'},
                        [{'action':'read_file','path':'input/main.c'},{'action':'read_file','path':extra}],
                        {'action':'record_diagnosis','diagnosis':diagnosis},
                        {'action':'read_file','path':extra,'offset':0,'limit':8192},
                        {'action':'read_file','path':'input/main.c','offset':1,'limit':1,
                            'evidence':{'gap_id':'G-current','reason':'Answer the accepted exact target.'}},
                        {'action':'finish','message':'No candidate; unverified target.'}],
                        protocol_profile='deepseek',max_attempts=8,rag_enabled=False)
                context=contexts[3]
                self.assertEqual(context.sources[extra]['sha256'],digest(body.encode()))
                self.assertEqual(context.sources[extra]['observed_ranges'],[[0,8192]])
                self.assertFalse(context.visible.get(extra))
                self.assertEqual(set(names(provider.bodies[3])),{'read_file','record_diagnosis','finish'})
                audit=json.loads((fixture.output/'history.json').read_text(encoding='utf-8'))
                paired={item['call_id']:json.loads(item['output']) for item in audit if item.get('type')=='function_call_output'}
                self.assertFalse(paired['call4_0']['ok'],'Omitted originals cannot bypass an existing accepted gap')
                self.assertEqual(paired['call4_0'].get('error_code'),'active_gap_required')
                self.assertTrue(paired['call5_0']['ok'])
                self.assertEqual(report['workflow']['gaps'][0]['id'],'G-current')
                self.assertFalse(report['candidate']['modified_paths'])

    def test_native_bounded_rehydration_survives_checkpoint_but_invented_gaps_and_new_tail_do_not(self):
        fixture=fixtures.RuntimeTests('runTest');fixture.setUp();self.addCleanup(fixture.doCleanups)
        path='input/contracts/dispatch.abi'
        body=('OBSERVED_HEADER\n'+'x'*8270)[:8270]
        target=fixture.root/'work/repo'/path;target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(body.encode())
        (fixture.root/'work/repo/input/note.txt').write_bytes(b'Unrelated supplemental note\n')
        (fixture.root/'input/initial-build.log').write_bytes((path+':1: error: unresolved peer binding\n').encode())
        original_rebuild=ContextManager.rebuild
        original_plan=RequestPlanner.plan
        observed=[]
        losses=[]
        def rebuilt(context,level,budget):
            if any(action=='read_file' and not receipt.get('ok')
                    for action,receipt in zip(context.last_actions,context.last_receipts)):
                if not losses:
                    losses.append(fixtures.evict_model_original(context,path,4096,4224))
                return original_rebuild(context,2,{**budget,'context_history_byte_limit':5000})
            return original_rebuild(context,level,budget)
        def plan(planner,provider,prompt,context,budget,ledger,**options):
            result=original_plan(planner,provider,prompt,context,budget,ledger,**options)
            observed.append((deepcopy(context),deepcopy(options['workflow'])))
            return result
        rehydrate={'action':'read_file','path':path,'offset':4096,'limit':128}
        with patch.object(ContextManager,'rebuild',rebuilt),patch.object(RequestPlanner,'plan',plan):
            report,provider,_=fixture.run_script([
                {'action':'list_files'}, {'action':'read_file','path':path},
                [{'action':'read_file','path':'input/note.txt'}, {'action':'read_file','path':'input/main.c'},
                    {'action':'read_file','path':path,'offset':8192,'limit':78}],
                {**rehydrate,'evidence':{'gap_id':'invented-range','reason':'Claim an unregistered question.'}},
                rehydrate, {'action':'read_file','path':path,'offset':8192,'limit':78},
                {'action':'finish','message':'No candidate; missing tail requires a legal diagnosis/gap.'}],
                protocol_profile='deepseek',max_attempts=10,rag_enabled=False)
        fixtures.save_body_loss_evidence(self._testMethodName,provider,report,losses)
        self.assertEqual(len(losses),1)
        self.assertEqual(losses[0]['before']['sha256'],digest(body.encode()))
        self.assertEqual(losses[0]['before']['observed_ranges'],losses[0]['after']['observed_ranges'])
        facts=json.loads(provider.histories[4][0]['content'])
        self.assertEqual(facts['sources'][path]['observed_ranges'],[[0,8192]])
        self.assertFalse(any(a<=4096 and b>=4224 for a,b in facts['sources'][path]['model_visible_ranges']))
        context,workflow=observed[4]
        self.assertGreaterEqual(workflow.ignored_checkpoints,2)
        self.assertEqual(context.current_versions[path],digest(body.encode()))
        self.assertEqual(context.sources[path]['observed_ranges'],[[0,8192]])
        self.assertFalse(any(a['offset']<=4096 and a['end_offset']>=4224 for a in context.visible.get(path,[])))
        self.assertIn('read_file',names(provider.bodies[4]))
        audit=json.loads((fixture.output/'history.json').read_text(encoding='utf-8'))
        paired={item['call_id']:json.loads(item['output']) for item in audit if item.get('type')=='function_call_output'}
        self.assertEqual(paired['call2_0']['content'],body[:8192])
        self.assertEqual(report['progress'][4]['new_source_chars'],0)
        self.assertFalse(paired['call4_0']['ok'])
        self.assertTrue(paired['call5_0']['ok'],'Previously observed current omitted range must be rehydratable')
        # Rehydration is the displayed/context observation, not a SourceTools
        # raw receipt field. The persistent workflow records that observation.
        self.assertGreaterEqual(report['workflow']['rehydration_reads'],1)
        self.assertEqual(paired['call5_0']['content'],body[4096:4224])
        self.assertFalse(paired['call6_0']['ok'])
        self.assertEqual(paired['call6_0'].get('error_code'),'diagnosis_checkpoint_required')
        self.assertFalse(report['workflow']['gaps'])
        self.assertFalse(report['candidate']['modified_paths'])

    def test_native_nonprefix_unicode_and_traceback_lines_preserve_only_observed_originals(self):
        variants=((False,'\n',''),(True,'\n','\u2028'*10),
            (True,'\r\n','\x85'*10),(True,'\r','\u2028'*10))
        for python_log,ending,separators in variants:
            with self.subTest(python_log=python_log,ending=repr(ending)):
                fixture=fixtures.RuntimeTests('runTest');fixture.setUp();self.addCleanup(fixture.doCleanups)
                path='input/renamed/运行桥.py' if python_log else 'input/contracts/dispatch.unit'
                lines=['# padding '+str(i)+' '+'a'*180+'\n' for i in range(1,61)]
                if python_log:
                    # Unicode separators inside a Python comment are not
                    # physical source newlines used by traceback line numbers.
                    lines[0]='# Unicode separators '+separators+'\n'
                lines[36]='selected_接口 = legacy_值\n'
                body=''.join(lines).replace('\n',ending)
                self.assertEqual(next(node for node in ast.parse(body).body if isinstance(node,ast.Assign)).lineno,37)
                source=fixture.root/'work/repo'/path;source.parent.mkdir(parents=True,exist_ok=True)
                source.write_bytes(body.encode('utf-8'))
                note=fixture.root/'work/repo/input/supplemental.note';note.write_bytes(b'Optional latest note\n')
                log=(f'  File "{path}", line 37, in launch\nRuntimeError: unsupported interface\n' if python_log else
                    f'{path}:37:5: error: unsupported interface\n')
                (fixture.root/'input/initial-build.log').write_bytes(log.encode('utf-8'))
                observed=[];original_rebuild=ContextManager.rebuild;original_plan=RequestPlanner.plan
                def rebuilt(context,level,budget):
                    if context.sources:
                        return original_rebuild(context,2,{**budget,'context_history_byte_limit':5000})
                    return original_rebuild(context,level,budget)
                def plan(planner,provider,prompt,context,budget,ledger,**options):
                    result=original_plan(planner,provider,prompt,context,budget,ledger,**options)
                    observed.append(deepcopy(context));return result
                with patch.object(ContextManager,'rebuild',rebuilt),patch.object(RequestPlanner,'plan',plan):
                    report,provider,_=fixture.run_script([{'action':'list_files'},
                        [{'action':'read_file','path':path},{'action':'read_file','path':'input/supplemental.note'}],
                        {'action':'finish','message':'No candidate; target unverified.'}],
                        protocol_profile='deepseek',max_attempts=8,rag_enabled=False)
                context=observed[2]
                self.assertEqual(context.current_versions[path],digest(body.encode()))
                marker=lines[36].rstrip('\n')
                context.require_visible_edit([{'kind':'edit','path':path,
                    'expected_sha256':digest(body.encode()),'old_text':marker}])
                self.assertIn(marker,json.dumps(json.loads(provider.bodies[2]),ensure_ascii=False))
                self.assertFalse(report['candidate']['modified_paths'])
                # Only the first 8192 current characters were observed. A real
                # log line beyond them must not create a source fragment.
                missing=deepcopy(context)
                missing.initial['failure_summary']['candidates']=[{'line':1,'text':path+':60: error: tail unknown'}]
                missing.log_windows={}
                missing.groups=[]
                history,_=missing.rebuild(2,{'remaining_calls':5,'context_history_byte_limit':5000})
                self.assertNotIn(lines[59].rstrip('\n'),json.dumps(history,ensure_ascii=False))
                self.assertFalse(any(piece['end_offset']>8192 for piece in missing.visible.get(path,[])))
        # A nonzero-offset receipt cannot establish physical line numbers from
        # file start, even though its hash and its own exact bytes are genuine.
        partial=fixtures.RuntimeTests('runTest');partial.setUp();self.addCleanup(partial.doCleanups)
        target=partial.root/'work/repo'/path;target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(body.encode('utf-8'))
        (partial.root/'input/initial-build.log').write_bytes(log.encode('utf-8'))
        contexts=[];original_plan=RequestPlanner.plan
        def captured(planner,provider,prompt,context,budget,ledger,**options):
            result=original_plan(planner,provider,prompt,context,budget,ledger,**options)
            contexts.append(deepcopy(context));return result
        with patch.object(RequestPlanner,'plan',captured):
            partial.run_script([{'action':'list_files'},
                {'action':'read_file','path':path,'offset':4096,'limit':128},
                {'action':'finish','message':'Only a nonprefix fragment was observed; no candidate.'}],
                protocol_profile='deepseek',max_attempts=8,rag_enabled=False)
        partial_context=contexts[2]
        self.assertEqual(partial_context.sources[path]['observed_ranges'],[[4096,4224]])
        self.assertEqual(partial_context.current_versions[path],digest(body.encode('utf-8')))
        self.assertFalse(any(piece['offset']<4096 or piece['end_offset']>4224
            for piece in partial_context.visible.get(path,[])))
        with self.assertRaises(AgentError):
            partial_context.require_visible_edit([{'kind':'edit','path':path,
                'expected_sha256':digest(body.encode()),'old_text':lines[36].rstrip('\n')}])

    def test_native_log_window_bounds_match_wire_feedback_and_registered_targets(self):
        fixture=fixtures.RuntimeTests('runTest');fixture.setUp();self.addCleanup(fixture.doCleanups)
        log=['progress '+str(i)+'\n' for i in range(1,201)]
        log[195]='input/main.c:1: error: unsupported interface\n'
        (fixture.root/'input/initial-build.log').write_bytes(''.join(log).encode())
        report,provider,_=fixture.run_script([
            [{'action':'list_files'},{'action':'read_log_window','start':1,'count':160}],
            {'action':'read_log_window','start':1,'count':100},{'action':'finish','message':'No candidate; unverified.'}],
            protocol_profile='deepseek',max_attempts=6,checkpoint_rounds=4,rag_enabled=False)
        audit=json.loads((fixture.output/'history.json').read_text(encoding='utf-8'))
        receipts=[json.loads(item['output']) for item in audit if item.get('type')=='function_call_output']
        self.assertTrue(receipts[0]['ok'])  # Legal list in the mixed batch executes.
        self.assertTrue(any(item.get('ok') and item.get('kind')=='log' and item.get('line_start')==1
            and '100: progress 100' in item.get('text','') for item in receipts))
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertFalse(report['workflow']['gaps'])
        plain=Provider('https://offline.invalid/v1','offline-key','offline-model',provider_id='deepseek',
            protocol='responses',mode='native',parameters={},tool_specs=specs())
        envelope={'status':'completed','output':[{'type':'function_call','call_id':'invalid-count',
            'name':'read_log_window','arguments':json.dumps({'start':1,'count':160})}]}
        parsed=plain.parse(envelope)
        wire=json.loads(provider.bodies[0])
        schema=next(tool for tool in wire['tools'] if tool['name']=='read_log_window')['parameters']['properties']
        missing=[]
        if schema['count'].get('minimum')!=1 or schema['count'].get('maximum')!=100:
            missing.append('actual wire count must be constrained to 1..100')
        if schema['start'].get('minimum')!=1:
            missing.append('actual wire start must be at least one')
        if parsed.calls[0].error!='invalid_tool_parameters' or (parsed.calls[0].refusal or {}).get('field')!='count':
            missing.append('native count160 must reject at field count before execution')
        refused=next(item for item in receipts if not item.get('ok'))
        if refused.get('field')!='count':
            missing.append('controller refusal must identify count, never edits')
        if gap_schema()['properties']['target']['properties']['count'].get('maximum')!=100:
            missing.append('registered target count must share the same 100-line maximum')
        self.assertFalse(missing,'; '.join(missing))

    def workspace(self,count,reverse=False):
        fixture=fixtures.RuntimeTests('runTest');fixture.setUp();self.addCleanup(fixture.doCleanups)
        fixture.file.unlink()
        base='input/omega' if reverse else 'input/alpha'
        leaves=('entry.bridge','dispatcher.flow','control.recipe','extra.note') if reverse else (
            'front.entry','handler.stage','build.recipe','optional.check')
        paths=[base+'/'+leaf for leaf in leaves]
        markers=['LAUNCH_CURRENT=stable\n','CALL_TARGET=old\n','SELECTED_API=legacy\n','UNRELATED_CHECK=present\n']
        bodies=[]
        for path,marker,length in zip(paths,markers,(76,7335,4606,96)):
            body=marker+'#'+(' filler\n'*2000)
            body=body[:length]
            target=fixture.root/'work/repo'/path;target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(body.encode('utf-8'));bodies.append(body)
        for i in range(count-4):
            path=fixture.root/'work/repo/input/.pc'/f'archived-{count-i if reverse else i:03d}'/'unrelated.txt'
            path.parent.mkdir(parents=True,exist_ok=True);path.write_text('irrelevant archived material\n',encoding='utf-8')
        (fixture.root/'input/initial-build.log').write_text(
            paths[1]+':1: error: unsupported CALL_TARGET=old while '+paths[2]+' selects SELECTED_API=legacy\n',encoding='utf-8')
        return fixture,paths,bodies,markers

    def run_native(self,fixture,script,*,reverse=False,compact_after_rejection=False,label='generic'):
        original_list=SourceTools.list_files
        original_rebuild=ContextManager.rebuild
        original_plan=RequestPlanner.plan
        contexts=[]
        def listed(tools,*args,**kwargs):
            value=original_list(tools,*args,**kwargs)
            if reverse:value['files']=list(reversed(value['files']))
            return value
        def rebuilt(context,level,budget):
            rejected=any(action in ('read_file','read_log_window','search_text','list_files','search_knowledge')
                and not receipt.get('ok') for action,receipt in zip(context.last_actions,context.last_receipts))
            if compact_after_rejection and rejected:
                budget={**budget,'context_history_byte_limit':13965}
                return original_rebuild(context,2,budget)
            return original_rebuild(context,level,budget)
        def plan(planner,provider,prompt,context,budget,ledger,**kwargs):
            result=original_plan(planner,provider,prompt,context,budget,ledger,**kwargs)
            contexts.append((deepcopy(context),deepcopy(kwargs['workflow'])))
            return result
        with patch.object(SourceTools,'list_files',listed),patch.object(ContextManager,'rebuild',rebuilt),patch.object(RequestPlanner,'plan',plan):
            report,provider,ledger=fixture.run_script(script,protocol_profile='deepseek',max_attempts=8,
                max_output=4096,rag_enabled=False)
        audit=json.loads((fixture.output/'history.json').read_text(encoding='utf-8'))
        receipts=[json.loads(item['output']) for item in audit if item.get('type')=='function_call_output']
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertFalse(report['candidate']['modified_paths'])
        return report,provider,contexts,receipts

    def test_complete_sources_at_checkpoint_use_existing_diagnosis_edit_finish_triad(self):
        for count,reverse in ((39,False),(97,True)):
            with self.subTest(count=count,reverse=reverse):
                fixture,paths,bodies,_=self.workspace(count,reverse)
                report,provider,contexts,_=self.run_native(fixture,[{'action':'list_files','limit':200},
                    [{'action':'read_file','path':path} for path in paths],{'action':'finish','message':'No target validation performed.'}],
                    reverse=reverse,label=str(count))
                context,workflow=contexts[2]
                self.assertEqual(workflow.phase,'diagnose')
                self.assertFalse(workflow.pending_recovery)
                self.assertEqual(len(context.discovered_files),count)
                for path,body in zip(paths,bodies):
                    self.assertEqual(context.current_versions[path],digest(body.encode()))
                    self.assertEqual(context.sources[path]['sha256'],digest(body.encode()))
                    context.require_visible_edit([{'kind':'replace','path':path,'expected_sha256':digest(body.encode())}])
                self.assertEqual(set(names(provider.bodies[2])),{'record_diagnosis','apply_edits','finish'},
                    'All observed source bodies are current and visible, but diagnose checkpoint exposes unrestricted reads')

    def test_rejected_redundant_gaps_do_not_erase_minimal_known_causal_originals(self):
        fixture,paths,bodies,markers=self.workspace(97,True)
        refused=[{'action':'read_file','path':path,'evidence':{'gap_id':'invented-'+str(i),
            'reason':'Reinspect already visible original'}} for i,path in enumerate(paths[1:3])]
        diagnosis={'stage':'compile','log_lines':[1],'hypothesis':'The observed log identifies incompatible launch selection.',
            'hypothesis_status':'suspected','supporting_evidence':['Log line 1 identifies the incompatible selection.'],
            'opposing_evidence':[],'missing_information':['Refresh the observed causal binding.'],
            'next_step':'Read the precisely registered discriminator.','next_action':'fill_gap','source_evidence':[],
            'gaps':[{'id':'G'+str(i),'question':'Which current selector does this observed path contain?',
                'target':{'tool':'read_file','path':path,'offset':0,'limit':8192},
                'expected_discriminator':'The exact current selector and invocation.','status':'open'} for i,path in enumerate(paths[1:3])]}
        report,provider,contexts,receipts=self.run_native(fixture,[{'action':'list_files','limit':200},
            [{'action':'read_file','path':path} for path in paths],refused,
            {'action':'record_diagnosis','diagnosis':diagnosis},{'action':'finish','message':'Unverified, no candidate.'}],
            reverse=True,compact_after_rejection=True,label='97-rejection')
        # An earlier execution-scope gate may reject these same illegal reads.
        # The historical error string is not the contract being fixed.
        self.assertEqual(sum(not x.get('ok') for x in receipts),2)
        self.assertFalse(any(gap['id'].startswith('invented-') for gap in report['workflow']['gaps']))
        before,_=contexts[2]
        after,workflow=contexts[3]
        for path,body in zip(paths,bodies):
            self.assertEqual(before.current_versions[path],digest(body.encode()))
            before.require_visible_edit([{'kind':'replace','path':path,'expected_sha256':digest(body.encode())}])
        self.assertFalse(workflow.pending_recovery)
        missing=[]
        for path,marker,body in zip(paths[1:3],markers[1:3],bodies[1:3]):
            try:after.require_visible_edit([{'kind':'edit','path':path,
                'expected_sha256':digest(body.encode()),'old_text':marker.rstrip('\n')}])
            except AgentError:missing.append(path)
        self.assertFalse(missing,'Level2 erased the previously visible minimal causal originals: '+', '.join(missing))

    def test_partial_8192_of_8270_tail_keeps_reads_but_checkpoint_guard_requires_real_gap(self):
        fixture=fixtures.RuntimeTests('runTest');fixture.setUp();self.addCleanup(fixture.doCleanups)
        path='input/contracts/variant.abi'
        prefix=('GENERIC_ABI_HEADER\n'+'x'*8192)[:8192]
        tail=('REQUIRED_PEER_BINDING=undecided\n'+'z'*78)[:78]
        target=fixture.root/'work/repo'/path;target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes((prefix+tail).encode('utf-8'))
        version=digest((prefix+tail).encode())
        note=fixture.root/'work/repo/input/note.txt';note.write_text('Supplemental unrelated note\n',encoding='utf-8')
        (fixture.root/'input/initial-build.log').write_text(path+':1: error: required peer binding needs tail evidence\n',encoding='utf-8')
        diagnosis={'stage':'compile','log_lines':[1],'hypothesis':'The initial error needs the unobserved current tail.',
            'hypothesis_status':'suspected','supporting_evidence':['Log line 1 names the current binding.'],
            'opposing_evidence':[],'missing_information':['Last 78 characters of the current file.'],
            # Citation is the exact currently visible header, never a claim
            # that the planner retained the entire previously observed page.
            'source_evidence':[{'path':path,'sha256':version,'offset':0,'end_offset':64}],
            'next_step':'Read the exact registered tail.','next_action':'fill_gap',
            'gaps':[{'id':'tail-current','question':'Which peer binding occurs in the unobserved tail?',
                'target':{'tool':'read_file','path':path,'offset':8192,'limit':78},
                'expected_discriminator':'The actual current last 78 characters.','status':'open'}]}
        script=[{'action':'list_files'},{'action':'read_file','path':path},
            [{'action':'read_file','path':'input/note.txt'}, {'action':'read_file','path':'input/main.c'},
                {'action':'read_file','path':path,'offset':8192,'limit':78}],
            {'action':'record_diagnosis','diagnosis':diagnosis},
            {'action':'read_file','path':path,'offset':8192,'limit':78,
                'evidence':{'gap_id':'tail-current','reason':'Answer the accepted current tail discriminator.'}},
            {'action':'finish','message':'Source tail observed; target build remains unverified.'}]
        _,provider,contexts,receipts=self.run_native(fixture,script,label='partial-tail')
        context,_=contexts[2]
        self.assertEqual(context.sources[path]['observed_ranges'],[[0,8192]])
        self.assertEqual(context.sources[path]['total'],8270)
        self.assertIn('read_file',names(provider.bodies[2]))
        self.assertTrue(any(x.get('error_code')=='diagnosis_checkpoint_required' for x in receipts))
        self.assertEqual(set(names(provider.bodies[4])),{'read_file','record_diagnosis','finish'})
        self.assertTrue(any(x.get('ok') and x.get('path')==path and x.get('offset')==8192
            and x.get('content')==tail for x in receipts))


if __name__=='__main__':unittest.main()
