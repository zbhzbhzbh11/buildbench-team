"""Checkable analysis summaries, not private reasoning or invented observations."""
from __future__ import annotations
import re
from .common import AgentError, digest, json_bytes

def capture(data, evidence, tree_sha, log_sha, environment_sha, cycle):
    by_id = {e['id']: e for e in evidence}
    refs = set(data.get('evidence_ids', []))
    for hypothesis in data.get('hypotheses', []):
        refs.update(hypothesis['evidence_ids'])
    dependencies = {by_id[r]['path']: by_id[r]['file_sha256'] for r in refs
                    if r in by_id and by_id[r].get('kind') == 'source'}
    hypotheses = [{'claim': h['claim'][:600], 'evidence_ids': h['evidence_ids'][:10],
                   'unknowns': [x[:240] for x in h['unknowns'][:3]], 'status': 'unverified'}
                  for h in data.get('hypotheses', [])[:3]]
    record = {'id': f'A{cycle}', 'decision_cycle': cycle, 'summary': data.get('summary', '')[:1000],
              'hypotheses': hypotheses, 'expected_change': data.get('expected_change', '')[:600],
              'dependencies': dependencies, 'tree_sha256': tree_sha, 'log_sha256': log_sha,
              'environment_sha256': environment_sha, 'validation': None,
              'next_steps': data.get('gaps', [])[:3], 'origin': 'model_analysis_unverified'}
    # Large untrusted gap reasons are shortened without changing tool parameters.
    record['next_steps'] = [{**g, 'reason': g['reason'][:300]} for g in record['next_steps']]
    return record

def validate_memory(record):
    keys = {'id', 'decision_cycle', 'summary', 'hypotheses', 'expected_change', 'dependencies',
            'tree_sha256', 'log_sha256', 'environment_sha256', 'validation', 'next_steps', 'origin'}
    if type(record) is not dict or set(record) != keys or record['origin'] != 'model_analysis_unverified':
        raise AgentError('Invalid analysis memory')
    if type(record['decision_cycle']) is not int or not 1 <= record['decision_cycle'] <= 20:
        raise AgentError('Invalid analysis cycle')
    if record['id'] != f"A{record['decision_cycle']}":
        raise AgentError('Invalid analysis identity')
    for key in ['tree_sha256', 'log_sha256', 'environment_sha256']:
        if type(record[key]) is not str or not re.fullmatch('[0-9a-f]{64}', record[key]):
            raise AgentError('Invalid analysis binding')
    if type(record['dependencies']) is not dict or len(record['dependencies']) > 30:
        raise AgentError('Invalid analysis dependencies')
    from .policy_guard import relative_path
    for path, sha in record['dependencies'].items():
        relative_path(path)
        if type(sha) is not str or not re.fullmatch('[0-9a-f]{64}', sha):
            raise AgentError('Invalid analysis source hash')
    if (type(record['summary']) is not str or len(record['summary']) > 1000 or
            type(record['expected_change']) is not str or len(record['expected_change']) > 600 or
            type(record['hypotheses']) is not list or len(record['hypotheses']) > 3 or
            type(record['next_steps']) is not list or len(record['next_steps']) > 3 or len(json_bytes(record)) > 18000):
        raise AgentError('Analysis memory exceeds bounds')
    for h in record['hypotheses']:
        if (type(h) is not dict or set(h) != {'claim', 'evidence_ids', 'unknowns', 'status'} or
                h['status'] != 'unverified' or type(h['claim']) is not str or len(h['claim']) > 600 or
                type(h['unknowns']) is not list or len(h['unknowns']) > 3 or
                any(type(x) is not str or len(x) > 240 for x in h['unknowns']) or
                type(h['evidence_ids']) is not list or len(h['evidence_ids']) > 10 or
                any(type(x) is not str or not re.fullmatch(r'(?:R[1-9][0-9]*)?E[1-9][0-9]*', x) for x in h['evidence_ids'])):
            raise AgentError('Invalid remembered hypothesis')
    from .diagnostic_contract import validate_target, RECOVERABLE
    for gap in record['next_steps']:
        if (type(gap) is not dict or set(gap) != {'kind', 'reason', 'tool', 'args', 'evidence_ids'} or
                gap['kind'] not in RECOVERABLE or type(gap['reason']) is not str or len(gap['reason']) > 300 or
                type(gap['evidence_ids']) is not list or len(gap['evidence_ids']) > 10 or
                any(type(x) is not str or not re.fullmatch(r'(?:R[1-9][0-9]*)?E[1-9][0-9]*', x) for x in gap['evidence_ids']) or
                type(gap['args']) is not dict):
            raise AgentError('Invalid remembered gap')
        validate_target(gap['tool'], gap['args'], {gap['args'].get('path'): {}})
    if record['validation'] is not None:
        v = record['validation']
        if (type(v) is not dict or set(v) != {'status', 'task_id', 'primary_error', 'log_sha256', 'validation_kind'} or
                v['status'] not in {'failed', 'succeeded', 'timeout', 'infrastructure_error'} or
                v['validation_kind'] not in {'real', 'synthetic'} or
                any(type(v[k]) is not str for k in v) or len(v['primary_error']) > 800 or
                not re.fullmatch('[0-9a-f]{64}', v['log_sha256'])):
            raise AgentError('Invalid remembered validation')
    return record

def refresh(records, files, tree_sha, log_sha, environment_sha):
    result = []
    for record in records:
        validate_memory(record)
        unchanged = all(p in files and files[p]['sha256'] == sha for p, sha in record['dependencies'].items())
        current = unchanged and record['tree_sha256'] == tree_sha and record['log_sha256'] == log_sha and record['environment_sha256'] == environment_sha
        result.append({**record, 'scope': 'current_analysis_unverified' if current else 'historical_needs_recheck',
                       'source_dependencies_unchanged': unchanged})
    return result
