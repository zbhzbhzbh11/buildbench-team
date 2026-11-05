"""Versioned evidence projection; full audit is kept by the controller.

Projection is deterministic, not an LLM summary. Native call/output groups are
indivisible. Omitted source must be reread before it can authorize an edit.
"""
from copy import deepcopy
import json
from .common import AgentError, json_bytes, digest
from .paged_findings import PagedFindings, PAGE_KEYS


class EvidenceContext:
    def __init__(self,initial):
        self.initial=deepcopy(initial)
        self.sources={};self.logs={};self.groups=[];self.findings=PagedFindings()
        self.focus={};self.candidate={}
        self.rebuilds=0;self.active=False
        for receipt in initial.get('log_windows',[]):self.observe('read_log_window',receipt)

    def invalidate(self,paths):
        for key in list(self.sources):
            if key[0] in paths:del self.sources[key]
        for path in paths:self.focus.pop(path,None)
        self.findings.clear()

    def set_candidate(self,candidate):
        if self.candidate.get('candidate_sha256')!=candidate.get('candidate_sha256'):
            self.findings.clear()
        self.candidate=deepcopy(candidate)

    def observe(self,name,receipt,arguments=None):
        if receipt.get('ok') is False:return
        if name in PAGE_KEYS:
            self.findings.observe(name,receipt,self.candidate,arguments)
            return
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
            import re
            rows=receipt.get('lines',[])
            if name=='read_log_window':
                rows=[]
                for line in receipt.get('text','').splitlines():
                    m=re.match(r'^(\d+): (.*)',line)
                    if m:rows.append({'line':int(m[1]),'text':m[2],
                                      'truncated':m[2].endswith(' [line truncated]')})
            for row in rows:
                if type(row.get('line')) is int:self.logs[row['line']]=deepcopy(row)

    def append_group(self,items,receipts):
        if items:self.groups.append({'items':deepcopy(items),'receipts':deepcopy(receipts)})

    def project(self,byte_limit,recent_groups=2,patch_history=None,*,decision_evidence_selection=False,decision_state=None):
        from .candidate_projection import candidate_overview
        self.active=True;self.rebuilds+=1
        initial={k:deepcopy(v) for k,v in self.initial.items() if k not in ('log_windows','source_listing')}
        initial['evidence_mode']='versioned_projection'
        knowledge=initial.get('knowledge_context')
        if isinstance(knowledge,dict):
            from .knowledge_selection import select_packet
            initial['knowledge_context']=select_packet(knowledge,min(6000,byte_limit//4))
        initial['source_evidence']=[];initial['log_evidence']=[];initial['recent_findings']={}
        initial['candidate_state']={k:self.candidate[k] for k in ('candidate_sha256','verification_status') if k in self.candidate}
        modified=list(dict.fromkeys([*self.candidate.get('modified_paths',[]),
            *(row['path'] for row in self.candidate.get('changes',[]) if isinstance(row,dict) and isinstance(row.get('path'),str))]))
        initial['candidate_state'].update(modified_paths=[],modified_paths_total=len(modified),
            modified_paths_omitted=len(modified),target_build='unverified')
        has_history=bool(patch_history and (patch_history.get('records') or patch_history.get('omitted_records') or patch_history.get('legacy_records')))
        initial['candidate_overview']=None
        initial['candidate_overview_omitted']=bool(modified or has_history)
        retained=len(self.findings.scans)
        initial['analysis_display']={'retained_scans':retained,'shown_scans':0,'omitted_scans':retained,'complete':retained==0}
        retention=self.findings.projected()['analysis_retention']
        if retained or retention['omitted_pages']:
            initial['recent_findings']['analysis_retention']=retention
        initial['omitted_findings']=list(dict.fromkeys(scan['tool'] for scan in self.findings.scans.values()))
        chunk=max(128,min(8192,byte_limit//8))
        source_parts=[]
        for (path,version),pieces in reversed(list(self.sources.items())):
            parts=[(left+i,text[i:i+chunk]) for left,text in pieces for i in range(0,len(text),chunk)]
            anchor=self.focus.get(path,(version,0,0))[1]
            source_parts.extend({'path':path,'sha256':version,'offset':offset,
                'end_offset':offset+len(text),'content':text}
                for offset,text in sorted(parts,key=lambda p:abs(p[0]-anchor)))
        selection=None
        if decision_evidence_selection:
            from .decision_evidence_selection import DecisionSelection
            state={**(decision_state or {}),'paths':list(dict.fromkeys([*self.focus,*modified]))}
            selection=DecisionSelection(state,source_parts,self.logs,self.initial.get('failure_log_sha256'))
            if not selection.fallback:
                initial['decision_evidence']=selection.marker()
                # Existing complete historical transactions, reordered within the
                # existing candidate slot. Association never proves causality.
                priority=min(row['priority'] for row in selection.focus)
                focus_ids={row['id'] for row in selection.focus if row['priority']==priority}
                focus_paths={r['locator']['path'] for r in selection.references if 'path' in r['locator'] and
                    any(link['hypothesis'] in focus_ids for link in r['links'])}
        fragments=sum((len(text)+chunk-1)//chunk for pieces in self.sources.values() for _,text in pieces)
        initial['omitted_source_ranges']=fragments;initial['omitted_log_lines']=len(self.logs)
        initial['limitations']=['Omitted raw evidence remains in the audit, not in this request.',
            'Read omitted/current source before editing. Locations, candidate diffs and analysis scans grant no edit authority.',
            'Facts are observations; model hypotheses and static checks are not build verification.']
        history=[{'role':'user','content':''}];selected=[];visible=[]
        def size(items=None):
            history[0]['content']=json.dumps(initial,ensure_ascii=False)
            return len(json_bytes(history+(selected if items is None else items)))
        base=size()
        if base>byte_limit and selection and not selection.fallback:
            initial.pop('decision_evidence',None)
            selection.fallback='index_exceeds_available_budget'
            base=size()
        if base>byte_limit:raise AgentError('evidence_projection_base_exceeds_limit')
        if selection and not selection.fallback and patch_history:
            patch_history=deepcopy(patch_history)
            patch_history['records'].sort(key=lambda r:bool(focus_ids.intersection(r.get('hypothesis_ids',[])) or
                focus_paths.intersection(r.get('paths',[]))))
        available=byte_limit-base
        # Slots are proportions of the space after mandatory identity/markers,
        # capped independently. Unused space immediately returns to raw evidence.
        analysis_slot=min(8192,available*3//10) if retained else 0
        candidate_slot=min(4096,available//5) if modified or self.candidate.get('changes') or has_history else 0
        if analysis_slot:
            facts,display=self.findings.select(analysis_slot, [*self.focus,*modified])
            initial['recent_findings'].update(facts);initial['analysis_display']=display
            initial['omitted_findings']=[name for name in initial['omitted_findings'] if name not in facts]
        if candidate_slot:
            # Include the compatibility path list in the same measured slot.
            allowance=candidate_slot
            while allowance>0:
                overview=candidate_overview(self.candidate,allowance,patch_history=patch_history)
                if overview is None:break
                before=size()
                initial['candidate_overview']=overview
                initial['candidate_overview_omitted']=False
                shown=[row['path'] for row in overview['changes']]
                initial['candidate_state'].update(modified_paths=shown,
                    modified_paths_total=overview['modified_paths_total'],modified_paths_omitted=overview['omitted_paths'])
                cost=size()-before
                if cost<=candidate_slot:break
                initial['candidate_overview']=None
                initial['candidate_overview_omitted']=bool(modified or has_history)
                initial['candidate_state'].update(modified_paths=[],modified_paths_total=len(modified),modified_paths_omitted=len(modified))
                allowance-=max(1,cost-candidate_slot)
        # Native call/output groups remain indivisible.
        groups=self.groups[-recent_groups:] if recent_groups else []
        for group in reversed(groups):
            proposed=group['items']+selected
            if len(json_bytes(history+proposed))<byte_limit//2 and size(proposed)<=byte_limit:
                selected=proposed
                for ref in group['receipts']:
                    if ref.get('ok') is not False:
                        raw=self._receipt_sources(ref)
                        if selection:
                            raw=[{**r,'end_offset':r['offset']+len(r['content'])} for r in raw]
                        visible.extend(raw)
        used=size()
        def include(container,value):
            nonlocal used
            cost=len(json.dumps(json.dumps(value,ensure_ascii=False),ensure_ascii=False).encode('utf-8'))+4
            if used+cost>byte_limit:return False
            container.append(value);used+=cost;return True
        # Keep existing log pinning and order, independent of fact relevance.
        anchors=[item['line'] for item in self.initial.get('failure_summary',{}).get('candidates',[])
                 if type(item.get('line')) is int]
        initial_lines=set()
        import re
        for receipt in self.initial.get('log_windows',[]):
            initial_lines.update(int(n) for n in re.findall(r'(?m)^(\d+):',receipt.get('text','')))
        pinned=self.visible_log_lines(selected) if selection and not selection.fallback else set()
        pin_bytes=0;pin_limit=min(4096,max(512,byte_limit//4))
        for number in sorted(initial_lines,key=lambda n:(min((abs(n-a) for a in anchors),default=0),n)):
            if number in pinned:continue
            row=self.logs.get(number)
            if row is None:continue
            cost=len(json.dumps(json.dumps(row,ensure_ascii=False),ensure_ascii=False).encode('utf-8'))+4
            if pin_bytes+cost<=pin_limit and include(initial['log_evidence'],row):
                pinned.add(number);pin_bytes+=cost
        chosen=set()
        if selection and not selection.fallback:
            from .decision_evidence_selection import source_key
            from .inquiry_state import covers
            by_key={source_key(ref):ref for ref in source_parts}
            for key in selection.order:
                if key[0]=='log':
                    if key[1] not in pinned and include(initial['log_evidence'],self.logs[key[1]]):pinned.add(key[1])
                else:
                    ref=by_key[key]
                    ranges=[(r['offset'],r['end_offset']) for r in visible
                            if r['path']==ref['path'] and r['sha256']==ref['sha256']]
                    if covers(ranges,ref['offset'],ref['end_offset']):
                        chosen.add(key)
                    elif include(initial['source_evidence'],ref):
                        visible.append(ref);chosen.add(key)
        for ref in source_parts:
            if selection and not selection.fallback:
                if source_key(ref) in chosen:continue
                ranges=[(r['offset'],r['end_offset']) for r in visible
                        if r['path']==ref['path'] and r['sha256']==ref['sha256']]
                if covers(ranges,ref['offset'],ref['end_offset']):continue
            if include(initial['source_evidence'],ref):visible.append(ref)
        for row in reversed(list(self.logs.values())):
            if row['line'] not in pinned:include(initial['log_evidence'],row)
        initial['log_evidence'].sort(key=lambda x:x['line'])
        initial['omitted_source_ranges']=fragments-len(initial['source_evidence'])
        initial['omitted_log_lines']=len(self.logs)-len(initial['log_evidence'])
        if selection and not selection.fallback:
            initial['omitted_source_ranges']=sum(not covers([(r['offset'],r['end_offset']) for r in visible
                if r['path']==ref['path'] and r['sha256']==ref['sha256']],ref['offset'],ref['end_offset']) for ref in source_parts)
            shown_lines={r['line'] for r in initial['log_evidence']} | self.visible_log_lines(selected)
            initial['omitted_log_lines']=sum(n not in shown_lines for n in self.logs)
        if selection:
            from .decision_evidence_selection import raw_log_hashes
            log_hashes=raw_log_hashes(selected)
            for row in initial['log_evidence']:
                if not row.get('truncated'):log_hashes.setdefault(row['line'],set()).add(
                    digest(row.get('text','').encode()))
            selection.finish(visible,log_hashes,initial.get('decision_evidence'))
        # Check the actual nested JSON bytes, including all omission markers.
        # The incremental cost is conservative; this guard is a hard boundary.
        actual=size()
        if actual>byte_limit:raise AgentError('evidence_projection_exceeds_limit')
        stats={'rebuilds':self.rebuilds,'body_history_bytes':actual,
            'source_ranges':len(initial['source_evidence']),'omitted_source_ranges':initial['omitted_source_ranges'],
            'omitted_log_lines':initial['omitted_log_lines'],'recent_groups':len(selected),
            'analysis_slot_bytes':analysis_slot,'candidate_slot_bytes':candidate_slot}
        if selection:
            audit=selection.audit(byte_limit,actual)
            overview=initial.get('candidate_overview') or {}
            audit['visible_edit_transactions']=[r.get('transaction_id') for r in overview.get('edit_history',{}).get('records',[])]
            audit['candidate_overview_visible']=bool(overview)
            audit['analysis_display']=deepcopy(initial['analysis_display'])
            audit['raw_units']=[]
            for ref in source_parts:
                ranges=[(r['offset'],r['end_offset']) for r in visible
                        if r['path']==ref['path'] and r['sha256']==ref['sha256']]
                from .inquiry_state import covers
                retained=covers(ranges,ref['offset'],ref['end_offset'])
                audit['raw_units'].append({k:ref[k] for k in ('path','sha256','offset','end_offset')} |
                    {'kind':'source','selected':retained,'scope':'observed_version',
                     'reason':'explicit_reference_priority' if not selection.fallback and
                         ('source',ref['path'],ref['sha256'],ref['offset'],ref['end_offset']) in selection.order else 'legacy_fill'})
            lines=self.visible_log_lines(history+selected)
            audit['raw_units'].extend({'kind':'log','line':n,'selected':n in lines,
                'truncated':bool(row.get('truncated')),'reason':'explicit_reference_priority' if
                    not selection.fallback and ('log',n) in selection.order else 'legacy_fill_or_pin'} for n,row in self.logs.items())
            stats['decision_selection']=audit
        return history+selected,visible,stats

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
        import re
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
            for row in data.get('text','').splitlines():
                match=re.match(r'^(\d+): ',row)
                if match and not row.endswith(' [line truncated]'):visible.add(int(match[1]))
        return visible

    def export(self):
        return {'schema_version':2,'initial':self.initial,'sources':[{'path':p,'sha256':v,'pieces':pieces} for (p,v),pieces in self.sources.items()],
            'logs':list(self.logs.values()),'groups':self.groups,'findings':self.findings.export(),'rebuilds':self.rebuilds,
            'candidate':self.candidate,'focus':self.focus}

    @classmethod
    def restore(cls,data):
        if data.get('schema_version')!=2:
            raise ValueError('incompatible_evidence_context_schema')
        context=cls(data['initial'])
        context.sources={(x['path'],x['sha256']):[tuple(p) for p in x['pieces']] for x in data['sources']}
        context.logs={x['line']:x for x in data['logs']};context.groups=data['groups']
        context.findings.restore(data['findings']);context.rebuilds=data['rebuilds'];context.active=True
        context.candidate=data.get('candidate',{});context.focus=data.get('focus',{})
        return context
