"""Versioned evidence projection; full audit is kept by the controller.

Projection is deterministic, not an LLM summary. Native call/output groups are
indivisible. Omitted source must be reread before it can authorize an edit.
"""
from copy import deepcopy
import json
from .common import AgentError, json_bytes
from .inquiry_state import covers
from .log_analyzer import window_rows


class EvidenceContext:
    def __init__(self,initial):
        self.initial=deepcopy(initial)
        self.sources={};self.logs={};self.groups=[];self.findings={}
        self.focus={};self.candidate={}
        self.priority_evidence=[]
        self.rebuilds=0;self.active=False
        for receipt in initial.get('log_windows',[]):self.observe('read_log_window',receipt)

    def invalidate(self,paths):
        for key in list(self.sources):
            if key[0] in paths:del self.sources[key]
        for path in paths:self.focus.pop(path,None)
        for name in ('inspect_build','inspect_errors','inspect_impact','inspect_relations'):
            self.findings.pop(name,None)

    def set_candidate(self,candidate):
        self.candidate=deepcopy(candidate)

    def set_priority_evidence(self,refs):
        self.priority_evidence=deepcopy(refs[:16])

    def observe(self,name,receipt):
        if receipt.get('ok') is False:return
        refs=receipt.get('matches',[]) if name=='search_text' else [receipt]
        for ref in refs:
            text=ref.get('content',ref.get('text') if name=='search_text' else None)
            if not isinstance(text,str) or not ref.get('path') or not ref.get('sha256'):continue
            path,version=ref['path'],ref['sha256'];start=ref.get('offset',0)
            if type(start) is not int or start<0:continue
            self.focus[path]=(version,start,len(text))
            for key in list(self.sources):
                if key[0]==path and key[1]!=version:del self.sources[key]
            key=(path,version)
            pieces=self.sources.pop(key,[])+[(start,text)]
            merged=[]
            for left,content in sorted(pieces):
                if merged and left<=merged[-1][0]+len(merged[-1][1]):
                    old_start,old_text=merged[-1];overlap=old_start+len(old_text)-left
                    if old_text[left-old_start:left-old_start+min(overlap,len(content))]!=content[:min(overlap,len(content))]:
                        raise AgentError('inconsistent_source_evidence')
                    merged[-1]=(old_start,old_text+content[max(0,overlap):])
                else:merged.append((left,content))
            self.sources[key]=merged
        if name in ('search_log','read_log_window'):
            rows = window_rows(receipt.get('text','')) if name=='read_log_window' else receipt.get('lines',[])
            for row in rows:
                if type(row.get('line')) is int:self.logs[row['line']]=deepcopy(row)
        if name in ('inspect_errors','inspect_build','inspect_impact','inspect_relations'):
            self.findings[name]=deepcopy(receipt)

    def append_group(self,items,receipts):
        if items:self.groups.append({'items':deepcopy(items),'receipts':deepcopy(receipts)})

    def delivery_projection(self, ranges):
        """Focus a closing request on already-read changed source.

        This can exceed the soft history target. The caller must check the
        full serialized request against the actual token and money limits.
        """
        visible = []
        for row in ranges:
            path, version = row['path'], row['sha256']
            start, end = row['offset'], row['end_offset']
            for offset, text in self.sources.get((path, version), []):
                left, right = max(start, offset), min(end, offset + len(text))
                if left < right or start == end == left == right:
                    visible.append({'path': path, 'sha256': version, 'offset': left,
                                    'end_offset': right, 'content': text[left-offset:right-offset]})
        payload = {key: self.initial[key] for key in
                   ('case', 'environment', 'failure_summary', 'failure_log_sha256') if key in self.initial}
        payload.update(evidence_mode='delivery_review', source_evidence=visible,
                       candidate_state={key: self.candidate[key] for key in
                                        ('candidate_sha256', 'modified_paths') if key in self.candidate},
                       instruction='Review these actual changed ranges. Read any remaining ranges, '
                                   'then finish with the candidate status. Target build is unverified.')
        return [{'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}], visible

    def project(self,byte_limit,recent_groups=2):
        self.active=True;self.rebuilds+=1
        initial={k:deepcopy(v) for k,v in self.initial.items() if k not in ('log_windows','source_listing')}
        initial['evidence_mode']='versioned_projection'
        knowledge=initial.get('knowledge_context')
        if isinstance(knowledge,dict):
            # Retained advice is bounded independently from raw source evidence.
            from .knowledge_selection import select_packet
            initial['knowledge_context']=select_packet(knowledge,min(6000,byte_limit//4))
        initial['source_evidence']=[];initial['log_evidence']=[];initial['recent_findings']={}
        initial['candidate_state']={k:self.candidate[k] for k in ('candidate_sha256','verification_status') if k in self.candidate}
        modified=self.candidate.get('modified_paths',[])
        initial['candidate_state'].update(modified_paths=modified[:40],modified_paths_total=len(modified),
            modified_paths_omitted=max(0,len(modified)-40),target_build='unverified')
        initial['limitations']=['Omitted raw evidence remains in the audit, not in this request.',
            'Read omitted/current source before editing. Locations and analysis scans grant no edit authority.',
            'Facts are observations; model hypotheses and static checks are not build verification.']
        history=[{'role':'user','content':json.dumps(initial,ensure_ascii=False)}]
        selected=[];visible=[]
        def size():
            history[0]['content']=json.dumps(initial,ensure_ascii=False)
            return len(json_bytes(history+selected))
        # Keep complete latest native groups or none, never orphan outputs.
        groups=self.groups[-recent_groups:] if recent_groups else []
        for group in reversed(groups):
            items=group['items']
            proposed=items+selected
            if len(json_bytes(history+proposed))<byte_limit//2:
                selected=proposed
                for ref in group['receipts']:
                    if ref.get('ok') is not False:
                        visible.extend(self._receipt_sources(ref))
        # Estimate serialized contribution conservatively, then measure the
        # finished request exactly in the controller. Avoid O(n * context) JSON
        # serialization for thousands of observed log lines.
        used=size()
        def include(container,value):
            nonlocal used
            cost=len(json.dumps(json.dumps(value,ensure_ascii=False),ensure_ascii=False).encode('utf-8'))+4
            if used+cost+256>byte_limit:return False
            container.append(value);used+=cost;return True
        pinned=set()
        priority_bytes=0
        priority_limit=min(6000,byte_limit//3)
        delivered_priorities=0
        recent_logs=self.visible_log_lines(selected)
        for ref in self.priority_evidence:
            candidates=[]
            if ref.get('kind')=='source':
                visible_ranges=[(r['offset'],r['offset']+len(r['content'])) for r in visible
                                if r['path']==ref['path'] and r['sha256']==ref['sha256']]
                if covers(visible_ranges,ref['offset'],ref['end_offset']):
                    delivered_priorities+=1
                    continue
                for start,text in self.sources.get((ref.get('path'),ref.get('sha256')),[]):
                    left=max(start,ref['offset']);right=min(start+len(text),ref['end_offset'])
                    for offset in range(left,right,2048):
                        content=text[offset-start:min(right-start,offset-start+2048)]
                        candidates.append({'path':ref['path'],'sha256':ref['sha256'],
                            'offset':offset,'end_offset':offset+len(content),'content':content})
                container=initial['source_evidence']
            elif ref.get('kind')=='log' and ref.get('sha256')==self.initial.get('failure_log_sha256'):
                if ref.get('line') in recent_logs:
                    delivered_priorities+=1;pinned.add(ref['line'])
                    continue
                row=self.logs.get(ref.get('line'))
                if row and not row.get('truncated'):candidates=[row]
                container=initial['log_evidence']
            else:
                continue
            admitted=False
            for value in candidates:
                cost=len(json.dumps(json.dumps(value,ensure_ascii=False),ensure_ascii=False).encode('utf-8'))+4
                if priority_bytes+cost<=priority_limit and include(container,value):
                    priority_bytes+=cost;admitted=True
                    if ref['kind']=='source':visible.append(value)
                    else:pinned.add(value['line'])
            if ref['kind']=='source':
                ranges=[(r['offset'],r['offset']+len(r['content'])) for r in visible
                        if r['path']==ref['path'] and r['sha256']==ref['sha256']]
                delivered_priorities+=int(covers(ranges,ref['offset'],ref['end_offset']))
            else:delivered_priorities+=int(admitted)
        # Source reads must not evict the diagnostic block that motivated them.
        # Pin only raw lines already observed in initial windows; these remain
        # log evidence, never source-read permission or inferred causal proof.
        anchors=[item['line'] for item in self.initial.get('failure_summary',{}).get('candidates',[])
                 if type(item.get('line')) is int]
        initial_lines=set()
        import re
        for receipt in self.initial.get('log_windows',[]):
            initial_lines.update(int(n) for n in re.findall(r'(?m)^(\d+):',receipt.get('text','')))
        pin_bytes=0;pin_limit=min(4096,max(512,byte_limit//4))
        for number in sorted(initial_lines,key=lambda n:(min((abs(n-a) for a in anchors),default=0),n)):
            row=self.logs.get(number)
            if row is None or number in pinned:continue
            cost=len(json.dumps(json.dumps(row,ensure_ascii=False),ensure_ascii=False).encode('utf-8'))+4
            if pin_bytes+cost<=pin_limit and include(initial['log_evidence'],row):
                pinned.add(number);pin_bytes+=cost
        chunk=max(128,min(8192,byte_limit//8))
        for (path,version),pieces in reversed(list(self.sources.items())):
            parts=[(left+i,text[i:i+chunk]) for left,text in pieces for i in range(0,len(text),chunk)]
            anchor=self.focus.get(path,(version,0,0))[1]
            for offset,text in sorted(parts,key=lambda p:abs(p[0]-anchor)):
                ranges=[(r['offset'],r['offset']+len(r['content'])) for r in visible
                        if r['path']==path and r['sha256']==version]
                if covers(ranges,offset,offset+len(text)):continue
                ref={'path':path,'sha256':version,'offset':offset,'end_offset':offset+len(text),'content':text}
                if include(initial['source_evidence'],ref):visible.append(ref)
        for row in reversed(list(self.logs.values())):
            if row['line'] not in pinned:include(initial['log_evidence'],row)
        initial['log_evidence'].sort(key=lambda x:x['line'])
        facts={**self.findings,'candidate_diff':{'diff':self.candidate.get('diff','')[:16000],
            'diff_truncated':len(self.candidate.get('diff',''))>16000}}
        for name,value in facts.items():
            if include([],value):initial['recent_findings'][name]=value
        visible_ranges={}
        for ref in visible:
            visible_ranges.setdefault((ref['path'],ref['sha256']),[]).append(
                (ref['offset'],ref['offset']+len(ref['content'])))
        omitted=0
        for key,pieces in self.sources.items():
            for left,text in pieces:
                for offset in range(0,len(text),chunk):
                    omitted+=not covers(visible_ranges.get(key,()),left+offset,left+min(len(text),offset+chunk))
        initial['omitted_source_ranges']=omitted
        initial['priority_evidence_omitted']=len(self.priority_evidence)-delivered_priorities
        initial['omitted_log_lines']=len(self.logs)-len(initial['log_evidence'])
        size()
        return history+selected,visible,{'rebuilds':self.rebuilds,'body_history_bytes':len(json_bytes(history+selected)),
            'source_ranges':len(initial['source_evidence']),'omitted_source_ranges':initial['omitted_source_ranges'],
            'omitted_log_lines':initial['omitted_log_lines'],'recent_groups':len(selected)}

    def set_knowledge(self,packet):
        if packet.get('enabled'):self.initial['knowledge_context']=deepcopy(packet)

    @staticmethod
    def _receipt_sources(receipt):
        result=[]
        # search_text returns match records, while read_context uses the same
        # field for a scalar hit count. The context receipt itself still carries
        # the exact observed source; a count never grants extra read authority.
        matches=receipt.get('matches',[])
        refs=[receipt]+(matches if isinstance(matches,list) else [])
        for ref in refs:
            if not isinstance(ref,dict) or ref.get('ok') is False:continue
            text=ref.get('content',ref.get('text'))
            if ref.get('path') and ref.get('sha256') and type(ref.get('offset')) is int and isinstance(text,str):
                result.append({**ref,'content':text})
        return result

    def restrict_observations(self,tools,visible):
        tools._observed={}
        for ref in visible:
            try:
                _,text,version=tools._text(ref['path'])
                offset=ref['offset'];content=ref['content']
                if version==ref['sha256'] and text[offset:offset+len(content)]==content:
                    tools._observe(ref['path'],version,offset,offset+len(content))
            except (AgentError,OSError,ValueError):continue

    @staticmethod
    def visible_log_lines(history):
        visible=set()
        for item in history:
            if item.get('role')=='user':raw=item.get('content')
            elif item.get('type')=='function_call_output':raw=item.get('output')
            elif item.get('role')=='tool':raw=item.get('content')
            else:continue
            try:data=json.loads(raw)
            except (TypeError,ValueError):continue
            if not isinstance(data,dict):continue
            for row in [*data.get('log_evidence',[]),*data.get('lines',[])]:
                if isinstance(row,dict) and type(row.get('line')) is int and not row.get('truncated'):
                    visible.add(row['line'])
            visible.update(row['line'] for row in window_rows(data.get('text',''))
                           if not row['truncated'])
        return visible

    def export(self):
        return {'initial':self.initial,'sources':[{'path':p,'sha256':v,'pieces':pieces} for (p,v),pieces in self.sources.items()],
            'logs':list(self.logs.values()),'groups':self.groups,'findings':self.findings,'rebuilds':self.rebuilds,
            'candidate':self.candidate,'focus':self.focus,'priority_evidence':self.priority_evidence}

    @classmethod
    def restore(cls,data):
        context=cls(data['initial'])
        context.sources={(x['path'],x['sha256']):[tuple(p) for p in x['pieces']] for x in data['sources']}
        context.logs={x['line']:x for x in data['logs']};context.groups=data['groups']
        context.findings=data['findings'];context.rebuilds=data['rebuilds'];context.active=True
        context.candidate=data.get('candidate',{});context.focus=data.get('focus',{})
        context.priority_evidence=deepcopy(data.get('priority_evidence',[]))
        return context
