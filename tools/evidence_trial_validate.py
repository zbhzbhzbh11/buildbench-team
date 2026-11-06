"""One independent local build of a native exported trial candidate."""
from __future__ import annotations

import argparse
from copy import deepcopy
import fnmatch
import hashlib
import inspect
import json
import math
import os
from pathlib import Path
import re
import sys
import uuid


ROOT = 'D:/竞赛/build-bench'
TRIAL = ROOT + '/测试结果/evidence-decision-real-had-20261106'
VM_HOST = '172.18.175.235'
VM_KEY = ROOT + '/environment/official-validator-vm-20261023/keys/bbvalidator'
RUNNER_ROOT = ROOT + '/tmp/official-ten-fixed-eval'
DERIVED_ROOT = '/opt/buildbench-results/runner-vm-v1/evidence-decision-had-derived-20261106'
PROFILE_BASE = '/opt/buildbench-local/fixed24-derived-local-development-v1'
PROFILE_SOURCE = ROOT + '/测试结果/official200-r1-v0.2.1-20261028/local-fixed24-build-20261028/local-development-profile-preparation/profile_adapter.py'
XSIMD_REQUEST = {'path': TRIAL+'/xsimd-preflight/route-template.disabled.json',
                 'sha256':'dea59568deab56fd396002d713ec65880673bfea5d70910fb86e7d7c3a715046'}
DIGEST = 'launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f'
NODE = 'launchpad-jammy-amd64-arm64-node-re2-836a739b9d33'
EEG = 'launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17'
CORE = 'launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280'
XSIMD = 'launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889'
_FIXED24 = ROOT + '/测试结果/official200-r1-v0.2.1-20261028/local-fixed24-build-20261028/vm-validation'
TRUSTED_REQUESTS = {
    DIGEST: {'path': ROOT + '/测试结果/evident-core-digest-resumed-20261024T181035Z/vm-agent/digest/round-1/download/workspace/independent-final-workspace/output/vm-6b49e8696c844713af6c4829cbd132a2/request.json',
             'sha256': 'fd104ff2ff0bccd2d6a6595629fbd32511d2d8d63cd71a83b47cb723440d63dd'},
    NODE: {'path': _FIXED24 + '/remaining-836a739b9d33/request-frozen.json',
           'sha256': '98e0840353fc88120176f7a05706d320930c4255b416950b02f28608b3551abe'},
    EEG: {'path': _FIXED24 + '/remaining-d0b87ba3dd17/request-frozen.json',
          'sha256': 'bb7edd5011f7952f0c2f24b3c4daca1858bb989eee1e27836f9014c9c1b1e30c'},
    CORE: {'path': _FIXED24 + '/core/request-frozen.json',
           'sha256': 'dd45f6fed4e71b29d08e998f29cc1a1a18d81a73ca380f136413be56e2d1d0e0'},
}
RUNNER_FILES = {
    '__init__.py': '01ba4719c80b6fe911b091a7c05124b64eeece964e09c058ef8f9805daca546b',
    'case_catalog.py': '63e79cddff09e8436daaa285a30cfaa4c1d1918c4a2eca4724bd936f53fe9354',
    'host_tools.py': '9716c89c8566e7fff2886cd7ba0c86600ccd760c85340e21d0923d13f8cfeeae',
    'source.py': 'a84591014415c80d7bc7ba46fbc42cd5854b94a41ba3196626565fa8b57098f0',
    'vm_authority.py': 'd36f46159382d30501677dcc5c26664080d936e91580082c7ca0886825c88599',
    'vm_bridge.py': '85fd4aa6cf91b3983c90137d11ec4612b229d307758d865cf2e51a9514ae3ebc',
    'vm_worker.py': '0d51ea1aafb5a21d8054cdde2c6b9fc40032b9561fa56d95763f7592b058bf6e',
}


