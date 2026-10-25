import copy,json,unittest
from test_managed_v2 import ManagedV2
from src.controller import AutoRepairClient
import test_record_arguments as atomic_fixtures

class ContinuationContract(ManagedV2):
    def test_A01_A09_invalid_nested_fields_are_recoverable(self):
        c=AutoRepairClient(self.ctx,self.model({}),feedback_backend=self.backend([]),time_budget=self.budget)
        for tool,data in [('query_dependencies',{'query':v}) for v in (1,None,[],{},False)]+[
            ('get_file_content_tool',{'file_path':[]}),('search_files',{'query':'x'}),
            ('read_log',{'start':True,'end':2}),('read_log',{'start':1,'end':2,'extra':0})]:
            with self.subTest(tool=tool,data=data):
                before=atomic_fixtures.RecordArguments.snapshot(self,c)
                try:r=c.dispatch('continue_repair',json.dumps(dict(tool_name=tool,arguments=json.dumps(data),reason='specific evidence')))
                except Exception as e:self.fail('invalid model input escaped: '+type(e).__name__)
                self.assertFalse(r['success']);self.assertIn('field',r)
                self.assertIsNone(c.next_action);self.assertEqual(c.used_continuations,set());self.assertEqual(before,atomic_fixtures.RecordArguments.snapshot(self,c))
    def test_A10_correct_in_same_session(self):
        bad=('continue_repair',dict(tool_name='query_dependencies',arguments='{"query":null}',reason='find module'))
        good=('continue_repair',dict(tool_name='query_dependencies',arguments='{"query":"module.mod"}',reason='find module'))
        result=self.run_case({1:[bad,good,self.finish],2:[self.finish]},[])
        self.assertNotEqual(result['model_status'],'model_error',result)
        self.assertEqual(len(self.calls),4)

# Do not rediscover inherited fixture tests in this contract module.
for name in list(ManagedV2.__dict__):
    if name.startswith('test_'):setattr(ContinuationContract,name,None)
del ManagedV2
