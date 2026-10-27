import difflib, hashlib, json, os, pathlib, secrets, stat, tempfile
from .runtime import checkpoint
from .quilt_policy import QuiltPolicy

def digest(data):return hashlib.sha256(data).hexdigest()

def inventory(root):
    result={}
    for p in pathlib.Path(root).rglob('*'):
        checkpoint()
        rel=p.relative_to(root)
        if any(x in ('.git','.pc') for x in rel.parts):continue
        if p.is_symlink():result[rel.as_posix()]={'link':os.readlink(p)}
        elif p.is_file():result[rel.as_posix()]={'sha256':digest(p.read_bytes()),'executable':bool(p.stat().st_mode&0o111)}
    return result

def tree_hash(root):return digest(json.dumps(inventory(root),sort_keys=True).encode())

EDIT_INTERFACE_VERSION='local-exact-v1'
EDIT_RECOVERY={
    'unknown_version':'Read the target file again and use its current version_id.',
    'version_path_mismatch':'Read this target path; the supplied version belongs to another file.',
    'stale_version':'The file changed. Read it again and edit the current content.',
    'invalid_replacements':'Supply a nonempty list of objects with nonempty old_text and string new_text only.',
    'old_text_not_found':'Copy the exact old_text from the current read, including whitespace and newlines.',
    'ambiguous_match':'Include more unchanged context so old_text matches exactly once.',
    'overlapping_replacements':'Combine overlapping changes into one exact replacement.',
    'suspicious_shrinkage':'Preserve the complete file; check for accidental deletion and narrow the edit.'}

class FileEditError(ValueError):
    def __init__(self,code):
        self.code=code;self.recovery=EDIT_RECOVERY[code]
        super().__init__(code)

