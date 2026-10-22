"""Lexical source navigation: locations are hints, never read authorization."""
import re
import json
from pathlib import PurePosixPath
from .common import AgentError


def page(result, keys, offset=0, limit=20):
    if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=200:
        raise AgentError('invalid_analysis_page')
    total=max((len(result.get(k,[])) for k in keys),default=0)
    count=limit
    def render():
        return {**result,**{k:result.get(k,[])[offset:offset+count] for k in keys},
            'offset':offset,'total':total,'next_offset':offset+count if offset+count<total else None,
            'complete':offset+count>=total,'page_semantics':'same index range applied to each result list'}
    output=render()
    while count>1 and len(json.dumps(output,ensure_ascii=False).encode('utf-8'))>32768:
        count=max(1,count//2);output=render()
    for key in keys:
        for i,entry in enumerate(output[key]):
            if len(json.dumps(entry,ensure_ascii=False).encode('utf-8'))>8000:
                if isinstance(entry,dict):
                    output[key][i]={k:entry[k] for k in ('path','line','kind','ecosystem','family','availability') if k in entry}
                    output[key][i].update(entry_truncated=True,
                        guidance='Inspect the cited source with read_lines/read_file; this entry is not complete.',
                        full_entry_bytes=len(json.dumps(entry,ensure_ascii=False).encode('utf-8')))
                else:output[key][i]={'entry_truncated':True,'guidance':'Read cited source for the full entry.'}
    output['analysis_truncated']=any(isinstance(x,dict) and x.get('entry_truncated') for k in keys for x in output[k])
    return output


def resolve_reference(reference, paths, offset=0, limit=20):
    if not isinstance(reference,str) or not reference.strip() or len(reference)>4096:
        raise AgentError('invalid_source_reference')
    reference=reference.replace('\\','/').strip()
    if '..' in reference.split('/'):
        raise AgentError('source_reference_traversal')
    # Handles compiler, traceback, Lua and Go locations, without host access.
    match=re.search(r'([^\s:"\[\]()]+):(\d+)(?::(\d+))?',reference)
    py=re.search(r'File ["\']([^"\']+)["\'], line (\d+)',reference)
    match=py or match
    name=(match[1] if match else reference).strip('"\'')
    line=int(match[2]) if match else None
    scored=[]
    for path in paths:
        if name==path or name.endswith('/'+path) or path.endswith('/'+name):score=3
        elif PurePosixPath(name).name==PurePosixPath(path).name:score=1
        else:continue
        scored.append((score,path))
    best=max((x[0] for x in scored),default=0)
    matches=[{'path':p,'line':line,'match':'suffix' if score==3 else 'basename',
              'next_tool':'read_lines' if line else 'read_file'} for score,p in sorted(scored,key=lambda x:x[1]) if score==best]
    return page({'kind':'source_locations','reference':reference,'line':line,
        'ambiguous':len(matches)>1,'matches':matches,'source_observed':False,
        'guidance':'Choose an exact candidate path. Locations do not authorize edits; read the current source.'},['matches'],offset,limit)
