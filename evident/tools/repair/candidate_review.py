"""Conservative change inspection; risk is a request for evidence, not a verdict."""
import ast
import hashlib
import re
import tarfile
import zipfile
from pathlib import Path
from tools.dataset.preflight import inspect_package
from tools.repair.archive_io import _safe_members
from tools.repair.edit_guard import review_change


def _files(root: Path) -> dict:
    data={}
    for p in sorted(root.iterdir()):
        if p.is_symlink():
            raise ValueError('Source symlink cannot be inspected')
        if not p.is_file() or p.name.startswith(('obs_log_','obs_meta_')) or p.suffix=='.log':
            continue
        raw=p.read_bytes()
        if tarfile.is_tarfile(p):
            with tarfile.open(p) as archive:
                members=archive.getmembers()
                _safe_members([dict(name=m.name,kind='file' if m.isfile() else 'dir' if m.isdir() else 'symlink' if m.issym() else 'hardlink' if m.islnk() else 'unsupported',linkname=m.linkname) for m in members])
                if len(members)>40000 or sum(m.size for m in members)>512*1024*1024: raise ValueError('Archive inspection limit')
                for m in members:
                    if m.isfile():
                        with archive.extractfile(m) as stream: data[p.name+'!'+m.name]=stream.read()
                    elif m.issym() or m.islnk(): data[p.name+'!'+m.name]=('link:'+m.linkname).encode()
        elif zipfile.is_zipfile(p):
            with zipfile.ZipFile(p) as archive:
                entries=archive.infolist()
                _safe_members([dict(name=m.filename,kind='dir' if m.is_dir() else 'symlink' if (m.external_attr>>16)&0o170000==0o120000 else 'file',linkname='') for m in entries])
                if len(entries)>40000 or sum(m.file_size for m in entries)>512*1024*1024: raise ValueError('Archive inspection limit')
                data.update({p.name+'!'+m.filename:archive.read(m) for m in entries if not m.is_dir()})
        else: data[p.name]=raw
    return data


def candidate_hash(root: Path) -> str:
    value=inspect_package(root).get('input_sha256')
    if value: return value
    h=hashlib.sha256()
    for name,raw in sorted(_files(root).items()): h.update(name.encode()+b'\0'+raw)
    return h.hexdigest()


def _contracts(name, before, after):
    if not name.endswith('.py'): return [name+'::file']
    try:
        def symbols(text):
            tree=ast.parse(text); result={}
            for node in tree.body:
                if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
                    result[node.name]=ast.dump(node,include_attributes=False)
                else: result['module']=result.get('module','')+ast.dump(node,include_attributes=False)
            return result
        a,b=symbols(before),symbols(after)
        return [name+'::'+k for k in sorted(a.keys()|b.keys()) if a.get(k)!=b.get(k)]
    except SyntaxError: return [name+'::unknown']


def build_candidate_review(original_dir: Path, candidate_dir: Path, migration_evidence: dict | None = None) -> dict:
    result=dict(candidate_sha256=candidate_hash(candidate_dir),changed_files=[],risks=[],affected_contracts=[],uninspectable_files=[],original_checks_preserved=True,intent_complete=False)
    try: a,b=_files(original_dir),_files(candidate_dir)
    except (ValueError,OSError,tarfile.TarError) as exc:
        result.update(risks=['unknown_semantics'],uninspectable_files=[str(exc)],original_checks_preserved=False)
        return result
    risks=set()
    for name in sorted(a.keys()|b.keys()):
        if a.get(name)==b.get(name):continue
        result['changed_files'].append(name)
        try: before=a.get(name,b'').decode('utf-8');after=b.get(name,b'').decode('utf-8')
        except UnicodeDecodeError:
            risks.add('unknown_semantics');result['uninspectable_files'].append(name);result['affected_contracts'].append(name+'::unknown');continue
        contracts=_contracts(name,before,after)
        result['affected_contracts'].extend(contracts)
        if not contracts:continue  # formatting/comment-only Python change
        combined=before+'\n'+after
        if re.search(r'encode|decode|bytes\(|str\(|repr|__repr__',combined):risks.add('data_conversion')
        if re.search(r'global |setattr\(|sys\.modules|\w+\.\w+\s*=\s*(?:lambda|\w+)',combined):risks.add('shared_state')
        if re.search(r'thread|PyEval_SetProfile|callback|pthread|char\s*\*',combined,re.I):risks.add('execution_scope')
        if name.endswith(('.py','.c','.cpp','.cc','.h')):risks.add('api_contract')
        if name not in b or len(after.splitlines())<len(before.splitlines()):risks.add('removed_behavior')
        if name.endswith(('.spec','.patch')) or re.search(r'(?:^|/)(?:tests?/|test_)',name):risks.add('test_or_dependency')
        if not name.endswith(('.py','.c','.cpp','.cc','.h','.spec','.patch','.toml','.cfg','.txt')):risks.add('unknown_semantics')
        if name.endswith('.py'):
            try:ast.parse(after)
            except SyntaxError:risks.add('unknown_semantics')
        try:review_change(name,before,after,migration_evidence)
        except ValueError:result['original_checks_preserved']=False
    result['risks']=sorted(risks)
    return result


def bind_repair_intent(review: dict, changes: list[dict]) -> dict:
    described={c.get('file') for c in changes if isinstance(c,dict) and c.get('reason') and isinstance(c.get('affected_functions'),list) and isinstance(c.get('suggested_checks'),list)}
    missing=[name for name in review['changed_files'] if name not in described and name.split('!')[-1] not in described and name.split('!')[0] not in described]
    return {**review,'intent':changes,'intent_missing':missing,'intent_complete':not missing}
