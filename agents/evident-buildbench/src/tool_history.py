"""Validate tool transactions without changing execution or accounting."""
import json
from pathlib import Path

def record_aborted_transaction(items,calls,error,output):
 """Permanent termination audit. Pending calls are never described as successful."""
 ids={c['call_id'] for c in calls}
 results=[x for x in items if x.get('type')=='function_call_output' and x.get('call_id') in ids]
 done={x['call_id'] for x in results}
 record=dict(status='aborted_no_further_request',error_type=type(error).__name__,completed_results=results,pending_call_ids=[c['call_id'] for c in calls if c['call_id'] not in done])
 try:
  path=Path(output)/'tool-transaction-abort.json';path.parent.mkdir(parents=True,exist_ok=True)
  path.write_text(json.dumps(record,ensure_ascii=False),encoding='utf-8')
 except OSError:
  # Audit I/O must never replace the original tool exception.
  return False
 return True

class ToolHistoryError(ValueError):
 def __init__(self,code,index,call_id=None):
  self.code,self.item_index,self.call_id=code,index,call_id
  super().__init__(code)

def validate_tool_history(items):
 pending=set();seen=set();outputs=set();results_started=False
 for i,item in enumerate(items):
  kind=item.get('type');cid=item.get('call_id')
  if kind=='function_call':
   if not isinstance(cid,str) or not cid or cid in seen:raise ToolHistoryError('duplicate_or_invalid_call_id',i,cid)
   if pending and results_started:raise ToolHistoryError('new_call_before_results_complete',i,cid)
   pending.add(cid);seen.add(cid);results_started=False
  elif kind=='function_call_output':
   if cid not in pending:raise ToolHistoryError('duplicate_or_orphan_output',i,cid)
   pending.remove(cid);outputs.add(cid);results_started=True
  elif pending and item.get('role') in ('user','system','developer'):
   raise ToolHistoryError('message_inside_tool_transaction',i)
 if pending:raise ToolHistoryError('missing_tool_output',len(items),sorted(pending)[0])

class GuidanceQueue:
 """Transport-only queue: does not invoke checkpoints or spend correction credits."""
 def __init__(self):self.entries=[];self.seen=set()
 def add(self,reason,message,turn,event_id=None):
  event_id=event_id or f'{reason}:{turn}:{message}'
  if event_id in self.seen:return
  self.seen.add(event_id);self.entries.append((reason,message,turn,event_id))
 def abandon(self,events,reason):
  if self.entries:
   events.append(dict(event='guidance_unsent',reason=reason,sources=[dict(reason=r,turn=t,event_id=e) for r,_,t,e in self.entries]))
   self.entries.clear()
 def flush(self,items,events,budget=None):
  if not self.entries:return
  if budget is not None:
   try:budget.check()
   except Exception:
    self.abandon(events,'budget_exhausted');raise
  validate_tool_history(items)
  entries=self.entries[:];self.entries.clear()
  items.append(dict(role='user',content='\n'.join(dict.fromkeys(x[1] for x in entries))))
  events.append(dict(event='guidance_sent',sources=[dict(reason=r,turn=t,event_id=e) for r,_,t,e in entries]))

def close_unexecuted(items,calls,reason,events=None):
 done={x.get('call_id') for x in items if x.get('type')=='function_call_output'}
 for call in calls:
  if call['call_id'] not in done:
   result=dict(success=False,error='not_executed',reason=reason)
   items.append(dict(type='function_call_output',call_id=call['call_id'],output=json.dumps(result)))
   if events is not None:events.append(dict(event='tool_not_executed',call_id=call['call_id'],tool=call['name'],result=result))
