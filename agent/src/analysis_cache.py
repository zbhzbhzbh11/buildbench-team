"""Bounded deterministic analysis cache keyed by candidate version and arguments.

Read tools are never cached: only actual returned source can authorize edits.
"""
from copy import deepcopy
from .common import digest,json_bytes


class AnalysisCache:
    def __init__(self):self.entries={};self.hits=0;self.misses=0

    def get(self,tool,args,revision,produce):
        key=digest(json_bytes([tool,args,revision]))
        if key in self.entries:
            self.hits+=1;result=deepcopy(self.entries.pop(key));self.entries[key]=deepcopy(result);hit=True
        else:
            self.misses+=1;result=produce();hit=False
            if len(json_bytes(result))<=65536:
                self.entries[key]=deepcopy(result)
                while len(self.entries)>16 or len(json_bytes(self.entries))>262144:
                    self.entries.pop(next(iter(self.entries)))
        return {**deepcopy(result),'analysis_cache':{'hit':hit,'candidate_sha256':revision,
                'grants_source_observation':False}}

    def invalidate(self):self.entries.clear()

    def export(self):return deepcopy({'entries':self.entries,'hits':self.hits,'misses':self.misses})

    def restore(self,state):
        self.entries=deepcopy(state['entries']);self.hits=state['hits'];self.misses=state['misses']

    def report(self):return {'entries':len(self.entries),'bytes':len(json_bytes(self.entries)),
                            'hits':self.hits,'misses':self.misses,'grants_source_observation':False}
