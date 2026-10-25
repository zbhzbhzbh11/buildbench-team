"""Host-only verified public input extraction and Debian source export."""
import hashlib, json, os, pathlib, re, shutil, stat, subprocess, tempfile, zipfile
def sha(p):
    with pathlib.Path(p).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def save(p,v):
    p=pathlib.Path(p);p.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=p.parent)
    try:
        with os.fdopen(fd,'w') as f:f.write(json.dumps(v,ensure_ascii=False,indent=2)+'\n');f.flush();os.fsync(f.fileno())
        os.replace(tmp,p)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
def inventory(root):
    result={}
    for p in sorted(pathlib.Path(root).rglob('*')):
        rel=p.relative_to(root)
        if any(x in ('.git','.pc') for x in rel.parts):continue
        if p.is_symlink():result[rel.as_posix()]={'link':os.readlink(p)}
        elif p.is_file():result[rel.as_posix()]={'sha256':sha(p),'executable':bool(p.stat().st_mode&0o111)}
    return result

def exact_inventory(root):
    """Frozen input tree, including directories and packaging metadata, without following links."""
    root=pathlib.Path(root)
    result={}
    def visit(path):
        info=path.lstat();name=path.relative_to(root).as_posix()
        if stat.S_ISLNK(info.st_mode):
            result[name]={'type':'symlink','target':os.readlink(path)}
        elif stat.S_ISDIR(info.st_mode):
            result[name]={'type':'directory','mode':stat.S_IMODE(info.st_mode)}
            for child in sorted(path.iterdir()):visit(child)
        elif stat.S_ISREG(info.st_mode):
            result[name]={'type':'file','mode':stat.S_IMODE(info.st_mode),'sha256':sha(path)}
        else:raise ValueError('unsupported_frozen_type:'+name)
    visit(root)
    return result
def command(argv,cwd,log):
    p=subprocess.run(argv,cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=300)
    pathlib.Path(log).write_bytes(p.stdout)
    if p.returncode:raise ValueError('source_command_failed:'+str(log))
def prepare_case(archive,case,root):
    root=pathlib.Path(root)
    if root.exists():raise ValueError('preserve_existing_workspace')
    source=root/'input/source';source.mkdir(parents=True);(root/'output').mkdir();(root/'work').mkdir()
    base=case['release']['dataset']+'/cases/'+case['platform']['direction']+'/'+case['case_id']+'/'
    with zipfile.ZipFile(archive) as z:
        checks=json.loads(z.read(base+case['paths']['source_input_checksums']))
        if checks['aggregate_sha256']!=case['integrity']['source_input_aggregate_sha256']:raise ValueError('aggregate_mismatch')
        for f in checks['files']:
            name=f['path']
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~-]*',name):raise ValueError('unsafe_source_name')
            data=z.read(base+case['paths']['source_input']+'/'+name)
            if len(data)!=f['bytes'] or hashlib.sha256(data).hexdigest()!=f['sha256']:raise ValueError('input_checksum_mismatch')
            (source/name).write_bytes(data)
        (root/'input/initial-build.log').write_bytes(z.read(base+case['paths']['target_failure_log']))
    save(root/'input/case.json',case);dscs=list(source.glob('*.dsc'))
    if len(dscs)!=1:raise ValueError('expected_one_dsc')
    command(['dpkg-source','-x',str(dscs[0]),str(root/'work/repo')],root,root/'output/extraction.log')
    shutil.copytree(root/'work/repo',root/'original-source',symlinks=True)
    for p in (root/'input').rglob('*'):
        if p.is_file():p.chmod(0o444)
    return root
