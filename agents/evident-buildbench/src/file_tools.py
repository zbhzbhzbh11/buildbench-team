import difflib, fnmatch, hashlib, json, os, pathlib, re, stat, tempfile

def digest(data):return hashlib.sha256(data).hexdigest()

def inventory(root):
    result={}
    for p in sorted(pathlib.Path(root).rglob('*')):
        rel=p.relative_to(root)
        if any(x in ('.git','.pc','__pycache__') for x in rel.parts):continue
        if p.is_symlink():result[rel.as_posix()]={'link':os.readlink(p)}
        elif p.is_file():result[rel.as_posix()]={'sha256':digest(p.read_bytes()),'executable':bool(p.stat().st_mode&0o111)}
    return result

def tree_hash(root):return digest(json.dumps(inventory(root),sort_keys=True).encode())

def _text_view(raw):
    try:return raw.decode('utf-8'),{}
    except UnicodeDecodeError:
        return raw.decode('utf-8','surrogateescape'),{
            'encoding':'utf-8-with-byte-escapes','editable':False,
            'warning':r'Non-UTF-8 file: invalid bytes are shown as \xHH and literal backslashes as \\; original encoding is unknown; file.replace is disabled.'}

def _escape_bytes(text):
    # Keep byte escapes unambiguous and avoid lone surrogates in JSON tool output.
    return ''.join('\\x%02x'%(ord(c)-0xdc00) if 0xdc80<=ord(c)<=0xdcff else ('\\\\' if c=='\\' else c) for c in text)

SOURCE_RESPONSE_CHARS=12000
SOURCE_LINE_LIMIT=200
SOURCE_LINE_DISPLAY_CHARS=2000
BOUNDED_PATH_CHARS=1024


def _json_chars(value):return len(json.dumps(value,ensure_ascii=False))


def _source_lines(text):
    # Physical LF lines only. Preserve CRLF and Unicode separators as source
    # characters instead of inventing extra source line numbers.
    parts=text.split('\n')
    return [line+'\n' for line in parts[:-1]]+([parts[-1]] if parts[-1] else [])


def _line_view(number,text,escaped,limit,start=0):
    end=min(len(text),start+limit)
    display=lambda stop:_escape_bytes(text[start:stop]) if escaped else text[start:stop]
    if len(display(end))>limit:
        low,high=start,end
        while low<high:
            mid=(low+high+1)//2
            if len(display(mid))<=limit:low=mid
            else:high=mid-1
        end=low
    return {'line':number,'text':display(end),'text_complete':start==0 and end==len(text),
            'char_range':[start,end],'line_chars':len(text)}


def _bounded_path_name(name):
    if not isinstance(name,str):raise ValueError('relative_posix_path_required')
    if len(name)>BOUNDED_PATH_CHARS:raise ValueError('file_path_too_long_for_bounded_view')
    if any(0xd800<=ord(c)<=0xdfff for c in name):raise ValueError('bounded_path_requires_unicode')


def _source_range_result(reference,metadata,total,start,end,rows):
    first=rows[0]['line'] if rows else None;last=rows[-1]['line'] if rows else 0
    whole=not total or (first==1 and last==total and all(r['text_complete'] for r in rows))
    range_complete=not total or (last==min(end,total) and all(r['text_complete'] for r in rows))
    omitted=[]
    if total and start>1:omitted.append([1,start-1])
    if last<total:omitted.append([max(start,last+1),total])
    return {**reference,'total_lines':total,
            'requested_range':{'start':start,'end':end},
            'returned_range':{'start':first,'end':last} if rows else None,'lines':rows,
            'complete':whole,'partial':not whole,'range_complete':range_complete,
            'end_clamped_to_eof':end>total,'truncated':not range_complete,'omitted_ranges':omitted,
            'line_numbers_are_metadata':True,'line_endings_preserved':True,
            'response_char_limit':SOURCE_RESPONSE_CHARS,'max_lines':SOURCE_LINE_LIMIT,
            'line_display_char_limit':SOURCE_LINE_DISPLAY_CHARS,
            'guidance':'Line numbers are metadata, not source text. Text preserves original line endings. Truncated line text is a prefix only. Continue omitted lines with read_file_lines_tool; use get_file_content_tool for the rest of a long line and before any full-file modify_file_tool edit. Check enough context before an exact replace_text_tool edit.',**metadata}

