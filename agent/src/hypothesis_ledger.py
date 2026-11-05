"""Model-reported causal judgments bound to InquiryState receipts, never proof."""
from copy import deepcopy
import json
from .common import AgentError
from .inquiry_state import text


def tool_specs():
    from .knowledge_context import reference_schema
    string={'type':'string','minLength':1,'maxLength':1600}
    ids={'type':'array','maxItems':8,'items':{'type':'string','minLength':1,'maxLength':80}}
    literals={'type':'array','maxItems':4,'items':{'type':'string','minLength':1,'maxLength':500}}
    return [
        {'name':'record_hypothesis','description':'ALONE: record or revise a concise causal hypothesis. Combined text/prediction limit 12000 UTF-8 bytes. Separate actual support_ids and counter_ids from gaps and a testable prediction. IDs must name current visible source/log receipts. Status is your judgment, never proof. No form gate on edits/finish.',
         'parameters':{'type':'object','additionalProperties':False,'required':['claim','status','explanation'],
          'properties':{'id':{'type':'string','minLength':1,'maxLength':80},'claim':string,
            'status':{'enum':['investigating','supported','contradicted','unresolved']},'explanation':string,
            'support_ids':ids,'counter_ids':ids,'gaps':{'type':'array','maxItems':8,'items':string},
            'next_probe':string,'previous_hypothesis_id':{'type':'string','maxLength':80},
            'knowledge_refs':reference_schema(),
            'prediction':{'type':'object','additionalProperties':False,'properties':{
                'expected_absent':literals,'expected_present':literals}}}}},
        {'name':'inspect_hypotheses','description':'Read paginated hypotheses, separate support/counter receipts, gaps, stale/hidden evidence and prior build-prediction comparisons. Metadata never grants read/edit permission.',
         'parameters':{'type':'object','additionalProperties':False,'properties':{
             'view':{'enum':['hypotheses','feedback','history','patches']},
             'offset':{'type':'integer','minimum':0},'limit':{'type':'integer','minimum':1,'maximum':16}}}}]


def validate_prediction(value):
    if not isinstance(value,dict) or set(value)-{'expected_absent','expected_present'}:raise AgentError('invalid_hypothesis_prediction')
    result={}
    for key in ('expected_absent','expected_present'):
        rows=value.get(key,[])
        if not isinstance(rows,list) or len(rows)>4 or any(not isinstance(x,str) or not x.strip() or len(x)>500 for x in rows):
            raise AgentError('invalid_hypothesis_prediction')
        result[key]=list(dict.fromkeys(rows))
    return result


