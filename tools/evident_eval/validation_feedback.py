"""Identity-bound development feedback, independent of the legacy full-log gate."""
import copy
import hashlib
import pathlib
import re

SCHEMA = 'buildbench-validation-feedback-v1'
LEGACY_MAPPING_VERSION = 'validation-status-v1'
MAPPING_VERSION = 'validation-status-v2'
BINDINGS = ('experiment_id', 'case_id', 'round', 'candidate_sha256', 'original_sha256', 'task_id', 'route')
COMPLETENESS = {'full_public', 'public_excerpt', 'truncated', 'unknown', 'missing'}
MAX_LOG_BYTES = 16 * 1024 * 1024
SOURCE_KINDS = {'compiler_diagnostic', 'linker_diagnostic', 'test_failure', 'build_configuration_failure', 'candidate_delivery_failure'}


def _status(raw, mapping_version=MAPPING_VERSION):
    if not isinstance(raw, str):
        return 'unknown'
    if mapping_version == MAPPING_VERSION:
        if raw in ('checking', 'preparing', 'canonicalizing', 'building', 'cancelling'):
            return 'waiting'
        if raw in ('infrastructure_error', 'invalid_patch'):
            return 'blocked'
    return {'succeeded': 'passed', 'passed': 'passed', 'success': 'passed',
            'failed': 'failed', 'build_failed': 'failed', 'source_failure': 'failed',
            'invalid_worktree': 'blocked', 'queued': 'waiting', 'running': 'waiting',
            'system_error': 'blocked', 'cancelled': 'blocked', 'timeout': 'blocked'}.get(raw, 'unknown')


def normalize_feedback(request, raw):
    """Map explicit upstream facts; text alone never diagnoses source failure."""
    value = copy.deepcopy(raw)
    for key in BINDINGS + ('bundle_sha256',):
        if key in request:
            if key in value and value[key] != request[key]:
                raise ValueError('feedback_binding_mismatch:' + key)
            value[key] = request[key]
    status = value.get('raw_status', value.get('status', 'unknown'))
    value.update(schema=SCHEMA, raw_status=status, status=_status(status), mapping_version=MAPPING_VERSION)
    value.setdefault('phase', 'unknown')
    value.setdefault('log', None)
    value.setdefault('evidence_context', {})
    if value['status'] == 'passed':
        value['category'] = 'passed'
    elif value['status'] == 'waiting':
        value['category'] = 'undetermined'
    elif status in ('system_error', 'infrastructure_error', 'login_required', 'session_expired'):
        value['category'] = 'environment_blocked'
    elif status in ('cancelled', 'timeout', 'invalid_worktree', 'invalid_patch'):
        value['category'] = 'runner_blocked'
    elif value['status'] == 'unknown':
        value['category'] = 'undetermined'
    elif value.get('category') not in ('source_failure', 'environment_blocked', 'runner_blocked', 'undetermined'):
        value['category'] = 'undetermined'
    value['actionable'] = False
    return value


def _file(ref, allowed_roots):
    from .case_catalog import plain
    path = plain(ref['path'])
    resolved = path.resolve(strict=True)
    if not any(resolved.is_relative_to(plain(root).resolve()) for root in allowed_roots):
        raise ValueError('feedback_log_path_outside_allowed_roots')
    if not resolved.is_file() or resolved.stat().st_size > MAX_LOG_BYTES:
        raise ValueError('feedback_log_size_limit')
    data = resolved.read_bytes()
    if ref.get('bytes') != len(data) or ref.get('sha256') != hashlib.sha256(data).hexdigest():
        raise ValueError('feedback_log_identity_changed')
    return data.decode('utf-8', errors='replace')


def validate_feedback(request, value, allowed_roots):
    """Revalidate immutable identities, original log and explicit diagnostic evidence."""
    value = copy.deepcopy(value)
    mapping_version = value.get('mapping_version')
    if value.get('schema') != SCHEMA or mapping_version not in (LEGACY_MAPPING_VERSION, MAPPING_VERSION):
        raise ValueError('feedback_schema_or_mapping_version')
    if request.get('route') not in ('official', 'local') or not 1 <= request.get('round', 0) <= 3:
        raise ValueError('feedback_request_route_or_round')
    for key in BINDINGS + (('bundle_sha256',) if request['route'] == 'official' else ()):
        if key not in request or value.get(key) != request[key] or not request[key]:
            raise ValueError('feedback_binding_mismatch:' + key)
    for key in ('candidate_sha256', 'original_sha256') + (('bundle_sha256',) if request['route'] == 'official' else ()):
        if not re.fullmatch('[0-9a-f]{64}', request[key]):
            raise ValueError('feedback_invalid_hash:' + key)
    if value.get('status') != _status(value.get('raw_status'), mapping_version):
        raise ValueError('feedback_status_mapping_changed')
    if value.get('category') not in ('passed', 'source_failure', 'environment_blocked', 'runner_blocked', 'undetermined'):
        raise ValueError('feedback_category')
    ref = value.get('log')
    text = None
    if ref:
        if ref.get('completeness') not in COMPLETENESS:
            raise ValueError('feedback_log_completeness_required')
        if ref.get('completeness') != 'missing':
            text = _file(ref, allowed_roots)
    context = value.get('evidence_context') or {}
    excerpt = context.get('excerpt', '')
    if excerpt and text is not None and excerpt not in text:
        raise ValueError('feedback_excerpt_not_in_log')
    if value['status'] == 'passed':
        if request['route'] == 'local' and not all(value.get(key) is True for key in (
                'complete_build', 'required_checks_passed', 'environment_bound')):
            raise ValueError('local_success_complete_checks_bound_environment_required')
        evidence = value.get('artifact_evidence')
        if not evidence and value.get('artifacts'):
            evidence = value['artifacts']
        rows = evidence if isinstance(evidence, list) else [evidence]
        if not any(isinstance(row, dict) and row.get('verified') is True
                   and row.get('candidate_sha256') == request['candidate_sha256']
                   and row.get('task_id') == request['task_id'] for row in rows):
            raise ValueError('feedback_success_evidence_required')
        if value['category'] != 'passed':
            raise ValueError('feedback_success_category_changed')
    structured = value.get('structured_evidence') or {}
    source = (value['status'] == 'failed' and value['category'] == 'source_failure'
              and text is not None and ref['completeness'] in ('full_public', 'public_excerpt', 'truncated')
              and bool(excerpt.strip()) and bool(context.get('reason', '').strip())
              and structured.get('kind') in SOURCE_KINDS
              and structured.get('source') == request['route']
              and structured.get('phase') == value.get('phase')
              and value.get('phase') not in (None, '', 'unknown')
              and bool(structured.get('location')) and structured['location'] in excerpt)
    value['actionable'] = bool(source)
    return value
