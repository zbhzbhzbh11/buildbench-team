"""Exact observation provenance and declared counterexamples, never execution proof."""
from copy import deepcopy
from .common import AgentError, digest


def text(value, name, maximum=4000):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise AgentError('invalid_witness_' + name)
    return value


def source_claims(claims, tools):
    if not isinstance(claims, list) or not 1 <= len(claims) <= 8:
        raise AgentError('source_claims_required: cite exact current observed source')
    checked = []
    for claim in claims:
        if not isinstance(claim, dict) or set(claim) != {'path', 'sha256', 'offset', 'quote'}:
            raise AgentError('invalid_source_claim')
        quote = text(claim['quote'], 'quote', 8000)
        start = claim['offset']
        if type(start) is not int or start < 0:
            raise AgentError('invalid_witness_offset')
        _, current, version = tools._text(claim['path'])
        if current[start:start + len(quote)] != quote:
            raise AgentError('source_quote_mismatch: copy exact text at the cited offset')
        tools.validate_citations([{'path': claim['path'], 'sha256': claim['sha256'],
                                  'offset': start, 'end_offset': start + len(quote)}])
        checked.append(deepcopy(claim))
    return checked


def validate_analysis(data, tools, *, log, visible_log_lines, previous_failure=False):
    if not isinstance(data, dict) or not data:
        raise AgentError('analysis_required: hypothesis, alternatives, prediction, source_claims, log_claims')
    result = {key: text(data.get(key), key, 2000) for key in ('hypothesis', 'prediction')}
    alternatives = data.get('alternatives')
    if not isinstance(alternatives, list) or not 1 <= len(alternatives) <= 4:
        raise AgentError('alternative_explanation_required')
    result['alternatives'] = [text(item, 'alternative', 2000) for item in alternatives]
    result['source_claims'] = source_claims(data.get('source_claims'), tools)
    claims = data.get('log_claims')
    if not isinstance(claims, list) or not 1 <= len(claims) <= 8:
        raise AgentError('log_claims_required')
    raw = log.read_bytes()
    lines = [line.rstrip('\r') for line in raw.decode('utf-8', errors='replace').split('\n')]
    for claim in claims:
        if not isinstance(claim, dict) or set(claim) != {'line', 'sha256', 'quote'}:
            raise AgentError('invalid_log_claim')
        line = claim['line']
        if type(line) is not int or line < 1 or line not in visible_log_lines:
            raise AgentError('analysis_log_not_visible')
        if claim['sha256'] != digest(raw) or line > len(lines) or claim['quote'] != lines[line - 1]:
            raise AgentError('log_quote_mismatch: cite the current immutable log verbatim')
    result['log_claims'] = deepcopy(claims)
    if previous_failure:
        if not isinstance(data.get('reconsideration'), str) or not data['reconsideration'].strip():
            raise AgentError('reconsideration_required: explain the old assumption and new contrary observation')
        result['reconsideration'] = text(data['reconsideration'], 'reconsideration')
    result['root_cause_verified'] = False
    return result


def validate_review_witness(data, tools):
    claims = source_claims(data.get('source_claims'), tools)
    checks = data.get('behavior_checks')
    if not isinstance(checks, list) or not 2 <= len(checks) <= 8:
        raise AgentError('behavior_coverage_required: normal and failure/boundary/compatibility examples')
    kinds = set()
    for check in checks:
        if not isinstance(check, dict) or set(check) != {'kind', 'input', 'expected', 'predicted', 'reason'}:
            raise AgentError('invalid_behavior_check')
        if check['kind'] not in {'normal', 'failure', 'boundary', 'compatibility'}:
            raise AgentError('invalid_behavior_kind')
        kinds.add(check['kind'])
        for field in ('input', 'expected', 'predicted', 'reason'):
            text(check[field], field, 2000)
        # Check the declared values, not arbitrary code or model-supplied eval.
        # Equal strings are not a proof that the prediction describes the source.
        if check['expected'].strip() != check['predicted'].strip():
            raise AgentError('behavior_counterexample: predicted value differs from expected')
    if 'normal' not in kinds or not kinds.intersection({'failure', 'boundary', 'compatibility'}):
        raise AgentError('behavior_coverage_required')
    return {'status': 'model_predicted_consistent', 'execution_verified': False,
            'source_claims': claims, 'behavior_checks': deepcopy(checks)}


def extend_specs(specs):
    string = {'type': 'string', 'minLength': 1, 'maxLength': 4000}
    claim = {'type': 'object', 'additionalProperties': False,
             'required': ['path', 'sha256', 'offset', 'quote'], 'properties': {
                 'path': string, 'sha256': {'type': 'string', 'minLength': 64, 'maxLength': 64},
                 'offset': {'type': 'integer', 'minimum': 0},
                 'quote': {'type': 'string', 'minLength': 1, 'maxLength': 8000}}}
    claims = {'type': 'array', 'minItems': 1, 'maxItems': 8, 'items': claim}
    log_claim = {'type': 'object', 'additionalProperties': False,
                 'required': ['line', 'sha256', 'quote'], 'properties': {
                     'line': {'type': 'integer', 'minimum': 1}, 'sha256': string, 'quote': string}}
    analysis = {'type': 'object', 'additionalProperties': False,
                'required': ['hypothesis', 'alternatives', 'prediction', 'source_claims', 'log_claims'],
                'properties': {'hypothesis': {**string, 'maxLength': 2000},
                               'prediction': {**string, 'maxLength': 2000},
                               'alternatives': {'type': 'array', 'minItems': 1, 'maxItems': 4, 'items': string},
                               'source_claims': claims, 'log_claims': {'type': 'array', 'minItems': 1, 'maxItems': 8, 'items': log_claim},
                               'reconsideration': string}}
    check = {'type': 'object', 'additionalProperties': False,
             'required': ['kind', 'input', 'expected', 'predicted', 'reason'],
             'properties': {**{k: string for k in ('input', 'expected', 'predicted', 'reason')},
                            'kind': {'type': 'string', 'enum': ['normal', 'failure', 'boundary', 'compatibility']}}}
    for spec in specs:
        fields = spec['parameters']['properties']
        if spec['name'] == 'apply_edits':
            fields['analysis'] = analysis
            spec['description'] += ' Normal edits need observed old_text/current version and a causal reason; analysis is optional. If supplied, all analysis quotes must be exact. Prior failure analysis must reconsider the old assumption.'
        if spec['name'] == 'review_candidate':
            fields['source_claims'] = claims
            fields['behavior_checks'] = {'type': 'array', 'minItems': 2, 'maxItems': 8, 'items': check}
            spec['description'] += ' Production ready requires current source_claims and concrete behavior_checks covering normal and failure/boundary/compatibility inputs. Use identical canonical text for equal expected/predicted values; no claim of execution.'
    return specs
