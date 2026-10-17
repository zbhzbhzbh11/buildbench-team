import hashlib,json,pathlib,tempfile,unittest
from src.case_adapter import CaseContext
from src.controller import AutoRepairClient

def response(name,args,cid):return {'status':'completed','output':[{'type':'function_call','call_id':cid,'name':name,'arguments':json.dumps(args)}],'usage':{'input_tokens':1,'output_tokens':1}}

class EditRecovery(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=pathlib.Path(temp.name)
        for d in ['input','work/repo','output']:(self.root/d).mkdir(parents=True)
        (self.root/'input/case.json').write_text(json.dumps({'case_id':'protocol-replay','platform':{'source_arch':'aarch64','target_arch':'x86_64'}}))
        (self.root/'input/initial-build.log').write_text('error: old text\n');(self.root/'work/repo/README').write_text('old\n');self.context=CaseContext.load(self.root)
    def provider(self,corrected):
        class Replay:
            def __init__(self):self.calls=0;self.tools=[]
            def request(inner,items,tools,stage,force=None):
                turn=inner.calls;inner.calls+=1;inner.tools.append({x['name'] for x in tools})
                if force:return response('finish',{'summary':'no more legal actions'},'finish'+str(turn))
                if turn<7:return response('get_file_content_tool',{'file_path':'README'},'read'+str(turn))
                if turn==7:return response('modify_file_tool',{'file_path':'README','old_string':'old','new_string':'new'},'malformed')
                return corrected(inner,turn)
        return Replay()
    def test_schema_error_at_stagnation_boundary_allows_one_guarded_correction(self):
        def correct(p,turn):
            if turn==8:return response('modify_file_tool',{'file_path':'README','new_content':'new\n','expected_hash':hashlib.sha256(b'old\n').hexdigest()},'corrected')
            return response('finish',{'summary':'candidate needs external validation'},'end')
        p=self.provider(correct);result=AutoRepairClient(self.context,p,max_rounds=12,stagnation=7).run()
        self.assertEqual((self.root/'work/repo/README').read_text(),'new\n')
        self.assertEqual(p.tools[8],{'modify_file_tool','apply_edits','finish'})
        self.assertEqual(result['build_status'],'unverified')
        self.assertFalse(result['valid_repair'])
    def test_repeated_bad_edits_do_not_extend_correction_window(self):
        p=self.provider(lambda p,turn:response('modify_file_tool',{'file_path':'README','old_string':'old','new_string':'new'},'bad'+str(turn)))
        result=AutoRepairClient(self.context,p,max_rounds=20,stagnation=7).run()
        self.assertEqual(p.calls,10)
        self.assertEqual((self.root/'work/repo/README').read_text(),'old\n')
        self.assertEqual(result['model_status'],'completed')
        self.assertEqual(p.tools[-1],{'finish'})
    def test_correction_window_never_dispatches_new_read(self):
        p=self.provider(lambda p,turn:response('get_file_content_tool',{'file_path':'README'},'extra-read'))
        result=AutoRepairClient(self.context,p,max_rounds=20,stagnation=7).run()
        trajectory=json.loads((self.root/'output/trajectory.json').read_text())
        rejected=[e for e in trajectory if e.get('call_id')=='extra-read']
        self.assertEqual(len(rejected),1)
        self.assertEqual(rejected[0]['result']['error'],'edit_correction_only_required')
        self.assertEqual(p.calls,10)
        self.assertEqual(result['candidate_status'],'unchanged')
    def test_round_cap_takes_priority_over_parameter_correction(self):
        class Limited:
            def __init__(self):self.calls=0;self.last_tools=set()
            def request(inner,items,tools,stage,force=None):
                inner.calls+=1;inner.last_tools={x['name'] for x in tools}
                return response('finish',{'summary':'round cap reached'},'end') if force else response('modify_file_tool',{'file_path':'README','old_string':'old','new_string':'new'},'bad')
        p=Limited();result=AutoRepairClient(self.context,p,max_rounds=1,stagnation=1).run()
        self.assertEqual(p.calls,2);self.assertEqual(p.last_tools,{'finish'})
        self.assertEqual(result['candidate_status'],'unchanged')

if __name__=='__main__':unittest.main(verbosity=2)
