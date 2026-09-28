"""Validate actionable read-only gaps; never execute arbitrary model commands."""
from __future__ import annotations
from .common import AgentError, digest, json_bytes
from .policy_guard import classify_path

RECOVERABLE = {'missing_evidence', 'context_gap', 'contract_misunderstanding'}

def validate_target(tool, args, files):
    if type(args) is not dict:
        raise AgentError('Invalid gap tool arguments')
    if tool == 'read_file':
        if set(args) != {'path', 'start', 'count'} or args.get('path') not in files:
            raise AgentError('Gap file is outside indexed source')
        if type(args['start']) is not int or args['start'] < 1 or type(args['count']) is not int or not 1 <= args['count'] <= 160:
            raise AgentError('Invalid gap source window')
    elif tool == 'read_log_window':
        if set(args) != {'start', 'count'} or type(args['start']) is not int or args['start'] < 1 or type(args['count']) is not int or not 1 <= args['count'] <= 100:
            raise AgentError('Invalid gap log window')
    elif tool == 'search_text':
        if set(args) != {'query', 'pattern'} or any(type(args[k]) is not str for k in args) or not 1 <= len(args['query']) <= 100 or len(args['pattern']) > 200:
            raise AgentError('Invalid gap search')
    elif tool == 'list_files':
        if set(args) != {'pattern'} or type(args['pattern']) is not str or len(args['pattern']) > 200:
            raise AgentError('Invalid gap listing')
    else:
        raise AgentError('Unsupported gap tool')

def tasks(data, files, evidence, prefix=''):
    if data.get('stop_class', 'unknown') not in RECOVERABLE:
        return []
    result = []
    known = {e['id'] for e in evidence if not e.get('stale')}
    for gap in data.get('gaps', [])[:3]:
        if gap.get('kind') not in RECOVERABLE or not set(gap.get('evidence_ids', [])) <= known:
            raise AgentError('Gap references unknown/stale evidence')
        validate_target(gap['tool'], gap['args'], files)
        correction = None
        if gap['kind'] == 'contract_misunderstanding':
            if gap['tool'] != 'read_file':
                raise AgentError('Contract correction requires a specific source path')
            path = gap['args']['path']
            correction = {'path': path, 'file_sha256': files[path]['sha256'], 'hash_scope': 'entire_current_file',
                          'edit_contract': classify_path(path, prefix), 'fact_only': True}
        task = {'tool': gap['tool'], 'args': dict(gap['args']), 'reason': gap['reason'][:300],
                'kind': gap['kind'], 'correction': correction}
        task['fingerprint'] = digest(json_bytes({'tool': task['tool'], 'args': task['args'], 'kind': task['kind']}))
        if task['fingerprint'] not in {t['fingerprint'] for t in result}:
            result.append(task)
    return result

def content_identity(item):
    # IDs/request wording are not progress; actual ranges and content are.
    fields = {k: item[k] for k in ['kind', 'path', 'line_start', 'line_end', 'file_sha256', 'log_sha256',
                                 'text', 'matches', 'paths', 'total'] if k in item}
    return digest(json_bytes(fields))


def progress_identities(item):
    if item.get('kind') in {'source', 'log'}:
        identities = []
        for offset, line in enumerate(item.get('text', '').splitlines()):
            identities.append(digest(json_bytes({'kind': item['kind'], 'path': item.get('path'),
                'binding': item.get('file_sha256', item.get('log_sha256')),
                'line': item.get('line_start', 1) + offset, 'text': line})))
        return identities
    if item.get('kind') == 'search':
        return [digest(json_bytes({'match': x})) for x in item.get('matches', [])]
    if item.get('kind') == 'file_list':
        return [digest(json_bytes({'indexed_path': x})) for x in item.get('paths', [])]
    return []
