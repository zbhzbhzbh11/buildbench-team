"""Run-local diagnostic goals and receipt provenance, not a semantic oracle.

Raw source stays in the audit/context. IDs and model judgments grant no read
authority. Pre-edit evidence can explain a candidate only as historical data.
"""
from copy import deepcopy
import re
from .common import AgentError, digest, json_bytes

SCHEMA = 'inquiry-state.1'
_DEFAULT = object()
STATUSES = {'open','evidence_needed','supported','contradicted','insufficient_evidence'}
PROBES = {'list_files','read_file','read_lines','read_context','search_text',
          'read_log_window','search_log','search_knowledge','locate_source',
          'inspect_errors','inspect_build','inspect_impact','inspect_relations'}


def text(value, name, optional=False):
    if optional and value is None:return ''
    if not isinstance(value,str) or not value.strip() or len(value)>4000:
        raise AgentError('invalid_inquiry_'+name)
    return value.strip()


def covers(ranges, start, end):
    for left,right in sorted(ranges):
        if left>start:break
        if right>start:start=right
        if start>=end:return True
    return False


class InquiryState:
    def __init__(self, obligations=(), *, log_sha256):
        obligations=list(obligations)
        self.log_sha256=log_sha256
        self.issues={};self.evidence={};self.patches=[];self.reviews={};self.probes={};self.probe_history=[]
        self._questions={};self._materialized_obligations=set()
        self.focus=None;self.candidate_sha256=None;self.sequence=0
        self.obligation_ids={x['id'] for x in obligations}
        for item in obligations[:64]:
            self.open('Investigate '+item['key'],obligation_ids=[item['id']],origin='initial_log')
        self.focus=next(iter(self.issues)) if len(self.issues)==1 else None

    def _issue(self, issue_id):
        if issue_id not in self.issues:raise AgentError('unknown_inquiry_issue: use inspect_inquiry')
        return self.issues[issue_id]

    def open(self, question, hypothesis=None, next_probe=None, obligation_ids=None, origin='model'):
        question=text(question,'question');hypothesis=text(hypothesis,'hypothesis',True)
        next_probe=text(next_probe,'next_probe',True)
        ids=obligation_ids or []
        if not isinstance(ids,list) or any(x not in self.obligation_ids for x in ids):
            raise AgentError('unknown_inquiry_obligation')
        existing=self.issues.get(self._questions.get(question))
        if existing:
            if set(ids)-set(existing['obligation_ids']):
                self.reviews.pop(existing['id'],None)
            existing['obligation_ids']=list(dict.fromkeys(existing['obligation_ids']+ids))
            self._materialized_obligations.update(ids)
            self.focus=existing['id'];return {'issue_id':existing['id'],'created':False}
        self.sequence+=1;identity='Q'+str(self.sequence)
        self.issues[identity]={'id':identity,'question':question,'hypothesis':hypothesis,
            'next_probe':next_probe,'obligation_ids':list(dict.fromkeys(ids)),'origin':origin,
            'status':'open','judgment':'model_reported','evidence_ids':[],
            'explanation':'','reads_without_new_evidence':0,'updates':[]}
        self._questions[question]=identity
        self._materialized_obligations.update(ids)
        self.focus=identity
        self.reviews={}
        return {'issue_id':identity,'created':True,'root_cause_verified':False}

    def select_probe(self, inquiry=None, default_focus=_DEFAULT):
        if inquiry is None:
            identity=self.focus if default_focus is _DEFAULT else default_focus
            return {'issue_id':identity,'purpose':'','association':'inherited_focus' if identity else 'exploratory'}
        if not isinstance(inquiry,dict) or set(inquiry)-{'issue_id','question','purpose'}:
            raise AgentError('invalid_inquiry_probe')
        purpose=text(inquiry.get('purpose'),'purpose')
        identity=inquiry.get('issue_id')
        question=inquiry.get('question')
        if question is not None:question=text(question,'question')
        # A read may name an existing issue AND describe its discriminating
        # question. Both are allowed by the published tool schema. The ID binds
        # provenance; the question is audit metadata, never a new issue or proof.
        if identity:self._issue(identity)
        elif question:identity=self.open(question)['issue_id']
        else:identity=self.focus if default_focus is _DEFAULT else default_focus
        if identity:self.focus=identity
        return {'issue_id':identity,'purpose':purpose,
                **({'question':question} if question else {}),
                'association':'explicit' if inquiry.get('issue_id') or question else 'inherited_focus'}

    def _add(self, record):
        identity='V'+digest(json_bytes(record))[:24]
        if identity not in self.evidence:
            self.evidence[identity]={**record,'id':identity,'stale':False,'visible':True,'issue_ids':[]}
        return identity

    def register_source(self, ref):
        start=ref.get('offset',0);end=ref.get('end_offset',start+len(ref.get('content',ref.get('text',''))))
        if type(start) is not int or type(end) is not int or end<=start:return None
        return self._add({'kind':'source','path':ref['path'],'sha256':ref['sha256'],
                          'offset':start,'end_offset':end})

    def observe(self, action, args, receipt, probe=None):
        probe=probe or {'issue_id':None,'purpose':'','association':'exploratory'}
        identity=probe['issue_id'];q=self._issue(identity) if identity else None
        refs=[];novel=[]
        if receipt.get('ok') is not False:
            if action in {'read_file','read_context','read_lines','search_text'}:
                rows=receipt.get('matches',[]) if action=='search_text' else [receipt]
                for ref in rows:
                    content=ref.get('content',ref.get('text'))
                    if not ref.get('path') or not ref.get('sha256'):continue
                    if not isinstance(content,str) and not ref.get('already_visible'):continue
                    start=ref.get('offset',0);end=ref.get('end_offset',start+len(content or ''))
                    outdated={v['id'] for v in self.evidence.values() if v['kind']=='source'
                              and v['path']==ref['path'] and v['sha256']!=ref['sha256'] and not v['stale']}
                    self._invalidate_ids(outdated)
                    ranges=[(v['offset'],v['end_offset']) for v in self.evidence.values()
                            if v['kind']=='source' and v['path']==ref['path'] and v['sha256']==ref['sha256']]
                    eid=self.register_source(ref)
                    if eid:
                        refs.append(eid)
                        if not covers(ranges,start,end):novel.append(eid)
                        self.evidence[eid].update(visible=True,stale=False)
            elif action in {'search_log','read_log_window'}:
                rows=receipt.get('lines',[])
                if action=='read_log_window':
                    rows=[]
                    for line in receipt.get('text','').splitlines():
                        m=re.match(r'^(\d+): (.*)',line)
                        if m:rows.append({'line':int(m[1]),'text':m[2],
                                          'truncated':m[2].endswith(' [line truncated]')})
                for row in rows:
                    record={'kind':'hint' if row.get('truncated') else 'log',
                            'sha256':self.log_sha256,'line':row['line'],
                            'text_sha256':digest(row.get('text','').encode('utf-8'))}
                    eid=self._add(record)
                    if eid not in refs:refs.append(eid)
                    if not self.evidence[eid].get('seen') and record['kind']=='log':novel.append(eid)
                    self.evidence[eid].update(seen=True,visible=True)
                for line in receipt.get('already_visible_lines',[]):
                    refs.extend(v['id'] for v in self.evidence.values() if v['kind']=='log' and v['line']==line)
            else:
                eid=self._add({'kind':'hint','tool':action,'receipt_sha256':digest(json_bytes(receipt)),
                               'note':'Navigation/analysis/reference hint; not observed source or verified cause.'})
                refs.append(eid)
        refs=list(dict.fromkeys(refs));novel=list(dict.fromkeys(novel))
        for eid in refs:
            if identity and identity not in self.evidence[eid]['issue_ids']:
                self.evidence[eid]['issue_ids'].append(identity)
        key=digest(json_bytes({'issue_id':identity,'action':action,'args':args}))
        count=self.probes.get(key,0);self.probes[key]=count+1
        if q:q['reads_without_new_evidence']=0 if novel else q['reads_without_new_evidence']+1
        self.probe_history.append({'tool':action,'arguments':deepcopy(args),**deepcopy(probe),
                                   'evidence_ids':refs,'new_evidence_ids':novel})
        stalled=q['reads_without_new_evidence'] if q else (0 if novel else count)
        return {**probe,'evidence_ids':refs,'new_evidence_ids':novel,'repeated_probes':count,
            'reads_without_new_evidence':stalled,'semantic_progress_verified':False,
            'guidance':('No new observed evidence: try a different discriminator, full definition, caller, '
                        'generator rule or alternative hypothesis; do not repeat the same read.' if stalled>=3 else
                        'Relate observations to the question; receipt provenance alone does not establish causality.')}

    def checked(self, evidence_ids, *, historical=None):
        if not isinstance(evidence_ids,list) or any(not isinstance(x,str) for x in evidence_ids):
            raise AgentError('invalid_inquiry_evidence_ids')
        records=[]
        for eid in dict.fromkeys(evidence_ids):
            value=self.evidence.get(eid)
            if value is None:raise AgentError('unknown_inquiry_evidence: use inspect_inquiry')
            if value['kind'] not in {'source','log'}:raise AgentError('inquiry_requires_observed_source_or_log')
            if historical and eid in historical:
                records.append({**deepcopy(historical[eid]),'use':'historical_pre_edit'});continue
            if value['stale']:raise AgentError('inquiry_evidence_stale: reread current source')
            if not value['visible']:raise AgentError('inquiry_evidence_not_visible: reread the exact source/log')
            records.append(deepcopy(value))
        return records

    def update(self, issue_id, *, status, explanation, evidence_ids, hypothesis=None, next_probe=None):
        q=self._issue(issue_id)
        if status not in STATUSES:raise AgentError('invalid_inquiry_status')
        explanation=text(explanation,'explanation')
        records=self.checked(evidence_ids)
        if status in {'supported','contradicted'} and not records:
            raise AgentError('inquiry_judgment_requires_observed_evidence')
        change={'status':status,'explanation':explanation,'evidence_ids':list(dict.fromkeys(evidence_ids)),
                'judgment':'model_reported'}
        if hypothesis is not None:change['hypothesis']=text(hypothesis,'hypothesis')
        if next_probe is not None:change['next_probe']=text(next_probe,'next_probe')
        q.update(change);q['updates'].append(deepcopy(change));self.focus=issue_id;self.reviews={}
        for eid in evidence_ids:
            if issue_id not in self.evidence[eid]['issue_ids']:self.evidence[eid]['issue_ids'].append(issue_id)
        return {'issue_id':issue_id,'status':status,'root_cause_verified':False,'judgment':'model_reported'}

    def invalidate(self, paths):
        self._invalidate_ids({v['id'] for v in self.evidence.values() if v.get('path') in paths})

    def _invalidate_ids(self, affected):
        for identity in affected:self.evidence[identity].update(stale=True,visible=False)
        for q in self.issues.values():
            if affected.intersection(q['evidence_ids']):q['status']='needs_recheck'
        if affected:self.reviews={}

    def sync_visibility(self, observed, log_lines):
        for value in self.evidence.values():
            if value['kind']=='source':
                ref=observed.get(value['path'],{})
                value['visible']=(not value['stale'] and ref.get('sha256')==value['sha256'] and
                    covers(ref.get('ranges',[]),value['offset'],value['end_offset']))
            elif value['kind']=='log':value['visible']=value['line'] in log_lines

    def validate_basis(self, basis):
        if not isinstance(basis,list):raise AgentError('invalid_inquiry_patch_basis')
        prepared=[]
        for entry in basis:
            if not isinstance(entry,dict) or set(entry)!={'issue_id','evidence_ids','explanation'}:
                raise AgentError('invalid_inquiry_patch_basis')
            self._issue(entry['issue_id']);why=text(entry['explanation'],'explanation')
            records=self.checked(entry['evidence_ids'])
            if not records:raise AgentError('inquiry_patch_basis_requires_evidence')
            prepared.append({**deepcopy(entry),'explanation':why,'evidence':records})
        return prepared

    def bind_patch(self, candidate_sha256, paths, basis):
        # Capture receipts before invalidation; never grant authority from them.
        available={eid:deepcopy(v) for eid,v in self.evidence.items()
                   if v['kind'] in {'source','log'} and not v['stale'] and v['visible']}
        self.patches.append({'candidate_sha256':candidate_sha256,'modified_paths':list(paths),
            'basis':deepcopy(basis),'available_pre_edit_evidence':available,
            'basis_missing':not bool(basis),'judgment':'model_reported','target_validation':'not_run'})
        self.candidate_sha256=candidate_sha256;self.reviews={}

    def review(self, candidate_sha256, entries, *, ready):
        if candidate_sha256!=self.candidate_sha256:raise AgentError('inquiry_review_stale_candidate')
        if not isinstance(entries,list):raise AgentError('invalid_inquiry_issue_reviews')
        historical={}
        for patch in self.patches:historical.update(patch['available_pre_edit_evidence'])
        updates={}
        for entry in entries:
            if not isinstance(entry,dict):raise AgentError('invalid_inquiry_issue_review')
            if bool(entry.get('issue_id'))==bool(entry.get('issue_ids')):
                raise AgentError('inquiry_review_choose_issue_id_or_issue_ids')
            identities=entry.get('issue_ids',[entry.get('issue_id')])
            if not isinstance(identities,list) or any(not isinstance(q,str) for q in identities):
                raise AgentError('invalid_inquiry_issue_ids')
            for identity in identities:self._issue(identity)
            disposition=entry.get('disposition')
            if disposition not in {'addressed','downstream','unrelated','unresolved'}:
                raise AgentError('invalid_inquiry_disposition')
            reason=text(entry.get('reason'),'review_reason')
            records=self.checked(entry.get('evidence_ids',[]),historical=historical)
            if disposition!='unresolved' and not records:raise AgentError('inquiry_review_requires_evidence')
            for identity in identities:
                updates[identity]={'issue_id':identity,'disposition':disposition,'reason':reason,
                    'evidence_ids':entry.get('evidence_ids',[]),'evidence':deepcopy(records),'judgment':'model_reported'}
        proposed={**self.reviews,**updates}
        missing=[q for q in self.issues if q not in proposed]
        unresolved=[q for q,value in proposed.items() if value['disposition']=='unresolved']
        deferred=len(self.obligation_ids-self._materialized_obligations)
        if ready and deferred:
            raise AgentError('inquiry_review_deferred_obligations: '+str(deferred)+
                             '; page inspect_errors and associate remaining IDs using open_issue')
        if ready and missing:raise AgentError('inquiry_review_unexplained_issues: '+','.join(missing[:20])+'; use inspect_inquiry')
        if ready and unresolved:raise AgentError('inquiry_review_unresolved_issues: '+','.join(unresolved[:20]))
        self.reviews=proposed
        return {'unexplained_total':len(missing)+deferred,'unresolved_total':len(unresolved),
                'deferred_initial_obligations':deferred,
                'judgment':'model_reported','root_cause_verified':False}

    def inspect(self, view='issues', offset=0, limit=20, issue_id=None):
        if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=100:
            raise AgentError('invalid_inquiry_page')
        if issue_id:self._issue(issue_id)
        if view=='issues':
            rows=[{k:v for k,v in q.items() if k!='updates'} for q in self.issues.values()
                  if not issue_id or q['id']==issue_id]
        elif view=='evidence':rows=[v for v in self.evidence.values() if not issue_id or issue_id in v['issue_ids']]
        elif view=='patches':rows=[{k:v for k,v in p.items() if k!='available_pre_edit_evidence'} for p in self.patches]
        elif view=='probes':rows=[v for v in self.probe_history if not issue_id or v['issue_id']==issue_id]
        elif view=='history':
            rows=[{'issue_id':q['id'],**v} for q in self.issues.values() if not issue_id or q['id']==issue_id for v in q['updates']]
        else:raise AgentError('invalid_inquiry_view')
        selected=deepcopy(rows[offset:offset+limit])
        for row in selected:
            for field in ('issue_ids','evidence_ids','new_evidence_ids'):
                if isinstance(row.get(field),list) and len(row[field])>24:
                    row[field+'_total']=len(row[field]);row[field+'_omitted']=len(row[field])-24;row[field]=row[field][:24]
            if view=='patches':
                row['basis']=[{k:v for k,v in entry.items() if k!='evidence'} for entry in row['basis']]
        while len(selected)>1 and len(json_bytes(selected))>24000:selected=selected[:max(1,len(selected)//2)]
        # Individual records stay navigable without putting their full arrays in a request.
        for i,row in enumerate(selected):
            if len(json_bytes(row))>24000:
                selected[i]={'id':row.get('id'),'candidate_sha256':row.get('candidate_sha256'),
                    'entry_truncated':True,'guidance':'Filter by issue_id or inspect individual evidence IDs; full record remains in audit.'}
        end=offset+len(selected)
        return {'view':view,'items':selected,'total':len(rows),'offset':offset,
            'next_offset':end if end<len(rows) else None,'root_cause_verified':False,
            'note':'IDs retain provenance; they never authorize source edits or establish semantic truth.'}

    def ready(self, candidate_sha256):
        return not (self.obligation_ids-self._materialized_obligations) and candidate_sha256==self.candidate_sha256 and all(q in self.reviews and
            self.reviews[q]['disposition']!='unresolved' for q in self.issues)

    def summary(self, limit=4):
        values=list(self.issues.values())
        values.sort(key=lambda q:(q['id']!=self.focus,q['status']!='needs_recheck',q['id'] in self.reviews))
        rows=[{'id':q['id'],'question':q['question'][:320],'status':q['status'],
               'hypothesis':q['hypothesis'][:240],'next_probe':q['next_probe'][:240],
               'reads_without_new_evidence':q['reads_without_new_evidence']} for q in values[:limit]]
        return {'schema_version':SCHEMA,'focus':self.focus,'issues':rows,'total_issues':len(values),
            'deferred_initial_obligations':len(self.obligation_ids-self._materialized_obligations),
            'issues_omitted':max(0,len(values)-limit),'evidence_total':len(self.evidence),
            'unexplained_total':sum(q not in self.reviews for q in self.issues)+len(self.obligation_ids-self._materialized_obligations),
            'root_cause_verified':False,'guidance':'Use inspect_inquiry for full paginated questions/evidence. '
            'Page inspect_errors and associate deferred obligation IDs using open_issue. '
            'State which uncertainty a probe will distinguish; update a judgment only from actual receipts.'}

    def export(self):
        return deepcopy({'schema_version':SCHEMA,'log_sha256':self.log_sha256,'issues':self.issues,
            'evidence':self.evidence,'patches':self.patches,'reviews':self.reviews,'probes':self.probes,
            'focus':self.focus,'candidate_sha256':self.candidate_sha256,'sequence':self.sequence,'probe_history':self.probe_history,
            'obligation_ids':sorted(self.obligation_ids)})

    @classmethod
    def restore(cls, data):
        try:
            if data['schema_version']!=SCHEMA:raise ValueError()
            state=cls(log_sha256=data['log_sha256'])
            for key in ('issues','evidence','reviews','probes'):
                if not isinstance(data[key],dict):raise ValueError()
                setattr(state,key,deepcopy(data[key]))
            for key in ('patches','focus','candidate_sha256','sequence','probe_history'):setattr(state,key,deepcopy(data[key]))
            state.obligation_ids=set(data['obligation_ids'])
            state._questions={row['question']:key for key,row in state.issues.items()}
            state._materialized_obligations={ident for row in state.issues.values() for ident in row['obligation_ids']}
            if state.focus:state._issue(state.focus)
            return state
        except (KeyError,TypeError,ValueError):raise AgentError('invalid_inquiry_checkpoint') from None