def local_path(value):
    value = os.fspath(value)
    if os.name == 'posix' and value.startswith(('D:/', 'd:/')):
        value = '/mnt/d/' + value[3:]
    elif os.name == 'nt' and value.startswith('/mnt/d/'):
        value = 'D:/' + value[7:]
    path = Path(value)
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('absolute_local_path_required')
    return path


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('ordinary_JSON_file_required')
    return json.loads(path.read_text(encoding='utf-8-sig'))


def ref(path):
    return {'path': str(path), 'sha256': sha(path)}


def load_runner():
    root = local_path(RUNNER_ROOT)
    for name, expected in RUNNER_FILES.items():
        path = root/'tools/evident_eval'/name
        if path.is_symlink() or sha(path) != expected:
            raise ValueError('pinned_runner_changed:'+name)
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from tools.evident_eval import vm_authority, vm_bridge
    for module in (vm_authority, vm_bridge):
        if not Path(module.__file__).resolve().is_relative_to(root.resolve()):
            raise ValueError('untrusted_runner_module_location')
    return vm_bridge, vm_authority


def bind_candidate_profile(profile, request, case_id, attempt_id, route_script):
    """Rebind only source identities already checked by the frozen worker."""
    import re
    if (request.get('schema') != 'evident-vm-request-v1' or profile.get('case_id') != case_id
            or request.get('case_id') != case_id or request.get('attempt_id') != attempt_id
            or not re.fullmatch('[a-f0-9]{32}',attempt_id)
            or not re.fullmatch('[a-f0-9]{64}',request.get('candidate_hash',''))
            or request['route'].get('script') != route_script
            or request['route'].get('image_id') != profile.get('image_id')):
        raise ValueError('profile_candidate_request_binding_changed')
    refs, names, dscs = [], set(), []
    for row in request['source_files']:
        name = row['name']
        if (not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~-]*',name) or name in names
                or type(row['bytes']) is not int or row['bytes'] < 1
                or not re.fullmatch('[a-f0-9]{64}',row['sha256'])):
            raise ValueError('profile_source_reference_invalid')
        names.add(name)
        refs.append({'path':name,'bytes':row['bytes'],'sha256':row['sha256'],'mode':0o644})
        if name.endswith('.dsc'):
            dscs.append(row['sha256'])
    if dscs != [request['dsc_sha256']]:
        raise ValueError('profile_DSC_binding_changed')
    return {**profile,'expected_current_input_files':sorted(refs,key=lambda row:row['path'])}