class Files:
    def __init__(self,root,quilt_policy=None):
        self.root=pathlib.Path(root).resolve(strict=True)
        self.quilt_policy=quilt_policy if quilt_policy is not None else QuiltPolicy(self.root)
        self._versions={};self._current={};self._serial=0;self._namespace=secrets.token_hex(4)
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
    def read_path(self,name):
        # Reads may follow source aliases; writes still use the stricter path().
        if not isinstance(name,str) or not name or '\\' in name:raise ValueError('relative_posix_path_required')
        rel=pathlib.PurePosixPath(name)
        if rel.is_absolute() or '..' in rel.parts or any(x in ('.git','.pc') for x in rel.parts):raise ValueError('unsafe_path')
        try:p=(self.root/rel).resolve(strict=False)
        except RuntimeError:raise ValueError('symlink_cycle') from None
        if not p.is_relative_to(self.root):raise ValueError('path_escape')
        if any(x in ('.git','.pc') for x in p.relative_to(self.root).parts):raise ValueError('unsafe_path')
        if p.is_file() and p.stat().st_nlink>1:raise ValueError('hardlink_not_allowed')
        return p
    def read(self,path):
        checkpoint()
        p=self.read_path(path);raw=p.read_bytes();content=raw.decode('utf-8')
        return {'path':path,'content':content,'sha256':digest(raw),'bytes':len(raw),'complete':True,
                'resolved_path':p.relative_to(self.root).as_posix(),'version_id':self._version(p,digest(raw))}
    def _invalidate(self,p):
        name=p.relative_to(self.root).as_posix();previous=self._current.pop(name,None)
        if previous:self._versions.pop(previous,None)
    def _version(self,p,checksum):
        name=p.relative_to(self.root).as_posix();previous=self._current.get(name)
        if previous and self._versions.get(previous)==(name,checksum):return previous
        self._invalidate(p);self._serial+=1
        version='v%s-%d'%(self._namespace,self._serial)
        self._versions[version]=(name,checksum);self._current[name]=version
        return version
    def _guard(self,old,new,partial):
        empty=old.strip() and not new.strip()
        old_lines=len(old.splitlines());new_lines=len(new.splitlines())
        shrink=(len(old)>=4096 or old_lines>=100) and (len(new)*2<len(old) or new_lines*2<old_lines)
        if partial and (empty or shrink):raise FileEditError('suspicious_shrinkage')
        if empty:raise ValueError('empty_full_file_replacement: preserve the complete file')
        if shrink:raise ValueError('suspicious_full_file_replacement: %d bytes/%d lines -> %d bytes/%d lines; reread and submit the entire updated file'%(len(old),old_lines,len(new),new_lines))
    def _temporary(self,p,data,mode,prefix):
        fd,temp=tempfile.mkstemp(prefix=prefix,dir=p.parent)
        try:
            with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
            os.chmod(temp,mode)
            return temp
        except BaseException:
            if os.path.exists(temp):os.unlink(temp)
            raise
    def _save(self,path,p,old,new,partial=False):
        old_text=old.decode('utf-8');new_text=new.decode('utf-8')
        changed=old!=new
        if changed:
            self.quilt_policy.check(p,old,new)
            self._guard(old,new,partial)
            mode=stat.S_IMODE(p.stat().st_mode)
            temp=self._temporary(p,new,mode,'.evident-');replaced=False
            try:
                checkpoint()
                current=self.path(path)
                if current.read_bytes()!=old:
                    self._invalidate(p)
                    if partial:raise FileEditError('stale_version')
                    raise ValueError('stale_hash_read_current_file')
                # Single source writer per Case. This last check is not a filesystem CAS.
                os.replace(temp,current);replaced=True
                if self.path(path).read_bytes()!=new:raise OSError('write_verification_failed')
            except Exception:
                if replaced:
                    restore=self._temporary(p,old,mode,'.evident-restore-')
                    try:os.replace(restore,self.path(path))
                    finally:
                        if os.path.exists(restore):os.unlink(restore)
                raise
            finally:
                if os.path.exists(temp):os.unlink(temp)
        return {'success':True,'path':path,'before_hash':digest(old),'after_hash':digest(new),'changed':changed,
                'version_id':self._version(p,digest(new)),
                'diff':''.join(difflib.unified_diff(old_text.splitlines(True),new_text.splitlines(True),fromfile=path,tofile=path))}
    def replace(self,path,new_content,expected_hash):
        checkpoint()
        if not isinstance(new_content,str):raise ValueError('content_must_be_string')
        p=self.path(path);old=p.read_bytes()
        if digest(old)!=expected_hash:raise ValueError('stale_hash_read_current_file')
        return self._save(path,p,old,new_content.encode('utf-8'))
    def edit(self,path,version_id,replacements):
        checkpoint();p=self.path(path);name=p.relative_to(self.root).as_posix()
        if not isinstance(version_id,str) or version_id not in self._versions:raise FileEditError('unknown_version')
        bound,checksum=self._versions[version_id]
        if bound!=name:raise FileEditError('version_path_mismatch')
        old=p.read_bytes()
        if digest(old)!=checksum:
            self._invalidate(p);raise FileEditError('stale_version')
        old.decode('utf-8')
        if type(replacements) is not list or not replacements:raise FileEditError('invalid_replacements')
        spans=[]
        for item in replacements:
            checkpoint()
            if type(item) is not dict or set(item)!={'old_text','new_text'} or any(type(item[k]) is not str for k in item) or not item['old_text']:
                raise FileEditError('invalid_replacements')
            needle=item['old_text'].encode('utf-8');start=old.find(needle)
            if start<0:raise FileEditError('old_text_not_found')
            if old.find(needle,start+1)>=0:raise FileEditError('ambiguous_match')
            spans.append((start,start+len(needle),item['new_text'].encode('utf-8')))
        spans.sort();pieces=[];end=0
        for start,stop,replacement in spans:
            if start<end:raise FileEditError('overlapping_replacements')
            pieces.extend((old[end:start],replacement));end=stop
        pieces.append(old[end:])
        return self._save(path,p,old,b''.join(pieces),partial=True)
    def list(self,path='.'):
        p=self.read_path(path)
        return [{'path':x.relative_to(self.root).as_posix(),'kind':'symlink' if x.is_symlink() else ('directory' if x.is_dir() else 'file')} for x in sorted(p.iterdir()) if x.name not in ('.git','.pc')]
    def search(self,query,path='.'):
        if not isinstance(query,str) or not query:raise ValueError('query_required')
        stack=[self.read_path(path)];hits=[];seen=set()
        while stack:
            checkpoint()
            entry=stack.pop()
            try:
                f=self.read_path(entry.relative_to(self.root).as_posix())
                if f in seen:continue
                seen.add(f)
                if f.is_dir():
                    stack.extend(reversed(sorted(x for x in f.iterdir() if x.name not in ('.git','.pc'))))
                    continue
                if not f.is_file():continue
                lines=f.read_text(encoding='utf-8').splitlines()
            except (UnicodeError,OSError,ValueError):continue
            for n,line in enumerate(lines,1):
                if n % 256 == 0:checkpoint()
                if query.lower() in line.lower():hits.append({'path':f.relative_to(self.root).as_posix(),'line':n,'text':line[:1000]})
                if len(hits)>=100:return {'hits':hits,'truncated':True}
        return {'hits':hits,'truncated':False}
