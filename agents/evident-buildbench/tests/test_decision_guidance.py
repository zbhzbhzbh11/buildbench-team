import json
from pathlib import Path
import tempfile
import unittest
from src.case_adapter import CaseContext
from src.controller import AutoRepairClient


def reply(name,args,identifier):
    return {'status':'completed','output':[{'type':'function_call','call_id':str(identifier),
            'name':name,'arguments':json.dumps(args)}]}


def notes(items):
    return '\n'.join(i.get('content','') for i in items if i.get('role')=='user')


class DecisionGuidance(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        for folder in ('input','output','work/repo'):(self.root/folder).mkdir(parents=True)
        (self.root/'input/case.json').write_text(json.dumps({'case_id':'some-case',
            'platform':{'source_arch':'aarch64','target_arch':'x86_64'}}))
        (self.root/'input/initial-build.log').write_text('error: wrong constant\n')
        (self.root/'work/repo/code.c').write_text('int old_constant = 1;\n')
        self.ctx=CaseContext.load(self.root)

    def test_twenty_read_only_turns_get_edit_checkpoint_and_can_submit_unverified_candidate(self):
        seen=[]
        for number in range(20):(self.ctx.repo/('reference-'+str(number))).write_text('reference '+str(number)+'\n')
        def request(items,tools,stage,force=None):
            step=len(seen);seen.append(json.loads(json.dumps(items)))
            if step<20:return reply('get_file_content_tool',{'file_path':'reference-'+str(step)},step)
            self.assertIsNone(force)
            self.assertIn('edit_file_tool',[t['name'] for t in tools])
            if step==20:
                self.assertIn('[analysis_checkpoint]',notes(items))
                return reply('get_file_content_tool',{'file_path':'code.c'},step)
            if step==21:
                read=json.loads(items[-1]['output'])
                return reply('edit_file_tool',{'file_path':'code.c','version_id':read['version_id'],
                    'replacements':[{'old_text':'= 1','new_text':'= 2'}]},step)
            return reply('finish',{'summary':'evidence-based candidate; external validation pending'},step)
        provider=type('Provider',(),{'request':staticmethod(request)})()
        client=AutoRepairClient(self.ctx,provider);result=client.run()
        self.assertEqual(result['model_status'],'completed',result)
        self.assertEqual((self.ctx.repo/'code.c').read_text(),'int old_constant = 2;\n')
        self.assertEqual(result['candidate_status'],'modified')
        self.assertEqual(result['build_status'],'unverified')
        self.assertEqual(sum(e.get('reason')=='analysis_checkpoint' for e in client.events),1)
        self.assertEqual(len(seen),23)

    def test_three_empty_searches_get_one_convergence_reminder_without_forcing_edit(self):
        seen=[]
        def request(items,tools,stage,force=None):
            step=len(seen);seen.append(json.loads(json.dumps(items)))
            self.assertIsNone(force)
            if step<6:return reply('search_files',{'path':'.','query':'absent-'+str(step)},step)
            self.assertIn('[search_convergence]',notes(items))
            return reply('finish',{'summary':'missing required evidence; no safe candidate'},step)
        client=AutoRepairClient(self.ctx,type('Provider',(),{'request':staticmethod(request)})())
        result=client.run()
        self.assertIn('[search_convergence]',notes(seen[3]))
        self.assertNotIn('[search_convergence]',notes(seen[2]))
        self.assertEqual(sum(e.get('reason')=='empty_search_streak' for e in client.events),1)
        self.assertEqual(result['candidate_status'],'unchanged')

    def test_successful_searches_do_not_emit_empty_search_guidance(self):
        seen=[]
        def request(items,tools,stage,force=None):
            step=len(seen);seen.append(json.loads(json.dumps(items)))
            if step<3:return reply('search_files',{'path':'.','query':('old','constant','int')[step]},step)
            return reply('finish',{'summary':'no causal candidate'},step)
        client=AutoRepairClient(self.ctx,type('Provider',(),{'request':staticmethod(request)})())
        client.run();self.assertFalse(any(e.get('reason')=='empty_search_streak' for e in client.events))

    def test_round_limit_no_candidate_is_not_reported_as_voluntary_finish(self):
        count=[]
        def request(items,tools,stage,force=None):
            count.append(1)
            if force:
                self.assertEqual([t['name'] for t in tools],['finish'])
                return reply('finish',{'summary':'no candidate before limit'},len(count))
            return reply('search_files',{'path':'.','query':'missing-'+str(len(count))},len(count))
        result=AutoRepairClient(self.ctx,type('Provider',(),{'request':staticmethod(request)})(),max_rounds=2).run()
        self.assertEqual(result['stop_reason'],'tool_round_limit_no_candidate')
        self.assertEqual(len(count),3)

    def test_stagnation_no_candidate_has_a_distinct_stop_reason(self):
        count=[]
        def request(items,tools,stage,force=None):
            count.append(1)
            return reply('finish',{'summary':'no progress'},len(count)) if force else reply(
                'get_file_content_tool',{'file_path':'code.c'},len(count))
        result=AutoRepairClient(self.ctx,type('Provider',(),{'request':staticmethod(request)})(),stagnation=2).run()
        self.assertEqual(result['stop_reason'],'stagnation_no_candidate')
        self.assertEqual(len(count),4)


if __name__=='__main__':unittest.main()
