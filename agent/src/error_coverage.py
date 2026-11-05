"""Initial-log obligations and conservative actual-source coverage, never builds.

Only an unchanged mandatory symbols entry with no potential emission changes is
mechanically flagged. Changed entries still need ABI/semantic judgment.
"""
import re
from pathlib import PurePosixPath
from .log_analyzer import diagnostic_lines, rank, failure_kind, build_stage, diagnostic_signature, large_log
from .common import AgentError


class ErrorCoverage:
    def __init__(self, path):
        self.items=[]
        self.truncated=large_log(path)
        seen={}
        stage='unknown'
        previous=0
        for number,text in diagnostic_lines(path):
            if number>previous+1:stage='unknown'
            previous=number
            stage=build_stage(text,stage)
            missing=re.search(r'#MISSING:[^#\n]*#\s+(\S+@\S+)',text)
            if missing:
                kind,key='missing_symbol',missing[1]
            elif rank(text,stage)>=85:
                kind,key=failure_kind(text),diagnostic_signature(text.strip()[:800])
            else:continue
            identity=(kind,key)
            if identity in seen:
                if len(seen[identity]['log_lines'])<20:seen[identity]['log_lines'].append(number)
                continue
            item={'id':'E'+str(len(self.items)+1),'kind':kind,'key':key,'log_lines':[number]}
            if '[line truncated]' in text:self.truncated=True
            seen[identity]=item
            self.items.append(item)

    def audit(self,tools,offset=0,limit=128):
        if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=1024:
            raise AgentError('invalid_error_page')
        modified=tools.candidate()['modified_paths']
        is_symbols=lambda path:bool(re.search(r'\.symbols(?:\.[A-Za-z0-9_-]+)?$',PurePosixPath(path).name))
        def document(path):
            name=PurePosixPath(path).name.lower()
            return PurePosixPath(path).suffix.lower() in {'.md','.rst','.adoc'} or name in {'readme','license','copying','authors','news'}
        emission_changes=any(not is_symbols(path) and not document(path) for path in modified)
        symbol_paths=[path for path in tools.store.baseline
                      if re.search(r'\.symbols(?:\.[A-Za-z0-9_-]+)?$',PurePosixPath(path).name)]
        edited_symbols=[path for path in symbol_paths if path in modified]
        if edited_symbols:
            symbol_paths=edited_symbols
        elif len(symbol_paths)>1:
            # Without an unambiguous target template, don't bind another ISA's
            # symbols requirements to this failure.
            symbol_paths=[]
        sources=[]
        # Internal checks never call _observe or authorize model edits.
        for path in symbol_paths:
            try:
                before=tools.store.baseline_content(path).decode('utf-8')
                _,after,_=tools._text(path)
                sources.append((path,before.splitlines(),after.splitlines()))
            except (AgentError,ValueError,OSError):
                continue
        items=[]
        for original in self.items:
            item={**original,'status':'needs_semantic_review'}
            if item['kind']=='missing_symbol':
                token=item['key']
                matches=[]
                for path,before,after in sources:
                    find=lambda rows:[line.strip() for line in rows if re.search(r'(?<!\S|\))'+re.escape(token)+r'(?=\s|$)',line)
                                      or re.search(r'\)'+re.escape(token)+r'(?=\s|$)',line)]
                    old,new=find(before),find(after)
                    if old:
                        mandatory=not any('(optional)' in line for line in old)
                        matches.append({'path':path,'unchanged':old==new,'mandatory':mandatory})
                item['source_entries']=matches[:16]
                if matches and any(x['unchanged'] and x['mandatory'] for x in matches) and not emission_changes:
                    item['status']='unchanged_required'
                elif matches and any(not x['unchanged'] for x in matches):
                    item['status']='changed_requires_review'
            items.append(item)
        return {'items':items[offset:offset+limit],'total':len(items),'offset':offset,
                'next_offset':offset+limit if offset+limit<len(items) else None,
                'page_complete':offset+limit>=len(items),
                'truncated':self.truncated or offset+limit<len(items),
                'evidence_truncated':self.truncated,'repair_verified':False,
                'unchanged_required':[item['id'] for item in items if item['status']=='unchanged_required'],
                'scope':'initial-log static obligations; changed metadata is not proof of valid repair'}