_HUNK=re.compile(r'^@@ -([0-9]+)(?:,([0-9]+))? \+([0-9]+)(?:,([0-9]+))? @@(?:.*)$')
_PATCH_PREAMBLE=re.compile(r'^(?:Description|Author|Origin|Forwarded|Last-Update|Bug(?:-[^: ]+)?|Applied-Upstream|Reviewed-By|From|Date|Subject|To|Cc|Message-Id|MIME-Version|Content-Type|Content-Transfer-Encoding):')
_PATCH_META=('index ','new file mode ','deleted file mode ','old mode ','new mode ',
             'similarity index ','dissimilarity index ','rename from ','rename to ','copy from ','copy to ')

def _patch_lines(text):
    # Patch records are physical LF lines. Source text can itself contain VT,
    # form-feed, U+0085 or U+2028, which str.splitlines would incorrectly split.
    lines=text.split('\n')
    if lines[-1]=='':lines.pop()
    return [line.removesuffix('\r') for line in lines]

def _strong_patch_signature(text):
    lines=_patch_lines(text)
    mail=bool(lines and re.fullmatch(r'From [0-9a-fA-F]{7,64} Mon Sep 17 00:00:00 2001',lines[0]))
    for i,line in enumerate(lines):
        if line.startswith('--- '):
            return (i+2<len(lines) and lines[i+1].startswith('+++ ')
                    and _HUNK.fullmatch(lines[i+2]) is not None)
        if (mail or not line or line=='---' or line[0].isspace() or _PATCH_PREAMBLE.match(line)
                or line.startswith(('From ','diff ','Index:',*_PATCH_META))
                or re.fullmatch(r'=+',line)):
            continue
        return False
    return False

def _patch_error(path,line,reason,expected=None,actual=None,unsupported=False):
    # Keep the complete diagnostic within the controller's existing 300-char
    # feedback limit. Never echo patch body/source text or host absolute paths.
    location=repr(path)[1:-1][:80]
    counts='' if expected is None else ' expected old/new %d/%d, actual %d/%d;'%(*expected,*actual)
    code='patch_format_unsupported' if unsupported else 'patch_format_invalid'
    raise ValueError('%s: %s hunk line %d:%s %s'%(code,location,line,counts,reason))

def _validate_unified_patch(path,text):
    """Syntax only: neither apply a patch nor infer source/build acceptance."""
    lines=_patch_lines(text);i=0;have_file=False;file_hunks=0;hunks=0;pending_file=False
    while i<len(lines):
        line=lines[i]
        if line.startswith(('diff --cc ','diff --combined ','@@@','GIT binary patch','Binary files ','*** ')) or line=='***************':
            _patch_error(path,i+1,'only unified text patches are supported',unsupported=True)
        if line.startswith('--- '):
            if have_file and not file_hunks:_patch_error(path,i+1,'previous file has no hunk')
            if len(line)==4 or i+1>=len(lines) or not lines[i+1].startswith('+++ ') or len(lines[i+1])==4:
                _patch_error(path,i+1,'expected paired ---/+++ file headers')
            have_file=True;file_hunks=0;pending_file=False;i+=2;continue
        if line.startswith('@@'):
            match=_HUNK.fullmatch(line)
            if match is None or any(len(x)>18 for x in match.groups() if x is not None):
                _patch_error(path,i+1,'invalid unified hunk header')
            if not have_file or pending_file:_patch_error(path,i+1,'hunk requires paired ---/+++ file headers')
            expected=(int(match[2] or '1'),int(match[4] or '1'));old=new=changes=0;header=i+1;i+=1;previous_body=False
            while i<len(lines):
                body=lines[i]
                # Counts delimit ambiguous ---/+++ body lines. Until the
                # declared body is complete, these can be literal -/+ content.
                paired=(body.startswith('--- ') and i+1<len(lines) and lines[i+1].startswith('+++ '))
                if body.startswith(('@@','diff ','Index:')) or (paired and old>=expected[0] and new>=expected[1]):break
                if body=='-- ' and (old,new)==expected:break  # explicit mail signature
                if body=='\\ No newline at end of file':
                    if not previous_body:_patch_error(path,header,'orphan or repeated no-newline marker',expected,(old,new))
                    previous_body=False;i+=1;continue
                if body.startswith(' '):old+=1;new+=1
                elif body.startswith('-'):old+=1;changes+=1
                elif body.startswith('+'):new+=1;changes+=1
                else:break
                if i==len(lines)-1 and not text.endswith('\n'):
                    _patch_error(path,header,'unterminated hunk body line',expected,(old,new))
                previous_body=True;i+=1
            if (old,new)!=expected:_patch_error(path,header,'hunk body count mismatch',expected,(old,new))
            if not changes:_patch_error(path,header,'hunk has no changes',expected,(old,new))
            file_hunks+=1;hunks+=1;continue
        if line.startswith(('diff ','Index:')):
            if have_file and not file_hunks:_patch_error(path,i+1,'previous file has no hunk')
            pending_file=True;i+=1;continue
        if line.startswith(_PATCH_META) or re.fullmatch(r'=+',line):
            if have_file and not pending_file:_patch_error(path,i+1,'unexpected diff metadata after hunk')
            i+=1;continue
        if line=='-- ' and have_file and file_hunks and not pending_file:
            for n,tail in enumerate(lines[i+1:],i+2):
                if tail.startswith(('--- ','+++ ','@@','diff ','Index:','GIT binary patch','Binary files ','*** ')):
                    _patch_error(path,n,'multiple patch payloads after mail footer are unsupported',unsupported=True)
            break
        if line.startswith(('+++ ','\\')):_patch_error(path,i+1,'orphan file header or no-newline marker')
        if line and have_file:_patch_error(path,i+1,'unexpected text outside unified hunk')
        i+=1  # DEP-3/mail preamble, or an empty separator outside the body.
    if not have_file or not hunks or pending_file or not file_hunks:
        _patch_error(path,len(lines) or 1,'expected unified file headers and complete hunks')

