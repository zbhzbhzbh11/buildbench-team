"""Runner-only source delivery preserving every legal source-tree member.

Origin: generic_hosted/native.py::export_candidate, frozen source SHA256
d94b208f74709e286d86d6fd0a6613fa1e0d760a51c200bbeb06bcaefd452bba.
The original identity, path, immutable-input, quilt, DSC, roundtrip, source
stability and independent tar verification rules below are retained. This is
not Agent code and never invokes an Agent, model or target package build.

Rule v1 changes only source packing: a proved nonmatching explicit tar-ignore
literal replaces dpkg-source's default exclusions. Command records sit beside,
and are not added to, the original candidate archive/receipt schema.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tarfile

SOURCE_NATIVE_SHA256='d94b208f74709e286d86d6fd0a6613fa1e0d760a51c200bbeb06bcaefd452bba'
RULE_VERSION='buildbench-runner-sourcepack-preserve-metadata-v1'
TAR_IGNORE_PATTERN='__buildbench_no_tar_exclusions__'


def _nonmatching_pattern(before):
    # GNU tar's slash-free literal can match a basename at any depth; a matched
    # directory would also exclude its descendants. Check every component, not
    # just complete relative filenames. The prefix plus decimal suffix contains
    # no glob/slash syntax. A finite tree cannot occupy all numbered literals;
    # choose the first free one deterministically without restricting filenames.
    components={part for name in before for part in name.split('/')}
    suffix=0
    while True:
        candidate=TAR_IGNORE_PATTERN+(str(suffix) if suffix else '')
        if candidate not in components:
            return candidate
        suffix+=1


def _command_record(native,path,argv,cwd):
    native._save(path,dict(schema='buildbench-runner-sourcepack-command-v1',
        rule_version=RULE_VERSION,native_source_sha256=SOURCE_NATIVE_SHA256,
        argv=list(argv),cwd=str(cwd),Agent_executed=False,model_calls=0,target_builds=0))


def export_candidate(native,workspace,target,case_record):
    """Repack the actual edited source and verify exact DSC delivery fidelity."""
    if os.name!='posix':
        raise ValueError('native_POSIX_required_use_isolated_Linux_workspace')
    native_path=Path(native.__file__)
    if hashlib.sha256(native_path.read_bytes()).hexdigest()!=SOURCE_NATIVE_SHA256:
        raise ValueError('sourcepack_frozen_native_source_changed')
    workspace=native._plain(workspace);target=native._new(target)
    source=workspace/'work/repo/input'
    if target.is_relative_to(workspace) or workspace.is_relative_to(target):
        raise ValueError('export_workspace_overlap')
    baseline=json.loads(native._plain(workspace/'output/native-baseline.json').read_text())
    prepared=baseline['preparation']
    if case_record['case_id']!=prepared['case_id']:
        raise ValueError('candidate_case_identity_mismatch')
    if native._sha(workspace/'work/repo/manifest.json')!=prepared['manifest_sha256']:
        raise ValueError('workspace_manifest_changed')
    if set(p.name for p in (workspace/'work/repo').iterdir())!={'input','manifest.json'}:
        raise ValueError('candidate_outside_patch_policy')
    for name,digest in baseline['immutable_inputs'].items():
        if native._sha(workspace/name)!=digest:
            raise ValueError('immutable_input_changed')
    before=native.tree_state(source)
    changed=sorted('input/'+name for name in baseline['source'].keys()|before.keys()
        if baseline['source'].get(name)!=before.get(name))
    if any(name=='input/.pc' or name.startswith('input/.pc/') for name in changed):
        raise ValueError('candidate_quilt_bookkeeping_is_not_delivered_source')
    pattern=_nonmatching_pattern(before)
    target.mkdir(parents=True)
    package_root=target/'source-package';package_root.mkdir()
    shutil.copytree(source,package_root/'repo',symlinks=True)
    for original in (workspace/'input/source').glob('*orig*.tar.*'):
        shutil.copy2(native._plain(original),package_root/original.name)
    fmt=source/'debian/source/format'
    quilt=fmt.is_file() and native._plain(fmt).read_text().strip()=='3.0 (quilt)'
    build=['dpkg-source']+(['--auto-commit'] if quilt else [])+['--tar-ignore='+pattern,'-b','repo']
    _command_record(native,target/'sourcepack-build-command.json',build,package_root)
    native._command(build,package_root,package_root/'source-build.log')
    case=json.loads((workspace/'input/case.json').read_text())
    dsc,refs=native._dsc(package_root,case)
    extract=['dpkg-source','-x','--',str(dsc),str(package_root/'roundtrip')]
    _command_record(native,target/'sourcepack-extract-command.json',extract,package_root)
    native._command(extract,package_root,package_root/'roundtrip.log')
    after=native.tree_state(package_root/'roundtrip')
    a=native._content_state(before);b=native._content_state(after)
    different=sorted(name for name in a.keys()|b.keys() if a.get(name)!=b.get(name))
    auto='debian/patches/debian-changes-'+case['package']['version']
    allowed={auto,'debian/patches/series','debian/patches'} if quilt else set()
    if any(name not in allowed for name in different):
        raise ValueError('candidate_source_roundtrip_bytes_modes_or_links_changed:'+','.join(different[:5]))
    if 'debian/patches/series' in different:
        old=(source/'debian/patches/series').read_text() if (source/'debian/patches/series').is_file() else ''
        new=(package_root/'roundtrip/debian/patches/series').read_text()
        if not new.startswith(old) or new[len(old):].strip()!=Path(auto).name:
            raise ValueError('candidate_patch_sequence_changed')
    if any(path[6:] in different for path in changed):
        raise ValueError('intended_candidate_change_not_preserved')
    if native.tree_state(source)!=before:
        raise ValueError('candidate_changed_during_export')
    archive=target/'candidate.tar'
    with tarfile.open(archive,'x',dereference=False) as bundle:
        bundle.add(workspace/'work/repo/manifest.json',arcname='manifest.json',recursive=False)
        bundle.add(source,arcname='input',recursive=False)
        for name in before:
            bundle.add(source/name,arcname='input/'+name,recursive=False)
    native.inspect_tar(archive,allow_identical_duplicates=False)
    # Preserve the independent verification against bytes/modes/links rather
    # than trusting tar.add or accepting a roundtrip-only original fallback.
    with tarfile.open(archive) as bundle:
        for name,row in before.items():
            item=bundle.getmember('input/'+name)
            if item.mode!=row['mode'] or (row['kind']=='symlink' and item.linkname!=row['link']):
                raise ValueError('candidate_archive_mode_or_link_mismatch')
            if row['kind']=='file' and hashlib.file_digest(bundle.extractfile(item),'sha256').hexdigest()!=row['sha256']:
                raise ValueError('candidate_archive_bytes_mismatch')
    delivery=dict(status='verified',source_origin='candidate',dsc=str(dsc),dsc_sha256=native._sha(dsc),
        source_files=refs,identity={'Source':case['package']['name'],'Version':case['package']['version']},
        candidate_hash=native._digest(before),metadata_changes=different,tree_files=len(before))
    result=dict(status='exported',case_id=case['case_id'],archive_path=str(archive),archive_sha256=native._sha(archive),
        source_tree_sha256=native._digest(before),changed_paths=changed,manifest_sha256=prepared['manifest_sha256'],
        source_package={'delivery':delivery},source_origin='candidate',target_builds=0)
    native._save(target/'candidate-receipt.json',result)
    return result
