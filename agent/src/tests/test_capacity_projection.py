"""Generic native capacity regression; fixture usage is offline input, not real HTTP.

The complete Provider/controller/workflow/compression/planning/wire chain is
exercised using private temporary workspaces and ledgers. Production Cases,
SYSTEM, knowledge and historical evidence are never modified by this fixture.
"""
from __future__ import annotations
from copy import deepcopy
import os
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.budget import CaseBudget, Ledger
from src.case_loader import Workspace
from src.common import digest, write_json
from src.context_manager import ContextManager
from src.controller import run
from src.providers import Provider
from src.repair_workflow import RepairWorkflow
from src.request_planner import RequestPlanner
from src.tool_registry import specs

FIXTURE = json.loads((Path(__file__).parent / 'fixtures/capacity-generic-native.json').read_text(encoding='utf-8'))

def encoded(value):
    return json.dumps(value,ensure_ascii=False,separators=(',',':'))

def facts_from(body):
    return json.loads(next(x['content'] for x in body['input'] if x.get('role')=='user'))

def wire_tools(body):
    return [x['name'] for x in body['tools']]

def nested_sizes(value):
    if isinstance(value,dict):
        return {k:{'bytes':len(encoded(v).encode()),'children':nested_sizes(v)} for k,v in value.items()}
    if isinstance(value,list):
        return {str(i):{'bytes':len(encoded(v).encode()),'children':nested_sizes(v)} for i,v in enumerate(value)}
    return None


