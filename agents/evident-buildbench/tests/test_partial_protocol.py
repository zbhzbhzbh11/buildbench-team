import hashlib
import json
import pathlib
import tempfile
import unittest

from src.case_adapter import CaseContext
from src.controller import AutoRepairClient,specs
from src.budget import Ledger
from src.provider import Provider


def output(name,args,cid):
    return {'status':'completed','output':[{'type':'function_call','name':name,'arguments':json.dumps(args),'call_id':cid}],
            'usage':{'input_tokens':20,'output_tokens':10}}


class PartialProtocol(unittest.TestCase):
    def workspace(self,root):
        for part in ('input','work/repo','output'):(root/part).mkdir(parents=True)
        (root/'input/case.json').write_text(json.dumps({'case_id':'offline-fixture','platform':{'source_arch':'aarch64','target_arch':'x86_64'}}))
        (root/'input/initial-build.log').write_text('error: unique old must be unique fixed\n')
        text='unchanged\n'*3000+'unique old\n';(root/'work/repo/long.txt').write_text(text)
        return CaseContext.load(root),text

    def test_partial_tool_schema_and_invalid_parameters_are_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);context,text=self.workspace(root);client=AutoRepairClient(context,None)
            tool=next(t for t in specs() if t['name']=='apply_edits')
            self.assertEqual(tool['parameters']['properties']['edits']['items']['required'],['old_text','new_text'])
            for raw in ['{"file_path":"long.txt"}{"edits":[]}',json.dumps({'file_path':'long.txt','expected_hash':'x','edits':[{'old_text':'x'}]})]:
                self.assertFalse(client.dispatch('apply_edits',raw)['success'])
                self.assertEqual((root/'work/repo/long.txt').read_text(),text)

    def test_truncated_response_recovers_through_actual_provider_and_controller_classes(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);context,text=self.workspace(root);requests=[]
            edit={'file_path':'long.txt','expected_hash':hashlib.sha256(text.encode()).hexdigest(),
                  'edits':[{'old_text':'unique old','new_text':'unique fixed'}]}
            responses=iter([{'status':'incomplete','incomplete_details':{'reason':'max_output_tokens'},
                            'output':[{'type':'function_call','name':'modify_file_tool','call_id':'partial','arguments':'{"new_content":"INVALID'}],
                            'usage':{'input_tokens':20,'output_tokens':10}},output('apply_edits',edit,'edit'),output('finish',{'summary':'edited, unverified'},'finish')])
            def transport(raw):requests.append(json.loads(raw));return next(responses)
            ledger=Ledger(root/'ledger.json',limit=1);provider=Provider('offline-fixture',ledger,root/'wire',transport=transport,retries=0)
            result=AutoRepairClient(context,provider,max_rounds=4).run()
            self.assertEqual(result['model_status'],'completed')
            self.assertEqual((root/'work/repo/long.txt').read_text(),text.replace('unique old','unique fixed'))
            self.assertTrue(any('apply_edits' in i.get('content','') for i in requests[1]['input'] if isinstance(i.get('content'),str)))
            self.assertEqual(ledger.summary()['http_calls'],3)
            self.assertNotIn('partial',[x.get('call_id') for request in requests for x in request['input'] if x.get('type')=='function_call_output'])