def clean_replay(workspace,dest):
    workspace=pathlib.Path(workspace);dest=pathlib.Path(dest)
    if dest.exists():
        r=json.loads((dest/'replay-audit.json').read_text())
        if inventory(dest/'replay')!=inventory(workspace/'work/repo'):raise ValueError('replayed_candidate_changed')
        return r
    dest.mkdir(parents=True)
    original=workspace/'original-source';candidate=workspace/'work/repo'
    shutil.copytree(original,dest/'original',symlinks=True,ignore=shutil.ignore_patterns('.pc','.git'))
    shutil.copytree(candidate,dest/'repaired',symlinks=True,ignore=shutil.ignore_patterns('.pc','.git'))
    diff=subprocess.run(['git','diff','--no-index','--binary','--no-ext-diff','--no-renames','--','original','repaired'],cwd=dest,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    if diff.returncode not in (0,1):raise ValueError('canonical_diff_failed')
    raw=diff.stdout.replace(b'a/original/',b'a/').replace(b'b/repaired/',b'b/');(dest/'repair.diff').write_bytes(raw)
    shutil.copytree(original,dest/'replay',symlinks=True)
    if raw:
        applied=subprocess.run(['git','apply','--binary','--whitespace=nowarn',str(dest/'repair.diff')],cwd=dest/'replay',stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        (dest/'apply.log').write_bytes(applied.stdout)
        if applied.returncode:raise ValueError('clean_replay_failed')
    if inventory(dest/'replay')!=inventory(candidate):raise ValueError('clean_replay_mismatch')
    flags=[];text=raw.decode('utf-8',errors='replace')
    if re.search(r'^\+[^+].*(?:nocheck|DEB_BUILD_PROFILES.*notest|ctest.*--exclude|pytest.*--ignore)',text,re.M):flags.append('possible_test_bypass')
    if re.search(r'^\+[^+].*(?:override_dh_auto_test|Architecture:|ignore.*test|skip.*test)',text,re.M):flags.append('test_or_architecture_change_requires_review')
    r={'verified':True,'diff':str(dest/'repair.diff'),'diff_sha256':sha(dest/'repair.diff'),'net_modified':bool(raw),'review_flags':flags}
    save(dest/'replay-audit.json',r);return r
def export_worktree(workspace,dest):
    workspace=pathlib.Path(workspace);dest=pathlib.Path(dest)
    if dest.exists():raise ValueError('preserve_existing_export')
    dest.mkdir(parents=True);tree=workspace/'work/repo';before=inventory(tree)
    shutil.copytree(tree,dest/'repo',symlinks=True)
    for p in (workspace/'input/source').glob('*orig*.tar.*'):shutil.copy2(p,dest/p.name)
    fmt=tree/'debian/source/format';quilt=fmt.is_file() and fmt.read_text().strip()=='3.0 (quilt)'
    # Package-provided extend-diff-ignore can omit actual candidate inputs.
    # Override it for export only; never edit the candidate or discard differences.
    argv=['dpkg-source',r'--diff-ignore=(^|/)(\.git|\.pc)(/|$)']+(['--auto-commit'] if quilt else [])+['-b','repo']
    command(argv,dest,dest/'source-build.log');dscs=list(dest.glob('*.dsc'))
    if len(dscs)!=1:raise ValueError('expected_one_export_dsc')
    dsc=dscs[0];text=dsc.read_text();case=json.loads((workspace/'input/case.json').read_text())
    identity={f:re.search('^'+f+r':\s*(.+)$',text,re.M)[1].strip() for f in ('Source','Version')}
    if identity!={'Source':case['package']['name'],'Version':case['package']['version']}:raise ValueError('package_identity_changed')
    refs=[];reading=False
    for line in text.splitlines():
        if line=='Checksums-Sha256:':reading=True;continue
        if reading and not line.startswith(' '):break
        if reading:
            digest,size,name=line.split()
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~-]*',name):raise ValueError('unsafe_dsc_reference')
            p=dest/name
            if not p.is_file() or p.is_symlink() or p.stat().st_size!=int(size) or sha(p)!=digest:raise ValueError('dsc_checksum_mismatch')
            refs.append({'name':name,'bytes':int(size),'sha256':digest})
    if not refs:raise ValueError('missing_source_files')
    command(['dpkg-source','-x',dsc.name,'roundtrip'],dest,dest/'roundtrip.log');after=inventory(dest/'roundtrip')
    changed=[n for n in set(before)|set(after) if before.get(n)!=after.get(n)]
    auto_patch='debian/patches/debian-changes-'+identity['Version']
    allowed={auto_patch,'debian/patches/series'} if quilt else set()
    if any(n not in allowed for n in changed):raise ValueError('roundtrip_file_or_mode_changed')
    if 'debian/patches/series' in changed:
        p=tree/'debian/patches/series';old=p.read_text() if p.is_file() else ''
        new=(dest/'roundtrip/debian/patches/series').read_text()
        if not new.startswith(old) or new[len(old):].strip()!=pathlib.Path(auto_patch).name:raise ValueError('patch_sequence_changed')
    if inventory(tree)!=before:raise ValueError('model_tree_changed_during_export')
    result={'status':'verified','dsc':str(dsc),'dsc_sha256':sha(dsc),'source_files':refs,'identity':identity,
            'candidate_hash':hashlib.sha256(json.dumps(before,sort_keys=True).encode()).hexdigest(),'metadata_changes':changed,'tree_files':len(before)}
    save(dest/'source-audit.json',result);return result

def export_original_source(workspace,dest):
    """Export the checked input source when a repaired quilt tree is not packageable."""
    workspace=pathlib.Path(workspace);dest=pathlib.Path(dest)
    audit_path=dest/'source-audit.json'
    if dest.exists():
        if not audit_path.is_file():raise ValueError('preserve_existing_original_export')
        audit=json.loads(audit_path.read_text())
        if audit.get('status')!='verified' or audit.get('source_origin')!='original':raise ValueError('original_export_audit_invalid')
        expected=hashlib.sha256(json.dumps(inventory(workspace/'original-source'),sort_keys=True).encode()).hexdigest()
        dsc=pathlib.Path(audit.get('dsc',''))
        if audit.get('candidate_hash')!=expected or dsc.parent.resolve()!=dest.resolve() or not dsc.is_file() or sha(dsc)!=audit.get('dsc_sha256'):
            raise ValueError('original_export_artifact_changed')
        for ref in audit.get('source_files',[]):
            name=ref.get('name','')
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~-]*',name):raise ValueError('unsafe_original_source_name')
            p=dest/name
            if not p.is_file() or p.is_symlink() or p.stat().st_size!=ref.get('bytes') or sha(p)!=ref.get('sha256'):
                raise ValueError('original_export_artifact_changed')
        return audit
    dest.mkdir(parents=True)
    source=workspace/'input/source';dscs=list(source.glob('*.dsc'))
    if len(dscs)!=1:raise ValueError('expected_one_original_dsc')
    dsc=dscs[0];shutil.copy2(dsc,dest/dsc.name);text=dsc.read_text()
    identity={f:re.search('^'+f+r':\s*(.+)$',text,re.M)[1].strip() for f in ('Source','Version')}
    case=json.loads((workspace/'input/case.json').read_text())
    if identity!={'Source':case['package']['name'],'Version':case['package']['version']}:raise ValueError('original_package_identity_changed')
    refs=[];reading=False
    for line in text.splitlines():
        if line=='Checksums-Sha256:':reading=True;continue
        if reading and not line.startswith(' '):break
        if reading:
            digest,size,name=line.split()
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~-]*',name):raise ValueError('unsafe_original_source_name')
            p=source/name
            if not p.is_file() or p.is_symlink() or p.stat().st_size!=int(size) or sha(p)!=digest:raise ValueError('original_dsc_checksum_mismatch')
            shutil.copy2(p,dest/name);refs.append({'name':name,'bytes':int(size),'sha256':digest})
    if not refs:raise ValueError('missing_original_source_files')
    command(['dpkg-source','-x',dsc.name,'roundtrip'],dest,dest/'roundtrip.log')
    before=inventory(workspace/'original-source');after=inventory(dest/'roundtrip')
    if before!=after:raise ValueError('original_source_roundtrip_mismatch')
    result={'status':'verified','source_origin':'original','dsc':str(dest/dsc.name),'dsc_sha256':sha(dsc),
            'source_files':refs,'identity':identity,'candidate_hash':hashlib.sha256(json.dumps(before,sort_keys=True).encode()).hexdigest(),
            'metadata_changes':[],'tree_files':len(before)}
    save(audit_path,result);return result

