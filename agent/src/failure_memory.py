"""Small run-local reasoning state; normalized identities adapted from 0.4.10
RepairWorkflow.edit_key/rejection_key. No semantic or cross-case learning claim.
"""
from copy import deepcopy
import re
from .common import AgentError, digest, json_bytes


def failure_category(receipt):
    code=receipt.get('error_code') or receipt.get('error','')
    if receipt.get('rejection_category')=='request' or code in {
            'invalid_tool_parameters','invalid_edit_parameters','Unexpected edit field or missing reason',
            'Unsupported source edit kind'}:
        return 'request'
    if code.startswith('model_') or code=='tool_unavailable':return 'service'
    if 'stale' in code.lower() or 'changed before' in code.lower():return 'stale_source'
    if 'inquiry' in code:return 'evidence_gap'
    if receipt.get('rejection_category')=='policy':return 'policy'
    return 'static_rejection'


def edit_key(decision):
    fields={'edit':('expected_sha256','old_text','new_text'),
            'replace':('expected_sha256','content'),'create':('content',)}
    edits=[]
    for item in decision.get('edits',[]):
        value={k:item.get(k) for k in ('kind','path',*fields.get(item.get('kind'),()))}
        if item.get('kind')=='create':value['executable']=item.get('executable',False)
        edits.append(value)
    return digest(json_bytes(sorted(edits,key=lambda x:json_bytes(x))))


def rejection_key(receipt):
    facts={k:receipt.get(k) for k in ('error_code','field','rejection_category','condition_sha256')}
    if not facts['error_code']:facts['error']=receipt.get('error','')[:240]
    for key in ('required_fields','allowed_values'):
        facts[key]=sorted(receipt.get(key) or [],key=json_bytes)
    return digest(json_bytes(facts))


class FailureMemory:
    def __init__(self):
        self.epoch=0
        self.ranges={}
        self.failures={}
        self.hypotheses=[]
        self.reads_without_progress=0
        self.log_lines=set()
        self.categories={}

    def guard_edit(self, decision):
        evidence=self._edit_evidence(decision)
        if any(state.get('evidence')==evidence and state['count']>=2
               for state in self.failures.get(edit_key(decision),{}).values()):
            raise AgentError('repeated_rejected_edit: obtain new evidence or change the actual edit')

    def _edit_evidence(self,decision):
        paths={item.get('path') for item in decision.get('edits',[])}
        return digest(json_bytes(sorted((path,version,ranges) for (path,version),ranges in self.ranges.items() if path in paths)))

    def record(self, data):
        if data.get('status') not in ('suspected','supported','contradicted'):
            raise AgentError('invalid_reasoning_status')
        for field in ('hypothesis','question','next_probe'):
            if not isinstance(data.get(field),str) or not data[field].strip() or len(data[field])>2000:
                raise AgentError('invalid_reasoning_text')
        evidence=data.get('evidence',[])
        if not isinstance(evidence,list) or len(evidence)>8:
            raise AgentError('invalid_reasoning_evidence')
        if data['status']!='suspected' and not evidence:
            raise AgentError('reasoning_judgment_requires_observed_evidence')
        record=deepcopy(data)
        record.update(judgment='model_reported',stale=False)
        self.hypotheses.append(record)
        return {'recorded':True,'root_cause_verified':False}

    def invalidate(self, paths):
        for record in self.hypotheses:
            if any(ref.get('path') in paths for ref in record.get('evidence',[])):
                record['stale']=True

    def sync_visible(self,observed):
        """Rejected-edit recovery is relative to evidence visible this request."""
        self.ranges={(path,record['sha256']):[tuple(r) for r in record['ranges']]
                     for path,record in observed.items()}

    def _observe_range(self,path,version,start,end):
        if end<=start:return False
        key=(path,version)
        intervals=self.ranges.get(key,[])
        novel=not any(left<=start and right>=end for left,right in intervals)
        merged=[]
        for left,right in sorted(intervals+[(start,end)]):
            if merged and left<=merged[-1][1]:merged[-1]=(merged[-1][0],max(right,merged[-1][1]))
            else:merged.append((left,right))
        self.ranges[key]=merged
        return novel

    def observe(self, decision, receipt):
        name=decision.get('action')
        novel=False
        if receipt.get('ok'):
            refs=receipt.get('matches',[]) if name=='search_text' else [receipt]
            for ref in refs:
                if ref.get('path') and ref.get('sha256') and ('content' in ref or 'end_offset' in ref):
                    start=ref.get('offset',0)
                    end=ref.get('end_offset',start+len(ref.get('content','')))
                    novel=self._observe_range(ref['path'],ref['sha256'],start,end) or novel
            for row in receipt.get('lines',[]):
                if not row.get('truncated') and row.get('line') not in self.log_lines:
                    self.log_lines.add(row['line']);novel=True
            if name=='read_log_window':
                for row in receipt.get('text','').splitlines():
                    match=re.match(r'^(\d+): ',row)
                    if match and not row.endswith(' [line truncated]') and int(match[1]) not in self.log_lines:
                        self.log_lines.add(int(match[1]));novel=True
        if novel:
            self.epoch+=1
            self.reads_without_progress=0
        elif name in ('read_file','read_context','read_lines','search_text','search_log','read_log_window'):
            self.reads_without_progress+=1
        if not receipt.get('ok'):
            category=failure_category(receipt)
            self.categories[category]=self.categories.get(category,0)+1
        if (name=='apply_edits' and not receipt.get('ok')
                and failure_category(receipt) not in ('request','service','stale_source','evidence_gap')):
            key=edit_key(decision)
            if key not in self.failures and len(self.failures)>=64:self.failures.pop(next(iter(self.failures)))
            group=self.failures.setdefault(key,{})
            rejection=rejection_key(receipt)
            state=group.setdefault(rejection,{'epoch':self.epoch,'count':0})
            evidence=self._edit_evidence(decision)
            state.update(epoch=self.epoch,count=state['count']+1 if state.get('evidence')==evidence else 1,
                         evidence=evidence,
                         error=receipt.get('error_code') or receipt.get('error','')[:160])

    def snapshot(self):
        return {'evidence_epoch':self.epoch,'root_cause_verified':False,
                'failure_categories':dict(self.categories),
                'hypotheses':deepcopy(self.hypotheses[-12:]),'hypotheses_total':len(self.hypotheses),
                'reads_without_new_evidence':self.reads_without_progress,
                'recent_failures':[{'edit_id':key,**state} for key,group in self.failures.items()
                                   for state in group.values()][-8:],
                'guidance':'Follow the next discriminating source definition; repeated wording is not evidence. Stale judgments need rechecking.'}

    def export(self):
        return {'epoch':self.epoch,'ranges':[{'path':p,'sha256':v,'ranges':r} for (p,v),r in self.ranges.items()],
            'failures':self.failures,'hypotheses':self.hypotheses,'reads_without_progress':self.reads_without_progress,
            'log_lines':sorted(self.log_lines),'categories':self.categories}

    @classmethod
    def restore(cls,data):
        memory=cls();memory.epoch=data['epoch'];memory.failures=data['failures']
        memory.ranges={(x['path'],x['sha256']):x['ranges'] for x in data['ranges']}
        memory.hypotheses=data['hypotheses'];memory.reads_without_progress=data['reads_without_progress']
        memory.log_lines=set(data['log_lines']);memory.categories=data['categories']
        return memory
