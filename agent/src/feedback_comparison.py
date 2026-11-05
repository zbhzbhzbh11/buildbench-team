"""Compare prior literal predictions with a bound real log; no causal verdicts."""
from copy import deepcopy
import hashlib
import json
from .common import AgentError
from .hypothesis_ledger import validate_prediction

MAX_FEEDBACK_BYTES=256*1024*1024


def retained_context(value):
    if not isinstance(value,dict) or value.get('schema_version')!='causal-handoff.1':raise AgentError('invalid_causal_history')
    rows=value.get('hypotheses')
    if not isinstance(rows,list) or len(rows)>8 or len(json.dumps(value,ensure_ascii=False).encode())>32000:
        raise AgentError('invalid_causal_history')
    selected=[]
    def evidence(records):
        if not isinstance(records,list) or len(records)>8:raise AgentError('invalid_causal_evidence')
        refs=[]
        for ref in records:
            if not isinstance(ref,dict):raise AgentError('invalid_causal_evidence')
            safe={}
            for key in ('id','kind','path','sha256'):
                if key in ref:
                    if not isinstance(ref[key],str) or len(ref[key])>512:raise AgentError('invalid_causal_evidence')
                    safe[key]=ref[key]
            for key in ('offset','end_offset','line'):
                if key in ref:
                    if type(ref[key]) is not int or ref[key]<0:raise AgentError('invalid_causal_evidence')
                    safe[key]=ref[key]
            if safe.get('kind') not in {'source','log'}:raise AgentError('invalid_causal_evidence')
            refs.append(safe)
        return refs
    for row in rows:
        if not isinstance(row,dict) or not isinstance(row.get('id'),str) or not 1<=len(row['id'])<=80:
            raise AgentError('invalid_causal_history')
        claim=row.get('claim')
        if not isinstance(claim,str) or not 1<=len(claim)<=1600:raise AgentError('invalid_causal_history')
        # Imported claims never become current source observations or approvals.
        selected.append({'id':row['id'],'claim':claim,'status':'historical_needs_recheck',
            'prediction':validate_prediction(row.get('prediction',{})),
            'historical_evidence':{k:evidence(row.get(k,[])) for k in ('support_evidence','counter_evidence')},
            'gaps':[s[:1600] for s in row.get('gaps',[])[:8] if isinstance(s,str)],
            'grants_source_observation':False})
    return {'schema_version':'causal-handoff.1','hypotheses':selected,'root_cause_verified':False}


def compare_feedback(history,log_path):
    result={'status':'unavailable','items':[],'root_cause_verified':False,'hypothesis_disproved':False}
    if history.get('status')!='bound_untrusted_history' or not history.get('attempts'):return result
    previous=history['attempts'][-1].get('causal_context',{}).get('hypotheses',[])
    if not previous:return result
    patterns=set()
    for row in previous:
        predicted=validate_prediction(row.get('prediction',{}))
        patterns.update(predicted['expected_absent']+predicted['expected_present'])
    found={p:False for p in patterns}
    if log_path.stat().st_size>MAX_FEEDBACK_BYTES:
        return {**result,'reason':'feedback_log_exceeds_comparison_scope',
                'scope':'Prior prediction comparison unavailable; use current build diagnostics.'}
    overlap=max((len(p)-1 for p in patterns),default=0);tail=''
    with log_path.open(encoding='utf-8',errors='replace',newline='') as stream:
        while chunk:=stream.read(65536):
            block=tail+chunk
            for literal in patterns:
                if not found[literal] and literal in block:found[literal]=True
            tail=block[-overlap:] if overlap else ''
    with log_path.open('rb') as stream:result['log_sha256']=hashlib.file_digest(stream,'sha256').hexdigest()
    for row in previous:
        checks=[];predicted=validate_prediction(row.get('prediction',{}))
        for field,expected in (('expected_absent',False),('expected_present',True)):
            checks.extend({'literal':p,'expected_found':expected,'found':found[p]} for p in predicted[field])
        result['items'].append({'id':'previous:'+row['id'],'claim':row['claim'],
            'observations':checks,'expectation':('not_specified' if not checks else
                'met' if all(c['found']==c['expected_found'] for c in checks) else 'not_met'),
            'hypothesis_disproved':False,'judgment_required':True})
    result.update(status='bound_log_compared',scope='Literal presence in the actual log only; stage reachability and causal interpretation require analysis.')
    return result