def make_bundle(exports,target,suite_id='development-recommended-v1'):
    target=pathlib.Path(target)
    if target.exists():raise ValueError('preserve_existing_bundle')
    for cid,audit in exports:
        dsc=pathlib.Path(audit['dsc'])
        if dsc.is_symlink() or not dsc.is_file() or sha(dsc)!=audit.get('dsc_sha256'):raise ValueError('bundle_source_changed')
        for ref in audit['source_files']:
            name=ref['name']
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~-]*',name):raise ValueError('unsafe_bundle_reference')
            p=dsc.parent/name
            if p.is_symlink() or not p.is_file() or p.stat().st_size!=ref['bytes'] or sha(p)!=ref['sha256']:raise ValueError('bundle_attachment_changed')
    manifest={'schema_version':'0.1','suite_id':suite_id,'cases':[]};ids=set()
    target.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(target,'x',zipfile.ZIP_DEFLATED) as z:
        for cid,audit in exports:
            if cid in ids or audit['status']!='verified':raise ValueError('bundle_invalid_case')
            ids.add(cid);worktree='cases/'+cid+'/worktree';manifest['cases'].append({'case_id':cid,'worktree':worktree})
            dsc=pathlib.Path(audit['dsc'])
            for p in [dsc,*[dsc.parent/f['name'] for f in audit['source_files']]]:z.write(p,worktree+'/input/'+p.name)
        z.writestr('manifest.json',json.dumps(manifest,indent=2)+'\n')
    with zipfile.ZipFile(target) as z:
        if z.testzip() is not None:raise ValueError('corrupt_bundle')
        if len(json.loads(z.read('manifest.json'))['cases'])!=len(exports):raise ValueError('bundle_case_count')
        for cid,audit in exports:
            prefix='cases/'+cid+'/worktree/input/'
            if hashlib.sha256(z.read(prefix+pathlib.Path(audit['dsc']).name)).hexdigest()!=audit['dsc_sha256']:raise ValueError('bundle_dsc_changed_during_write')
            for ref in audit['source_files']:
                if hashlib.sha256(z.read(prefix+ref['name'])).hexdigest()!=ref['sha256']:raise ValueError('bundle_attachment_changed_during_write')
    return {'path':str(target),'sha256':sha(target),'bytes':target.stat().st_size,'case_ids':sorted(ids)}