def derived_adapter_sources():
    """Derive an isolated adapter from the already reviewed fixed24 implementation."""
    original = local_path(PROFILE_SOURCE)
    if sha(original) != '3bf19a384766f1ad3fd02c785b745902f850e1939e0643921195da8c125ea942':
        raise ValueError('fixed24_profile_source_changed')
    source = original.read_text(encoding='utf-8')
    # The immutable shared profile, in-container guard and build entrypoint
    # stay in the old root. Only the job-specific profile path is different.
    replacements = [
        ("sys.path.insert(0,str(Path(__file__).resolve().parent))", f"sys.path.insert(0,{PROFILE_BASE!r})"),
        ("def docker_argv(profile,case_root,output,*,check,name):", "def docker_argv(profile,case_root,output,*,check,name,bound_path):"),
        ("'--env','PYTHONPATH=/opt/docker-validator/src'", "'--mount','type=bind,src='+str(bound_path)+',dst=/bb-candidate-profile.json,readonly,bind-propagation=rprivate',\n        '--env','PYTHONPATH=/opt/docker-validator/src'"),
        ("'--profile','/bb-profile/cases/'+profile['case_id']+'/profile.json'", "'--profile','/bb-candidate-profile.json'"),
        ("def main():", inspect.getsource(bind_candidate_profile) + "\n\ndef main():"),
        ("guard.need(str(root)==GUEST_ROOT,'frozen_guest_root_changed')", f"guard.need(str(root)=={DERIVED_ROOT!r},'isolated_adapter_root_changed')"),
        ("profile=guard.read(root/'cases'/args.case/'profile.json')", "profile=guard.read(guard.regular(Path(GUEST_ROOT)/'cases'/args.case/'profile.json'))"),
        ("    guard.verify_profile_case(profile,case)",
         "    job=case.parent\n"
         "    guard.need(job.parent==Path('/opt/buildbench-results/runner-vm-v1') and case.name=='case','worker_job_required')\n"
         "    request=guard.read(guard.regular(job/'request-frozen.json'))\n"
         "    profile=bind_candidate_profile(profile,request,args.case,job.name,str(root/'run-profile.sh'))\n"
         "    guard.verify_profile_case(profile,case)\n"
         "    bound_path=job/'candidate-profile.json'\n"
         "    bound_bytes=json.dumps(profile,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()\n"
         "    try:\n"
         "        with bound_path.open('xb') as bound: bound.write(bound_bytes)\n"
         "    except FileExistsError:\n"
         "        guard.need(guard.regular(bound_path).read_bytes()==bound_bytes,'bound_profile_changed')\n"
         "    print(json.dumps(dict(candidate_hash=request['candidate_hash'],candidate_profile_sha256=hashlib.sha256(bound_bytes).hexdigest())),flush=True)"),
        ("argv=docker_argv(profile,case,inner_output,check=args.check,name=name)",
         "argv=docker_argv(profile,case,inner_output,check=args.check,name=name,bound_path=bound_path)"),
    ]
    for old, new in replacements:
        if source.count(old) != 1:
            raise ValueError('fixed24_profile_derivation_anchor_changed')
        source = source.replace(old,new)
    compile(source,'derived-profile-adapter.py','exec')
    adapter = source.encode()
    shell = (f'#!/usr/bin/env bash\nset -euo pipefail\nROOT={DERIVED_ROOT!r}\n'
             f'[[ "$(sha256sum -- "$ROOT/profile_adapter.py" | cut -d " " -f1)" == {hashlib.sha256(adapter).hexdigest()} ]]\n'
             'export PYTHONDONTWRITEBYTECODE=1\nexec /usr/bin/python3 -I "$ROOT/profile_adapter.py" "$@"\n').encode()
    return {'profile_adapter.py':adapter,'run-profile.sh':shell}


