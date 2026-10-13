"""Read-only identities for the authorized generic Agent improvement loop.

Loading a contract never initializes ledgers or accepts a Case candidate.
Current Git, package and snapshot equality is a separate, mandatory host check.
"""
from __future__ import annotations
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import zipfile

REPO = Path(__file__).resolve().parents[1]
HISTORY = {'http':118, 'known_tokens':1019375, 'cost_cny':'2.272312', 'full_builds':12}
LIMITS = {'max_http':60, 'max_cny':'30', 'max_candidate_builds':6}
ROUND_LIMITS = {'smoke_http':6, 'smoke_cny':'3', 'case_http':36, 'case_cny':'3',
    'per_case_http':12, 'per_case_cny':'1', 'token_limit':80000, 'seconds':600, 'max_output':4096}
SUCCESS_GATE = {'completed_cases':3, 'minimum_verified_fixes':2, 'no_systemic_blocker':True}
HTTP_AUTHORIZATION_QUOTE = '放宽限制，http不做限制，主要控制费用预算不耗尽就行了'
UNLIMITED_LIMITS = {**LIMITS, 'max_http':None}
UNLIMITED_ROUND_LIMITS = {**ROUND_LIMITS, 'smoke_http':None, 'case_http':None, 'per_case_http':None}


def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    def unique(pairs):
        if len(pairs) != len(dict(pairs)): raise ValueError('duplicate_json_keys')
        return dict(pairs)
    data = json.loads(Path(path).read_text(encoding='utf-8'), object_pairs_hook=unique,
        parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite_json')))
    if type(data) is not dict: raise ValueError('contract_object_required')
    return data


def absolute(value):
    if not isinstance(value, (str, Path)) or not Path(value).is_absolute():
        raise ValueError('contract_absolute_path_required')
    path = Path(value)
    if '..' in path.parts or any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('contract_unsafe_path')
    return path


def hexadecimal(value, size):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{' + str(size) + '}', value) is not None


def identical(actual, expected):
    # Python mapping equality would equate True/1 and 600.0/600.
    return json.dumps(actual, sort_keys=True, separators=(',',':')) == json.dumps(expected, sort_keys=True, separators=(',',':'))


def reference(path, digest):
    if not hexadecimal(digest, 64) or sha(absolute(path)) != digest:
        raise ValueError('contract_reference_changed')


def load_authority(path):
    path = absolute(path)
    data = read(path)
    try:
        if (data['schema_version'] != 'agent-development-loop-authority.1'
                or not isinstance(data['loop_id'], str) or not data['loop_id'].strip()
                or not identical(data['history'], HISTORY) or not identical(data['limits'], LIMITS)
                or not identical(data['round_limits'], ROUND_LIMITS) or not identical(data['success_gate'], SUCCESS_GATE)
                or type(data['case_ids']) is not list or len(data['case_ids']) != 3
                or len(set(data['case_ids'])) != 3
                or any(type(c) is not str or not c for c in data['case_ids'])
                or not hexadecimal(data['provider']['identity_sha256'], 64)
                or not isinstance(data['provider']['pricing_basis'], str)
                or not data['provider']['pricing_basis'].strip()):
            raise ValueError('development_authority_invalid')
        absolute(data['loop_root']); absolute(data['native_loop_root'])
        reference(data['history_evidence']['path'], data['history_evidence']['sha256'])
    except (KeyError, TypeError) as exc: raise ValueError('development_authority_invalid') from exc
    return data


def load_http_amendment(path, *, authority_path=None):
    """Validate an immutable reference; loading never activates a new policy."""
    path = absolute(path)
    data = read(path)
    try:
        original = absolute(data['loop_authority_path'])
        reference(original, data['loop_authority_sha256'])
        authority = load_authority(original)
        totals = data['preactivation_totals']
        from decimal import Decimal
        if (set(data) != {'schema_version','authorization_quote','loop_id','loop_authority_path',
                    'loop_authority_sha256','total_budget_path','total_budget_nonce',
                    'preactivation_total_sha256','preactivation_records_count','preactivation_records_sha256',
                    'preactivation_totals','limits','round_limits'}
                or data['schema_version'] != 'agent-development-http-amendment.1'
                or data['authorization_quote'] != HTTP_AUTHORIZATION_QUOTE
                or data['loop_id'] != authority['loop_id']
                or authority_path is not None and original != absolute(authority_path)
                or path != absolute(authority['loop_root']) / 'http-unlimited-amendment.json'
                or absolute(data['total_budget_path']) != absolute(authority['loop_root']) / 'total-budget.json'
                or not hexadecimal(data['total_budget_nonce'], 32)
                or not hexadecimal(data['preactivation_total_sha256'], 64)
                or not hexadecimal(data['preactivation_records_sha256'], 64)
                or type(data['preactivation_records_count']) is not int or data['preactivation_records_count'] < 0
                or not identical(data['limits'], UNLIMITED_LIMITS)
                or not identical(data['round_limits'], UNLIMITED_ROUND_LIMITS)
                or set(totals) != {'actual_http','known_actual_tokens','cost_cny','build_calls'}
                or any(type(totals[k]) is not int or totals[k] < 0
                       for k in ('actual_http','known_actual_tokens','build_calls'))
                or type(totals['cost_cny']) is not str
                or not Decimal(totals['cost_cny']).is_finite() or Decimal(totals['cost_cny']) < 0):
            raise ValueError('development_http_amendment_invalid')
    except (KeyError, TypeError, ArithmeticError) as exc:
        raise ValueError('development_http_amendment_invalid') from exc
    return data


def validate_files(files):
    if type(files) is not dict or not files: raise ValueError('agent_files_empty')
    for name, digest in files.items():
        if not isinstance(name, str): raise ValueError('agent_file_path_invalid')
        path = PurePosixPath(name)
        if (path.is_absolute() or '..' in path.parts or '\\' in name
                or name != path.as_posix() or not path.parts or path.parts[0] == 'agent'
                or '__pycache__' in path.parts or name.endswith(('.pyc', '.pyo'))
                or not hexadecimal(digest, 64)):
            raise ValueError('agent_file_namespace_or_cache_invalid')
    if 'agent.yaml' not in files or 'src/main.py' not in files:
        raise ValueError('formal_agent_entrypoint_missing')


def load_contract(path):
    path = absolute(path)
    data = read(path)
    try:
        authority_path = absolute(data['loop_authority_path'])
        reference(authority_path, data['loop_authority_sha256'])
        authority = load_authority(authority_path)
        amendment = data.get('http_amendment')
        round_limits = ROUND_LIMITS
        if amendment is not None:
            if type(amendment) is not dict or set(amendment) != {'path','sha256'}:
                raise ValueError('development_http_amendment_reference_invalid')
            reference(amendment['path'], amendment['sha256'])
            load_http_amendment(amendment['path'], authority_path=authority_path)
            round_limits = UNLIMITED_ROUND_LIMITS
        ident = data['round_id']
        if not isinstance(ident, str) or not re.fullmatch(r'round-[0-9]{4}', ident):
            raise ValueError('development_round_id_invalid')
        root = absolute(authority['loop_root']) / 'rounds' / ident
        native = absolute(authority['native_loop_root']) / ident
        agent = data['agent']
        if (data['schema_version'] != 'agent-development-round.1'
                or absolute(data['root']) != root or path != root / 'contract.json'
                or absolute(data['native_root']) != native
                or absolute(data['result_path']) != root / 'round-result.json'
                or data['case_ids'] != authority['case_ids']
                or not identical(data['round_limits'], round_limits)
                or not isinstance(agent['version'], str) or not agent['version'].strip()
                or not hexadecimal(agent['commit'], 40) or not hexadecimal(data['host_commit'], 40)
                or not hexadecimal(agent['package_sha256'], 64)
                or not isinstance(data['fix_hypothesis'], str) or not data['fix_hypothesis'].strip()
                or not hexadecimal(data['offline_evidence_sha256'], 64)):
            raise ValueError('development_round_identity_invalid')
        absolute(agent['package_path']); validate_files(agent['files'])
        previous = data['prior_round_id']
        if previous is not None and (not isinstance(previous, str)
                or not re.fullmatch(r'round-[0-9]{4}', previous) or previous >= ident):
            raise ValueError('development_prior_round_invalid')
        expected = {}
        for index in range(4):
            label = 'smoke' if index == 0 else f'case{index}'
            home = native / ('smoke' if index == 0 else f'cases/{index}/workspace')
            expected[ident + ':' + label] = dict(round_id=ident,
                kind='smoke' if index == 0 else 'case', case_index=index,
                case_id=None if index == 0 else data['case_ids'][index-1],
                local_path=str(home / 'output/runtime-state/budget-ledger.json'),
                max_http=round_limits['smoke_http' if index == 0 else 'per_case_http'],
                max_cny='3' if index == 0 else '1')
        if not identical(data['partitions'], expected): raise ValueError('development_partitions_rebound')
        for kind in ('legacy_prepared', 'legacy_results'):
            reference(data['history_source'][kind + '_path'], data['history_source'][kind + '_sha256'])
        if 'environment_resume' in data:
            from tools.development_environment_resume import validate_environment_resume
            validate_environment_resume(data)
    except (KeyError, TypeError) as exc: raise ValueError('development_round_identity_invalid') from exc
    return data


def file_map(root, *, ignore_caches=False):
    root = absolute(root)
    result = {}
    for path in root.rglob('*'):
        if path.is_symlink(): raise ValueError('agent_source_link_rejected')
        if path.is_file():
            name = path.relative_to(root).as_posix()
            if ignore_caches and ('__pycache__' in PurePosixPath(name).parts or name.endswith(('.pyc','.pyo'))):
                continue
            result[name] = sha(path)
    return result


def verify_agent_identity(contract, snapshot=None, *, repo=REPO):
    """Package namespace, Git archive, working source and manifest must agree."""
    repo = absolute(repo)
    agent = contract['agent']
    validate_files(agent['files'])
    branch = subprocess.check_output(['git','branch','--show-current'], cwd=repo, text=True).strip()
    if branch != 'feature/fullfile-evident-success-first': raise ValueError('wrong_feature_branch')
    raw = subprocess.check_output(['git','archive',agent['commit'],'agent'], cwd=repo, timeout=30)
    expected = {}
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        for member in archive.getmembers():
            if member.isfile():
                if not member.name.startswith('agent/'): raise ValueError('agent_archive_namespace_invalid')
                expected[member.name.removeprefix('agent/')] = hashlib.sha256(archive.extractfile(member).read()).hexdigest()
            elif not member.isdir(): raise ValueError('agent_archive_link_rejected')
    if expected != agent['files'] or file_map(repo / 'agent', ignore_caches=True) != expected:
        raise ValueError('agent_commit_or_source_changed')
    reference(agent['package_path'], agent['package_sha256'])
    with zipfile.ZipFile(agent['package_path']) as archive:
        names = [name for name in archive.namelist() if not name.endswith('/')]
        actual = {name:hashlib.sha256(archive.read(name)).hexdigest() for name in names}
        validate_files(actual)
        if len(names) != len(actual) or actual != expected:
            raise ValueError('package_namespace_or_files_changed')
        manifest = archive.read('agent.yaml').decode('utf-8').replace('\r\n','\n')
        # Protocol has its own version. Bind the Agent version only inside its
        # top-level mapping; the official check already validates this manifest.
        agent_block = re.search(r'^agent:[ \t]*\n((?:[ \t]+[^\n]*(?:\n|$))+)', manifest, re.M)
        version_lines = re.findall(r'^\s*version:\s*[\"\']?([^\"\'\s]+)',
            agent_block.group(1) if agent_block else '', re.M)
        if version_lines != [agent['version']]: raise ValueError('manifest_version_changed')
        init = archive.read('src/__init__.py').decode('utf-8')
        if not re.search(r'__version__\s*=\s*[\"\']' + re.escape(agent['version']) + r'[\"\']', init):
            raise ValueError('implementation_version_changed')
    if snapshot is not None and file_map(snapshot) != expected:
        raise ValueError('frozen_agent_snapshot_changed')
    return dict(agent_commit=agent['commit'], agent_version=agent['version'], files=expected,
                package=agent['package_path'], package_sha256=agent['package_sha256'])


def expansion_decision(rows, hard_stop=None):
    if hard_stop or len(rows) != 3 or any(r.get('closed') is not True for r in rows): return 'blocked'
    if (any(r.get('systemic_blocker') for r in rows)
            or sum(r.get('verified_fix') is True for r in rows) < 2): return 'no_go_24'
    return 'go_24'
