"""Case-bound protection of old quilt bodies; never refresh or generate patches."""
import hashlib
import json
import pathlib
import re
from .runtime import checkpoint


class QuiltEditError(ValueError):
    def __init__(self,code,path,reason,paths):
        self.code=code;self.path=path;self.reason=reason;self.paths=paths
        super().__init__(code)

    def result(self,capabilities):
        available=capabilities.get('source_difference_export',{}).get('status')=='available'
        recovery=('Read and edit the actual extracted source at suggested_source_paths, then use the existing validation tool. '
                  'This host exports source differences on a copy; it cannot repair malformed old patches.' if available else
                  'Read the actual source at suggested_source_paths. Source-difference export is not confirmed on this host; '
                  'report the capability gap rather than invent a quilt refresh or shell tool.')
        return {'success':False,'error':self.code,'path':self.path,'reason':self.reason,'changed':False,
                'suggested_source_paths':self.paths,'host_capabilities':capabilities,'recovery':recovery}


def _marker(line):
    # GNU patch also accepts space/tab-indented unified and context diffs.
    # They cannot be treated as harmless DEP-3 continuation text.
    return line.lstrip(b' \t').startswith((b'diff ',b'Index:',b'--- ',b'+++ ',b'@@',b'*** ',b'GIT binary patch'))


def _split_patch(raw):
    """Recognize bounded unified/git diffs, counting hunks before allowing metadata edits.

    Unsupported representations remain read-only. This is deliberately not a
    replacement for dpkg-source's applicability and roundtrip validation.
    """
    lines=raw.splitlines(keepends=True)
    first=next((i for i,line in enumerate(lines) if _marker(line)),None)
    if first is None:raise ValueError('no_recognized_diff')
    prefix=b''.join(lines[:first]);body=b''.join(lines[first:]);paths=[];i=first;files=0
    while i<len(lines):
        checkpoint()
        line=lines[i].rstrip(b'\r\n')
        if line.startswith((b'diff --git ',b'index ',b'Index:')) or re.fullmatch(b'=+',line):
            i+=1;continue
        if not line.startswith(b'--- ') or i+1>=len(lines) or not lines[i+1].startswith(b'+++ '):
            raise ValueError('unsupported_diff_section')
        for header in lines[i:i+2]:
            name=header[4:].rstrip(b'\r\n').split(b'\t',1)[0]
            if name.startswith((b'a/',b'b/')):name=name[2:]
            try:paths.append(name.decode('utf-8'))
            except UnicodeError:pass
        files+=1;i+=2;hunks=0
        while i<len(lines) and lines[i].startswith(b'@@'):
            match=re.fullmatch(rb'@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@[^\r\n]*[\r\n]*',lines[i])
            if not match:raise ValueError('invalid_hunk_header')
            old=int(match[2]) if match[2] is not None else 1
            new=int(match[4]) if match[4] is not None else 1
            i+=1;hunks+=1
            while old or new:
                if i>=len(lines):raise ValueError('truncated_hunk')
                text=lines[i];tag=text[:1]
                if tag==b' ':old-=1;new-=1
                elif tag==b'-':old-=1
                elif tag==b'+':new-=1
                elif text.rstrip(b'\r\n')!=b'\\ No newline at end of file':raise ValueError('invalid_hunk_line')
                if old<0 or new<0:raise ValueError('hunk_count_mismatch')
                i+=1
            if i<len(lines) and lines[i].rstrip(b'\r\n')==b'\\ No newline at end of file':i+=1
        if not hunks:raise ValueError('no_supported_hunks')
    if not files:raise ValueError('no_diff_files')
    return prefix,body,paths


class QuiltPolicy:
    def __init__(self,root,source_prefix='.'):
        self.root=pathlib.Path(root);self.active=False;self.patches={};self.controls={};self.initial_format='unknown'
        self.source_root=self.root/source_prefix
        fmt=self.source_root/'debian/source/format'
        try:
            if not self._safe(fmt):return
            self.initial_format=fmt.read_text(encoding='utf-8').strip()
            if self.initial_format!='3.0 (quilt)':return
            self.active=True
            for name in ('debian/source/format','debian/patches/series','debian/source/options','debian/source/local-options'):
                p=self.source_root/name
                self.controls[p]=p.read_bytes() if self._safe(p) else None
            patches=self.source_root/'debian/patches'
            if self._safe(patches,directory=True):
                for p in patches.rglob('*'):
                    checkpoint()
                    if not self._safe(p) or p.name=='series':continue
                    raw=p.read_bytes()
                    try:prefix,body,paths=_split_patch(raw);reason=None
                    except ValueError as error:prefix=body=None;paths=[];reason=str(error)
                    self.patches[p]={'raw':raw,'body':body,'paths':paths,'reason':reason}
        except (OSError,UnicodeError):
            # An identified quilt package must never lose its protection on a parse/read failure.
            pass

    def _safe(self,p,directory=False):
        try:
            rel=p.relative_to(self.root)
            if '..' in rel.parts or any(part in ('.pc','.git') for part in rel.parts):return False
            here=self.root
            for part in rel.parts:
                here=here/part
                if here.is_symlink():return False
            return p.is_dir() if directory else p.is_file() and p.stat().st_nlink==1
        except (OSError,ValueError):return False

    def source_paths(self,names):
        paths=[]
        for name in names:
            rel=pathlib.PurePosixPath(name)
            if rel.is_absolute() or '\\' in name or '..' in rel.parts or name=='/dev/null':continue
            p=self.source_root/rel;logical=p.relative_to(self.root).as_posix()
            if self._safe(p) and logical not in paths:
                try:
                    with p.open('rb') as stream:stream.read(1)
                    paths.append(logical)
                except OSError:pass
        return paths

    def check(self,path,old,new):
        if not self.active or old==new:return
        # Preserve native Path equality (case-insensitive on Windows), resolving
        # aliases such as a trailing dot after the existing Files path guards.
        path=path.resolve(strict=True)
        name=path.relative_to(self.root).as_posix()
        if path in self.controls:
            raise QuiltEditError('quilt_control_file_protected',name,'quilt_control_bytes_are_case_bound',[])
        if not path.is_relative_to(self.source_root/'debian/patches'):return
        saved=self.patches.get(path)
        if not saved or saved['body'] is None:
            raise QuiltEditError('quilt_patch_format_unsupported',name,
                                 saved['reason'] if saved else 'patch_not_in_initial_manifest',[])
        try:_,body,_=_split_patch(new)
        except ValueError:body=None
        if body!=saved['body']:
            raise QuiltEditError('quilt_patch_body_protected',name,'old_patch_body_must_remain_byte_identical',
                                 self.source_paths(saved['paths']))

    def audit(self):
        values={path.relative_to(self.root).as_posix():hashlib.sha256(value['raw']).hexdigest() for path,value in self.patches.items()}
        controls={path.relative_to(self.root).as_posix():hashlib.sha256(raw).hexdigest() if raw is not None else None for path,raw in self.controls.items()}
        payload={'active':self.active,'source_format':self.initial_format,'old_patches':values,'controls':controls}
        return {**payload,'manifest_hash':hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()}
