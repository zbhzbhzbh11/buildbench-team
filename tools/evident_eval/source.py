"""Host-only verified public input extraction and Debian source export."""
import hashlib, json, os, pathlib, re, shutil, stat, subprocess, tempfile, zipfile
from .host_tools import run_tool
def sha(p):
    with pathlib.Path(p).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def save(p,v):
    p=pathlib.Path(p);p.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=p.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8',newline='\n') as f:f.write(json.dumps(v,ensure_ascii=False,indent=2)+'\n');f.flush();os.fsync(f.fileno())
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
    from .vm_mirror import apply_posix_inventory
    return apply_posix_inventory(pathlib.Path(root),result)
def command(argv,cwd,log):
    p=run_tool(argv,cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=300)
    pathlib.Path(log).write_bytes(p.stdout)
    if p.returncode:raise ValueError('source_command_failed:'+str(log))
def source_filename(name):
    if (not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~:-]*',name)
            or re.match(r'^[A-Za-z]:',name)):raise ValueError('unsafe_source_name')
    return name

def prepare_case(archive,case,root,*,website_r1=False,max_initial_log_bytes=None):
    root=pathlib.Path(root)
    if root.exists():raise ValueError('preserve_existing_workspace')
    source=root/'input/source';source.mkdir(parents=True);(root/'output').mkdir();(root/'work').mkdir()
    base=case['release']['dataset']+'/cases/'+case['platform']['direction']+'/'+case['case_id']+'/'
    with zipfile.ZipFile(archive) as z:
        checks=json.loads(z.read(base+case['paths']['source_input_checksums']))
        if checks['aggregate_sha256']!=case['integrity']['source_input_aggregate_sha256']:raise ValueError('aggregate_mismatch')
        for f in checks['files']:
            name=f['path']
            source_filename(name)
            if os.name=='nt' and ':' in name:raise ValueError('Linux_required_for_legal_POSIX_source_filename')
            data=z.read(base+case['paths']['source_input']+'/'+name)
            if len(data)!=f['bytes'] or hashlib.sha256(data).hexdigest()!=f['sha256']:raise ValueError('input_checksum_mismatch')
            (source/name).write_bytes(data)
        if website_r1:
            from .website_r1_inputs import prepare_log
            member=base+case['paths']['target_failure_log']
            if max_initial_log_bytes is not None:
                if (type(max_initial_log_bytes) is not int or max_initial_log_bytes<=0
                        or not 0<z.getinfo(member).file_size<=max_initial_log_bytes):
                    raise ValueError('original_log_exceeds_selected_Agent_limit')
            original=root/'input/original-initial-build.log'
            with z.open(member) as stream,original.open('xb') as output:
                shutil.copyfileobj(stream,output,length=1048576)
            options={} if max_initial_log_bytes is None else dict(threshold=max_initial_log_bytes)
            record=prepare_log(original,root/'input/initial-build.log',full_entry=str(archive)+'!'+member,**options)
            record['original'].pop('path')
            record['original'].update(archive_path=str(archive),archive_sha256=sha(archive),archive_member=member)
            save(root/'input/log-input.json',record)
            # Only the new decompressed scratch copy is removed. The immutable
            # archive retains the complete member, whose own SHA is above.
            original.unlink()
        else:(root/'input/initial-build.log').write_bytes(z.read(base+case['paths']['target_failure_log']))
    save(root/'input/case.json',case);dscs=list(source.glob('*.dsc'))
    if len(dscs)!=1:raise ValueError('expected_one_dsc')
    command(['dpkg-source','-x',str(dscs[0]),str(root/'work/repo')],root,root/'output/extraction.log')
    shutil.copytree(root/'work/repo',root/'original-source',symlinks=True)
    for p in (root/'input').rglob('*'):
        if p.is_file():p.chmod(0o444)
    return root
