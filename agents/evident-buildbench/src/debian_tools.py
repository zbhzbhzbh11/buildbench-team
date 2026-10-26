import itertools, json, pathlib, re
from .file_tools import digest

def metadata(files):
    def read(name):
        p=files.path('debian/'+name)
        return p.read_text() if p.is_file() else ''
    control=read('control');changelog=read('changelog');m=re.match(r'(\S+)\s+\(([^)]+)\)',changelog)
    return {'control':control,'package':m[1] if m else None,'version':m[2] if m else None,
        'source_format':read('source/format').strip(),'patches':[s.split()[0] for l in read('patches/series').splitlines() if (s:=l.split('#',1)[0].strip())],
        'patch_state':'worktree already extracted by dpkg-source; host rebuilds with --auto-commit for quilt, no second patch application'}
LOG_SUMMARY_CHARS = 16000  # Complete JSON response, including reference/omission metadata.
LOG_LINE_CHARS = 800
LEGACY_FAILURE = re.compile(r'(?<!\w)error:|\bfatal\b|\bFAILED\b|undefined reference|No such file|Error [1-9]|not found', re.I)
EXPLICIT_FAILURE = re.compile(
    r'^\s*CMake Error(?:\s+at\b|\s+in\b|:|\s*$)'
    r'|^\s*Traceback \(most recent call last\):'
    r'|^\s*(?:E\s+)?(?-i:[\w.]+(?:Error|Exception)|Exception|SystemExit|KeyboardInterrupt)(?::|\s*$)'
    r'|(?:^|\s)(?:\S*/)?(?:ld(?:\.bfd|\.gold|\.lld)?|ld64|lld|collect2|LINK)(?:\.exe)?:.*(?:undefined symbol|cannot (?:find|open)|error:|fatal:)'
    r'|\brelocation\b.*(?:out of range|truncated to fit|cannot be used)'
    r'|\b(?:Permission denied|Operation not permitted|Read-only file system)\b', re.I)
EXAMPLE_LINE = re.compile(
    r'^\s*(?:(?:example|expected(?: output)?|documentation|warning|note)\s*:|CMake Warning\b|(?:print|printf|echo)\s*[( ]|[\'"`])', re.I)


def _failure_kind(line):
    # These are candidate failure signals, never a declaration of root cause.
    # Ignore clearly labelled warnings, examples and printed source strings.
    if EXAMPLE_LINE.search(line):return None
    warning = re.search(r'\bwarning:', line, re.I)
    if warning and not LEGACY_FAILURE.search(line[:warning.start()]):return None
    if LEGACY_FAILURE.search(line):return 'legacy'
    if EXPLICIT_FAILURE.search(line):return 'explicit'
    return None


def _ranges(indices):
    result=[]
    for i in sorted(indices):
        number=i+1
        if result and number==result[-1][1]+1:result[-1][1]=number
        else:result.append([number,number])
    return result


def _summary(reference, lines, indices, failures, rendered):
    selected=_ranges(indices);omitted=[];parts=[];cursor=1;truncated_lines=[]
    for first,last in selected:
        if cursor<first:
            omitted.append([cursor,first-1]);parts.append(f'[omitted lines {cursor}-{first-1}; use read_log]')
        for number in range(first,last+1):
            line=lines[number-1]
            if number not in rendered:
                if len(line)>LOG_LINE_CHARS:
                    marker=f' [... line truncated ({len(line)} chars); use read_log({number},{number}) ...] '
                    room=LOG_LINE_CHARS-len(marker);head=room//2
                    text=line[:head]+marker+line[-(room-head):]
                else:text=line
                rendered[number]=f'{number}: {text}'
            parts.append(rendered[number])
            if len(line)>LOG_LINE_CHARS:truncated_lines.append(number)
        cursor=last+1
    if cursor<=len(lines):
        omitted.append([cursor,len(lines)]);parts.append(f'[omitted lines {cursor}-{len(lines)}; use read_log]')
    return {**reference,'excerpt':'\n'.join(parts),'summary_only':True,
            'failure_candidates':failures,'selected_ranges':selected,'omitted_ranges':omitted,
            'truncated_lines':truncated_lines,'truncated':bool(omitted or truncated_lines),
            'summary_char_limit':LOG_SUMMARY_CHARS,
            'selection_note':'Heuristic failure candidates and context, not a complete log or proven root cause. read_log preserves exact requested lines.'}


def log_excerpt(path,start=None,end=None):
    p=pathlib.Path(path);raw=p.read_bytes();lines=raw.decode('utf-8',errors='replace').splitlines();n=len(lines)
    reference={'path':str(p),'sha256':digest(raw),'total_lines':n}
    if start is not None:
        if type(start)!=int or type(end)!=int or not 1<=start<=end<=n or end-start>2000:raise ValueError('invalid_log_range')
        return {**reference,'excerpt':'\n'.join(f'{i+1}: {lines[i]}' for i in range(start-1,end)),'summary_only':False}
    legacy=[];explicit=[]
    for i,line in enumerate(lines):
        kind=_failure_kind(line)
        if kind=='legacy':legacy.append(i)
        elif kind=='explicit':explicit.append(i)
    # Interleave early causes, late results and both signal families. New CMake
    # or traceback patterns cannot consume all places reserved for old errors.
    groups=(legacy[:5],list(reversed(legacy[-40:])),explicit[:5],list(reversed(explicit[-20:])),[n-1] if n else [])
    anchors=list(dict.fromkeys(i for row in itertools.zip_longest(*groups) for i in row if i is not None))
    candidates=list(anchors)
    for distance in (1,2,3):
        for i in anchors:
            candidates.extend(j for j in (i-distance,i+distance) if 0<=j<n)
    candidates.extend(range(n-1,max(-1,n-61),-1))
    indices=set();rendered={};failures=len(legacy)+len(explicit)
    result=_summary(reference,lines,indices,failures,rendered)
    if len(json.dumps(result,ensure_ascii=False))>LOG_SUMMARY_CHARS:raise ValueError('log_reference_exceeds_summary_budget')
    for i in dict.fromkeys(candidates):
        trial=_summary(reference,lines,indices|{i},failures,rendered)
        if len(json.dumps(trial,ensure_ascii=False))<=LOG_SUMMARY_CHARS:
            indices.add(i);result=trial
    return result