def bind_derived_route(template, deployment, bridge):
    path = local_path(deployment['path'])
    if not path.resolve().is_relative_to((local_path(TRIAL)/'inputs').resolve()) or sha(path) != deployment['sha256']:
        raise ValueError('derived_adapter_deployment_changed')
    receipt = read(path)
    sources = derived_adapter_sources()
    expected = {name:{'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()} for name,data in sources.items()}
    if (receipt.get('schema') != 'buildbench-derived-trial-adapter-v1' or receipt.get('guest_root') != DERIVED_ROOT
            or receipt.get('vm_uuid') != bridge.VM_UUID or receipt.get('engine_id') != bridge.ENGINE
            or receipt.get('files') != expected):
        raise ValueError('derived_adapter_deployment_identity_changed')
    for name, identity in expected.items():
        file = path.parent/name
        if file.is_symlink() or file.stat().st_size != identity['bytes'] or sha(file) != identity['sha256']:
            raise ValueError('derived_adapter_local_asset_changed')
    updated = deepcopy(template)
    route = updated['route']
    if route.get('root') != PROFILE_BASE or route.get('script_sha256') != '3affd7b58c9468e5a0f8ce237d69bf2a3993bae6632211a8e22615a08e925065':
        raise ValueError('unexpected_fixed24_base_route')
    route.update(script=DERIVED_ROOT+'/run-profile.sh',script_sha256=expected['run-profile.sh']['sha256'])
    binding = updated['catalog_binding']
    case = binding['case']
    case['build'].update(vm_route=route,script={'path':str(path.parent/'run-profile.sh'),**expected['run-profile.sh']})
    binding['policy']['case_bindings'][case['case_id']] = digest(case)
    updated['catalog_binding_sha256'] = digest(binding)
    return updated


def route_configuration(case_id, config, bridge):
    reference = config['route_request']
    path = local_path(reference['path'])
    known = TRUSTED_REQUESTS.get(case_id) or (XSIMD_REQUEST if case_id == XSIMD else None)
    if known:
        if reference['sha256'] != known['sha256']:
            raise ValueError('unapproved_case_route_template')
    else:
        raise ValueError('unapproved_case_route')
    if path.is_symlink() or sha(path) != reference['sha256']:
        raise ValueError('route_template_changed')
    template = read(path)
    if template.get('case_id') != case_id:
        raise ValueError('route_case_identity_changed')
    if case_id in (NODE, EEG, XSIMD):
        if not config.get('derived_adapter'):
            raise ValueError('candidate_aware_profile_required')
        template = bind_derived_route(template,config['derived_adapter'],bridge)
    route = template['route']
    vm = bridge.template_config()['vm_runner']
    ssh = config['ssh']
    if ssh['host'] != VM_HOST or local_path(ssh['key_path']) != local_path(VM_KEY):
        raise ValueError('VM_SSH_identity_changed')
    if (template.get('expected_vm_uuid') != bridge.VM_UUID or template.get('expected_engine_id') != bridge.ENGINE
            or template.get('serial_root') != vm['serial_root'] or route['global_lock'] != bridge.GLOBAL_LOCK):
        raise ValueError('VM_template_identity_changed')
    vm['ssh'].update(host=VM_HOST, key_path=str(local_path(VM_KEY)))
    vm['routes'] = {case_id: route}
    extra = {}
    if 'catalog_binding' in template:
        from tools.evident_eval.case_catalog import vm_contract
        extra = {key:template[key] for key in ('catalog_binding','catalog_binding_sha256')}
        extra['catalog_helper_sha256'] = template.get('catalog_helper_sha256',RUNNER_FILES['case_catalog.py'])
        if extra['catalog_helper_sha256'] != RUNNER_FILES['case_catalog.py']:
            raise ValueError('catalog_helper_changed')
        vm_contract({'case_id':case_id, 'route':route, **extra})
        if case_id == XSIMD and (route['kind'] != 'catalog-case' or route['target_architecture'] != 'aarch64'
                or route['image_id'] != bridge.CORE_IMAGE):
            raise ValueError('unapproved_xsimd_profile')
    elif case_id != DIGEST:
        raise ValueError('catalog_route_required')
    return vm, route, extra


def candidate_files(request, bridge):
    exported = request['export']
    candidate = request['candidate_sha256']
    workspace = local_path(request['workspace'])
    if read(workspace/'input/case.json').get('case_id') != request['case_id']:
        raise ValueError('workspace_case_identity_changed')
    if (exported.get('status') != 'exported' or exported.get('source_origin') != 'candidate'
            or exported.get('case_id') != request['case_id'] or exported.get('source_tree_sha256') != candidate
            or not exported.get('changed_paths') or not re.fullmatch('[a-f0-9]{64}', candidate)):
        raise ValueError('verified_changed_candidate_required')
    archive = local_path(exported['archive_path'])
    if archive.is_symlink() or sha(archive) != exported['archive_sha256']:
        raise ValueError('candidate_archive_changed')
    delivery = deepcopy(exported['source_package']['delivery'])
    if (delivery.get('status') != 'verified' or delivery.get('source_origin') != 'candidate'
            or delivery.get('candidate_hash') != candidate):
        raise ValueError('candidate_delivery_identity_changed')
    dsc = local_path(delivery['dsc'])
    if dsc.parent.resolve() != (archive.parent/'source-package').resolve() or dsc.parent.is_symlink():
        raise ValueError('candidate_delivery_outside_export')
    delivery['dsc'] = str(dsc)
    files = bridge.delivery_files(delivery)
    return delivery['dsc_sha256'], files, [(item,dsc.parent/item['name']) for item in files]


def required_test_evidence(case_id, log_path):
    markers = set()
    counts = {}
    with log_path.open(encoding='utf-8', errors='replace') as stream:
        for line in stream:
            text = re.sub(r'^\[\s*\d+s\]\s*', '', line).strip()
            if case_id == DIGEST and text in {
                    'dh_auto_test -O--buildsystem=R',
                    '** testing if installed package can be loaded from temporary location',
                    '** testing if installed package can be loaded from final location', '* DONE (digest)'}:
                markers.add(text)
            elif case_id == NODE:
                if text == '+ node tests/tests.js':
                    markers.add(text)
                match = re.fullmatch(r'info: SUCCESS: (\d+) test functions, (\d+) individual tests', text)
                if match:
                    counts.update(test_functions=int(match[1]), tests=int(match[2]))
            elif case_id == EEG and text in {'PASS: '+name for name in (
                    'testexamples.sh','verifysplit','verify-cast.sh','syseegfile','testfaketobiia.sh','testfakeact2.sh')}:
                markers.add(text)
            elif case_id in {CORE, XSIMD}:
                match = re.fullmatch(r'100% tests passed, 0 tests failed out of (\d+)', text)
                if match:
                    counts['ctest_passed'] = int(match[1])
                if case_id == XSIMD:
                    text = re.sub(r'^\d+:\s*', '', text)
                    match = re.fullmatch(
                        r'\[doctest\]\s+(test cases|assertions):\s*(\d+)\s*\|\s*(\d+) passed\s*\|\s*0 failed\s*\|\s*(0 skipped)?',
                        text)
                    if match and int(match[2]) == int(match[3]) > 0 and (match[1] == 'assertions' or match[4]):
                        counts[match[1].replace(' ', '_')] = int(match[2])
    if case_id == DIGEST:
        passed, scope = len(markers) == 4, 'Debian R recipe test step and temporary/final install-load checks; optional tinytest not separately verified'
    elif case_id == NODE:
        passed, scope = bool(markers and counts.get('test_functions',0) and counts.get('tests',0)), 'Debian pkg-js test runner summary'
    elif case_id == EEG:
        passed, scope = len(markers) == 6, 'Debian recipe five tests and examples check'
    elif case_id == CORE:
        passed, scope = bool(counts.get('ctest_passed')), 'CTest summary with zero failures'
    else:
        passed = bool(counts.get('ctest_passed') and {'test_cases','assertions'} <= counts.keys())
        scope = 'CTest and doctest case and assertion completion; observed counts reported'
    return passed, {'scope':scope, 'markers':sorted(markers), 'counts':counts}


def verify_result(bridge, request, raw, directory):
    bridge.verify_receipt(request, raw, directory)
    route = request['route']
    proof = route.get('native_proof')
    if route.get('cpu', {}).get('mode') == 'native' and (
            not proof or raw.get('native_proof_sha256') != proof['sha256'] or raw.get('boot_id') != proof['boot_id']):
        raise ValueError('native_terminal_proof_changed')
    patterns = route.get('expected_artifacts', {'binary':['r-cran-digest_*_arm64.deb'], 'source':['r-cran-digest_*.dsc']})
    artifacts = raw['artifacts']
    names = [Path(item['path']).name for item in artifacts]
    passed_artifacts = raw.get('validator_result',{}).get('artifact_validation_passed') is True and all(
        any(fnmatch.fnmatchcase(name, pattern) for name in names)
        for group in patterns.values() for pattern in group)
    completed_recipe = raw.get('build_exit_code') == 0
    precheck = raw.get('check_returncode') == 0
    bound_profile_sha = None
    if route['script'] == DERIVED_ROOT+'/run-profile.sh' and precheck:
        observed = []
        for name in (raw['check_log'],raw['log']):
            matches = set()
            with (directory/name).open(encoding='utf-8',errors='replace') as stream:
                for line in stream:
                    if not line.startswith('{"candidate_hash":'):
                        continue
                    entry = json.loads(line)
                    profile_sha = entry.get('candidate_profile_sha256')
                    if (entry.get('candidate_hash') != request['candidate_hash']
                            or not isinstance(profile_sha,str) or not re.fullmatch('[a-f0-9]{64}',profile_sha)):
                        raise ValueError('derived_profile_candidate_binding_changed')
                    matches.add(profile_sha)
            observed.append(matches)
        if len(observed[0]) != 1 or observed[0] != observed[1]:
            raise ValueError('derived_profile_check_build_binding_missing')
        bound_profile_sha = next(iter(observed[0]))
    tests, test_details = required_test_evidence(request['case_id'],directory/raw['log'])
    tests = tests and completed_recipe
    state, _, _ = bridge.classify(raw)
    if state == 'success':
        outcome = 'success' if passed_artifacts and tests and precheck else 'unverified'
    else:
        outcome = 'failed' if state == 'build_failed' else 'blocked'
    start, end = raw.get('started_at'), raw.get('ended_at')
    duration = end-start if type(start) in (int,float) and type(end) in (int,float) and math.isfinite(end-start) and end>=start else None
    return {'outcome':outcome, 'build_seconds':duration, 'build_recipe_completed':completed_recipe,
            'required_checks_passed':precheck, 'required_tests_passed':tests, 'test_evidence':test_details,
            'artifacts_passed':passed_artifacts, 'artifact_validation_passed':passed_artifacts, 'patch_policy_verified':True,
            'candidate_profile_sha256':bound_profile_sha,
            'evidence':[ref(directory/'receipt.json'),ref(directory/raw['log']),ref(directory/raw['check_log'])] +
                       [ref(directory/item['path']) for item in artifacts]}


def validate(request_path, *, transport_factory=None, guard=None):
    path = local_path(request_path)
    request = read(path)
    identity = {key:request[key] for key in ('case_id','candidate_sha256','contract_sha256')}
    binding = digest(request)
    config = request['config']
    if digest(config) != request['contract_sha256']:
        raise ValueError('validation_contract_changed')
    target = local_path(request['receipt_path'])
    if (target.parent != path.parent or target.name not in ('receipt.json','validator-receipt.json')
            or target == path or target.is_symlink()):
        raise ValueError('receipt_must_be_next_to_request')
    bridge, authority = load_runner()
    vm, route, extra = route_configuration(request['case_id'], config, bridge)
    dsc_sha, source_files, files = candidate_files(request, bridge)
    if request['case_id'] in (NODE, EEG, XSIMD) and not config.get('derived_adapter'):
        # The installed historical profile pins its former candidate's DSC
        # and attachments. An environment inventory alone cannot authorize
        # using this profile to build a fresh candidate.
        raise ValueError('profile_bound_to_historical_candidate')
    revalidation = request.get('revalidation')
    if revalidation is not None:
        if __package__:
            from .evidence_trial_resume import CANDIDATE, OLD_ATTEMPT, OLD_RECEIPT
        else:
            from evidence_trial_resume import CANDIDATE, OLD_ATTEMPT, OLD_RECEIPT
        if (identity['case_id'] != EEG or identity['candidate_sha256'] != CANDIDATE
                or revalidation != {'infrastructure_restored':True,
                                    'previous_attempts':[{'attempt_id':OLD_ATTEMPT,'receipt_sha256':OLD_RECEIPT}]}):
            raise ValueError('unauthorized_candidate_revalidation')
        old_h = Path('/home/han/buildbench-evidence-real-had-20261106/cases')/EEG/'H'
        old_vm = old_h/'vm-request.json'
        if (local_path(request['workspace']) != old_h/'workspace'
                or sha(old_vm) != 'f5f91625441e5859d8083d91b8d82db7cc530ba08bb789c5b1ac996ccdc61958'):
            raise ValueError('revalidation_parent_workspace_changed')
        old_request = read(old_vm)['vm_request']
        if old_request['source_files'] != source_files or old_request['dsc_sha256'] != dsc_sha or old_request['route'] != route:
            raise ValueError('revalidation_candidate_or_contract_changed')
    out = path.parent/'vm'
    intent = path.parent/'vm-request.json'
    serial = local_path(ROOT+'/environment/official-validator-vm-20261023/runner-serial')
    guard = guard or authority.HostSerialGuard(serial.with_suffix('.lock'),serial.with_suffix('.json'))
    with authority.host_lock(path.parent/'validation.lock'):
        if target.exists():
            prior = read(target)
            if prior.get('request_sha256') != binding:
                raise ValueError('validation_receipt_request_changed')
            if not prior.get('pending'):
                for item in prior['evidence']:
                    evidence = local_path(item['path'])
                    if not evidence.resolve().is_relative_to(path.parent.resolve()) or ref(evidence) != item:
                        raise ValueError('validation_terminal_evidence_changed')
                return prior
        vmrequest = {'schema':'evident-vm-request-v1', 'case_id':identity['case_id'], 'round':1,
            'candidate_hash':identity['candidate_sha256'], 'dsc_sha256':dsc_sha, 'source_files':source_files,
            'route':route, 'serial_root':vm['serial_root'], 'expected_vm_uuid':vm['expected_vm_uuid'],
            'expected_engine_id':vm['expected_engine_id'], 'vm_runner_sha256':bridge.request_digest(vm), **extra}
        if revalidation is not None:
            vmrequest["revalidation"] = revalidation
        existing = intent.exists()
        if existing:
            saved = read(intent)
            vmrequest['attempt_id'] = saved['vm_request']['attempt_id']
            if saved != {'request_sha256':binding,'vm_request':vmrequest}:
                raise ValueError('validation_intent_changed')
        else:
            vmrequest['attempt_id'] = uuid.uuid4().hex
            # Exclusive write means an interrupted intent is never retried as new.
            with intent.open('x', encoding='utf-8') as stream:
                json.dump({'request_sha256':binding,'vm_request':vmrequest},stream,ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
        if out.is_symlink():
            raise ValueError('validation_output_link_refused')
        out.mkdir(exist_ok=existing)
        task = {key:vmrequest[key] for key in ('attempt_id','case_id','round','candidate_hash')}
        if transport_factory is None:
            if __package__:
                from .evidence_trial_transport import ssh_transport
            else:
                from evidence_trial_transport import ssh_transport
            transport = ssh_transport(bridge, vm)
        else:
            transport = transport_factory(vm)
        try:
            if existing:
                raw = transport.recover(vmrequest,out)
                result = verify_result(bridge,vmrequest,raw,out)
                transport.recover_guest(vmrequest)
                guard.recover(task,probe=lambda _:transport.probe(vmrequest),terminal_evidence=out/'receipt.json')
            else:
                with guard.claim(task) as lease:
                    raw = transport.execute(vmrequest,files,out)
                    result = verify_result(bridge,vmrequest,raw,out)
                    lease.complete(probe=lambda _:transport.probe(vmrequest),terminal_evidence=out/'receipt.json')
        except Exception as error:
            result = {'outcome':'unverified', 'build_seconds':None, 'pending':True,
                      'reason':type(error).__name__, 'required_tests_passed':None,
                      'artifacts_passed':None,'artifact_validation_passed':None,
                      'patch_policy_verified':None, 'evidence':[]}
        receipt = {**identity, **result, 'request_sha256':binding}
        receipt['evidence'].insert(0,ref(intent))
        if receipt.get('pending') and not (path.parent/'first-pending.json').exists():
            bridge.save(path.parent/'first-pending.json',receipt)
        bridge.save(target,receipt)
        return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request', required=True, type=Path)
    parser.add_argument('--check', action='store_true', help='Verify the frozen route only, without SSH or launch.')
    args = parser.parse_args(argv)
    if args.check:
        request = read(local_path(args.request))
        if digest(request['config']) != request['contract_sha256']:
            raise ValueError('validation_contract_changed')
        bridge, _ = load_runner()
        _, route, _ = route_configuration(request['case_id'],request['config'],bridge)
        print(json.dumps({'case_id':request['case_id'],'route':route['kind'],'route_verified':True,
                          'fresh_candidate_eligible':request['case_id'] in (DIGEST,CORE) or
                          bool(request['config'].get('derived_adapter'))}))
    else:
        print(json.dumps(validate(args.request),ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
