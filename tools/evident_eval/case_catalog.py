"""Read-only Case catalog admission. A catalog never authorizes its own inputs."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import stat

SCHEMA='buildbench-case-catalog-v1'
POLICY='buildbench-case-policy-v1'
ROUTES={'vm-script-single-v1':{'aarch64'},
        'vm-script-case-v1':{'aarch64','x86_64'},
        'riscv-uhub-v1':{'riscv64'}}


def need(ok, reason):
    if not ok:raise ValueError(reason)


def encoded(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf-8')


def digest(value):return hashlib.sha256(encoded(value)).hexdigest()


def sha(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def plain(path):
    need(isinstance(path,(str,Path)) and bool(str(path)),'absolute_material_path_required')
    p=Path(path)
    need(p.is_absolute() and '..' not in p.parts,'absolute_material_path_required')
    for item in (p,*p.parents):
        if item.exists() or item.is_symlink():
            info=item.lstat()
            need(not stat.S_ISLNK(info.st_mode) and not getattr(info,'st_file_attributes',0)&0x400,'reparse_refused')
    return p


def relative(value, *, prefix=False):
    need(isinstance(value,str) and bool(value),'relative_path_required')
    text=value[:-1] if prefix and value.endswith('/') else value
    need(text and not any(x in text for x in ('\\',':','\x00')) and not PurePosixPath(text).is_absolute()
         and all(x not in ('','.','..') for x in text.split('/')),'unsafe_relative_path')
    return value


def check_ref(ref, roots, cache=None):
    need(isinstance(ref,dict),'material_reference_required')
    path=plain(ref.get('path',''))
    need(any(path.resolve().is_relative_to(plain(root).resolve()) for root in roots),'material_outside_policy_roots')
    need(type(ref.get('bytes')) is int and ref['bytes']>=0
         and re.fullmatch('[0-9a-f]{64}',str(ref.get('sha256',''))),'material_reference_invalid')
    need(path.is_file(),'missing_material:'+str(path))
    info=path.stat();key=(str(path),info.st_size,info.st_mtime_ns,info.st_ctime_ns)
    actual=(cache or {}).get(key)
    if actual is None:
        actual=sha(path)
        if cache is not None:cache[key]=actual
    after=path.stat()
    need((info.st_size,info.st_mtime_ns,info.st_ctime_ns)==(after.st_size,after.st_mtime_ns,after.st_ctime_ns),
         'material_changed_during_identity_check')
    need(info.st_size==ref['bytes'] and actual==ref['sha256'],'material_identity_mismatch:'+str(path))
    return path


def read(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def validate_case(row,policy,*,check_files=True,cache=None):
    need(isinstance(row,dict),'case_object_required')
    cid=row.get('case_id')
    need(isinstance(cid,str) and re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,159}',cid),'case_id_invalid')
    need(policy['case_bindings'].get(cid)==digest(row),'policy_case_binding_missing_or_changed:'+cid)
    need(re.fullmatch('[0-9a-f]{64}',str(row.get('original_tree_sha256',''))),'original_tree_identity_required')
    allowed=row.get('allowed_paths')
    need(isinstance(allowed,list) and bool(allowed) and len(set(allowed))==len(allowed),'allowed_paths_required')
    for name in allowed:relative(name,prefix=True)
    build=row.get('build',{})
    need(build.get('type') in ROUTES,'unsupported_build_route')
    need(build.get('architecture') in ROUTES[build['type']],'unsupported_architecture_for_route')
    need(re.fullmatch('sha256:[0-9a-f]{64}',str(build.get('image_id',''))),'immutable_image_identity_required')
    need(build.get('image_platform') in ('linux/arm64','linux/amd64','linux/riscv64'),
         'explicit_image_platform_required')
    for key in ('jobs','timeout_seconds','outer_timeout_seconds'):
        need(type(build.get(key)) is int and build[key]>0,'explicit_positive_build_'+key+'_required')
    need(build['outer_timeout_seconds']>=build['timeout_seconds'],'outer_timeout_less_than_inner')
    cpu=build.get('cpu',{})
    need(cpu.get('mode') in ('native','qemu') and 'model' in cpu,'explicit_cpu_configuration_required')
    if cpu['mode']=='qemu':
        need(isinstance(cpu['model'],str) and bool(cpu['model'])
             and re.fullmatch('[0-9a-f]{64}',str(cpu.get('qemu_sha256',''))),'explicit_qemu_identity_required')
    else:need(cpu['model'] is None,'native_cpu_model_must_be_null')
    need(isinstance(build.get('parameters'),list) and all(isinstance(v,str) and '\x00' not in v for v in build['parameters']),
         'explicit_build_parameters_required')
    expected=build.get('expected_artifacts')
    need(isinstance(expected,dict) and bool(expected),'expected_artifacts_required')
    for patterns in expected.values():
        need(isinstance(patterns,list) and bool(patterns),'artifact_patterns_required')
        for pattern in patterns:
            relative(pattern);need('/' not in pattern,'flat_artifact_pattern_required')
    for key in ('source','manifest','dependencies'):
        need(isinstance(row.get(key),dict),'required_material_'+key)
    need(isinstance(build.get('script'),dict),'required_material_script')
    if check_files:
        roots=policy['allowed_roots']
        for ref in (row['source'],row['manifest'],row['dependencies'],build['script'],*row.get('materials',[])):
            check_ref(ref,roots,cache)
        manifest=read(row['manifest']['path']);spec=manifest.get('build',{})
        need(manifest.get('case_id')==cid,'manifest_case_identity_mismatch')
        need(all(spec.get(key)==build[key] for key in ('architecture','jobs','timeout_seconds'))
             and manifest.get('expected_artifacts')==expected,'manifest_build_mismatch')
        lock=read(row['dependencies']['path'])
        need(lock.get('schema')=='buildbench-dependency-lock-v1' and lock.get('case_id')==cid
             and lock.get('architecture')==build['architecture'] and isinstance(lock.get('files'),list),
             'dependency_lock_format_or_identity_mismatch')
        names=[]
        for ref in lock['files']:
            check_ref(ref,roots,cache);names.append(ref['path'])
        need(len(set(names))==len(names),'duplicate_dependency_reference')
    return row


def inspect_catalog(catalog,policy):
    need(isinstance(catalog,dict) and catalog.get('schema')==SCHEMA,'unknown_catalog_schema')
    need(isinstance(policy,dict) and policy.get('schema')==POLICY,'unknown_policy_schema')
    need(isinstance(policy.get('case_bindings'),dict) and isinstance(policy.get('allowed_roots'),list)
         and bool(policy['allowed_roots']),'separate_trusted_policy_required')
    need(isinstance(catalog.get('catalog_id'),str) and catalog['catalog_id'],'catalog_id_required')
    rows=catalog.get('cases');need(isinstance(rows,list) and bool(rows),'fixed_case_set_required')
    ids=[row.get('case_id') if isinstance(row,dict) else None for row in rows]
    need(all(isinstance(cid,str) for cid in ids) and len(set(ids))==len(ids),'duplicate_or_invalid_case_id')
    result=[];cache={}
    for row in rows:
        try:
            validate_case(row,policy,cache=cache)
            result.append(dict(case_id=row['case_id'],status='configuration_checked',reason=None))
        except (ValueError,KeyError,TypeError,OSError) as error:
            result.append(dict(case_id=row['case_id'],status='blocked',reason=str(error)))
    return dict(schema='buildbench-catalog-check-v1',catalog_sha256=digest(catalog),policy_sha256=digest(policy),
        cases=result,execution_started=False,real_environment_validated=0)


def snapshot(catalog,policy):
    return dict(schema='buildbench-batch-freeze-v1',catalog=copy.deepcopy(catalog),policy=copy.deepcopy(policy),
                admission=inspect_catalog(catalog,policy),max_rounds=3,agent_seconds=1200,
                selection_policy='earliest_pass_else_last_legal',execution_enabled=False)


def vm_contract(request):
    """A new Case must match a separately frozen, exact policy binding.

    Pure validation is also used by the isolated Linux worker. It does not
    resolve host paths or trust a catalog's claimed completeness/qualification.
    """
    binding=request.get('catalog_binding',{})
    need(binding.get('schema')=='buildbench-vm-catalog-binding-v1'
         and digest(binding)==request.get('catalog_binding_sha256'),'VM_catalog_binding_changed')
    row,policy=binding.get('case',{}),binding.get('policy',{})
    need(policy.get('schema')==POLICY and isinstance(policy.get('case_bindings'),dict),'VM_catalog_policy_required')
    validate_case(row,policy,check_files=False)
    build=row['build'];route=build.get('vm_route')
    need(build['type'] in ('vm-script-single-v1','vm-script-case-v1'),
         'VM_route_requires_independent_scoped_builder')
    need(isinstance(route,dict) and route==request.get('route') and request.get('case_id')==row['case_id'],
         'VM_catalog_route_or_case_changed')
    expected=dict(kind='catalog-single' if build['type']=='vm-script-single-v1' else 'catalog-case',
        image_id=build['image_id'],image_platform=build['image_platform'],script_sha256=build['script']['sha256'],jobs=build['jobs'],
        inner_timeout_seconds=build['timeout_seconds'],target_architecture=build['architecture'],
        outer_timeout_seconds=build['outer_timeout_seconds'],
        cpu=build['cpu'],parameters=build['parameters'],expected_artifacts=build['expected_artifacts'],
        source_return_mode='posix_archive_v1')
    need(all(route.get(key)==value for key,value in expected.items()),'VM_catalog_build_contract_changed')
    for key in ('root','script','global_lock'):
        value=route.get(key)
        need(isinstance(value,str) and value.startswith(('/opt/buildbench-local/','/opt/buildbench-results/'))
             and '..' not in PurePosixPath(value).parts and not any(x in value for x in ('\\','\x00')),
             'VM_catalog_guest_path_outside_allowlist')
    relative(route.get('case_relative',''))
    for key in ('frozen_files','case_inventory'):
        rows=route.get(key)
        need(isinstance(rows,list) and bool(rows),'VM_catalog_material_inventory_required')
        names=[]
        for item in rows:
            relative(item['path']);names.append(item['path'])
            need(type(item.get('bytes')) is int and item['bytes']>=0
                 and re.fullmatch('[0-9a-f]{64}',str(item.get('sha256',''))),'VM_catalog_material_identity_required')
        need(len(set(names))==len(names),'VM_catalog_duplicate_material')
    need('manifest.json' in {item['path'] for item in route['case_inventory']},'VM_catalog_manifest_required')
    if build['cpu']['mode']=='qemu':
        need(isinstance(route.get('qemu_binary'),str) and route['qemu_binary'].startswith('/usr/bin/qemu-')
             and '..' not in PurePosixPath(route['qemu_binary']).parts,'VM_catalog_qemu_binary_required')
        need(isinstance(build['cpu'].get('handler_path'),str)
             and build['cpu']['handler_path'].startswith('/proc/sys/fs/binfmt_misc/')
             and '..' not in PurePosixPath(build['cpu']['handler_path']).parts
             and re.fullmatch('[0-9a-f]{64}',str(build['cpu'].get('handler_sha256',''))),
               'VM_catalog_frozen_binfmt_identity_required')
    else:
        if build['cpu'].get('tool_emulator'):
            tool=build['cpu']['tool_emulator']
            need(isinstance(tool.get('binary'),str) and tool['binary'].startswith('/usr/bin/qemu-')
                and '..' not in PurePosixPath(tool['binary']).parts
                and isinstance(tool.get('handler_path'),str) and tool['handler_path'].startswith('/proc/sys/fs/binfmt_misc/')
                and '..' not in PurePosixPath(tool['handler_path']).parts
                and all(re.fullmatch('[0-9a-f]{64}',str(tool.get(key,''))) for key in ('qemu_sha256','handler_sha256')),
                'VM_catalog_tool_emulator_identity_required')
        proof=route.get('native_proof',{})
        need(proof.get('status')=='local_native_x86_probe_qualification_accepted'
             and proof.get('runtime_id')==build['image_id'] and proof.get('boot_id')
             and all(re.fullmatch('[0-9a-f]{64}',str(proof.get(key,''))) for key in ('sha256','verifier_sha256'))
             and all(isinstance(proof.get(key),str) and proof[key].startswith('/opt/buildbench-results/')
                 and '..' not in PurePosixPath(proof[key]).parts for key in ('path','verifier_path')),
               'VM_catalog_native_qualification_proof_required')
    return dict(case_id=row['case_id'],image_id=build['image_id'],budget=build['timeout_seconds'],
                with_case=build['type']=='vm-script-case-v1',architecture=build['architecture'],cpu=build['cpu'])


def vm_binding(config,cid):
    value=config['vm_case_catalog']
    row=next(row for row in value['catalog']['cases'] if row['case_id']==cid)
    return dict(schema='buildbench-vm-catalog-binding-v1',case=row,policy=value['policy'])


def validate_vm_config(config):
    from . import vm_bridge as bridge
    value=config.get('vm_case_catalog',{});vm=config.get('vm_runner',{})
    need(value.get('schema')=='buildbench-vm-catalog-freeze-v1'
         and config.get('vm_case_catalog_sha256')==digest(value),'VM_catalog_freeze_changed')
    ids=[row['case_id'] for row in value['catalog']['cases']]
    need(ids==config.get('case_ids') and len(set(ids))==len(ids)
         and set(vm.get('routes',{}))==set(ids),'VM_catalog_fixed_case_set_changed')
    template=bridge.template_config()['vm_runner']
    need(all(vm.get(key)==template[key] for key in
        ('schema','expected_vm_uuid','expected_engine_id','remote_root','serial_root'))
         and config.get('package_sha256')==bridge.PACKAGE_SHA,'VM_catalog_platform_identity_changed')
    control=config.get('controlled_runtime',{})
    need(control.get('feedback_factory')==bridge.FACTORY and control.get('delivery_policy')=='after_delivery'
         and control.get('agent_total_seconds')==1200,'VM_catalog_Agent_contract_changed')
    ssh=vm.get('ssh',{})
    need(ssh.get('host_key_sha256')==bridge.FINGERPRINT and ssh.get('user')=='bbvalidator'
         and ssh.get('port')==22 and re.fullmatch('[0-9.]+',str(ssh.get('host',''))),'VM_catalog_SSH_identity_changed')
    for cid in ids:
        binding=vm_binding(config,cid)
        need(vm.get('catalog_bindings',{}).get(cid)==binding,'VM_catalog_policy_binding_changed')
        vm_contract(dict(case_id=cid,route=vm['routes'][cid],catalog_binding=binding,catalog_binding_sha256=digest(binding)))
        need(vm['routes'][cid]['global_lock']==bridge.GLOBAL_LOCK,'VM_catalog_shared_resource_lock_changed')
    need(config.get('vm_runner_sha256')==digest(vm),'VM_catalog_runner_digest_changed')
    return vm
