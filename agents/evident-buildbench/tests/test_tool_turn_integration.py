import copy,json,unittest
import test_managed_v2 as fixture
from src.controller import AutoRepairClient
class ToolTurns(fixture.ManagedV2):
 def test_M02_all_results_before_guidance(self):
  seen=[];outer=self
  class Model:
   def request(self,items,*args,**kwargs):
    pending=set()
    for x in items:
     if x.get('type')=='function_call':pending.add(x['call_id'])
     elif x.get('type')=='function_call_output':pending.remove(x['call_id'])
     elif x.get('role') in ('user','system','developer'):outer.assertFalse(pending,'guidance interrupts tools')
    outer.assertFalse(pending)
    seen.append(copy.deepcopy(items));n=len(seen)
    names=['read_log']*3 if n<4 else ['finish']
    return dict(status='completed',output=[dict(type='function_call',call_id=f'{n}-{i}',name=name,arguments=json.dumps({'start':1,'end':1} if name=='read_log' else {'summary':'done'})) for i,name in enumerate(names)])
  c=AutoRepairClient(self.ctx,Model(),feedback_backend=self.backend([]),time_budget=self.budget)
  result=c.run()
  self.assertNotEqual(result.get('model_status'),'model_error',result)
  self.assertGreaterEqual(len(seen),4)
for name in fixture.ManagedV2.__dict__:
 if name.startswith('test_'):setattr(ToolTurns,name,None)