def pipeline(variant, *, token_delta=0, case_id=None, candidate=False, full_candidate_citations=False, refused_action=None):
    data = deepcopy(FIXTURE)
    data['usage'][3]['completion_tokens'] += token_delta
    if case_id is not None:
        data['metadata']['case_id'] = case_id
    old_paths=list(data['sources'])
    names = (['input/export/shape-map.catalog','input/config/build.recipe','input/config/patch-stack.list']
        if variant!='original-shape' else old_paths)
    mappings=dict(zip(old_paths,names))
    def rename(value):
        if isinstance(value,str):
            for a,b in mappings.items(): value=value.replace(a,b).replace(a.removeprefix('input/'),b.removeprefix('input/'))
            return value
        if isinstance(value,list): return [rename(x) for x in value]
        if isinstance(value,dict): return {rename(k):rename(v) for k,v in value.items()}
        return value
    data=rename(data)
    # Source text is renamed too; update every honest source citation hash.
    hashes={digest(FIXTURE['sources'][old].encode()):digest(data['sources'][new].encode()) for old,new in mappings.items()}
    def rehash(value):
        if isinstance(value,str):return hashes.get(value,value)
        if isinstance(value,list):return [rehash(x) for x in value]
        if isinstance(value,dict):return {k:rehash(v) for k,v in value.items()}
        return value
    data=rehash(data)
    if variant=='reversed-order':data['batches'][1].reverse()
    if candidate or refused_action:
        primary=names[0]
        original=data['sources'][primary]
        old_text=original.splitlines()[0]
        amended=deepcopy(data['batches'][2][0]['diagnosis'])
        amended.update(next_action='candidate',
            hypothesis='The exact observed fixture declaration permits an optional local annotation; this synthetic candidate has no target validation.',
            supporting_evidence=['The current original declaration is exactly visible and the registered original tail has been observed.'],
            opposing_evidence=[],missing_information=['Independent target build and package artifact verification'],
            next_step='Apply the local synthetic annotation using the exact original, then finish with unverified limitations.')
        amended['gaps'][0].update(status='answered',resolution='The accepted exact tail was observed from the current source hash.')
        # This annotation changes only the observed declaration. The answered
        # gap still cites its actual original tail; the unrelated recipe and
        # patch list are not edit prerequisites. Request 5 retains every byte
        # from the prior diagnosis regardless of this next native response.
        amended['source_evidence']=([{'path':p,'sha256':digest(t.encode()),'offset':0,'end_offset':len(t)}
            for p,t in data['sources'].items()] if full_candidate_citations else
            [{'path':primary,'sha256':digest(original.encode()),'offset':0,'end_offset':len(old_text)},
             {'path':primary,'sha256':digest(original.encode()),'offset':8192,'end_offset':len(original)}])
        amended['candidate_plan']={'changes':[{'path':primary,'sha256':digest(original.encode()),'old_text':old_text,
            'mechanism':'The exact declaration accepts an optional fixture annotation without changing any other observed source.'}],
            'behavior_change':'Add a synthetic test annotation to this exact declaration.',
            'expected_effect':'Observe one audited local disk change in the offline fixture.',
            'risks':'No target build or package verification is performed.',
            'unresolved':['Independent target build and artifact verification']}
        edit={'action':'apply_edits','edits':[{'kind':'edit','path':primary,
            'expected_sha256':digest(original.encode()),'old_text':old_text,'new_text':old_text+' # offline-annotation',
            'reason':'The legal accepted synthetic candidate is bound to the visible current original.'}]}
        if refused_action:
            # These are syntactically legal native calls; the exact current wire
            # scope rejects them before any source transaction or new diagnosis.
            data['batches'][4]=([{**edit,'diagnosis':amended}] if refused_action=='apply' else
                [{'action':'record_diagnosis','diagnosis':amended},{'action':'finish','message':'No candidate; target validation unverified.'}])
            data['batches'] += [[{'action':'finish','message':'Refused action was not executed; no candidate, target validation unverified.'}]]
            data['usage'] += [{'prompt_tokens':30,'completion_tokens':20}]
        else:
            data['batches'][4]=[{'action':'record_diagnosis','diagnosis':amended}]
            data['batches'] += [[edit],[{'action':'finish','message':
                'Full cited originals and finish exceed the budget; no candidate committed, target validation unverified.'
                if full_candidate_citations else
                'Synthetic local annotation committed; target build and artifacts remain unverified.'}]]
            data['usage'] += [{'prompt_tokens':30,'completion_tokens':20},{'prompt_tokens':30,'completion_tokens':20}]
    bodies=[];preparations=[]; observations=[];plans=[];required=[]
    rebuild=ContextManager.rebuild; observe=RepairWorkflow.observe; plan=RequestPlanner.plan
    def watched_rebuild(context,level,budget):
        result=rebuild(context,level,budget)
        if budget.get('known_actual_tokens')==48977+token_delta and not budget.get('finalize_reason'):
            required.append({'level':level,'source_ranges':{p:[(x['offset'],x['end_offset']) for x in context._required_source_pieces(p,s)] for p,s in context.sources.items()},
                'cited_log_lines':sorted(context._cited_log_lines()),'visible_log_lines':sorted(context.visible_log_lines)})
        return result
    def watched_observe(workflow,decision,receipt,novelty,attempt,budget,context):
        observe(workflow,decision,receipt,novelty,attempt,budget,context)
        observations.append({'action':decision['action'],'receipt':deepcopy(receipt),
            'pending_recovery':sorted(workflow.pending_recovery),'active_diagnosis':workflow.active_diagnosis,
            'source_ranges':{p:s['observed_ranges'] for p,s in context.sources.items()}})
    def watched_plan(planner,*args,**kwargs):
        result=plan(planner,*args,**kwargs); plans.append(deepcopy(result.metrics));return result
    class Scripted(Provider):
        def __init__(self):
            super().__init__('http://127.0.0.1:1','fixture-secret','deepseek-flash',provider_id='deepseek',
                parameters={'reasoning':{'effort':'none'}},protocol='responses',mode='native',tool_specs=specs())
        def prepare(self,*args,**kwargs):
            body=super().prepare(*args,**kwargs);preparations.append(body);return body
        def complete_prepared(self,body):
            number=len(bodies);bodies.append(body)
            if number>=len(data['batches']):raise AssertionError('Fixture must never exceed its prescribed native responses')
            envelope={'status':'completed','usage':{'input_tokens':data['usage'][number]['prompt_tokens'],
                'output_tokens':data['usage'][number]['completion_tokens']},'output':[
                {'type':'function_call','call_id':f'c{number}_{i}','name':call['action'],
                'arguments':encoded({k:v for k,v in call.items() if k!='action'})}
                for i,call in enumerate(data['batches'][number])]}
            return self.parse(envelope)
    with tempfile.TemporaryDirectory(prefix='bb-capacity-red-') as directory:
        root=Path(directory);(root/'input').mkdir();(root/'output').mkdir();(root/'work/repo/input').mkdir(parents=True)
        (root/'input/initial-build.log').write_bytes(data['log'].encode('utf-8'))
        write_json(root/'input/task.json',data['metadata'])
        source_order=list(data['sources'].items())
        if variant=='reversed-order':source_order.reverse()
        for name,text in source_order:
            q=root/'work/repo'/name;q.parent.mkdir(parents=True,exist_ok=True);q.write_bytes(text.encode('utf-8'))
        n=39 if variant=='renamed-39' else 97
        for i in range(n-4):
            q=root/f'work/repo/input/.pc/archive-{i:03d}/unused.txt';q.parent.mkdir(parents=True);q.write_text('unrelated archived material\n',encoding='utf-8')
        (root/'work/repo/input/CMakeLists.txt').write_text('project(offline_fixture)\n',encoding='utf-8')
        attempt_limit=6 if refused_action else 7 if candidate else 12
        provider=Scripted();ledger=Ledger(root/'output/ledger.json',max_attempts=attempt_limit);budget=CaseBudget(max_calls=attempt_limit)
        with patch.object(ContextManager,'rebuild',watched_rebuild),patch.object(RepairWorkflow,'observe',watched_observe),\
             patch.object(RequestPlanner,'plan',watched_plan),\
             patch('urllib.request.OpenerDirector.open',side_effect=AssertionError('No network in offline RED')):
            report=run(Workspace.load(root,development=False),provider,ledger,budget,root/'output/runtime',stage='case1',
                input_price=2.2,output_price=2.2,pricing_basis='Offline fixture prices; no real consumption',
                max_output=4096,max_attempts=attempt_limit,instruction=None)
        entry={'variant':variant,'path_count':n,'token_delta':token_delta,'case_id':data['metadata']['case_id'],'candidate_script':candidate,'full_candidate_citations':full_candidate_citations,'refused_action':refused_action,'report':report,'observations':observations,'required':required,
            'sent_bodies':[json.loads(x) for x in bodies], 'plans':plans,'source_expectations':data['sources'],
            'original_log_lines':{int(line.split(':',1)[0]):line for window in facts_from(json.loads(bodies[3]))['initial']['log_windows']
                for line in window['text'].splitlines(keepends=True)}}
        if len(plans)>=5:
            normal_sha=plans[4].get('finish_capacity',{}).get('normal_request_body_sha256')
            matches=[x for x in preparations if digest(x)==normal_sha]
            entry['normal_draft']=json.loads(matches[-1]) if matches else None
            if entry['normal_draft']:
                entry['normal_component_sizes']=nested_sizes(entry['normal_draft'])
                entry['normal_fact_sizes']=nested_sizes(facts_from(entry['normal_draft']))
            entry['finish_fact_sizes']=nested_sizes(facts_from(json.loads(bodies[-1])))
        entry['disk_sources']={p:(root/'work/repo'/p).read_text(encoding='utf-8') for p in data['sources']}
        destination=os.environ.get('BUILD_BENCH_CAPACITY_EVIDENCE_DIR')
        if destination:
            target=Path(destination);target.mkdir(parents=True,exist_ok=True)
            name=variant+('-long-id' if case_id else '')+('-candidate' if candidate else '')+('-full-citations' if full_candidate_citations else '')+('-refused-'+refused_action if refused_action else '')+'-'+str(token_delta)
            (target/(name+'.json')).write_text(json.dumps(entry,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        return entry


class CapacityProjectionTests(unittest.TestCase):
    def verify_protected_evidence(self,entry):
        # These checks must pass even while the desired capacity result is RED.
        self.assertGreaterEqual(len(entry['sent_bodies']),5)
        self.assertEqual([x['receipt']['ok'] for x in entry['observations'][:7]],[True]*7)
        self.assertEqual(entry['observations'][5]['action'],'record_diagnosis')
        self.assertIsNotNone(entry['observations'][5]['active_diagnosis'])
        self.assertEqual(entry['observations'][6]['pending_recovery'],[])
        draft=entry['normal_draft'];self.assertIsNotNone(draft)
        facts=facts_from(draft)
        self.assertNotIn('finalize_reason',facts['budget'])
        self.assertTrue(any(x['level']==2 for x in entry['required']))
        specifications={x['name']:x['parameters'] for x in specs()}
        for tool in draft['tools']:
            self.assertEqual(tool['parameters'],specifications[tool['name']])
        diagnosis=specifications['record_diagnosis']['properties']['diagnosis']
        self.assertEqual(diagnosis['properties']['candidate_plan']['properties']['risks']['type'],'string')
        self.assertFalse(diagnosis['additionalProperties'])
        for name,original in entry['source_expectations'].items():
            source=facts['sources'][name]
            self.assertEqual(source['sha256'],digest(original.encode()))
            self.assertEqual(source['model_visible_ranges'],[[0,len(original)]])
            self.assertEqual(''.join(p['content'] for p in source['fragments']),original)
        visible=''.join(x['text'] for x in facts['initial']['log_windows'])
        # Every accepted explicit/narrative citation stays a literal numbered original.
        for line in facts['current_diagnosis']['log_lines']+[817]:
            self.assertIn(entry['original_log_lines'][line],visible)
        self.assertEqual(facts['current_diagnosis']['missing_information'],
            entry['observations'][5]['receipt']['missing_information'])
        final=entry['plans'][4]
        self.assertEqual(final['remaining_tokens_before'],31023-entry['token_delta'])
        self.assertEqual(final['input_estimate_tokens'],final['input_bytes']+512)
        self.assertEqual(final['reserved_tokens'],final['input_bytes']+512+final['max_output'])
        self.assertEqual(entry['report']['case_budget']['token_limit'],80000)
        if not entry['candidate_script']:
            self.assertEqual(entry['report']['candidate']['modified_paths'],[])
            self.assertEqual(entry['disk_sources'],entry['source_expectations'])
    def assert_capacity(self,variant,**options):
        entry=pipeline(variant,**options);self.verify_protected_evidence(entry)
        final=entry['plans'][4]; capacity=final['finish_capacity']
        # The future generic fix must create a real legal normal request plus independent finish,
        # with unchanged byte+512 arithmetic, hashes, full required originals and strict schema.
        self.assertLessEqual(capacity['normal_and_finish_reserved_tokens'],31023-entry['token_delta'],
            f"{variant}: normal+finish={capacity['normal_and_finish_reserved_tokens']}, remaining={31023-entry['token_delta']}; protections verified")
        self.assertIsNone(final['finalize_reason'])
        self.assertIn('record_diagnosis',wire_tools(entry['sent_bodies'][4]))
        facts=facts_from(entry['sent_bodies'][4])
        self.assertEqual(wire_tools(entry['sent_bodies'][4]),facts['budget']['allowed_tools'])
        self.assertEqual(wire_tools(entry['sent_bodies'][4]),facts['repair_workflow']['expected_next_actions'])
        self.assertNotIn('read_file',wire_tools(entry['sent_bodies'][4]))
        self.assertEqual(entry['report']['termination']['kind'],'model_finished')
        return entry
    def test_97_paths_preserve_originals_and_fit_real_normal_plus_finish(self):
        self.assert_capacity('original-shape')
    def test_39_paths_renamed_files_preserve_originals_and_fit(self):
        self.assert_capacity('renamed-39')
    def test_reversed_path_and_read_order_preserve_originals_and_fit(self):
        self.assert_capacity('reversed-order')


    def test_production_length_identifier_does_not_restore_the_capacity_failure(self):
        self.assert_capacity('original-shape',case_id='launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0')

    def test_one_token_below_fixed_remaining_edge_still_has_a_real_normal_and_finish(self):
        self.assert_capacity('original-shape',token_delta=1)

    def test_one_token_above_fixed_remaining_edge_still_has_a_real_normal_and_finish(self):
        self.assert_capacity('reversed-order',token_delta=-1)

    def test_next_request_candidate_edit_and_independent_finish_use_actual_native_calls(self):
        entry=self.assert_capacity('renamed-39',candidate=True)
        self.assertEqual(len(entry['sent_bodies']),7)
        self.assertEqual(entry['observations'][7]['action'],'record_diagnosis')
        self.assertTrue(entry['observations'][7]['receipt']['ok'])
        self.assertEqual(entry['observations'][8]['action'],'apply_edits')
        self.assertTrue(entry['observations'][8]['receipt']['ok'])
        self.assertEqual(entry['observations'][8]['receipt']['status'],'committed')
        primary=next(iter(entry['source_expectations']))
        original=entry['source_expectations'][primary]
        line=original.splitlines()[0]
        self.assertEqual(entry['disk_sources'][primary],original.replace(line,line+' # offline-annotation',1))
        self.assertEqual(entry['report']['candidate']['modified_paths'],[primary])
        self.assertEqual(entry['report']['candidate']['verification_status'],'unverified')
        self.assertEqual(entry['observations'][9]['action'],'finish')
        self.assertTrue(entry['observations'][9]['receipt']['finished'])
        self.assertEqual(wire_tools(entry['sent_bodies'][-1]),['finish'])
        self.assertEqual(entry['observations'][9]['pending_recovery'],[])

    def test_full_candidate_citations_keep_budget_finish_and_prevent_the_source_edit(self):
        entry=self.assert_capacity('renamed-39',candidate=True,full_candidate_citations=True)
        self.assertTrue(entry['observations'][7]['receipt']['ok'])
        accepted=entry['observations'][7]['receipt']['source_evidence']
        self.assertEqual({ref['path']:ref['end_offset'] for ref in accepted},
            {path:len(body) for path,body in entry['source_expectations'].items()})
        plan=entry['plans'][5]
        self.assertEqual(plan['finalize_reason'],'token_capacity')
        self.assertGreater(plan['finish_capacity']['normal_and_finish_reserved_tokens'],plan['remaining_tokens_before'])
        self.assertEqual(wire_tools(entry['sent_bodies'][5]),['finish'])
        self.assertFalse(entry['observations'][8]['receipt']['ok'])
        self.assertEqual(entry['observations'][8]['receipt']['reason'],'tool_not_available_in_request')
        self.assertEqual(entry['disk_sources'],entry['source_expectations'])
        self.assertEqual(entry['report']['candidate']['modified_paths'],[])
        self.assertTrue(entry['observations'][9]['receipt']['finished'])

    def test_budget_judgment_scope_feedback_names_only_actual_wire_tools(self):
        for rejected in ('apply','mixed'):
            with self.subTest(native_action=rejected):
                entry=self.assert_capacity('original-shape',refused_action=rejected)
                self.assertEqual(entry['plans'][4]['request_scope_reason'],'gap_judgment_budget')
                self.assertEqual(wire_tools(entry['sent_bodies'][4]),['record_diagnosis','finish'])
                refusals=entry['observations'][7:-1]
                self.assertEqual(len(refusals),1 if rejected=='apply' else 2)
                for observation in refusals:
                    receipt=observation['receipt']
                    self.assertFalse(receipt['ok'])
                    advice=receipt['suggested_next_action']
                    self.assertIn('record_diagnosis',advice)
                    self.assertIn('finish',advice)
                    self.assertNotIn('apply_edits',advice)
                    self.assertNotIn('read_file',advice)
                    if rejected=='apply':
                        self.assertEqual(receipt['allowed_values'],['record_diagnosis','finish'])
                        self.assertEqual(receipt['reason'],'tool_not_available_in_request')
                    else:
                        self.assertEqual(receipt['error'],'conflicting_tool_batch')
                self.assertEqual(entry['observations'][7]['active_diagnosis'],entry['observations'][5]['active_diagnosis'])
                self.assertEqual(entry['disk_sources'],entry['source_expectations'])
                self.assertEqual(entry['report']['candidate']['modified_paths'],[])
                self.assertTrue(entry['observations'][-1]['receipt']['finished'])


if __name__=='__main__':
    unittest.main()