class Files:
    def __init__(self,root,write_policy=None):
        self.root=pathlib.Path(root).resolve(strict=True);self.write_policy=write_policy
        # Keep the first write's source even after a rollback. Splitting a large
        # deletion among several edits must not weaken the existing size guard.
        self._initial_contents={}
    def path(self,name):
        if not isinstance(name,str) or not name or '\\' in name:raise ValueError('relative_posix_path_required')
        rel=pathlib.PurePosixPath(name)
        if rel.is_absolute() or '..' in rel.parts or any(x in ('.git','.pc') for x in rel.parts):raise ValueError('unsafe_path')
        p=self.root
        for part in rel.parts:
            p=p/part
            if p.is_symlink():raise ValueError('symlink_not_allowed')
        if not p.resolve().is_relative_to(self.root):raise ValueError('path_escape')
        if p.is_file() and p.stat().st_nlink>1:raise ValueError('hardlink_not_allowed')
        return p
    def read(self,path):
        raw=self.path(path).read_bytes()
        text,metadata=_text_view(raw)
        return {'path':path,'content':_escape_bytes(text) if metadata else text,'sha256':digest(raw),'bytes':len(raw),'complete':True,**metadata}
    def read_lines(self,path,start,end):
        _bounded_path_name(path)
        if type(start)!=int or type(end)!=int or not 1<=start<=end<=2**63-1:raise ValueError('invalid_file_line_range')
        raw=self.path(path).read_bytes();text,metadata=_text_view(raw);lines=_source_lines(text);total=len(lines)
        if (total and start>total) or (not total and start!=1):raise ValueError('invalid_file_line_range')
        reference={'path':path,'sha256':digest(raw),'bytes':len(raw)}
        rows=[];result=lambda proposed:_source_range_result(reference,metadata,total,start,end,proposed)
        for number in range(start,min(end,total,start+SOURCE_LINE_LIMIT-1)+1):
            original=lines[number-1]
            row=_line_view(number,original,bool(metadata),SOURCE_LINE_DISPLAY_CHARS)
            if _json_chars(result(rows+[row]))>SOURCE_RESPONSE_CHARS:
                low,high=0,row['char_range'][1]
                while low<high:
                    mid=(low+high+1)//2
                    trial=_line_view(number,original[:mid],bool(metadata),SOURCE_LINE_DISPLAY_CHARS)
                    trial.update(text_complete=False,line_chars=len(original))
                    if _json_chars(result(rows+[trial]))<=SOURCE_RESPONSE_CHARS:low=mid
                    else:high=mid-1
                if not low:break
                row=_line_view(number,original[:low],bool(metadata),SOURCE_LINE_DISPLAY_CHARS)
                row.update(text_complete=False,line_chars=len(original))
            rows.append(row)
        return result(rows)
    def _writable_path(self,path):
        p=self.path(path)
        if self.write_policy is not None:
            canonical=p.relative_to(self.root).as_posix()
            allowed=self.write_policy['allowed_paths'];forbidden=self.write_policy['forbidden_paths']
            if not any(fnmatch.fnmatchcase(canonical,p) for p in allowed) or any(fnmatch.fnmatchcase(canonical,p) for p in forbidden):
                raise ValueError('patch_policy_write_forbidden')
        return p
    def _read_for_write(self,p,expected_hash):
        old=p.read_bytes()
        if digest(old)!=expected_hash:raise ValueError('stale_hash_read_current_file')
        try:return old,old.decode('utf-8')
        except UnicodeDecodeError:raise ValueError('non_utf8_file_is_read_only: byte-escaped display cannot be replaced with UTF-8 text') from None
    @staticmethod
    def _guard_replacement(old,new):
        if old.strip() and not new.strip():raise ValueError('empty_full_file_replacement: preserve the complete file')
        old_lines=len(old.splitlines());new_lines=len(new.splitlines())
        if (len(old)>=4096 or old_lines>=100) and (len(new)*2<len(old) or new_lines*2<old_lines):
            raise ValueError('suspicious_full_file_replacement: %d bytes/%d lines -> %d bytes/%d lines; preserve the complete file'%(len(old),old_lines,len(new),new_lines))
    @staticmethod
    def _atomic_write(p,old,new):
        mode=stat.S_IMODE(p.stat().st_mode)
        fd,temp=tempfile.mkstemp(prefix='.evident-',dir=p.parent)
        replaced=False
        try:
            with os.fdopen(fd,'wb') as f:f.write(new);f.flush();os.fsync(f.fileno())
            os.chmod(temp,mode);os.replace(temp,p);replaced=True
            if p.read_bytes()!=new:raise OSError('write_verification_failed')
        except Exception:
            if replaced:
                restore_fd,restore=tempfile.mkstemp(prefix='.evident-restore-',dir=p.parent)
                try:
                    with os.fdopen(restore_fd,'wb') as f:f.write(old);f.flush();os.fsync(f.fileno())
                    os.chmod(restore,mode);os.replace(restore,p)
                finally:
                    if os.path.exists(restore):os.unlink(restore)
            raise
        finally:
            if os.path.exists(temp):os.unlink(temp)
    def _guard_patch(self,path,p,old_content,new_content):
        canonical=p.relative_to(self.root).as_posix()
        if canonical=='debian/patches/series':return
        identified=p.suffix.lower() in ('.patch','.diff')
        if not identified and canonical.startswith('debian/patches/'):
            series=self.path('debian/patches/series')
            if series.is_file():
                for line in series.read_text(encoding='utf-8').split('\n'):
                    fields=line.split()
                    if not fields or fields[0].startswith('#'):continue
                    rel=pathlib.PurePosixPath(fields[0])
                    if not rel.is_absolute() and '..' not in rel.parts and canonical==(pathlib.PurePosixPath('debian/patches')/rel).as_posix():
                        identified=True;break
        if not identified and not p.name.lower().startswith('readme'):
            identified=_strong_patch_signature(old_content)
        if identified:_validate_unified_patch(path,new_content)
    def _replace(self,path,p,old,old_content,new_content,concise=False):
        new=new_content.encode('utf-8');changed=old!=new
        if changed:
            baseline=self._initial_contents.setdefault(p,old)
            self._guard_replacement(old,new)
            if baseline!=old:self._guard_replacement(baseline,new)
            self._guard_patch(path,p,old_content,new_content)
            self._atomic_write(p,old,new)
        diff=difflib.unified_diff(old_content.splitlines(True),new_content.splitlines(True),fromfile=path,tofile=path)
        receipt={'success':True,'path':path,'before_hash':digest(old),'after_hash':digest(new),'changed':changed}
        if concise:
            # Bound both long individual lines and multi-hunk diffs, without
            # building the unbounded unified diff used by the legacy tool.
            parts=[];size=0;truncated=False;marker='\n... diff truncated ...\n';limit=8192-len(marker)
            for line in diff:
                if len(parts)>=80 or size+len(line)>limit:
                    if len(parts)<80:parts.append(line[:max(0,limit-size)])
                    truncated=True;break
                parts.append(line);size+=len(line)
            receipt.update(status='modified' if changed else 'unchanged',diff=''.join(parts)+(marker if truncated else ''),diff_truncated=truncated)
        else:receipt['diff']=''.join(diff)
        return receipt
    def replace(self,path,new_content,expected_hash):
        p=self._writable_path(path)
        if not isinstance(new_content,str):raise ValueError('content_must_be_string')
        old,old_content=self._read_for_write(p,expected_hash)
        return self._replace(path,p,old,old_content,new_content)
    def replace_text(self,path,old_text,new_text,expected_hash):
        p=self._writable_path(path)
        if not isinstance(old_text,str) or not old_text:raise ValueError('old_text_must_be_nonempty_string')
        if not isinstance(new_text,str):raise ValueError('content_must_be_string')
        old,old_content=self._read_for_write(p,expected_hash)
        start=old_content.find(old_text)
        if start<0:raise ValueError('old_text_not_found')
        # Search at start+1 rather than str.count: overlapping matches are also
        # ambiguous (for example "aba" occurs twice in "ababa").
        if old_content.find(old_text,start+1)>=0:raise ValueError('old_text_not_unique')
        new_content=old_content[:start]+new_text+old_content[start+len(old_text):]
        return self._replace(path,p,old,old_content,new_content,concise=True)
    def list(self,path='.'):
        p=self.path(path)
        return [{'path':x.relative_to(self.root).as_posix(),'kind':'symlink' if x.is_symlink() else ('directory' if x.is_dir() else 'file')} for x in sorted(p.iterdir()) if x.name not in ('.git','.pc')]
    def search(self,query,path='.'):
        return _search_sources(self,query,path)


