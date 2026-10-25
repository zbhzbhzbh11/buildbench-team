import copy,json,unittest
from unittest.mock import patch
from test_managed_v2 import ManagedV2
from test_task_input import task_document
from src.controller import AutoRepairClient,validate_arguments
from src.main import run_worker
from src.runtime import TimeBudgetExceeded
from src.file_tools import tree_hash

class PlanContracts(ManagedV2):
    def client(self):return AutoRepairClient(self.ctx,self.model({}),feedback_backend=self.backend([]),time_budget=self.budget)
    def test_A04_A08_A13_A17_schema_and_continuation_policy(self):
        c=self.client()
        for raw in ('[', '[]','"str"','1','null'):
            r=c.dispatch('continue_repair',json.dumps(dict(tool_name='query_dependencies',arguments=raw,reason='why')))
            self.assertFalse(r['success']);self.assertIsNone(c.next_action)
        for tool,args,reason in [('absent',{},'why'),('query_dependencies',{'query':'  '},'why'),('read_diagnostics',{},' ')]:
            self.assertFalse(c.dispatch('continue_repair',json.dumps(dict(tool_name=tool,arguments=json.dumps(args),reason=reason)))['success'])
        args={'query':'specific.h'}
        self.assertIsNone(validate_arguments('query_dependencies',args))
        packet=json.dumps(dict(tool_name='query_dependencies',arguments=json.dumps(args),reason='specific header'))
        self.assertTrue(c.dispatch('continue_repair',packet)['success'])
        self.assertFalse(c.dispatch('continue_repair',packet)['success'])
    def test_A12_internal_programming_error_is_not_input_error(self):
        c=self.client()
        with patch.object(c.files,'read',side_effect=AttributeError('fixture programming bug')):
            with self.assertRaises(AttributeError):c.dispatch('get_file_content_tool','{"file_path":"code"}')
    def test_A14_A16_exhausted_time_prevents_correction(self):
        c=self.client();initial_remaining=self.budget.remaining()
        for elapsed in (100,400,800,1100):
            self.clock=elapsed
            self.assertFalse(c.dispatch('continue_repair',json.dumps(dict(tool_name='query_dependencies',arguments='{"query":false}',reason='why')))['success'])
            self.assertEqual(self.budget.remaining(),initial_remaining-elapsed)
        self.clock=1300
        with self.assertRaises(TimeBudgetExceeded):c.dispatch('continue_repair',json.dumps(dict(tool_name='query_dependencies',arguments='{"query":"x"}',reason='why')))
        self.assertIsNone(c.next_action)
        self.assertEqual(self.requests,[]);self.assertEqual(self.calls,[])
    def test_A15_invalid_requests_cannot_extend_turn_limit(self):
        bad=('continue_repair',dict(tool_name='query_dependencies',arguments='{"query":false}',reason='why'))
        c=AutoRepairClient(self.ctx,self.model({1:[bad]*20}),max_rounds=2,feedback_backend=self.backend([]),time_budget=self.budget)
        result=c.run();self.assertEqual(len(self.calls),3);self.assertEqual(result['build_attempts'],0)
        self.assertEqual(len(result['rounds']),1)
    def test_C01_C15_actual_formal_worker_task_input(self):
        (self.root/'input/case.json').unlink();(self.root/'input/task.json').write_text(json.dumps(task_document('toy')))
        outer=self
        class Model:
            def __init__(self):self.n=0;self.results=[]
            def request(self,items,tools,stage,force=None):
                self.results=[json.loads(i['output']) for i in items if i.get('type')=='function_call_output']
                seq=[('get_diagnostic_capabilities',{}),('request_diagnostic',dict(kind='test_crash',step_id='s',question='stack')),outer.finish()]
                name,args=seq[self.n];self.n+=1
                return {'status':'completed','output':[{'type':'function_call','call_id':str(self.n),'name':name,'arguments':json.dumps(args)}]}
        m=Model()
        with patch.dict('os.environ',{'BB_WORKSPACE':str(self.root),'EVIDENT_LEDGER':str(self.root/'output/ledger.json')}),patch('src.provider.provider_from_environment',return_value=m):
            self.assertEqual(run_worker(),0)
        self.assertEqual([r['status'] for r in m.results],['unsupported','unsupported'])
        self.assertEqual(json.loads((self.root/'output/case-result.json').read_text())['mode'],'competition')
    def test_C02_C04_C10_C16_C18_actual_development_worker(self):
        outer=self;backend=self.backend([{'status':'build_failed'},{'status':'success','artifacts':[{'name':'toy'}]}])
        diagnostic=self.root/'output/stack.log';diagnostic.write_text('#0 fault() at fixture.c:1\n')
        backend.request_diagnostic=lambda args,seconds:dict(status='observed',log_path=str(diagnostic),candidate_hash=tree_hash(outer.ctx.repo))
        plans={1:[('continue_repair',dict(tool_name='query_dependencies',arguments='{"query":null}',reason='need header')),
            ('continue_repair',dict(tool_name='query_dependencies',arguments='{"query":"x.h"}',reason='need header')),
            ('request_diagnostic',dict(kind='test_crash',step_id='s',question='stack')),self.edit,self.finish],2:[self.edit,self.finish]}
        with patch.dict('os.environ',{'BB_WORKSPACE':str(self.root),'EVIDENT_LEDGER':str(self.root/'output/ledger.json')}),patch('src.provider.provider_from_environment',return_value=self.model(plans)):
            self.assertEqual(run_worker(mode='development',feedback_backend=backend,round_budget=self.budget),0)
        result=json.loads((self.root/'output/case-result.json').read_text())
        self.assertEqual(result['build_attempts'],2);self.assertEqual(len(result['rounds']),2)
        state=json.loads((self.root/'output/rounds/002/evidence-state.json').read_text())
        self.assertTrue(any(v['role']=='diagnostic_log' for v in state['investigation']['materials'].values()))
    def test_C17_feedback_replay_does_not_duplicate_history(self):
        c=self.client();f={**c.state.feedback,'validation_id':'one','stage':'link','signature':'x','object':'o'}
        c.dispatch('record_repair',json.dumps({'record_json':json.dumps({'repair_id':'r'})}))
        c.before_validation(c.initial_hash);c.state.update_feedback(f,c.initial_hash);c.after_validation(f,c.initial_hash)
        before=copy.deepcopy(c.state.history)
        records=copy.deepcopy(c.repair_records)
        c.before_validation(c.initial_hash);c.state.update_feedback(f,c.initial_hash);c.after_validation(f,c.initial_hash)
        self.assertEqual(before,c.state.history)
        self.assertEqual(records,c.repair_records)
        self.assertEqual(len(c.state.investigation.summary()['observation_results']),1)
        g={**f,'validation_id':'two'};c.before_validation(c.initial_hash);c.state.update_feedback(g,c.initial_hash);c.after_validation(g,c.initial_hash)
        self.assertEqual(c.state.history[-1]['failure_transition']['classification'],'same_failure')

for name in list(ManagedV2.__dict__):
    if name.startswith('test_'):setattr(PlanContracts,name,None)
del ManagedV2