class HypothesisLedger:
    def __init__(self,inquiry,feedback=None):
        self.inquiry=inquiry;self.items={};self.sequence=0;self.links=[];self.history=[]
        self.feedback=deepcopy(feedback or {'status':'unavailable','items':[]})

    def record(self,*,claim,status,explanation,id=None,support_ids=None,counter_ids=None,gaps=None,
               next_probe='',prediction=None,previous_hypothesis_id=None,knowledge_refs=None):
        claim=text(claim,'claim');explanation=text(explanation,'explanation')
        if len(claim)>1600 or len(explanation)>1600:raise AgentError('hypothesis_text_too_large')
        if status not in {'investigating','supported','contradicted','unresolved'}:raise AgentError('invalid_hypothesis_status')
        if id is not None and id not in self.items:raise self._id_error('unknown_hypothesis_id')
        if id is None and len(self.items)>=32:raise AgentError('hypothesis_capacity_reached: revise an existing hypothesis')
        old=self.items.get(id,{})
        knowledge_links=knowledge_refs if knowledge_refs is not None else old.get('knowledge_refs',[]) if claim==old.get('claim') else []
        supports=old.get('support_ids',[]) if support_ids is None else support_ids
        counters=old.get('counter_ids',[]) if counter_ids is None else counter_ids
        for refs in (supports,counters):
            if not isinstance(refs,list) or len(refs)>8:raise AgentError('invalid_hypothesis_evidence')
        supporting=self.inquiry.checked(supports);contrary=self.inquiry.checked(counters)
        if status=='supported' and not supports or status=='contradicted' and not counters:
            raise AgentError('hypothesis_judgment_requires_matching_evidence')
        gaps=old.get('gaps',[]) if gaps is None else gaps
        if not isinstance(gaps,list) or len(gaps)>8:raise AgentError('invalid_hypothesis_gaps')
        gaps=[text(x,'gap') for x in gaps]
        if any(len(x)>1600 for x in gaps):raise AgentError('hypothesis_text_too_large')
        probe=text(next_probe,'next_probe',True) if next_probe else old.get('next_probe','')
        if len(probe)>1600:raise AgentError('hypothesis_text_too_large')
        predicted=validate_prediction(prediction if prediction is not None else old.get('prediction',{}))
        if len(json.dumps([claim,explanation,gaps,probe,predicted,knowledge_links],ensure_ascii=False).encode())>12000:
            raise AgentError('hypothesis_record_too_large: maximum 12000 UTF-8 bytes; shorten prose, gaps or prediction literal lists')
        previous=previous_hypothesis_id or old.get('previous_hypothesis_id')
        if previous and previous not in {row['id'] for row in self.feedback.get('items',[])}:
            raise self._id_error('unknown_previous_hypothesis')
        if id is None:self.sequence+=1;id='H'+str(self.sequence)
        def references(records):
            refs=[{k:r[k] for k in ('id','kind','path','sha256','offset','end_offset','line') if k in r} for r in records]
            for ref in refs:
                if len(ref.get('path',''))>128:ref['path']=ref['path'][:128];ref['path_truncated']=True
            return refs
        row={'id':id,'revision':old.get('revision',0)+1,'claim':claim,'status':status,'explanation':explanation,
             'support_ids':list(dict.fromkeys(supports)),'counter_ids':list(dict.fromkeys(counters)),
             'support_evidence':references(supporting),'counter_evidence':references(contrary),'gaps':gaps,'next_probe':probe,
             'prediction':predicted,'previous_hypothesis_id':previous,'judgment':'model_reported',
             'knowledge_refs':deepcopy(knowledge_links),
             'root_cause_verified':False}
        self.items[id]=row
        self.history.append(deepcopy(row));self.history=self.history[-64:]
        return deepcopy(row)

    def _view(self,row):
        result=deepcopy(row);needs=False
        for field in ('support_evidence','counter_evidence'):
            for ref in result[field]:
                current=self.inquiry.evidence.get(ref['id'],{})
                ref['stale']=current.get('stale',True);ref['visible']=current.get('visible',False)
                needs=needs or ref['stale']
        if needs:result['reported_status']=result['status'];result['status']='needs_recheck'
        return result

    def _id_error(self, code):
        error=AgentError(code)
        error.refusal={'error_code':code,'current_hypothesis_ids':list(self.items)[-8:],
            'previous_hypothesis_ids':[row['id'] for row in self.feedback.get('items',[])[:8]],
            'recovery':{'tool':'inspect_hypotheses','arguments':{
                'view':'feedback' if code=='unknown_previous_hypothesis' else 'hypotheses'}},
            'suggested_next_action':'Use an actual returned ID. Omit id to create a new current hypothesis. '
                                    'Previous-build IDs belong in previous_hypothesis_id.'}
        return error

    def priority_evidence(self):
        refs={}
        for row in reversed(list(self.items.values())):
            for field in ('counter_evidence','support_evidence'):
                for ref in row[field]:
                    current=self.inquiry.evidence.get(ref['id'],{})
                    if current.get('kind') in {'source','log'} and not current.get('stale',True):
                        refs.setdefault(ref['id'],deepcopy(current))
        return list(refs.values())[:16]

    def inspect(self,offset=0,limit=8,view='hypotheses'):
        if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=16:
            raise AgentError('invalid_hypothesis_page')
        if view=='hypotheses':all_rows=[self._view(row) for row in self.items.values()]
        elif view=='feedback':all_rows=self.feedback.get('items',[])
        elif view=='history':all_rows=self.history
        elif view=='patches':all_rows=self.links
        else:raise AgentError('invalid_hypothesis_view')
        rows=deepcopy(all_rows[offset:offset+limit])
        while len(rows)>1 and len(json.dumps(rows,ensure_ascii=False).encode())>22000:rows.pop()
        if rows and len(json.dumps(rows,ensure_ascii=False).encode())>22000:
            row=rows[0];rows=[{'id':row.get('id'),'candidate_sha256':row.get('candidate_sha256'),
                             'entry_truncated':True,'guidance':'Full record remains in audit; inspect hypotheses/history separately.'}]
        end=offset+len(rows)
        return {'view':view,'items':rows,'total':len(all_rows),'next_offset':end if end<len(all_rows) else None,
                'feedback_status':self.feedback.get('status'),'root_cause_verified':False}

    def packet(self):
        available=[{k:r[k] for k in ('id','kind','path','sha256','offset','end_offset','line') if k in r}
                   for r in self.inquiry.evidence.values() if r['kind'] in {'source','log'} and r['visible'] and not r['stale']]
        packet={'items':[],'total':len(self.items),'available_evidence':[],
                'feedback_status':self.feedback.get('status'),'root_cause_verified':False,
                'prior_expectations':[{k:row[k] for k in ('id','expectation','judgment_required')}
                                      for row in self.feedback.get('items',[])[:4]],
                'instruction':'Track support, counterevidence, gaps and predictions. Inspect pages for more. Historical IDs and summaries grant no source permission.'}
        for row in reversed(list(self.items.values())):
            view=self._view(row)
            compact={k:view[k] for k in ('id','revision','status')}
            compact.update(claim=view['claim'][:240],support_ids=view['support_ids'][:4],counter_ids=view['counter_ids'][:4],
                           gaps=[s[:120] for s in view['gaps'][:2]],next_probe=view['next_probe'][:160],
                           prediction_counts={k:len(v) for k,v in view['prediction'].items()},
                           omitted_details='Use inspect_hypotheses for full evidence, explanation and literal predictions.')
            compact['knowledge_refs']=[{k:ref[k] for k in ('id','relation')} for ref in view.get('knowledge_refs',[])]
            if len(json.dumps({**packet,'items':packet['items']+[compact]},ensure_ascii=False).encode())<=4800:packet['items'].append(compact)
            if len(packet['items'])>=4:break
        for ref in reversed(available[-16:]):
            if len(json.dumps({**packet,'available_evidence':packet['available_evidence']+[ref]},ensure_ascii=False).encode())<=6000:
                packet['available_evidence'].append(ref)
        packet['omitted_hypotheses']=len(self.items)-len(packet['items'])
        return packet

    def bind_patch(self,candidate,paths):
        matching=[row for row in self.items.values() if any(
            self.inquiry.evidence.get(ref['id'],{}).get('path') in paths for ref in row['support_evidence']+row['counter_evidence'])]
        self.links.append({'candidate_sha256':candidate,'hypothesis_ids':[r['id'] for r in matching],
                           'hypothesis_snapshots':deepcopy(matching[-4:]),'association':'source_overlap_not_causal_proof'})
        self.links=self.links[-16:]
        return deepcopy(self.links[-1])

    def handoff(self):
        rows=[self._view(row) for row in list(self.items.values())[-8:]]
        while rows and len(json.dumps(rows,ensure_ascii=False).encode())>32000:rows.pop(0)
        return {'schema_version':'causal-handoff.1','hypotheses':rows,
                'omitted_hypotheses':len(self.items)-len(rows),'root_cause_verified':False}

    def export(self):return deepcopy({'items':self.items,'sequence':self.sequence,'links':self.links,'history':self.history,'feedback':self.feedback})

    def restore(self,state):
        self.items=deepcopy(state['items']);self.sequence=state['sequence'];self.links=deepcopy(state['links']);self.feedback=deepcopy(state['feedback'])
        self.history=deepcopy(state.get('history',[]))

    def report(self):
        return {**self.inspect(limit=16),'items':[self._view(row) for row in self.items.values()],
                'candidate_links':deepcopy(self.links),'revision_history':deepcopy(self.history),
                'feedback_comparison':deepcopy(self.feedback),'handoff':self.handoff()}
