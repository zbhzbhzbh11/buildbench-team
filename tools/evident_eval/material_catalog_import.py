"""Read-only adapter for material-task v1 catalogs. No execution authority."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import tarfile

from . import case_catalog as c
from .case_batch import once,ref


def _references(value):
    if isinstance(value,dict):
        if isinstance(value.get('path'),str) and value.get('sha256') and type(value.get('bytes')) is int:
            yield value
        for item in value.values():yield from _references(item)
    elif isinstance(value,list):
        for item in value:yield from _references(item)


def _source(row,roots,cache):
    source=row['source'];archive=c.check_ref(source['original_source_archive'],roots,cache)
    expected={item['tar_member']:item for item in source['files']}
    c.need(len(expected)==len(source['files']) and bool(expected),'material_source_member_set_invalid')
    payloads={};seen=set()
    with tarfile.open(archive,'r:') as stream:
        for member in stream:
            if member.isdir() and member.name.rstrip('/')=='input':continue
            # Debian names containing ':' stay in the portable tar. Nothing is
            # extracted on Windows. POSIX filenames are checked as data here.
            name=member.name
            c.need(name.startswith('input/') and len(name.split('/'))==2 and '\\' not in name
                 and PurePosixPath(name).name not in ('.','..') and '\x00' not in name,
                   'material_unsafe_source_member')
            c.need(member.isfile() and name in expected and name not in seen,'material_source_member_mismatch')
            seen.add(name);item=expected[name]
            with stream.extractfile(member) as content:
                if name.endswith('.dsc'):
                    data=content.read();actual=hashlib.sha256(data).hexdigest();payloads[name]=data
                else:actual=hashlib.file_digest(content,'sha256').hexdigest()
            c.need(member.size==item['bytes'] and actual==item['sha256']==item['official_sha256'],
                   'material_source_member_identity_mismatch')
    c.need(seen==set(expected) and len(payloads)==1,'material_source_set_or_DSC_missing')
    dsc=next(iter(payloads.values())).decode('utf-8')
    section=re.search(r'(?m)^Checksums-Sha256:[ \t]*\r?\n((?:[ \t][^\n]*\n?)+)',dsc)
    c.need(section is not None,'material_DSC_checksums_missing')
    for line in section[1].splitlines():
        parts=line.split();c.need(len(parts)==3,'material_DSC_checksum_invalid')
        digest,size,name=parts;entry=expected.get('input/'+name)
        c.need(entry and entry['sha256']==digest and entry['bytes']==int(size),'material_DSC_attachment_mismatch')


def inspect_materials(path,workspace,*,variants=None):
    path=c.plain(Path(path).absolute());workspace=c.plain(Path(workspace).absolute())
    c.need(path.resolve().is_relative_to(workspace.resolve()),'material_catalog_outside_workspace')
    before=c.sha(path);catalog=c.read(path)
    c.need(catalog.get('schema')=='buildbench.material-case-catalog.v1'
         and catalog.get('schema_version')=='1.0.0','unknown_material_catalog_schema')
    rows=catalog.get('cases',[]);ids=[row['case_id'] for row in rows]
    c.need(rows and len(set(ids))==len(ids) and catalog.get('summary',{}).get('case_count')==len(rows),
           'material_fixed_case_set_invalid')
    result=dict(schema='buildbench-material-import-check-v1',input=ref(path),input_sha256=before,
        publication_state=catalog.get('publication_state'),cases=[],files_hashed=0,
        execution_started=False,runner_execution_admitted=0,real_environment_validated=0)
    if catalog.get('publication_state')!='final':
        result.update(status='awaiting_final_catalog',reason='working_publication_is_not_a_frozen_input',
            cases=[dict(case_id=cid,status='pending_final_input',runner_execution_admitted=False) for cid in ids])
        return result
    cache={};variants=variants or {};roots=[str(workspace)]
    for row in rows:
        entry=dict(case_id=row['case_id'],declared_material_status=row.get('material_status'),
            status='material_references_checked',runner_execution_admitted=False,missing_dependencies=None,
            reasons=[],uncertainties=['Native source-tree identity, route policy, CPU/QEMU and execution qualification remain separate.'])
        try:
            c.need(row.get('schema')=='buildbench.material-case.v1' and row.get('schema_version')=='1.0.0',
                   'unknown_material_case_schema')
            case_dir=c.plain(row['case_directory']);c.need(case_dir.resolve().is_relative_to(path.parent.resolve()),'material_case_outside_catalog')
            c.need(row.get('target_architecture') in ('aarch64','x86_64'),'unsupported_material_target_architecture')
            for item in _references(row):
                if item.get('expected_sha256') is not None:
                    c.need(item['sha256']==item['expected_sha256'],'published_material_identity_mismatch')
                c.check_ref(item,roots,cache)
            _source(row,roots,cache)
            metadata=c.read(row['source']['public_case_metadata']['path'])
            c.need(metadata.get('case_id')==row['case_id'] and metadata.get('platform',{}).get('target_arch')==row['target_architecture'],
                   'public_Case_identity_mismatch')
            inventory=c.read(row['dependency_lock']['inventory']['path'])
            c.need(inventory.get('case_id')==row['case_id'] and isinstance(inventory.get('files'),list)
                 and inventory.get('count')==len(inventory['files']),'dependency_inventory_identity_mismatch')
            missing=0;present=0
            for dependency in inventory['files']:
                location=dependency.get('absolute_path')
                if not location:
                    missing+=1;continue
                checked=dict(path=location,bytes=dependency['bytes'],sha256=dependency['sha256'])
                c.check_ref(checked,roots,cache);present+=1
            entry.update(missing_dependencies=missing,verified_dependency_references=present,source_archive_checked=True)
            chosen=variants.get(row['case_id'])
            available=row.get('runner_handoff',{}).get('material_variants',[])
            entry['material_variants']=[variant['variant_id'] for variant in available]
            if chosen is not None:
                matches=[variant for variant in available if variant['variant_id']==chosen]
                c.need(len(matches)==1,'selected_material_variant_missing')
                entry['selected_variant']=chosen
            else:entry['reasons'].append('explicit_material_variant_not_selected')
            if missing:
                entry['status']='blocked_materials';entry['reasons'].append('exact_dependency_files_missing')
            elif row.get('gaps'):
                entry['status']='blocked_materials';entry['reasons'].extend(gap.get('code','unknown_material_gap') for gap in row['gaps'])
            else:
                entry['status']='configuration_references_checked_execution_blocked'
            entry['reasons'].append('trusted_Runner_policy_and_native_staging_not_supplied_by_material_catalog')
        except (ValueError,OSError,KeyError,TypeError,tarfile.TarError) as error:
            entry.update(status='identity_unverified');entry['reasons'].append(str(error))
        result['cases'].append(entry)
    c.need(c.sha(path)==before,'material_catalog_changed_during_read_only_import')
    result.update(status='read_only_import_checked',files_hashed=len(cache),
        counts={status:sum(row['status']==status for row in result['cases']) for status in {row['status'] for row in result['cases']}})
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('catalog');parser.add_argument('--workspace',required=True)
    parser.add_argument('--out',required=True);parser.add_argument('--variants')
    args=parser.parse_args();value=inspect_materials(args.catalog,args.workspace,
        variants=c.read(c.plain(Path(args.variants).absolute())) if args.variants else None)
    once(Path(args.out).absolute(),value)
    print(json.dumps({key:value[key] for key in ('schema','status','publication_state','files_hashed','runner_execution_admitted')},ensure_ascii=False))


if __name__=='__main__':main()