def clean_replay(workspace,dest):
    from .vm_mirror import copy_posix_inventory,mode_changes
    workspace=pathlib.Path(workspace);dest=pathlib.Path(dest)
    if dest.exists():
        r=json.loads((dest/'replay-audit.json').read_text(encoding='utf-8-sig'))
        if inventory(dest/'replay')!=inventory(workspace/'work/repo'):raise ValueError('replayed_candidate_changed')
        return r
    dest.mkdir(parents=True)
    original=workspace/'original-source';candidate=workspace/'work/repo'
    shutil.copytree(original,dest/'original',symlinks=True,ignore=shutil.ignore_patterns('.pc','.git'))
    shutil.copytree(candidate,dest/'repaired',symlinks=True,ignore=shutil.ignore_patterns('.pc','.git'))
    proven_original=copy_posix_inventory(original,dest/'original')
    proven_candidate=copy_posix_inventory(candidate,dest/'repaired')
    diff=subprocess.run(['git','-c','core.autocrlf=false','diff','--no-index','--binary','--no-ext-diff','--no-renames','--','original','repaired'],cwd=dest,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    if diff.returncode not in (0,1):raise ValueError('canonical_diff_failed')
    raw=diff.stdout.replace(b'a/original/',b'a/').replace(b'b/repaired/',b'b/');(dest/'repair.diff').write_bytes(raw)
    shutil.copytree(original,dest/'replay',symlinks=True)
    if raw:
        applied=subprocess.run(['git','-c','core.autocrlf=false','apply','--binary','--whitespace=nowarn',str(dest/'repair.diff')],cwd=dest/'replay',stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        (dest/'apply.log').write_bytes(applied.stdout)
        if applied.returncode:raise ValueError('clean_replay_failed')
    copy_posix_inventory(candidate,dest/'replay')
    if inventory(dest/'replay')!=inventory(candidate):raise ValueError('clean_replay_mismatch')
    flags=[];text=raw.decode('utf-8',errors='replace')
    if re.search(r'^\+[^+].*(?:nocheck|DEB_BUILD_PROFILES.*notest|ctest.*--exclude|pytest.*--ignore)',text,re.M):flags.append('possible_test_bypass')
    if re.search(r'^\+[^+].*(?:override_dh_auto_test|Architecture:|ignore.*test|skip.*test)',text,re.M):flags.append('test_or_architecture_change_requires_review')
    modes=mode_changes(inventory(original),inventory(candidate)) if proven_original and proven_candidate else []
    r={'verified':True,'diff':str(dest/'repair.diff'),'diff_sha256':sha(dest/'repair.diff'),'net_modified':bool(raw) or bool(modes),'review_flags':flags}
    if proven_original or proven_candidate:r.update(posix_mode_changes=modes,posix_mode_replay='verified_guest_inventory')
    save(dest/'replay-audit.json',r);return r
def export_worktree(workspace,dest):
    workspace=pathlib.Path(workspace);dest=pathlib.Path(dest)
    if dest.exists():raise ValueError('preserve_existing_export')
    dest.mkdir(parents=True);tree=workspace/'work/repo';before=inventory(tree)
    shutil.copytree(tree,dest/'repo',symlinks=True)
    modes=workspace/'.evident-source-modes.json'
    if modes.is_file():shutil.copyfile(modes,dest/modes.name)
    for p in (workspace/'input/source').glob('*orig*.tar.*'):shutil.copy2(p,dest/p.name)
    fmt=tree/'debian/source/format';quilt=fmt.is_file() and fmt.read_text(encoding='utf-8-sig').strip()=='3.0 (quilt)'
    argv=['dpkg-source']+(['--auto-commit'] if quilt else [])+['-b','repo']
    command(argv,dest,dest/'source-build.log');dscs=list(dest.glob('*.dsc'))
    if len(dscs)!=1:raise ValueError('expected_one_export_dsc')
    dsc=dscs[0];text=dsc.read_text(encoding='utf-8-sig');case=json.loads((workspace/'input/case.json').read_text(encoding='utf-8-sig'))
    identity={f:re.search('^'+f+r':\s*(.+)$',text,re.M)[1].strip() for f in ('Source','Version')}
    if identity!={'Source':case['package']['name'],'Version':case['package']['version']}:raise ValueError('package_identity_changed')
    refs=[];reading=False
    for line in text.splitlines():
        if line=='Checksums-Sha256:':reading=True;continue
        if reading and not line.startswith(' '):break
        if reading:
            digest,size,name=line.split()
            source_filename(name)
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
        p=tree/'debian/patches/series';old=p.read_text(encoding='utf-8-sig') if p.is_file() else ''
        new=(dest/'roundtrip/debian/patches/series').read_text(encoding='utf-8-sig')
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
        audit=json.loads(audit_path.read_text(encoding='utf-8-sig'))
        if audit.get('status')!='verified' or audit.get('source_origin')!='original':raise ValueError('original_export_audit_invalid')
        expected=hashlib.sha256(json.dumps(inventory(workspace/'original-source'),sort_keys=True).encode()).hexdigest()
        dsc=pathlib.Path(audit.get('dsc',''))
        if audit.get('candidate_hash')!=expected or dsc.parent.resolve()!=dest.resolve() or not dsc.is_file() or sha(dsc)!=audit.get('dsc_sha256'):
            raise ValueError('original_export_artifact_changed')
        for ref in audit.get('source_files',[]):
            name=ref.get('name','')
            source_filename(name)
            p=dest/name
            if not p.is_file() or p.is_symlink() or p.stat().st_size!=ref.get('bytes') or sha(p)!=ref.get('sha256'):
                raise ValueError('original_export_artifact_changed')
        return audit
    dest.mkdir(parents=True)
    source=workspace/'input/source';dscs=list(source.glob('*.dsc'))
    if len(dscs)!=1:raise ValueError('expected_one_original_dsc')
    dsc=dscs[0];shutil.copy2(dsc,dest/dsc.name);text=dsc.read_text(encoding='utf-8-sig')
    identity={f:re.search('^'+f+r':\s*(.+)$',text,re.M)[1].strip() for f in ('Source','Version')}
    case=json.loads((workspace/'input/case.json').read_text(encoding='utf-8-sig'))
    if identity!={'Source':case['package']['name'],'Version':case['package']['version']}:raise ValueError('original_package_identity_changed')
    refs=[];reading=False
    for line in text.splitlines():
        if line=='Checksums-Sha256:':reading=True;continue
        if reading and not line.startswith(' '):break
        if reading:
            digest,size,name=line.split()
            source_filename(name)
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

def make_bundle(exports,target,suite_id='development-recommended-v1',*,portable_source_files=False):
    target=pathlib.Path(target)
    if target.exists():raise ValueError('preserve_existing_bundle')
    manifest={'schema_version':'0.1','suite_id':suite_id,'cases':[]};ids=set()
    target.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(target,'x',zipfile.ZIP_DEFLATED) as z:
        for cid,audit in exports:
            if cid in ids or audit['status']!='verified':raise ValueError('bundle_invalid_case')
            ids.add(cid);worktree='cases/'+cid+'/worktree';manifest['cases'].append({'case_id':cid,'worktree':worktree})
            dsc=pathlib.Path(audit['dsc'])
            for p in [dsc,*[dsc.parent/f['name'] for f in audit['source_files']]]:
                name=worktree+'/input/'+p.name
                if portable_source_files:
                    if p.is_symlink() or not p.is_file():raise ValueError('bundle_source_regular_file_required')
                    attachment=next((f for f in audit['source_files'] if f['name']==p.name),None)
                    expected_size=attachment['bytes'] if attachment else p.stat().st_size
                    expected_hash=attachment['sha256'] if attachment else audit['dsc_sha256']
                    digest=hashlib.sha256();size=0
                    entry=zipfile.ZipInfo(name);entry.create_system=3
                    entry.external_attr=0o100644<<16;entry.compress_type=zipfile.ZIP_DEFLATED
                    with p.open('rb') as source,z.open(entry,'w',force_zip64=expected_size>=zipfile.ZIP64_LIMIT) as output:
                        for block in iter(lambda:source.read(1024*1024),b''):
                            digest.update(block);size+=len(block);output.write(block)
                    if size!=expected_size or digest.hexdigest()!=expected_hash:
                        raise ValueError('bundle_source_changed_during_pack')
                else:z.write(p,name)
        z.writestr('manifest.json',json.dumps(manifest,indent=2)+'\n')
    with zipfile.ZipFile(target) as z:
        if z.testzip() is not None:raise ValueError('corrupt_bundle')
        if len(json.loads(z.read('manifest.json'))['cases'])!=len(exports):raise ValueError('bundle_case_count')
    return {'path':str(target),'sha256':sha(target),'bytes':target.stat().st_size,'case_ids':sorted(ids)}
