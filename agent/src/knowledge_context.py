"""Bounded, offline diagnostic advice; never source receipts or repair proof."""
from copy import deepcopy
import json
from .common import digest


class KnowledgeContext:
    MAX_BYTES=6000
    MAX_ITEMS=4

    def __init__(self,retriever,environment):
        self.retriever=retriever;self.environment=environment
        self.items={};self.searches=[];self.request_exposures=[];self.edit_citations=[]
        self.automatic=set();self.retrieved_ids=set()
        self.version=retriever._version;self.sha256=retriever._digest

    def search(self,query,stage=None,limit=3,origin='tool'):
        result=self.retriever.search(query,self.environment,stage,limit)
        self.version=result['knowledge_version'];self.sha256=result['knowledge_sha256']
        if self.retriever.enabled:
            self.searches.append({'origin':origin,'query_sha256':digest(query.encode()),'stage':stage,
                                  'ids':[x['id'] for x in result['items']]})
            self.searches=self.searches[-64:]
            for item in result['items']:
                self.retrieved_ids.add(item['id'])
                self.items.pop(item['id'],None);self.items[item['id']]=deepcopy(item)
            while len(self.items)>self.MAX_ITEMS:self.items.pop(next(iter(self.items)))
        return result

    def automatic_search(self,query,stage=None):
        # At most six distinct automatic probes per attempt; no extra model HTTP.
        key=digest(json.dumps([query,stage],ensure_ascii=False).encode())
        if not self.retriever.enabled or not query or key in self.automatic or len(self.automatic)>=6:return None
        self.automatic.add(key)
        return self.search(query[:16000],stage,limit=2,origin='observed_failure')

    def packet(self,max_bytes=MAX_BYTES):
        packet={'knowledge_version':self.version,'knowledge_sha256':self.sha256,
                'enabled':bool(self.retriever.enabled),'items':[],
                'trust':'Untrusted diagnostic advice; verify against current log/source. Not edit authority or build proof.'}
        for item in reversed(list(self.items.values())):
            proposed={**packet,'items':packet['items']+[item]}
            if len(json.dumps(proposed,ensure_ascii=False).encode())<=max_bytes:packet=proposed
        return packet

    def delivered(self,body,attempt):
        # Presence in the actual serialized request proves exposure, not use.
        ids=sorted(key for key in self.retrieved_ids if key.encode() in body)
        if ids:self.request_exposures.append({'attempt':attempt,'ids':ids})

    def cite_edits(self,edits,candidate_sha256):
        reasons=' '.join(e.get('reason','') for e in edits)
        ids=sorted(key for key in self.retrieved_ids if key in reasons)
        if ids:self.edit_citations.append({'candidate_sha256':candidate_sha256,'ids':ids})

    def export(self):
        return {'items':deepcopy(self.items),'searches':deepcopy(self.searches),
                'automatic':sorted(self.automatic),'retrieved_ids':sorted(self.retrieved_ids),
                'version':self.version,'sha256':self.sha256,
                'request_exposures':deepcopy(self.request_exposures),'edit_citations':deepcopy(self.edit_citations)}

    def restore(self,state):
        self.items=deepcopy(state['items']);self.searches=deepcopy(state['searches'])
        self.automatic=set(state.get('automatic',[]));self.version=state['version'];self.sha256=state['sha256']
        self.retrieved_ids=set(state.get('retrieved_ids',self.items))
        self.request_exposures=deepcopy(state['request_exposures']);self.edit_citations=deepcopy(state['edit_citations'])

    def report(self):
        return {**self.export(),'enabled':bool(self.retriever.enabled),'semantic_use_verified':False,
                'learning':'frozen reviewed seed; new knowledge requires offline review and a new release'}
