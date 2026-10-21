import difflib, fnmatch, hashlib, json, os, pathlib, stat, tempfile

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
    def _replace(self,path,p,old,old_content,new_content,concise=False):
        new=new_content.encode('utf-8');changed=old!=new
        if changed:
            baseline=self._initial_contents.setdefault(p,old)
            self._guard_replacement(old,new)
            if baseline!=old:self._guard_replacement(baseline,new)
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
        if not isinstance(query,str) or not query:raise ValueError('query_required')
        p=self.path(path);hits=[];result={'hits':hits,'truncated':False}
        for f in ([p] if p.is_file() else sorted(p.rglob('*'))):
            if not f.is_file() or f.is_symlink() or any(x in ('.git','.pc') for x in f.relative_to(self.root).parts):continue
            try:text,metadata=_text_view(f.read_bytes())
            except OSError:continue
            name=f.relative_to(self.root).as_posix()
            if metadata:result.setdefault('non_utf8_files',[]).append({'path':name,**metadata})
            for n,line in enumerate(text.splitlines(),1):
                if query.lower() in line.lower():hits.append({'path':name,'line':n,'text':_escape_bytes(line[:1000]) if metadata else line[:1000],**metadata})
                if len(hits)>=100:result['truncated']=True;return result
        return result