SEARCH_RESPONSE_CHARS=32000
SEARCH_HIT_JSON_CHARS=28000
SEARCH_METADATA_CHARS=1500
SEARCH_CONTEXT_LINES=120


def _search_span(line,query):
    lowered=line.lower();position=lowered.find(query)
    if position<0:return None
    end=position+len(query)
    if len(lowered)==len(line):return position,end
    # Unicode lower() can expand a character (e.g. İ). Map only offsets, never
    # replace literal matching with a regex or return normalized source text.
    cursor=0;first=None
    for i,char in enumerate(line):
        previous=cursor;cursor+=len(char.lower())
        if first is None and previous<=position<cursor:first=i
        if cursor>=end:return first,i+1


def _search_fragment(number,line,metadata,limit,span=None):
    escaped=bool(metadata);display=lambda s:_escape_bytes(s) if escaped else s
    needs_cut=len(line)>limit or len(display(line[:limit]))>limit
    start=0
    if needs_cut and span is not None:
        capacity=limit//4 if escaped else limit
        start=max(0,span[0]-min(80,max(0,capacity-(span[1]-span[0]))))
    low,high=start,min(len(line),start+limit)
    while low<high:
        mid=(low+high+1)//2
        if len(display(line[start:mid]))<=limit:low=mid
        else:high=mid-1
    end=low;row={'line':number,'text':display(line[start:end])}
    if start or end<len(line):
        row.update(text_truncated=True,char_range=[start,end],line_chars=len(line))
        if span is not None:row.update(matched_char_range=list(span),match_complete=start<=span[0] and end>=span[1])
    return row


