import unittest,json
from src.tool_history import validate_tool_history,ToolHistoryError,GuidanceQueue,close_unexecuted
class Histories(unittest.TestCase):
 def call(self,i):return dict(type='function_call',call_id=i,name='read_log',arguments='{}')
 def out(self,i):return dict(type='function_call_output',call_id=i,output='{}')
 def test_M06_bad_histories(self):
  a,b=self.call('a'),self.call('b');o=self.out('a')
  for items in ([a,a],[o],[a],[a,o,o],[a,dict(role='user',content='x'),o],[a,b,o,self.call('c')]):
   with self.subTest(items=items),self.assertRaises(ToolHistoryError):validate_tool_history(items)
 def test_M01_M02_M08(self):
  for n in (1,2,3):
   items=[self.call(str(i)) for i in range(n)]+[dict(type='reasoning',summary=[])]+[self.out(str(i)) for i in range(n)]
   validate_tool_history(items)
 def test_M03_M09_queue_idempotence(self):
  q=GuidanceQueue();items=[];events=[]
  q.add('one','A',1);q.add('one','A',1);q.add('two','B',1)
  q.flush(items,events);q.flush(items,events)
  self.assertEqual(len(items),1);self.assertEqual(len(events),1);self.assertEqual(len(events[0]['sources']),2)
 def test_M05_close_does_not_execute(self):
  calls=[self.call('a'),self.call('b')];items=calls+[self.out('a')]
  close_unexecuted(items,calls,'stop');validate_tool_history(items)
  self.assertEqual(json.loads(items[-1]['output'])['error'],'not_executed')
 def test_M05_audit_failure_does_not_mask_tool_exception(self):
  from unittest.mock import patch
  from pathlib import Path
  from src.tool_history import record_aborted_transaction
  with patch.object(Path,'mkdir',side_effect=PermissionError('audit unavailable')):
   self.assertFalse(record_aborted_transaction([],[],RuntimeError('original'),'/unused'))
