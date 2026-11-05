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
            if 'causal_context' in row:
                from .feedback_comparison import retained_context
                try:selected[-1]['causal_context']=retained_context(row['causal_context'])
                except (AgentError,TypeError,ValueError,RecursionError):selected[-1]['causal_context_status']='invalid_optional_context_ignored'
        if selected[-1]['observed_failure_sha256'] != data['log_sha256']:
            raise AgentError('history_latest_build_mismatch')
        return {'status': 'bound_untrusted_history', 'requires_reconsideration': True,
                'grants_source_observation': False, 'root_cause_verified': False,
                'original_failure': _strings(data.get('original_failure'), 3, 1000),
                'attempts': selected,
                'instruction': 'Historical observations, not authenticated build authority. Compare the new failure with old predictions; '
                               'different diagnostics do not prove a regression or disprove a hypothesis. Reread current source.'}
    except (AgentError, OSError, UnicodeError, ValueError, TypeError, RecursionError):
        return {'status': 'ignored', 'reason': 'invalid_or_stale_optional_history',
                'requires_reconsideration': False, 'grants_source_observation': False, 'attempts': []}


def make_handoff(report):
    context = report.get('attempt_context', {})
    signature = [row['text'][:1000] for row in report['initial_failure'].get('candidates', [])[:3]]
    hypotheses = [row['hypothesis'][:2000] for row in report.get('edit_analyses', [])[-4:]]
    causal=report.get('hypothesis_ledger',{}).get('handoff')
    hypotheses=(hypotheses+[row['claim'][:2000] for row in (causal or {}).get('hypotheses',[])])[-4:]
    def bounded(value,cap):return value.encode('utf-8')[:cap].decode('utf-8',errors='ignore')
    full_diff=report['candidate'].get('diff','')
    current={'failure_signature':signature,'hypotheses':[bounded(s,1000) for s in hypotheses],
             'diff':bounded(full_diff,8000),'diff_truncated':len(full_diff.encode('utf-8'))>8000}
    previous=[]
    for row in context.get('attempts',[])[-7:]:
        previous.append({'failure_signature':[bounded(s,600) for s in row.get('failure_signature',[])[:3]],
            'hypotheses':[bounded(s,600) for s in row.get('hypotheses',[])[:4]],
            'diff':bounded(row.get('diff',''),2000),'observed_outcome':'failed',
            'observed_failure_sha256':row['observed_failure_sha256']})
    # Keep bounded cumulative failed-edit records; old complete logs stay outside
    # the request. Older causal snapshots are not duplicated across every round.
    while previous and len(json.dumps(previous,ensure_ascii=False).encode())>40000:previous.pop(0)
    if causal:current['causal_context']=causal
    return {'schema_version': 'repair-handoff.1',
            'original_failure': context.get('original_failure', signature),
            'previous_attempts': previous,
            'current_attempt': current,
            'root_cause_verified': False,
            'instruction': 'Host must bind this untrusted summary to the exact next source and actual failed build log. '
                           'No historical ready verdict, credential or source permission is exported.'}


def development_history(context):
    """Project a host-validated development context into the common history.

    Call only after development_session.validate_context has bound the source,
    environment and actual latest failed log. Summaries remain untrusted.
    """
    attempts = context['attempts']
    if not attempts:
        return None
    reports = {row.get('candidate_sha256'): row for row in context.get('previous_repairs', [])
               if isinstance(row, dict)}
    selected = []
    for attempt in attempts[-8:]:
        feedback = attempt['feedback']
        prior = reports.get(attempt['candidate_sha256'], {})
        current = prior.get('repair_handoff', {}).get('current_attempt', {})
        diff = current.get('diff', prior.get('diff', ''))
        row = {
            'failure_signature': _strings(current.get('failure_signature', []), 3, 1000),
            'hypotheses': _strings(current.get('hypotheses', []), 4, 2000),
            'diff': diff[:16000] if isinstance(diff, str) else '',
            'observed_outcome': 'failed', 'observed_failure_sha256': feedback['log_sha256']}
        if 'causal_context' in current:
            from .feedback_comparison import retained_context
            try:
                row['causal_context'] = retained_context(current['causal_context'])
            except (AgentError, TypeError, ValueError, RecursionError):
                row['causal_context_status'] = 'invalid_optional_context_ignored'
        selected.append(row)
    return {'status': 'bound_untrusted_history', 'requires_reconsideration': True,
            'grants_source_observation': False, 'root_cause_verified': False,
            'original_failure': selected[0]['failure_signature'], 'attempts': selected}