def _search_windows(keys,rows):
    windows=[]
    for key in sorted(keys):
        name,number=key;row,sha,metadata=rows[key]
        if windows and windows[-1]['path']==name and windows[-1]['end']+1==number:
            windows[-1]['end']=number;windows[-1]['lines'].append(row)
        else:
            window={'path':name,'sha256':sha,'start':number,'end':number,'lines':[row]}
            if metadata:window.update(encoding=metadata['encoding'],editable=False)
            windows.append(window)
    return windows


def _search_sources(files,query,path):
    if not isinstance(query,str) or not query:raise ValueError('query_required')
    p=files.path(path);needle=query.lower();hits=[];observed=0;hit_cut=False;stopped=False
    bad_files=[];bad_seen=bad_omitted=0;rows={};priority=[];skipped={'unsafe_path':0,'path_limit':0,'read_error':0}
    size=lambda value:len(json.dumps(value,ensure_ascii=False))
    for f in ([p] if p.is_file() else sorted(p.rglob('*'))):
        if not f.is_file() or f.is_symlink() or any(x in ('.git','.pc') for x in f.relative_to(files.root).parts):continue
        name=f.relative_to(files.root).as_posix()
        if len(name)>1024 or any(0xd800<=ord(c)<=0xdfff for c in name):skipped['path_limit']+=1;continue
        try:raw=files.path(name).read_bytes()
        except ValueError:skipped['unsafe_path']+=1;continue
        except OSError:skipped['read_error']+=1;continue
        text,metadata=_text_view(raw)
        if metadata:
            bad_seen+=1;item={'path':name,**metadata}
            if size(bad_files+[item])<=SEARCH_METADATA_CHARS:bad_files.append(item)
            else:bad_omitted+=1
        # Match physical source lines without changing their text. Context does
        # not carry terminators; the dedicated line-read tool preserves them.
        parts=text.split('\n');trailing=not parts[-1]
        if trailing:parts.pop()
        lines=[line.removesuffix('\r') if i<len(parts)-1 or trailing else line for i,line in enumerate(parts)]
        file_hits={}
        for i,line in enumerate(lines):
            span=_search_span(line,needle)
            if span is None:continue
            observed+=1;row=_search_fragment(i+1,line,metadata,1000,span)
            hit={'path':name,**row,**metadata}
            if size(hits+[hit])>SEARCH_HIT_JSON_CHARS:
                hit_cut=True;stopped=True;break
            hits.append(hit);file_hits[i]=span
            if len(hits)==100:hit_cut=True;stopped=True;break
        if file_hits:
            sha=digest(raw)
            for distance in (0,-1,1,-2,2,-3,3):
                for i in file_hits:
                    j=i+distance
                    if not 0<=j<len(lines):continue
                    key=(name,j+1)
                    if key not in rows:
                        rows[key]=(_search_fragment(j+1,lines[j],metadata,500,file_hits.get(j)),sha,metadata)
                        priority.append(key)
        if stopped:break
    scan_complete=not stopped and not any(skipped.values())
    hit_text_cut=any(h.get('text_truncated') for h in hits)
    def result(selected):
        context_cut=len(selected)<len(rows) or any(rows[k][0].get('text_truncated') for k in selected)
        value={'hits':hits,'truncated':hit_cut or hit_text_cut or context_cut or bool(bad_omitted) or not scan_complete,
            'scan_complete':scan_complete,'total_match_count':observed if scan_complete else None,
            'matches_observed':observed,'count_unit':'matching_lines','hits_truncated':hit_cut,
            'hit_text_truncated':hit_text_cut,'context_windows':_search_windows(selected,rows),
            'context_truncated':context_cut,'context_lines_omitted':len(rows)-len(selected),
            'non_utf8_metadata_truncated':bool(bad_omitted),'non_utf8_files_omitted_count':bad_omitted,
            'skipped_files':skipped,'response_char_limit':SEARCH_RESPONSE_CHARS,'max_hits':100,
            'context_radius':3,'context_line_limit':SEARCH_CONTEXT_LINES,
            'guidance':'Literal case-insensitive content matches, not filenames or regex. Line numbers are metadata. Hits have priority over context; windows may be partial. Narrow path/query or use read_file_lines_tool; use full get_file_content_tool for unreturned long-line characters. Unknown total means scanning stopped or files were skipped.'}
        if bad_seen:value['non_utf8_files']=bad_files
        return value
    selected=set()
    # The hit list (28k), encoding inventory (1.5k) and fixed counters/guidance
    # leave room for an honest response before optional context is considered.
    if size(result(selected))>SEARCH_RESPONSE_CHARS:raise ValueError('search_metadata_exceeds_response_budget')
    for key in priority:
        if len(selected)>=SEARCH_CONTEXT_LINES:break
        if size(result(selected|{key}))<=SEARCH_RESPONSE_CHARS:selected.add(key)
    return result(selected)
