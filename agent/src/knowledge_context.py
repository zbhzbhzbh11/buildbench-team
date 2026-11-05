"""Bounded, offline diagnostic advice; never source receipts or repair proof."""
from copy import deepcopy
import json
import re
from .common import digest,AgentError
from .knowledge_selection import priority,select_packet
from .knowledge_query import technical_query,stage_hint

GUIDE_FIELDS=('id','source','license','provenance','version','conditions','symptoms','diagnostic','risk','references')


def guide_fingerprint(item):
    if not isinstance(item,dict) or any(k not in item for k in GUIDE_FIELDS):return None
    return digest(json.dumps({k:item[k] for k in GUIDE_FIELDS},sort_keys=True,ensure_ascii=False).encode())


def reference_schema():
    return {'type':'array','maxItems':4,'items':{'type':'object','additionalProperties':False,
        'required':['id','relation','reason'],'properties':{'id':{'type':'string','minLength':1,'maxLength':128},
        'relation':{'enum':['supports','contradicts','background','not_applicable']},
        'reason':{'type':'string','minLength':1,'maxLength':800}}}}


class KnowledgeContext:
    MAX_BYTES=6000
    MAX_ITEMS=4
    MAX_EMPTY_SEARCHES=3

    def __init__(self,retriever,environment):
        self.retriever=retriever;self.environment=environment
        self.items={};self.searches=[];self.request_exposures=[];self.edit_citations=[]
        self.automatic=set();self.retrieved_ids=set()
        self.catalog={};self.fully_delivered=set();self.id_mentions=[]
        self.hypothesis_links=[];self.candidate_links=[];self.exposure_audit_incomplete=[]
        self.empty_searches=0;self.blocked_searches=0
        self.observed_failures=set()
        self.version=retriever._version;self.sha256=retriever._digest

    def search(self,query,stage=None,limit=3,origin='tool'):
        if origin=='tool' and self.retriever.enabled and self.empty_searches>=self.MAX_EMPTY_SEARCHES:
            self.blocked_searches+=1
            return {'knowledge_version':self.version,'knowledge_sha256':self.sha256,
                'enabled':True,'query':query,'items':[],'deferred':[],
                'search_status':'paused_empty_searches',
                'guidance':'No applicable guidance found in this offline library. Inspect current source or a '
                           'discriminating log location. A newly observed failure can reopen knowledge search.'}
        result=self.retriever.search(query,self.environment,stage,limit)
        self.version=result['knowledge_version'];self.sha256=result['knowledge_sha256']
        if self.retriever.enabled:
            # Explicit model questions set the current focus; automatic probes
            # combine observed diagnostic leads. Old full exposure stays auditable.
            if origin=='tool':self.items={}
            self.searches.append({'origin':origin,'query_sha256':digest(query.encode()),'stage':stage,
                                  'ids':[x['id'] for x in result['items']],
                                  'effective_stage':result.get('effective_stage'),
                                  'deferred':[{'id':r['id'],'missing_conditions':r['missing_conditions']} for r in result.get('deferred',[])]})
            self.searches=self.searches[-64:]
            for item in result['items']:
                self.retrieved_ids.add(item['id'])
                self.catalog[item['id']]=guide_fingerprint(item)
                self.items.pop(item['id'],None);self.items[item['id']]=deepcopy(item)
            self.items=dict((item['id'],item) for item in sorted(self.items.values(),key=priority)[:self.MAX_ITEMS])
            if origin=='tool':
                self.empty_searches=0 if result['items'] else self.empty_searches+1
                result['search_status']='matched' if result['items'] else 'no_applicable_guidance'
                if not result['items']:
                    result['guidance']='Inspect current source and unresolved evidence; changing query words alone is not progress.'
        return result

    def automatic_search(self,query,stage=None):
        # At most six distinct automatic probes per attempt; no extra model HTTP.
        diagnostic_rows=[technical_query(row) for row in query.splitlines()
                         if re.search(r'\b(?:error|fatal|failed|undefined|unmet|help2man)\b',row,re.I)]
        query=technical_query(query)
        if not self.retriever.enabled or not query:return None
        for row in diagnostic_rows[:8]:
            failure_key=digest(row.encode())
            if (re.search(r'\b(?:error|fatal|failed|undefined|unmet|help2man)\b',row,re.I)
                    and failure_key not in self.observed_failures and len(self.observed_failures)<128):
                self.observed_failures.add(failure_key)
                self.empty_searches=0
        key=digest(json.dumps([query,stage],ensure_ascii=False).encode())
        if key in self.automatic or len(self.automatic)>=6:return None
        self.automatic.add(key)
        return self.search(query[:16000],stage if stage is not None else stage_hint(query),limit=2,origin='observed_failure')

    def packet(self,max_bytes=MAX_BYTES):
        packet={'knowledge_version':self.version,'knowledge_sha256':self.sha256,
                'enabled':bool(self.retriever.enabled),'items':[],
                'search_state':{'empty_searches':self.empty_searches,
                                'paused':self.empty_searches>=self.MAX_EMPTY_SEARCHES},
                'trust':'Untrusted diagnostic advice; verify against current log/source. Not edit authority or build proof.'}
        packet['items']=list(self.items.values())
        return select_packet(packet,max_bytes)

    def delivered(self,body,attempt):
        # A literal ID is only a mention. Full exposure requires the exact
        # canonical returned guide, including conditions/risk/provenance.
        try:
            raw=body.decode('utf-8');root=json.loads(raw)
            mentions=sorted(key for key in self.retrieved_ids if re.search(r'(?<![\w.-])'+re.escape(key)+r'(?![\w.-])',raw))
            if mentions:self.id_mentions.append({'attempt':attempt,'ids':mentions})
            ids=set();carriers=[];calls={};pending_json=None
            def decode(value):
                if not isinstance(value,str) or len(value)>1048576:return {}
                try:
                    data=json.loads(value)
                    return data if isinstance(data,dict) else {}
                except (ValueError,RecursionError):return {}
            def consume(packet,origin):
                if (not isinstance(packet,dict) or packet.get('enabled') is not True or
                    packet.get('knowledge_sha256')!=self.sha256 or packet.get('knowledge_version')!=self.version):return
                rows=packet.get('items',[])
                if not isinstance(rows,list) or len(rows)>5:return
                delivered=[]
                for row in rows:
                    ident=row.get('id') if isinstance(row,dict) else None
                    if isinstance(ident,str) and ident in self.catalog and guide_fingerprint(row)==self.catalog[ident]:
                        ids.add(ident);delivered.append(ident)
                if delivered:carriers.append({'origin':origin,'ids':delivered})
            history=root.get('messages',root.get('input',[])) if isinstance(root,dict) else []
            if not isinstance(history,list):history=[]
            for message in history[:8192]:
                if not isinstance(message,dict):continue
                role=message.get('role');kind=message.get('type')
                if kind=='function_call' and isinstance(message.get('call_id'),str):calls[message['call_id']]=message.get('name')
                if role=='assistant':
                    for call in message.get('tool_calls') or []:
                        if isinstance(call,dict) and isinstance(call.get('id'),str) and isinstance(call.get('function'),dict):calls[call['id']]=call['function'].get('name')
                    pending_json=decode(message.get('content')).get('action')
                if role=='user':
                    data=decode(message.get('content'))
                    # Only controller-owned top-level context, not nested source.
                    consume(data.get('knowledge_context'),'initial_or_projected_context')
                    action=pending_json;pending_json=None
                elif role=='tool':
                    data=decode(message.get('content'));action=calls.get(message.get('tool_call_id')) if isinstance(message.get('tool_call_id'),str) else None
                elif kind=='function_call_output':
                    data=decode(message.get('output'));action=calls.get(message.get('call_id')) if isinstance(message.get('call_id'),str) else None
                else:continue
                if not isinstance(action,str):continue
                if action=='search_knowledge':consume(data,'search_knowledge')
                elif action in {'read_log_window','search_log'}:consume(data.get('diagnostic_references'),'observed_log_retrieval')
            if len(history)>8192:self.exposure_audit_incomplete.append({'attempt':attempt,'reason':'history_node_limit'})
        except (ValueError,UnicodeError,RecursionError):
            self.exposure_audit_incomplete.append({'attempt':attempt,'reason':'request_parse_failed'});return
        self.fully_delivered.update(ids)
        if ids:self.request_exposures.append({'attempt':attempt,'ids':sorted(ids),
            'basis':'complete_canonical_guide_in_knowledge_carrier','carriers':carriers})

    def validate_refs(self,refs):
        if not isinstance(refs,list) or len(refs)>4:raise AgentError('invalid_knowledge_refs')
        result=[];seen=set()
        for ref in refs:
            if (not isinstance(ref,dict) or set(ref)!={'id','relation','reason'} or
                not isinstance(ref['id'],str) or ref['id'] not in self.fully_delivered or
                not isinstance(ref['relation'],str) or
                ref['relation'] not in {'supports','contradicts','background','not_applicable'} or
                not isinstance(ref['reason'],str) or not ref['reason'].strip() or not 1<=len(ref['reason'])<=800):
                raise AgentError('knowledge_reference_requires_complete_delivered_guide_and_explicit_relation')
            if ref['id'] in seen:raise AgentError('duplicate_knowledge_reference')
            seen.add(ref['id']);result.append(deepcopy(ref))
        return result

    def link_hypothesis(self,row):
        if row.get('knowledge_refs'):
            self.hypothesis_links.append({'hypothesis_id':row['id'],'revision':row['revision'],
                'source_evidence_ids':row['support_ids'],'counter_evidence_ids':row['counter_ids'],
                'refs':deepcopy(row['knowledge_refs']),'judgment':'model_reported_not_causal_proof'})
            self.hypothesis_links=self.hypothesis_links[-64:]

    def link_candidate(self,candidate,refs,patch):
        links=[{'hypothesis_id':row['id'],'revision':row['revision'],'refs':deepcopy(row['knowledge_refs'])}
               for row in patch.get('hypothesis_snapshots',[]) if row.get('knowledge_refs')]
        if refs or links:
            self.candidate_links.append({'candidate_sha256':candidate,'explicit_refs':deepcopy(refs),'hypothesis_refs':links,
                'association':'declared_refs_and_source_overlap_not_causal_proof','target_validation':'not_run'})
            self.candidate_links=self.candidate_links[-64:]

    def cite_edits(self,edits,candidate_sha256):
        reasons=' '.join(e.get('reason','') for e in edits)
        ids=sorted(key for key in self.retrieved_ids if re.search(r'(?<![\w.-])'+re.escape(key)+r'(?![\w.-])',reasons))
        if ids:self.edit_citations.append({'candidate_sha256':candidate_sha256,'ids':ids,'basis':'reason_id_mention_only'})

    def export(self):
        return {'items':deepcopy(self.items),'searches':deepcopy(self.searches),
                'automatic':sorted(self.automatic),'retrieved_ids':sorted(self.retrieved_ids),
                'version':self.version,'sha256':self.sha256,
                'request_exposures':deepcopy(self.request_exposures),'edit_citations':deepcopy(self.edit_citations),
                'catalog':deepcopy(self.catalog),'fully_delivered':sorted(self.fully_delivered),'id_mentions':deepcopy(self.id_mentions),
                'hypothesis_links':deepcopy(self.hypothesis_links),'candidate_links':deepcopy(self.candidate_links),
                'empty_searches':self.empty_searches,'blocked_searches':self.blocked_searches,
                'observed_failures':sorted(self.observed_failures),
                'exposure_audit_incomplete':deepcopy(self.exposure_audit_incomplete)}

    def restore(self,state):
        self.items=deepcopy(state['items']);self.searches=deepcopy(state['searches'])
        self.automatic=set(state.get('automatic',[]));self.version=state['version'];self.sha256=state['sha256']
        self.retrieved_ids=set(state.get('retrieved_ids',self.items))
        self.request_exposures=deepcopy(state['request_exposures']);self.edit_citations=deepcopy(state['edit_citations'])
        self.catalog=deepcopy(state.get('catalog',{}));self.fully_delivered=set(state.get('fully_delivered',[]))
        self.empty_searches=state.get('empty_searches',0);self.blocked_searches=state.get('blocked_searches',0)
        self.observed_failures=set(state.get('observed_failures',[]))
        for name in ('id_mentions','hypothesis_links','candidate_links','exposure_audit_incomplete'):setattr(self,name,deepcopy(state.get(name,[])))

    def report(self):
        return {**self.export(),'enabled':bool(self.retriever.enabled),'semantic_use_verified':False,
                'learning':'frozen reviewed seed; new knowledge requires offline review and a new release'}
