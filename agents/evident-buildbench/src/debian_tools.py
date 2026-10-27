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
    if start is not None:
        if type(start)!=int or type(end)!=int or not 1<=start<=end<=n or end-start>2000:raise ValueError('invalid_log_range')
        indices=range(start-1,end)
    else:
        matched=[i for i,s in enumerate(lines) if re.search(r'error:|fatal|FAILED|undefined reference|No such file|Error [1-9]|not found',s,re.I)]
        selected=set(range(max(0,n-60),n))
        for i in matched[:5]+matched[-40:]:selected.update(range(max(0,i-3),min(n,i+4)))
        indices=sorted(selected)
    result={'path':str(p),'sha256':digest(raw),'total_lines':n,'excerpt':'\n'.join(f'{i+1}: {lines[i]}' for i in indices),'summary_only':start is None}
    if any('dpkg-gensymbols' in line for line in lines):
        matches=[(i+1,line) for i,line in enumerate(lines) if re.match(r'^\s*(?:[+-]?#(?:MISSING|NEW)\b|[+-](?![+-]))',line)]
        eligible=[(i,line) for i,line in matches if (start is None or i>=start) and (end is None or i<=end)]
        page=eligible[:80];last=page[-1][0] if page else end or n
        following=next((i for i,_ in matches if i>last),None)
        refs=sorted(set(re.findall(r'debian/[\w+.-]+\.symbols(?:\.[\w+-]+)?','\n'.join(lines))))
        result['symbol_differences']={'entries':[{'line':i,'text':line[:700],'text_truncated':len(line)>700} for i,line in page],
            'reference_files':refs,'total_matches':len(matches),'complete':bool(matches) and len(page)==len(matches) and all(len(line)<=700 for _,line in page),
            'truncated':len(page)<len(matches) or any(len(line)>700 for _,line in page),
            'coverage':'recognized_diff_lines_only',
            'next_read':{'start':following,'end':min(n,following+2000)} if following is not None else None}
    return result
