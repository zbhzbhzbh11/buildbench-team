"""Optional historical observations bound to current source/log, never permissions."""
import hashlib
import json
import os
import stat
from .common import AgentError, digest, strict_json
from .environment_profile import normalize_arch
from .policy_guard import checked_file, no_links, MAX_TREE_BYTES, MAX_FILES


def source_identity(repo):
    """Same explicit raw-tree format as the host; includes packaging metadata.

    Merely computing this identity never adds SourceTools observations.
    """
    repo = no_links(repo).resolve()
    entries = {}
    total = 0
    for directory, dirs, files in os.walk(repo, followlinks=False):
        for name in sorted(dirs + files):
            path = repo / os.path.relpath(os.path.join(directory, name), repo)
            relative = path.relative_to(repo).as_posix()
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode):
                if not path.resolve().is_relative_to(repo):
                    raise AgentError('history_source_link_escapes')
                entries[relative] = {'link': os.readlink(path)}
            elif stat.S_ISREG(info.st_mode):
                if info.st_nlink != 1:
                    raise AgentError('history_source_hardlink')
                total += info.st_size
                if total > MAX_TREE_BYTES:
                    raise AgentError('history_source_too_large')
                with path.open('rb') as stream:
                    checksum = hashlib.file_digest(stream, 'sha256').hexdigest()
                entries[relative] = {'sha256': checksum, 'mode': stat.S_IMODE(info.st_mode)}
            elif not stat.S_ISDIR(info.st_mode):
                raise AgentError('history_source_special_file')
            if len(entries) > MAX_FILES:
                raise AgentError('history_source_too_many_files')
    return digest(json.dumps(entries, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode())


def _strings(value, count, width):
    if not isinstance(value, list) or len(value) > count or any(
            not isinstance(x, str) or not x.strip() or len(x) > width for x in value):
        raise AgentError('invalid_history_text')
    return list(value)


def load_attempt_context(workspace, environment):
    path = workspace.root / 'input/repair-history.json'
    if not path.exists() and not path.is_symlink():
        return {'status': 'absent', 'requires_reconsideration': False,
                'grants_source_observation': False, 'attempts': []}
    try:
        path = checked_file(workspace.root / 'input', 'repair-history.json')
        if path.stat().st_size > 128000:
            raise AgentError('history_too_large')
        data = strict_json(path.read_text(encoding='utf-8'))
        if not isinstance(data, dict) or data.get('schema_version') != 'repair-history.1':
            raise AgentError('history_schema_mismatch')
        if (data.get('case_id') != workspace.metadata.get('case_id') or
                normalize_arch(data.get('target_arch')) != normalize_arch(environment.get('target_arch')) or
                normalize_arch(data.get('target_arch')) == 'unknown' or
                data.get('source_sha256') != source_identity(workspace.repo) or
                data.get('log_sha256') != digest(workspace.log.read_bytes())):
            raise AgentError('history_binding_mismatch')
        attempts = data.get('attempts')
        if not isinstance(attempts, list) or not 1 <= len(attempts) <= 8:
            raise AgentError('history_attempts_invalid')
        selected = []
        for row in attempts:
            if not isinstance(row, dict) or row.get('observed_outcome') != 'failed':
                raise AgentError('history_not_failed_build_observation')
            diff = row.get('diff')
            failure = row.get('observed_failure_sha256')
            if not isinstance(diff, str) or len(diff) > 16000 or not isinstance(failure, str) or len(failure) != 64:
                raise AgentError('history_record_invalid')
            selected.append({'failure_signature': _strings(row.get('failure_signature'), 3, 1000),
                             'hypotheses': _strings(row.get('hypotheses'), 4, 2000),
                             'diff': diff, 'observed_outcome': 'failed', 'observed_failure_sha256': failure})
        if selected[-1]['observed_failure_sha256'] != data['log_sha256']:
            raise AgentError('history_latest_build_mismatch')
        return {'status': 'bound_untrusted_history', 'requires_reconsideration': True,
                'grants_source_observation': False, 'root_cause_verified': False,
                'original_failure': _strings(data.get('original_failure'), 3, 1000),
                'attempts': selected,
                'instruction': 'Historical observations, not authenticated build authority. Compare the new failure with old predictions; '
                               'different diagnostics do not prove a regression or disprove a hypothesis. Reread current source.'}
    except (AgentError, OSError, UnicodeError, ValueError, TypeError):
        return {'status': 'ignored', 'reason': 'invalid_or_stale_optional_history',
                'requires_reconsideration': False, 'grants_source_observation': False, 'attempts': []}


def make_handoff(report):
    context = report.get('attempt_context', {})
    signature = [row['text'][:1000] for row in report['initial_failure'].get('candidates', [])[:3]]
    hypotheses = [row['hypothesis'][:2000] for row in report.get('edit_analyses', [])[-4:]]
    return {'schema_version': 'repair-handoff.1',
            'original_failure': context.get('original_failure', signature),
            'previous_attempts': context.get('attempts', [])[-7:],
            'current_attempt': {'failure_signature': signature, 'hypotheses': hypotheses,
                                'diff': report['candidate'].get('diff', '')[:16000]},
            'root_cause_verified': False,
            'instruction': 'Host must bind this untrusted summary to the exact next source and actual failed build log. '
                           'No historical ready verdict, credential or source permission is exported.'}
