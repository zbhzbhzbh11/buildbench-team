import codecs, hashlib, itertools, json, pathlib, re
from collections import deque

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
LOG_READ_CHUNK = 1024 * 1024
LOG_MAX_LINE_CHARS = 8 * 1024 * 1024
LOG_EXACT_CHARS = 8 * 1024 * 1024
_LOG_BREAK = re.compile(r'\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]')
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
            line,length=lines[number-1]
            if number not in rendered:
                rendered[number]=f'{number}: {line}'
            parts.append(rendered[number])
            if length>LOG_LINE_CHARS:truncated_lines.append(number)
        cursor=last+1
    total=reference['total_lines']
    if cursor<=total:
        omitted.append([cursor,total]);parts.append(f'[omitted lines {cursor}-{total}; use read_log]')
    return {**reference,'excerpt':'\n'.join(parts),'summary_only':True,
            'failure_candidates':failures,'selected_ranges':selected,'omitted_ranges':omitted,
            'truncated_lines':truncated_lines,'truncated':bool(omitted or truncated_lines),
            'summary_char_limit':LOG_SUMMARY_CHARS,
            'selection_note':'Heuristic failure candidates and context, not a complete log or proven root cause. read_log preserves exact requested lines.'}


def _log_lines(stream, sha):
    """Match decode(errors=replace).splitlines(), including CRLF across chunks.

    Memory is bounded by a chunk and the explicit maximum physical line size.
    No whole-file content, line table or persistent identity cache is retained.
    """
    decoder=codecs.getincrementaldecoder('utf-8')(errors='replace');pending=''
    while True:
        raw=stream.read(LOG_READ_CHUNK)
        sha.update(raw)
        text=pending+decoder.decode(raw,final=not raw);cursor=0
        for match in _LOG_BREAK.finditer(text):
            if raw and match.group()=='\r' and match.end()==len(text):break
            if match.start()-cursor>LOG_MAX_LINE_CHARS:raise ValueError('log_line_too_long')
            yield text[cursor:match.start()]
            cursor=match.end()
        pending=text[cursor:]
        if len(pending)>LOG_MAX_LINE_CHARS:raise ValueError('log_line_too_long')
        if not raw:
            if pending:yield pending
            break


def _log_identity(stream):
    import os
    s=os.fstat(stream.fileno())
    return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns


def _display_log_line(number,line):
    length=len(line)
    if length>LOG_LINE_CHARS:
        marker=f' [... line truncated ({length} chars); use read_log({number},{number}) ...] '
        room=LOG_LINE_CHARS-len(marker);head=room//2
        line=line[:head]+marker+line[-(room-head):]
    return line,length


def log_excerpt(path,start=None,end=None):
    p=pathlib.Path(path)
    if start is not None and (type(start)!=int or type(end)!=int or not 1<=start<=end or end-start>2000):
        raise ValueError('invalid_log_range')
    first={'legacy':[],'explicit':[]};last={'legacy':deque(maxlen=40),'explicit':deque(maxlen=20)}
    n=failures=exact_chars=0;exact=[];sha=hashlib.sha256()
    with p.open('rb') as stream:
        identity=_log_identity(stream)
        for i,line in enumerate(_log_lines(stream,sha)):
            n=i+1
            if start is not None:
                if start<=n<=end:
                    part=f'{n}: {line}';exact_chars+=len(part)+1
                    if exact_chars>LOG_EXACT_CHARS:raise ValueError('log_range_too_large; request_fewer_lines')
                    exact.append(part)
            else:
                kind=_failure_kind(line)
                if kind:
                    failures+=1
                    if len(first[kind])<5:first[kind].append(i)
                    last[kind].append(i)
        if identity!=_log_identity(stream):raise ValueError('log_changed_during_read')
        reference={'path':str(p),'sha256':sha.hexdigest(),'total_lines':n}
        if start is not None:
            if end>n:raise ValueError('invalid_log_range')
            return {**reference,'excerpt':'\n'.join(exact),'summary_only':False}
        return _stream_summary(stream,identity,reference,first,last,failures)


def _stream_summary(stream,identity,reference,first,last,failures):
    n=reference['total_lines']
    # Interleave early causes, late results and both signal families. New CMake
    # or traceback patterns cannot consume all places reserved for old errors.
    groups=(first['legacy'],list(reversed(last['legacy'])),first['explicit'],list(reversed(last['explicit'])),[n-1] if n else [])
    anchors=list(dict.fromkeys(i for row in itertools.zip_longest(*groups) for i in row if i is not None))
    candidates=list(anchors)
    for distance in (1,2,3):
        for i in anchors:
            candidates.extend(j for j in (i-distance,i+distance) if 0<=j<n)
    candidates.extend(range(n-1,max(-1,n-61),-1))
    wanted=set(candidates);lines={};sha=hashlib.sha256();stream.seek(0)
    for i,line in enumerate(_log_lines(stream,sha)):
        if i in wanted:lines[i]=_display_log_line(i+1,line)
    if sha.hexdigest()!=reference['sha256'] or identity!=_log_identity(stream):
        raise ValueError('log_changed_during_read')
    indices=set();rendered={}
    result=_summary(reference,lines,indices,failures,rendered)
    if len(json.dumps(result,ensure_ascii=False))>LOG_SUMMARY_CHARS:raise ValueError('log_reference_exceeds_summary_budget')
    for i in dict.fromkeys(candidates):
        trial=_summary(reference,lines,indices|{i},failures,rendered)
        if len(json.dumps(trial,ensure_ascii=False))<=LOG_SUMMARY_CHARS:
            indices.add(i);result=trial
    return result
