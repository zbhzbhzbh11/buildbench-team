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

class Files:
    def __init__(self,root,write_policy=None):self.root=pathlib.Path(root).resolve(strict=True);self.write_policy=write_policy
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
        return {'path':path,'content':raw.decode('utf-8'),'sha256':digest(raw),'bytes':len(raw),'complete':True}
    def apply_edits(self,path,expected_hash,edits):
        p=self.path(path);raw=p.read_bytes()
        if digest(raw)!=expected_hash:raise ValueError('stale_hash_read_current_file')
        if not isinstance(edits,list) or not edits:raise ValueError('nonempty_edits_required')
        text=raw.decode('utf-8');spans=[]
        for edit in edits:
            if not isinstance(edit,dict) or set(edit)!={'old_text','new_text'} or any(not isinstance(edit[k],str) for k in edit):
                raise ValueError('edit_requires_old_text_new_text')
            old=edit['old_text']
            if not old:raise ValueError('empty_old_text_not_allowed')
            first=text.find(old)
            if first<0:raise ValueError('old_text_not_found_read_current_file')
            if text.find(old,first+1)>=0:raise ValueError('ambiguous_old_text_include_unique_context')
            spans.append((first,first+len(old),edit['new_text']))
        spans.sort()
        if any(left[1]>right[0] for left,right in zip(spans,spans[1:])):raise ValueError('overlapping_edits_not_allowed')
        updated=text
        for start,end,replacement in reversed(spans):updated=updated[:start]+replacement+updated[end:]
        # Reuse atomic replacement, path/mode/version checks and shrink guard.
        result=self.replace(path,updated,expected_hash);result['edits_applied']=len(edits)
        return result
    def replace(self,path,new_content,expected_hash):
        if self.write_policy is not None:
            allowed=self.write_policy['allowed_paths'];forbidden=self.write_policy['forbidden_paths']
            if not any(fnmatch.fnmatchcase(path,p) for p in allowed) or any(fnmatch.fnmatchcase(path,p) for p in forbidden):
                raise ValueError('patch_policy_write_forbidden')
        if not isinstance(new_content,str):raise ValueError('content_must_be_string')
        p=self.path(path);old=p.read_bytes()
        if digest(old)!=expected_hash:raise ValueError('stale_hash_read_current_file')
        new=new_content.encode('utf-8');changed=old!=new
        if changed:
            # Conservative ABI contract: this editor cannot waive existing Debian
            # symbol requirements. Legitimate ABI migrations need separate review.
            name=pathlib.PurePosixPath(path)
            if 'debian' in name.parts and (name.name.endswith('.symbols') or '.symbols.' in name.name):
                entries=lambda text:{' '.join(line.split()) for line in text.splitlines()
                    if line.startswith((' ','\t')) and line.strip() and '@' in line.strip().split()[0]}
                if entries(old.decode('utf-8'))-entries(new_content):
                    raise ValueError('symbol_requirements_must_be_preserved: restore existing symbols, tags and minimum versions; fix implementation or build configuration, not the ABI contract')
            if old.strip() and not new.strip():raise ValueError('empty_full_file_replacement: preserve the complete file')
            old_lines=len(old.splitlines());new_lines=len(new.splitlines())
            if (len(old)>=4096 or old_lines>=100) and (len(new)*2<len(old) or new_lines*2<old_lines):
                raise ValueError('suspicious_full_file_replacement: %d bytes/%d lines -> %d bytes/%d lines; reread and submit the entire updated file'%(len(old),old_lines,len(new),new_lines))
            fd,temp=tempfile.mkstemp(prefix='.evident-',dir=p.parent)
            replaced=False
            try:
                with os.fdopen(fd,'wb') as f:f.write(new);f.flush();os.fsync(f.fileno())
                os.chmod(temp,stat.S_IMODE(p.stat().st_mode));os.replace(temp,p);replaced=True
                if p.read_bytes()!=new:raise OSError('write_verification_failed')
            except Exception:
                if replaced:
                    restore_fd,restore=tempfile.mkstemp(prefix='.evident-restore-',dir=p.parent)
                    with os.fdopen(restore_fd,'wb') as f:f.write(old);f.flush();os.fsync(f.fileno())
                    os.chmod(restore,stat.S_IMODE(p.stat().st_mode));os.replace(restore,p)
                raise
            finally:
                if os.path.exists(temp):os.unlink(temp)
        return {'success':True,'path':path,'before_hash':digest(old),'after_hash':digest(new),'changed':changed,
                'diff':''.join(difflib.unified_diff(old.decode('utf-8').splitlines(True),new_content.splitlines(True),fromfile=path,tofile=path))}
    def list(self,path='.'):
        p=self.path(path)
        return [{'path':x.relative_to(self.root).as_posix(),'kind':'symlink' if x.is_symlink() else ('directory' if x.is_dir() else 'file')} for x in sorted(p.iterdir()) if x.name not in ('.git','.pc')]
    def search(self,query,path='.'):
        if not isinstance(query,str) or not query:raise ValueError('query_required')
        p=self.path(path);hits=[]
        for f in ([p] if p.is_file() else sorted(p.rglob('*'))):
            if not f.is_file() or f.is_symlink() or any(x in ('.git','.pc') for x in f.relative_to(self.root).parts):continue
            try:lines=f.read_text(encoding='utf-8').splitlines()
            except (UnicodeError,OSError):continue
            for n,line in enumerate(lines,1):
                if query.lower() in line.lower():hits.append({'path':f.relative_to(self.root).as_posix(),'line':n,'text':line[:1000]})
                if len(hits)>=100:return {'hits':hits,'truncated':True}
        return {'hits':hits,'truncated':False}
