import pathlib, re
from .file_tools import digest

def metadata(files):
    def read(name):
        p=files.path('debian/'+name)
        return p.read_text() if p.is_file() else ''
    control=read('control');changelog=read('changelog');m=re.match(r'(\S+)\s+\(([^)]+)\)',changelog)
    return {'control':control,'package':m[1] if m else None,'version':m[2] if m else None,
        'source_format':read('source/format').strip(),'patches':[s.split()[0] for l in read('patches/series').splitlines() if (s:=l.split('#',1)[0].strip())],
        'patch_state':'worktree already extracted by dpkg-source; host rebuilds with --auto-commit for quilt, no second patch application'}
def log_excerpt(path,start=None,end=None):
    p=pathlib.Path(path);raw=p.read_bytes();lines=raw.decode('utf-8',errors='replace').splitlines();n=len(lines)
    pattern=r'error:|fatal|FAILED|undefined reference|hidden symbol .*referenced by DSO|No such file|Error [1-9]|not found'
    matched=[i for i,s in enumerate(lines) if re.search(pattern,s,re.I)]
    # Keep all diagnostic context, but do not promote signature warnings or
    # nonfatal setup probes above an explicit compiler/linker/package error.
    failures=[i for i in matched if not re.search(r'\bwarning:|#\s*(?:ERROR|FAIL(?:ED)?):\s*0\s*$',lines[i],re.I)]
    explicit=[i for i in failures if re.search(r'error:|fatal|undefined reference|hidden symbol .*referenced by DSO|\bFAILED\b',lines[i],re.I)]
    first=(explicit or failures or [None])[0]
    if start is not None:
        if type(start)!=int or type(end)!=int or not 1<=start<=end<=n or end-start>2000:raise ValueError('invalid_log_range')
        indices=range(start-1,end)
    else:
        selected=set(range(max(0,n-60),n))
        for i in matched[:5]+matched[-40:]:selected.update(range(max(0,i-3),min(n,i+4)))
        indices=sorted(selected)
    return {'path':str(p),'sha256':digest(raw),'total_lines':n,'excerpt':'\n'.join(f'{i+1}: {lines[i]}' for i in indices),'summary_only':start is None,
            'first_error':{'line':first+1,'text':lines[first]} if first is not None else None}
