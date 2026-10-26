"""Frozen identities use exact IDs and byte hashes, never package display names."""
import datetime as dt
import hashlib
import json
import re


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError('timezone_aware_timestamp_required')
    result = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('timezone_aware_timestamp_required')
    return result


def is_sha(value, length=64):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{'+str(length)+'}', value) is not None


def identity_digest(config):
    identity = dict(config['identity'])
    scoring = identity.get('scoring', {})
    identity['scoring'] = {k: scoring.get(k) for k in ['commit', 'sha256']}
    return digest({'case_set_sha256': config['case_set_sha256'], 'identity': identity,
                   'simulation': config.get('simulation')})


def validate_config(config):
    if not isinstance(config, dict) or config.get('schema_version') != 'buildbench.experiment.v1':
        raise ValueError('unknown_experiment_schema')
    if not isinstance(config.get('experiment_id'), str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', config['experiment_id']):
        raise ValueError('invalid_experiment_id')
    if type(config.get('simulation')) is not bool:
        raise ValueError('simulation_flag_required')
    timestamp(config.get('statistics_cutoff'))
    cases = config.get('cases')
    if not isinstance(cases, list) or not cases:
        raise ValueError('nonempty_frozen_cases_required')
    ids = []
    for row in cases:
        if not isinstance(row, dict) or not isinstance(row.get('case_id'), str) or not row['case_id']:
            raise ValueError('exact_case_id_required')
        ids.append(row['case_id'])
        for key in ['source_sha256', 'original_tree_sha256']:
            if not is_sha(row.get(key)):
                raise ValueError('invalid_'+key)
        if not isinstance(row.get('target_arch'), str) or not row['target_arch']:
            raise ValueError('target_arch_required')
    if len(ids) != len(set(ids)):
        raise ValueError('duplicate_case_id')
    if config.get('case_set_sha256') != digest(cases):
        raise ValueError('case_set_sha256_mismatch')
    identity = config.get('identity')
    if not isinstance(identity, dict):
        raise ValueError('frozen_identity_required')
    for key, length in [('agent_git_sha', 40), ('agent_zip_sha256', 64)]:
        if not is_sha(identity.get(key), length):
            raise ValueError('invalid_'+key)
    for key in ['model', 'environment']:
        if not isinstance(identity.get(key), dict) or not identity[key]:
            raise ValueError('frozen_'+key+'_required')
    if not isinstance(identity.get('runner_version'), str) or not identity['runner_version']:
        raise ValueError('runner_version_required')
    if type(identity.get('round_limit')) is not int or identity['round_limit'] < 1:
        raise ValueError('positive_round_limit_required')
    if identity.get('selection_rule') != 'first_pass_else_last_legal_v1':
        raise ValueError('unsupported_frozen_selection_rule')
    scoring = identity.get('scoring', {})
    if not isinstance(scoring, dict) or not is_sha(scoring.get('commit'), 40) or not is_sha(scoring.get('sha256')) or not scoring.get('path'):
        raise ValueError('scoring_path_commit_sha256_required')
    inputs = config.get('inputs')
    if not isinstance(inputs, list):
        raise ValueError('inputs_list_required')
    for source in inputs:
        if not isinstance(source, dict) or not source.get('path') or not isinstance(source.get('format'), str):
            raise ValueError('input_path_format_required')
    return config
