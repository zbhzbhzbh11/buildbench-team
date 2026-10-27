import hashlib
import json
import unittest
from unittest.mock import patch
import test_controller as fixture
from test_controller import Sequence,call,response
from src.controller import AutoRepairClient
from src.budget import BudgetExceeded


class ToolSequence(Sequence):
    def __init__(self,outputs):
        super().__init__(outputs);self.tool_specs=[]
    def request(self,items,tools,stage,force=None):
        self.tool_specs.append(json.loads(json.dumps(tools)))
        return super().request(items,tools,stage,force)


class SourceLineIntegration(unittest.TestCase):
    setUp=fixture.Controller.setUp

    def output(self,request,cid):
        return json.loads(next(x['output'] for x in request if x.get('type')=='function_call_output' and x['call_id']==cid))

    def test_partial_read_reaches_next_request_then_guarded_edit_keeps_evidence_update(self):
        for enabled in (False,True):
            with self.subTest(knowledge_enabled=enabled):
                raw=b'header\nold\nfooter\n';path=self.ctx.repo/'README';path.write_bytes(raw);mode=path.stat().st_mode
                provider=ToolSequence([response(call('read_file_lines_tool',{'file_path':'README','start':2,'end':2},'read')),
                    response(call('replace_text_tool',{'file_path':'README','expected_hash':hashlib.sha256(raw).hexdigest(),'old_text':'old','new_text':'new'},'edit')),
                    response(call('finish',{'summary':'candidate unverified'},'end'))])
                client=AutoRepairClient(self.ctx,provider,delivery_policy='after_delivery',knowledge_enabled=enabled)
                result=client.run();partial=self.output(provider.requests[1],'read')
                self.assertEqual(partial['lines'][0]['text'],'old\n')
                self.assertTrue(partial['partial']);self.assertFalse(partial['complete'])
                self.assertEqual(partial['sha256'],hashlib.sha256(raw).hexdigest())
                edit=self.output(provider.requests[2],'edit')
                self.assertTrue(edit['changed']);self.assertEqual(edit['evidence_update']['current_build_status'],'unverified')
                self.assertEqual(path.read_bytes(),b'header\nnew\nfooter\n');self.assertEqual(path.stat().st_mode,mode)
                self.assertEqual(len(provider.requests),3);self.assertEqual(result['build_attempts'],0)
                reader=next(t for t in provider.tool_specs[0] if t['name']=='read_file_lines_tool')
                self.assertEqual(reader['parameters']['properties']['start'],{'type':'integer'})
                self.assertEqual(reader['parameters']['properties']['end'],{'type':'integer'})
                self.assertIn('get_file_content_tool',reader['description'])
                self.assertIn('never treat a slice as the full file',reader['description'])

    def test_source_change_after_partial_read_rejects_old_full_hash_in_next_request(self):
        raw=b'header\nold\nfooter\n';path=self.ctx.repo/'README';path.write_bytes(raw);outer=self
        class Changing:
            def __init__(self):self.requests=[]
            def request(self,items,tools,stage,force=None):
                self.requests.append(json.loads(json.dumps(items)))
                if len(self.requests)==1:return response(call('read_file_lines_tool',{'file_path':'README','start':2,'end':2},'read'))
                if len(self.requests)==2:
                    path.write_bytes(b'header\nchanged\nfooter\n')
                    return response(call('replace_text_tool',{'file_path':'README','expected_hash':hashlib.sha256(raw).hexdigest(),'old_text':'old','new_text':'new'},'edit'))
                return response(call('finish',{'summary':'stale read rejected'},'end'))
        provider=Changing();AutoRepairClient(self.ctx,provider,delivery_policy='after_delivery').run()
        self.assertIn('lines',self.output(provider.requests[1],'read'))
        edit=self.output(provider.requests[2],'edit');self.assertFalse(edit['success'])
        self.assertIn('stale_hash_read_current_file',edit['reason']);self.assertNotIn('evidence_update',edit)
        self.assertEqual(path.read_bytes(),b'header\nchanged\nfooter\n')

    def test_repeated_partial_reads_still_trigger_existing_stagnation_rule(self):
        class Reactive:
            def __init__(self):self.requests=[]
            def request(self,items,tools,stage,force=None):
                self.requests.append(json.loads(json.dumps(items)))
                return response(call('finish',{'summary':'no new evidence'},'end')) if force else response(
                    call('read_file_lines_tool',{'file_path':'README','start':1,'end':1},str(len(self.requests))))
        provider=Reactive();result=AutoRepairClient(self.ctx,provider,delivery_policy='after_delivery',stagnation=2).run()
        self.assertEqual(result['model_status'],'completed');self.assertEqual(len(provider.requests),4)
        self.assertIn('lines',self.output(provider.requests[1],'1'))
        self.assertIn('You must now call finish',provider.requests[-1][-1]['content'])

    def test_budget_failure_after_partial_read_preserves_source_and_stops(self):
        class Exhausted:
            def __init__(self):self.requests=[]
            def request(self,items,tools,stage,force=None):
                self.requests.append(json.loads(json.dumps(items)))
                if len(self.requests)>1:raise BudgetExceeded('offline budget')
                return response(call('read_file_lines_tool',{'file_path':'README','start':1,'end':1},'read'))
        provider=Exhausted();result=AutoRepairClient(self.ctx,provider,delivery_policy='after_delivery').run()
        self.assertIn('lines',self.output(provider.requests[1],'read'))
        self.assertEqual(result['model_status'],'budget_exhausted');self.assertEqual(len(provider.requests),2)
        self.assertEqual((self.ctx.repo/'README').read_bytes(),b'old\n')


if __name__=='__main__':unittest.main()
