"""Versioned, byte-aware environment contracts; no model or package resolver."""
import copy
import hashlib
import json
import pathlib
import re

ALGORITHM = 'sorted-json-utf8-compact-v1'
HASH = re.compile(r'^[0-9a-f]{64}$')


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def architecture(value):
    return {'x86_64': 'amd64', 'aarch64': 'arm64'}.get(value, value)


def load_catalog(path):
    raw = pathlib.Path(path).read_bytes()
    value = json.loads(raw)
    if value.get('schema_version') != 'buildbench.environment-description.v1':
        raise ValueError('unsupported_catalog_schema')
    for key in ('runtime','verification'):
        if not isinstance(value.get(key),dict):raise ValueError('invalid_'+key)
    if not isinstance(value.get('environment_set_sha256'),str) or not HASH.fullmatch(value['environment_set_sha256']):
        raise ValueError('invalid_environment_set_sha256')
    for key in ('requested_image','effective_image','source_packaging_image'):
        if key in value['runtime'] and not re.fullmatch(r'sha256:[a-f0-9]{64}',str(value['runtime'][key])):raise ValueError('invalid_image_digest')
    for key,checksum in value['verification'].items():
        if key.endswith('_sha256'):
            hashes=checksum.values() if isinstance(checksum,dict) else [checksum]
            if any(not isinstance(h,str) or not HASH.fullmatch(h) for h in hashes):raise ValueError('invalid_verification_sha256')
    cases = value.get('cases')
    if not isinstance(cases, list) or type(value.get('case_count')) is not int or len(cases) != value['case_count']:
        raise ValueError('catalog_case_count')
    ids = set()
    for case in cases:
        cid = case.get('case_id')
        if not isinstance(cid, str) or not cid or cid in ids: raise ValueError('duplicate_or_invalid_case_id')
        ids.add(cid)
        for key in ('package', 'original_platform', 'build', 'checksums'):
            if not isinstance(case.get(key), dict): raise ValueError('invalid_'+key)
        for key in ('jobs', 'timeout_seconds', 'effective_timeout_seconds'):
            if key in case['build'] and (type(case['build'][key]) is not int or case['build'][key] <= 0):
                raise ValueError('invalid_'+key)
        for key in ('architecture', 'backend'):
            if not isinstance(case['build'].get(key), str): raise ValueError('invalid_'+key)
        for hash_value in case['checksums'].values():
            if not isinstance(hash_value, str) or not HASH.fullmatch(hash_value): raise ValueError('invalid_checksum')
        deps = case.get('dependencies')
        if not isinstance(deps, list) or case.get('dependency_count') != len(deps): raise ValueError('dependency_count')
        identities = set()
        for dep in deps:
            if any(not isinstance(dep.get(k), str) or not dep[k] for k in ('package', 'version', 'arch', 'filename', 'sha256')):
                raise ValueError('dependency_field')
            if not HASH.fullmatch(dep['sha256']): raise ValueError('dependency_sha256')
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~-]*',dep['filename']):raise ValueError('unsafe_dependency_filename')
            key = (dep['package'], architecture(dep['arch']))
            if key in identities: raise ValueError('duplicate_dependency')
            identities.add(key)
        for key in ('default_compilers', 'toolchain_packages', 'original_log_toolchain_packages'):
            if not isinstance(case.get(key), list): raise ValueError('invalid_'+key)
    value['_catalog_sha256'] = hashlib.sha256(raw).hexdigest()
    return value


def make_contract(catalog, case_id):
    matches = [c for c in catalog['cases'] if c['case_id'] == case_id]
    if len(matches) != 1: raise KeyError('not_in_official_catalog:'+case_id)
    case = copy.deepcopy(matches[0])
    contract = {k: copy.deepcopy(catalog[k]) for k in ('runtime', 'verification', 'suite_id', 'dataset_version', 'environment_set_sha256')}
    contract.update(case)
    contract.update(normalization=ALGORITHM, coverage='covered', target_arch=architecture(case['build']['architecture']))
    contract['dependencies'] = sorted(case['dependencies'], key=lambda p: (p['package'], p['arch'], p['version'], p['sha256']))
    contract['official_entry_sha256'] = digest(case)
    contract['contract_sha256'] = digest(contract)
    contract['catalog_sha256'] = catalog.get('_catalog_sha256')
    return contract


def compare_observation(contract, observation):
    differences, unknowns, matches = {}, [], []
    expected = {k: contract.get(k) for k in ('target_arch', 'runtime', 'build', 'default_compilers')}
    # Resources and execution mechanism are not disclosed by the catalog.
    unknowns.extend(['resources', 'official_emulation', 'official_timeout_scope'])
    for key, want in expected.items():
        if key not in observation or observation[key] is None:
            unknowns.append(key); continue
        actual = observation[key]
        if key == 'target_arch': actual = architecture(actual)
        if actual == want: matches.append(key)
        else: differences[key] = {'expected': want, 'observed': actual}
    def identities(deps):
        return sorted((p['package'], p['version'], architecture(p['arch']), p.get('sha256')) for p in deps)
    if 'dependencies' not in observation:
        dep_status = 'unavailable'; unknowns.append('dependencies')
    elif identities(contract['dependencies']) != identities(observation['dependencies']):
        dep_status = 'mismatch'
        differences['dependencies'] = {'expected': contract['dependencies'], 'observed': observation['dependencies']}
    elif observation.get('dependency_bytes_verified') is not True:
        dep_status = 'unverified'; unknowns.append('dependency_bytes')
    else:
        dep_status = 'verified'; matches.append('dependencies')
    return {'expected': expected, 'observed': observation, 'differences': differences, 'unknowns': unknowns,
            'matches': matches, 'dependency_status': dep_status,
            'validation_level': 'exploratory',
            'execution_consistency': 'known_difference' if differences else 'unknown' if unknowns else 'matched_observed_contract'}
