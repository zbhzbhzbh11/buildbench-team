"""Offline production adapters; synthetic credentials and transport only."""
import copy,json,pathlib,tempfile,unittest
from unittest.mock import patch
from src.tool_history import GuidanceQueue,ToolHistoryError,validate_tool_history
from src.provider import Provider,provider_from_environment
from src.budget import Ledger
from src.controller import specs
from src.runtime import TimeBudget,TimeBudgetExceeded
from test_official_provider import chat

class Matrix(unittest.TestCase):
 def test_M05_validation_closes_remaining_calls_without_execution(self):
  import test_managed_v2 as fixture
  from src.controller import AutoRepairClient
  case=fixture.ManagedV2();case.setUp()
  try:
   sent=[]
   class Model:
    def request(self,items,*args,**kwargs):
     validate_tool_history(items);sent.append(copy.deepcopy(items));n=len(sent)
     actions=[case.edit()] if n==1 else [('check_build_result',{}),('read_log',{'start':1,'end':1})] if n==2 else [case.finish()]
     return dict(status='completed',output=[dict(type='function_call',call_id=f'{n}-{i}',name=name,arguments=json.dumps(value)) for i,(name,value) in enumerate(actions)])
   client=AutoRepairClient(case.ctx,Model(),feedback_backend=case.backend([{'status':'build_failed'}]),time_budget=case.budget)
   original=client.dispatch;executed=[]
   def dispatch(name,args):executed.append(name);return original(name,args)
   client.dispatch=dispatch;client.run()
   self.assertNotIn('read_log',executed);self.assertEqual(len(case.requests),1)
   pending=[e for e in client.events if e.get('event')=='tool_not_executed']
   self.assertEqual(len(pending),1);self.assertEqual(pending[0]['call_id'],'2-1');self.assertFalse(pending[0]['result']['success'])
  finally:case.doCleanups()
 def test_M05_exception_preserves_completed_and_pending(self):
  import test_managed_v2 as fixture
  from src.controller import AutoRepairClient
  for managed in (False,True):
   with self.subTest(managed=managed):
    case=fixture.ManagedV2();case.setUp()
    try:
     class Model:
      calls=0
      def request(self,*args,**kwargs):
       self.calls+=1
       return dict(status='completed',output=[dict(type='function_call',call_id=str(i),name='read_log',arguments='{"start":1,"end":1}') for i in range(3)])
     model=Model();client=AutoRepairClient(case.ctx,model,feedback_backend=case.backend([]) if managed else None,time_budget=case.budget)
     executed=[]
     def dispatch(*args):
      executed.append(args)
      if len(executed)==2:raise RuntimeError('synthetic internal failure')
      return dict(success=True,text='first-result')
     client.dispatch=dispatch
     if managed:self.assertEqual(client.run()['model_status'],'model_error')
     else:
      with self.assertRaises(RuntimeError):client.run()
     self.assertEqual(model.calls,1);self.assertEqual(len(executed),2)
     record=json.loads((case.ctx.output/'tool-transaction-abort.json').read_text())
     self.assertEqual(record['pending_call_ids'],['1','2']);self.assertEqual(len(record['completed_results']),1)
     self.assertEqual(json.loads(record['completed_results'][0]['output'])['text'],'first-result')
    finally:case.doCleanups()
 def test_M04_both_loops_three_adapters(self):
  import test_managed_v2 as fixture
  from src.controller import AutoRepairClient
  for managed in (False,True):
   for kind in ('responses','official','local'):
    with self.subTest(managed=managed,adapter=kind):
     case=fixture.ManagedV2();case.setUp()
     try:
      sent=[];executed=[]
      def transport(raw):
       sent.append(json.loads(raw));n=len(sent)
       names=['read_log']*3 if n<=3 else ['finish']
       calls=[dict(type='function_call',call_id=f'{n}-{i}',name=name,arguments=json.dumps({'start':1,'end':1} if name=='read_log' else {'summary':'done'})) for i,name in enumerate(names)]
       if kind=='responses':return dict(status='completed',model='fixture',output=calls,usage=dict(input_tokens=100,output_tokens=20))
       return dict(model='fixture',choices=[dict(index=0,finish_reason='tool_calls',message=dict(role='assistant',content=None,tool_calls=[dict(id=c['call_id'],type='function',function=dict(name=c['name'],arguments=c['arguments'])) for c in calls]))],usage=dict(prompt_tokens=100,completion_tokens=20))
      p,_=self.provider(case.root/'provider',kind,transport)
      c=AutoRepairClient(case.ctx,p,feedback_backend=case.backend([]) if managed else None,time_budget=case.budget)
      def dispatch(name,args):
       executed.append(name)
       return dict(success=True,finish=True) if name=='finish' else dict(success=True,text='same')
      c.dispatch=dispatch;result=c.run()
      self.assertNotEqual(result['model_status'],'model_error',result)
      # Ordinary development retains its existing three-attempt finish policy.
      self.assertEqual(len(sent),4 if managed else 6);self.assertEqual(executed,['read_log']*9+['finish']*(1 if managed else 3))
      self.assertTrue(any(e.get('event')=='guidance_sent' for e in c.events))
     finally:case.doCleanups()
 def provider(self,root,kind,transport):
  ledger=Ledger(root/'ledger.json');token=root/'token';token.parent.mkdir(parents=True,exist_ok=True);token.write_text('synthetic-token')
  if kind=='responses':p=Provider('synthetic-token',ledger,root/'wire',usage_only=True)
  else:
   env=dict(BB_MODEL_BASE_URL='http://model-gateway:8000/v1' if kind=='official' else 'https://api.deepseek.com/v1',BB_MODEL_NAME='alias' if kind=='official' else 'deepseek-flash',BB_MODEL_TOKEN_FILE=str(token))
   if kind=='local':env['BB_MODEL_PROVIDER']='deepseek'
   p=provider_from_environment(ledger,root/'wire',env)
  p.transport=transport
  return p,ledger
 def test_M01_M02_M04_real_adapters_all_positions(self):
  with tempfile.TemporaryDirectory() as tmp:
   count=0
   for kind in ('responses','official','local'):
    for n in (1,2,3):
     for trigger in range(n):
      with self.subTest(adapter=kind,tools=n,trigger=trigger):
       count+=1;sent=[]
       response=chat(identifier='finish-new') if kind!='responses' else dict(status='completed',model='fixture',output=[dict(type='function_call',call_id='finish-new',name='finish',arguments='{"summary":"done"}')],usage=dict(input_tokens=100,output_tokens=20))
       p,_=self.provider(pathlib.Path(tmp)/str(count),kind,lambda raw:sent.append(json.loads(raw)) or response)
       items=[dict(role='user',content='fixture')]+[dict(type='function_call',call_id=str(i),name='read_log',arguments='{"start":1,"end":1}') for i in range(n)]
       q=GuidanceQueue();events=[]
       for i in range(n):
        if i==trigger:q.add('checkpoint','need evidence',0,event_id=str(i))
        items.append(dict(type='function_call_output',call_id=str(i),output=json.dumps(dict(success=True,position=i))))
       q.flush(items,events);before=copy.deepcopy(items)
       p.request(items,specs(['finish']),'fixture');self.assertEqual(items,before);self.assertEqual(len(sent),1)
       self.assertEqual(len(events),1);self.assertEqual(items[-1]['role'],'user')
   self.assertEqual(count,18)
 def test_M06_reject_before_transport_and_reservation(self):
  with tempfile.TemporaryDirectory() as tmp:
   for kind in ('responses','official','local'):
    p,ledger=self.provider(pathlib.Path(tmp)/kind,kind,lambda raw:self.fail('transport called'))
    history=[dict(type='function_call',call_id='a',name='finish',arguments='{}')]
    before=copy.deepcopy(history)
    with patch.object(ledger,'reserve',side_effect=AssertionError('reserved')), patch.object(ledger,'record_unpriced',side_effect=AssertionError('attempt recorded')):
     with self.assertRaises(ToolHistoryError):p.request(history,specs(),'fixture')
    self.assertEqual(history,before)
 def test_M09_unflushed_budget_and_duplicate_event(self):
  clock=[0.];budget=TimeBudget(started=0,clock=lambda:clock[0]);q=GuidanceQueue();events=[];items=[]
  q.add('checkpoint','one',0,'event1');q.add('checkpoint','one',0,'event1')
  clock[0]=1140
  with self.assertRaises(TimeBudgetExceeded):q.flush(items,events,budget)
  self.assertFalse(items);self.assertEqual(events[0]['event'],'guidance_unsent')
  q.add('checkpoint','one',0,'event1');q.flush(items,events)
  self.assertFalse(items);self.assertEqual(len(events),1)
