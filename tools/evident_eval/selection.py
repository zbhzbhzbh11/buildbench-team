"""Read a pinned 30-Case selection without conflating the two source datasets."""
import collections
import contextlib
import hashlib
import json
import pathlib
import re
import zipfile
from .environment_alignment import local_path
from .source import sha

DATASETS={'official_fixed24':'buildbench-development-cases-v0.1','local_riscv6':'buildbench-local-failures-v0.1'}
DIRECTIONS={'aarch64-to-x86_64':12,'x86_64-to-aarch64':12,'x86_64-to-riscv64':6}


def load_fixed30(path,expected_sha256,dataset_root):
    path=pathlib.Path(path)
    if path.is_symlink() or sha(path)!=expected_sha256:raise ValueError('selection_sha256_mismatch')
    document=json.loads(path.read_text());entries=document['cases']
    if document.get('case_count')!=30 or len(entries)!=30:raise ValueError('selection_count')
    ids=[entry['case_id'] for entry in entries]
    if len(set(ids))!=30 or any(not re.fullmatch(r'[a-z0-9][a-z0-9_-]*',cid) for cid in ids):raise ValueError('selection_ids')
    if collections.Counter(entry['group'] for entry in entries)!={'official_fixed24':24,'local_riscv6':6}:raise ValueError('selection_groups')
    if collections.Counter(entry['platform']['direction'] for entry in entries)!=DIRECTIONS:raise ValueError('selection_directions')
    refs={}
    for ref in document['source_references']:
        if ref['dataset'] in refs:raise ValueError('duplicate_dataset_reference')
        refs[ref['dataset']]=ref
    rows=[]
    with contextlib.ExitStack() as stack:
        archives={}
        for dataset in DATASETS.values():
            ref=refs[dataset];archive=local_path(ref['archive_path'])
            if archive.is_symlink() or not archive.resolve().is_relative_to(pathlib.Path(dataset_root).resolve()):raise ValueError('archive_outside_dataset_root')
            if sha(archive)!=ref['archive_sha256']:raise ValueError('archive_sha256_mismatch')
            archives[dataset]=(archive,stack.enter_context(zipfile.ZipFile(archive)))
        for entry in entries:
            dataset=entry['dataset'];group=entry['group'];platform=entry['platform']
            if dataset!=DATASETS[group]:raise ValueError('selection_dataset_mismatch')
            if platform['direction']!=platform['source_arch']+'-to-'+platform['target_arch']:raise ValueError('selection_direction_mismatch')
            if (platform['target_arch']=='riscv64')!=(group=='local_riscv6'):raise ValueError('selection_riscv_group_mismatch')
            archive,z=archives[dataset];base=dataset+'/cases/'+platform['direction']+'/'+entry['case_id']+'/'
            case=json.loads(z.read(base+'case.json'))
            if any(case.get(key)!=entry[key] for key in ['case_id','package','platform']):raise ValueError('selected_case_identity_mismatch')
            if case['release']['dataset']!=dataset:raise ValueError('case_dataset_mismatch')
            checks=json.loads(z.read(base+case['paths']['source_input_checksums']))
            expected=entry['source_input_aggregate_sha256']
            if case['integrity']['source_input_aggregate_sha256']!=expected or checks['aggregate_sha256']!=expected:raise ValueError('selected_source_identity_mismatch')
            if hashlib.sha256(z.read(base+case['paths']['target_failure_log'])).hexdigest()!=entry['target_failure_log_sha256']:raise ValueError('selected_log_identity_mismatch')
            rows.append({'group':group,'archive':str(archive),'archive_sha256':refs[dataset]['archive_sha256'],'case':case})
    return rows
