import json, pathlib, tempfile, unittest
from src.case_adapter import CaseContext
from src.controller import AutoRepairClient
from src.budget import Ledger
from src.provider import Provider, parse_response

def call(name,args,cid='c1'):
    return {'type':'function_call','call_id':cid,'name':name,'arguments':json.dumps(args)}
def response(*outputs):return {'status':'completed','output':list(outputs),'usage':{'input_tokens':20,'output_tokens':10}}
class Sequence:
    def __init__(self,outputs):self.outputs=iter(outputs);self.requests=[]
    def request(self,items,tools,stage,force=None):
        self.requests.append(json.loads(json.dumps(items)));return next(self.outputs)

class Controller(unittest.TestCase):
    def test_new_reads_are_bounded_by_total_round_cap(self):
        for index in range(12):(self.root/'work/repo'/('evidence'+str(index))).write_text(str(index))
        class Reader:
            def __init__(self):self.calls=0
            def request(self,items,tools,stage,force=None):
                self.calls+=1
                if force:return response(call('finish',{'summary':'facts gathered, next experiment unresolved'},'end'))
                return response(call('get_file_content_tool',{'file_path':'evidence'+str(self.calls-1)},'read'+str(self.calls)))
        provider=Reader();result=AutoRepairClient(self.ctx,provider,max_rounds=10,stagnation=4).run()
        self.assertEqual(provider.calls,11)
        self.assertEqual(result['stop_reason'],'forced_finish_round_limit')
        self.assertEqual(result['model_status'],'completed')
        self.assertEqual(result['candidate_status'],'unchanged')

    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.root=pathlib.Path(self.t.name)
        for path in ('input','work/repo','output'):(self.root/path).mkdir(parents=True)
        (self.root/'input/case.json').write_text(json.dumps({'case_id':'some-case','platform':{'source_arch':'aarch64','target_arch':'x86_64'}}))
        (self.root/'input/initial-build.log').write_text('error: wrong text\n')
        (self.root/'work/repo/README').write_bytes(b'old\n');self.ctx=CaseContext.load(self.root)
    def test_two_tools_paired_once_and_edit_real_file(self):
        import hashlib
        provider=Sequence([response(call('get_file_content_tool',{'file_path':'README'}),call('get_structure_of_files',{'path':'.'},'c2')),
            response(call('modify_file_tool',{'file_path':'README','new_content':'new\n','expected_hash':hashlib.sha256(b'old\n').hexdigest()},'c3')),
            response(call('finish',{'summary':'candidate awaiting validation'},'c4'))])
        result=AutoRepairClient(self.ctx,provider,max_rounds=8).run()
        self.assertEqual((self.root/'work/repo/README').read_bytes(),b'new\n');self.assertEqual(result['model_status'],'completed')
        ids=[x['call_id'] for x in provider.requests[1] if x.get('type')=='function_call_output']
        self.assertEqual(ids,['c1','c2']);self.assertEqual(result['build_status'],'unverified')
    def test_invalid_json_feedback_does_not_invent_finish(self):
        c=call('modify_file_tool',{});c['arguments']='{'
        provider=Sequence([response(c),response(call('finish',{'summary':'cannot repair'},'c2'))])
        r=AutoRepairClient(self.ctx,provider,max_rounds=3).run()
        self.assertEqual(r['candidate_status'],'unchanged')
        self.assertIn('invalid_arguments',provider.requests[1][-1]['output'])
    def test_truncated_response_does_not_write(self):
        r=AutoRepairClient(self.ctx,Sequence([{'status':'incomplete','output':[call('modify_file_tool',{'file_path':'README','new_content':'bad','expected_hash':'x'})]}])).run()
        self.assertEqual(r['model_status'],'model_error');self.assertEqual((self.root/'work/repo/README').read_bytes(),b'old\n')
    def test_text_without_finish_is_not_completed(self):
        r=AutoRepairClient(self.ctx,Sequence([response({'type':'message','content':[{'type':'output_text','text':'done'}]})]),max_rounds=1).run()
        self.assertNotEqual(r['model_status'],'completed')
    def test_stagnation_requests_one_legal_finish_and_ends(self):
        outputs=[response(call('get_structure_of_files',{'path':'.'},'c'+str(i))) for i in range(8)]
        outputs.append(response(call('finish',{'summary':'no progress'},'end')))
        provider=Sequence(outputs);r=AutoRepairClient(self.ctx,provider,max_rounds=20,stagnation=7).run()
        self.assertEqual(r['model_status'],'completed');self.assertEqual(r['candidate_status'],'unchanged')
        self.assertEqual(r['stop_reason'],'forced_finish_stagnation')
    def test_distinct_reads_reach_active_finish_before_round_cap(self):
        outputs=[]
        for i in range(9):
            name='file'+str(i);(self.root/'work/repo'/name).write_text(str(i))
            outputs.append(response(call('get_file_content_tool',{'file_path':name},'c'+str(i))))
        outputs.append(response(call('finish',{'summary':'all relevant evidence checked'},'end')))
        provider=Sequence(outputs);r=AutoRepairClient(self.ctx,provider,max_rounds=15,stagnation=7).run()
        self.assertEqual(r['model_status'],'completed')
        self.assertEqual(r['stop_reason'],'model_finish')
        self.assertEqual(len(provider.requests),10)
    def test_finish_only_contains_explicit_current_instruction(self):
        class Reactive:
            def request(self,items,tools,stage,force=None):
                if force and items[-1].get('role')=='user':return response(call('finish',{'summary':'no new evidence'},'end'))
                return response(call('get_structure_of_files',{'path':'.'},'read'))
        r=AutoRepairClient(self.ctx,Reactive(),max_rounds=15,stagnation=3).run()
        self.assertEqual(r['model_status'],'completed')
    def test_network_error_keeps_completed_edits(self):
        import hashlib
        provider=Sequence([response(call('modify_file_tool',{'file_path':'README','new_content':'new\n','expected_hash':hashlib.sha256(b'old\n').hexdigest()}))])
        r=AutoRepairClient(self.ctx,provider,max_rounds=3).run()
        self.assertEqual(r['model_status'],'model_error');self.assertEqual(r['candidate_status'],'modified')
    def test_competition_has_no_build_backend(self):
        provider=Sequence([response(call('check_build_result',{},'c')),response(call('finish',{'summary':'unverified'},'end'))])
        r=AutoRepairClient(self.ctx,provider).run();self.assertEqual(r['build_status'],'unverified')
    def test_development_feedback_bound_to_latest_candidate(self):
        self.ctx.mode='development';provider=Sequence([response(call('check_build_result',{}))])
        def build(h):return {'candidate_hash':h,'status':'success','artifacts':[{'name':'x.deb','sha256':'a'}]}
        r=AutoRepairClient(self.ctx,provider,feedback_backend=build).run()
        self.assertEqual(r['build_status'],'success');self.assertEqual(r['model_status'],'build_verified')
    def test_responses_parser_rejects_duplicate_call_id(self):
        with self.assertRaises(ValueError):parse_response(response(call('finish',{'summary':'a'}),call('finish',{'summary':'b'})))
    def test_provider_counts_timeout_as_unknown_reservation(self):
        l=Ledger(self.root/'ledger',30)
        def transport(*args):raise TimeoutError()
        p=Provider('key',l,self.root/'output',transport=transport,retries=0)
        with self.assertRaises(TimeoutError):p.request([{'role':'user','content':'x'}],[],'test')
        self.assertGreater(l.summary()['reserved_cny'],0);self.assertEqual(l.summary()['http_calls'],1)
    def test_provider_real_wire_accounts_usage(self):
        l=Ledger(self.root/'ledger',30);seen=[]
        def transport(data):seen.append(json.loads(data));return response(call('finish',{'summary':'x'}))
        p=Provider('key',l,self.root/'output',transport=transport,retries=0)
        p.request([{'role':'user','content':'x'}],[],'test')
        self.assertEqual(seen[0]['model'],'deepseek-flash');self.assertEqual(l.summary()['reserved_cny'],0)
        self.assertAlmostEqual(l.summary()['spent_cny'],.00012)
    def test_provider_settles_verified_cache_at_peak_cached_price(self):
        l=Ledger(self.root/'ledger',30)
        def transport(data):
            r=response(call('finish',{'summary':'x'}));r['usage']['input_tokens_details']={'cached_tokens':15};return r
        p=Provider('key',l,self.root/'output',transport=transport,retries=0)
        p.request([{'role':'user','content':'x'}],[],'test')
        self.assertAlmostEqual(l.summary()['spent_cny'],.0000906)
    def test_invalid_cache_count_keeps_no_cache_upper_cost(self):
        l=Ledger(self.root/'ledger',30)
        def transport(data):
            r=response(call('finish',{'summary':'x'}));r['usage']['input_tokens_details']={'cached_tokens':21};return r
        p=Provider('key',l,self.root/'output',transport=transport,retries=0)
        p.request([{'role':'user','content':'x'}],[],'test')
        self.assertAlmostEqual(l.summary()['spent_cny'],.00012)
    def test_output_limit_recovery_discards_partial_call_and_accounts_both_requests(self):
        import hashlib
        seen=[];l=Ledger(self.root/'ledger',30)
        def transport(raw):
            seen.append(json.loads(raw))
            if len(seen)==1:
                return {'status':'incomplete','incomplete_details':{'reason':'max_output_tokens'},
                        'output':[call('modify_file_tool',{'file_path':'README','new_content':'BROKEN',
                            'expected_hash':hashlib.sha256(b'old\n').hexdigest()})],
                        'usage':{'input_tokens':20,'output_tokens':10}}
            return response(call('finish',{'summary':'cannot safely fit full file'}))
        p=Provider('offline-key',l,self.root/'output/wire',transport=transport,retries=0)
        result=AutoRepairClient(self.ctx,p,max_rounds=2).run()
        self.assertEqual(result['model_status'],'completed')
        self.assertEqual((self.root/'work/repo/README').read_bytes(),b'old\n')
        self.assertEqual(len(seen),2);self.assertEqual(l.summary()['http_calls'],2)
        self.assertAlmostEqual(l.summary()['spent_cny'],.00024)
        self.assertEqual(l.summary()['reserved_cny'],0)
        self.assertNotIn('BROKEN',json.dumps(seen[1]['input']))
        self.assertIn('complete',seen[1]['input'][-1]['content'].lower())
        self.assertEqual(seen[1]['max_output_tokens'],seen[0]['max_output_tokens'])
    def test_repeated_output_limit_has_specific_stop_reason_and_no_unbounded_retry(self):
        seen=[];l=Ledger(self.root/'ledger',30)
        def transport(raw):
            seen.append(raw)
            return {'status':'incomplete','incomplete_details':{'reason':'max_output_tokens'},'output':[],
                    'usage':{'input_tokens':20,'output_tokens':10}}
        p=Provider('offline-key',l,self.root/'output/wire',transport=transport,retries=0)
        result=AutoRepairClient(self.ctx,p).run()
        self.assertEqual(result['model_status'],'model_error')
        self.assertEqual(result['stop_reason'],'response_output_limit')
        self.assertEqual(len(seen),2);self.assertEqual(l.summary()['http_calls'],2)
    def test_output_limit_recovery_stops_before_budget_overrun(self):
        seen=[];l=Ledger(self.root/'ledger',30)
        l.settle(l.reserve(29.8,'prior'),29.8,{})
        def transport(raw):
            seen.append(raw)
            return {'status':'incomplete','incomplete_details':{'reason':'max_output_tokens'},'output':[],
                    'usage':{'input_tokens':10000,'output_tokens':16000}}
        p=Provider('offline-key',l,self.root/'output/wire',transport=transport,retries=0)
        result=AutoRepairClient(self.ctx,p).run()
        self.assertEqual(result['model_status'],'budget_exhausted')
        self.assertEqual(len(seen),1);self.assertLessEqual(l.summary()['spent_cny'],30)
    def test_other_incomplete_reason_is_not_retried_as_output_limit(self):
        seen=[];l=Ledger(self.root/'ledger',30)
        def transport(raw):
            seen.append(raw)
            return {'status':'incomplete','incomplete_details':{'reason':'content_filter'},'output':[],
                    'usage':{'input_tokens':20,'output_tokens':10}}
        p=Provider('offline-key',l,self.root/'output/wire',transport=transport,retries=0)
        result=AutoRepairClient(self.ctx,p).run()
        self.assertEqual(result['stop_reason'],'response_incomplete')
        self.assertEqual(len(seen),1)
