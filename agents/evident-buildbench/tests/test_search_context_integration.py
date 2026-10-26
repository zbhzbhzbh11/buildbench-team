import hashlib
import json
import unittest
import test_controller as fixture
from test_controller import Sequence,call,response
from src.controller import AutoRepairClient


class SearchContextIntegration(unittest.TestCase):
    setUp=fixture.Controller.setUp

    def output(self,request,cid):
        return json.loads(next(x['output'] for x in request if x.get('type')=='function_call_output' and x['call_id']==cid))

    def test_search_context_then_partial_read_and_exact_edit_reach_real_next_requests(self):
        for enabled in (False,True):
            raw=b'#if TARGET\nint before;\nint needle = 1;\nint after;\n#endif\n';path=self.ctx.repo/'README';path.write_bytes(raw)
            provider=Sequence([response(call('search_files',{'query':'needle','path':'.'},'search')),
                response(call('read_file_lines_tool',{'file_path':'README','start':1,'end':5},'read')),
                response(call('replace_text_tool',{'file_path':'README','expected_hash':hashlib.sha256(raw).hexdigest(),
                    'old_text':'needle = 1','new_text':'needle = 2'},'edit')),
                response(call('finish',{'summary':'unverified'},'end'))])
            client=AutoRepairClient(self.ctx,provider,delivery_policy='after_delivery',knowledge_enabled=enabled)
            result=client.run();search=self.output(provider.requests[1],'search')
            self.assertEqual(search['hits'][0],{'path':'README','line':3,'text':'int needle = 1;'})
            self.assertEqual([r['line'] for r in search['context_windows'][0]['lines']],[1,2,3,4,5])
            self.assertEqual(search['context_windows'][0]['lines'][0]['text'],'#if TARGET')
            partial=self.output(provider.requests[2],'read');self.assertEqual(partial['sha256'],hashlib.sha256(raw).hexdigest())
            edit=self.output(provider.requests[3],'edit');self.assertEqual(edit['evidence_update']['current_build_status'],'unverified')
            self.assertEqual(path.read_bytes(),raw.replace(b'= 1',b'= 2'))
            self.assertEqual(len(provider.requests),4);self.assertEqual(result['build_attempts'],0)

    def test_repeated_search_context_does_not_bypass_stagnation(self):
        class Reactive:
            def __init__(self):self.requests=[]
            def request(self,items,tools,stage,force=None):
                self.requests.append(json.loads(json.dumps(items)))
                return response(call('finish',{'summary':'no new evidence'},'end')) if force else response(
                    call('search_files',{'query':'old','path':'.'},str(len(self.requests))))
        provider=Reactive();result=AutoRepairClient(self.ctx,provider,delivery_policy='after_delivery',stagnation=2).run()
        first=self.output(provider.requests[1],'1');again=self.output(provider.requests[2],'2')
        self.assertTrue(first['context_windows']);self.assertEqual(first,again)
        self.assertEqual(len(provider.requests),4);self.assertEqual(result['model_status'],'completed')


if __name__=='__main__':unittest.main()
