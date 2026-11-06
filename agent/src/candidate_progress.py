"""Bounded Hosted planning before a first edit, and recovery after refusals."""
from collections import Counter
from copy import deepcopy
import re

from .common import digest, json_bytes


FOCUS_AFTER_REQUESTS = 12
FOCUSED_PROBE_REQUESTS = 2
MAX_EVIDENCE_RENEWALS = 3
RECOVERY_REQUESTS = 4
SOURCE_READS = {'read_file', 'read_lines', 'read_context'}
PROBE_TOOLS = SOURCE_READS | {'read_log_window', 'locate_source', 'inspect_build'}
DECISION_TOOLS = {'apply_edits', 'finish'}
RECOVERY_CODES = {
    'Edit requires a previously observed source version': 'source_edit_version_unobserved',
    'Source SHA-256 precondition is stale': 'source_edit_stale_version',
    'Full replacement requires observation': 'source_edit_full_read_required',
    'Local edit ranges must not overlap': 'source_edit_ranges_overlap',
    'Edit must change source content': 'source_edit_no_change',
    'Edit must preserve CRLF': 'source_edit_line_endings',
    'Candidate fails Python syntax check': 'source_edit_syntax_invalid',
    'Source exceeds configured source text limit': 'source_edit_size_limit',
    'Unexpected edit field': 'invalid_edit_parameters',
    'Unsupported source edit kind': 'invalid_edit_parameters',
}


def edit_refusal_code(receipt):
    value = receipt.get('error_code') or receipt.get('error', '')
    for prefix, code in RECOVERY_CODES.items():
        if value.startswith(prefix):
            return code
    code = value.split(':', 1)[0]
    return code if re.fullmatch('[a-z][a-z0-9_]{0,95}', code) else 'edit_preflight_refused'


class CandidateProgress:
    def __init__(self, threshold=FOCUS_AFTER_REQUESTS):
        self.threshold = threshold
        self.answered = 0
        self.first_legal_edit_request = None
        self.focus_started_at = None
        self.probes_left = 0
        self.probe_evidence = []
        self.plan_available = True
        self.evidence_renewals = 0
        self.recovery = None
        self.recovery_evidence = []
        self.exhausted = []
        self.refusals = Counter()
        self.recoveries_started = self.recoveries_resolved = self.recovery_requests = 0

    def scope(self, remaining_calls, has_candidate):
        if self.recovery:
            route = self.recovery['route']
            target = self.recovery['target']
            if route == 'read' and remaining_calls >= 3:
                names = SOURCE_READS if target['tool'] in SOURCE_READS else {target['tool']}
                if self.recovery['code'] == 'source_edit_match_not_unique':
                    names = names | {'search_text'}
                return 'edit_recovery_read', sorted(names | {'finish'})
            if route == 'rethink' and remaining_calls >= 3:
                return 'edit_recovery_rethink', sorted(PROBE_TOOLS | DECISION_TOOLS | {'record_hypothesis'})
            return 'edit_recovery_retry', sorted(DECISION_TOOLS)
        if has_candidate or self.first_legal_edit_request is not None:
            return 'normal', None
        if self.focus_started_at is None and self.answered >= self.threshold:
            self.focus_started_at = self.answered + 1
            self.probes_left = FOCUSED_PROBE_REQUESTS
        if self.focus_started_at is None:
            return 'normal', None
        if self.probes_left and remaining_calls >= 3:
            return 'candidate_probe', sorted(PROBE_TOOLS | DECISION_TOOLS)
        may_replan = self.plan_available and self.evidence_renewals < MAX_EVIDENCE_RENEWALS and remaining_calls >= 4
        names = DECISION_TOOLS | ({'record_hypothesis'} if may_replan else set())
        return 'candidate_decision', sorted(names)

    def guidance(self, phase, tools):
        if phase.startswith('edit_recovery_'):
            return {**deepcopy(self.recovery), 'instruction': {
                'edit_recovery_read': 'Read the specified source target at its current version, then correct the edit.',
                'edit_recovery_retry': 'Correct the indicated arguments or submit a different evidence-supported edit.',
                'edit_recovery_rethink': 'Address the specific refusal. Read a discriminating source location or choose '
                                         'a different supported repair mechanism.',
            }[phase]}
        instruction = 'Apply a supported edit or finish with the precise unresolved gap.'
        if phase == 'candidate_probe':
            instruction = ('Use a targeted read only for an unresolved fact needed to decide the edit. '
                           'Apply a supported edit as soon as the necessary evidence is present.')
        elif 'record_hypothesis' in tools:
            instruction += (' To continue investigating, record a revised hypothesis with a newly observed '
                            'support or counterevidence ID and one concrete next probe.')
        return {'probes_remaining': self.probes_left, 'instruction': instruction}

    def target_matches(self, name, decision):
        target = self.recovery['target']['arguments']
        if 'path' in target:
            return (decision.get('pattern') if name == 'search_text' else decision.get('path')) == target['path']
        return name == 'list_files' and decision.get('prefix', '') == target.get('prefix', '')

    def _read_addresses_refusal(self, name, receipt):
        target = self.recovery['target']['arguments']
        if name == 'list_files':
            return True
        if name == 'search_text':
            return bool(receipt.get('matches'))
        if name not in SOURCE_READS:
            return False
        required = self.recovery['detail'].get('required_range')
        if self.recovery['code'] == 'source_edit_full_read_required':
            required = (0, receipt['total'])
        if required is not None:
            offset, end = required
            for left, right in receipt.get('observed_ranges', []):
                if left > offset:
                    break
                offset = max(offset, right)
                if offset >= end:
                    return True
            if offset < end:
                target['offset'] = offset
                target['limit'] = min(target['limit'], end - offset)
                return False
            return True
        offset = target.get('offset', 0)
        return receipt.get('offset', 0) <= offset < receipt.get('end_offset', 0) or (
            offset == receipt.get('offset') == receipt.get('end_offset') == receipt.get('total'))

    def _start_recovery(self, receipt):
        code = receipt['error_code']
        self.refusals[code] += 1
        target = receipt.get('recovery')
        if not isinstance(target, dict) or target.get('tool') not in SOURCE_READS | {'list_files'}:
            target = None
        location = [target['tool'], target['arguments'].get('path'), target['arguments'].get('prefix')] if target else None
        key = digest(json_bytes([code, location, receipt.get('sha256'), receipt.get('condition_sha256'),
                                 receipt.get('path'), sorted(receipt.get('options', []))]))
        if key in self.exhausted:
            return
        route = 'read' if target else 'retry' if (
            code in {'invalid_tool_parameters', 'invalid_edit_parameters', 'conflicting_tool_batch',
                     'source_edit_ranges_overlap', 'source_edit_no_change', 'source_edit_line_endings',
                     'source_edit_syntax_invalid', 'source_edit_size_limit'}
            or receipt.get('retryable') is False) else 'rethink'
        remaining = self.recovery['remaining'] if self.recovery else RECOVERY_REQUESTS
        if self.recovery is None:
            self.recoveries_started += 1
        previous_keys = self.recovery['keys'] if self.recovery else []
        self.recovery = {'code': code, 'target': deepcopy(target), 'route': route,
                         'remaining': remaining, 'keys': list(dict.fromkeys([*previous_keys, key])),
                         'detail': {k: deepcopy(receipt[k]) for k in
                                    ('field', 'path', 'sha256', 'match_count', 'required_fields',
                                     'options', 'scope_conflicts', 'required_range',
                                     'suggested_next_action') if k in receipt}}
        self.recovery_evidence = []

    def observe(self, phase, names, receipts, new_evidence, request, has_candidate):
        self.answered += 1
        if phase.startswith('edit_recovery_') and self.recovery:
            self.recovery_requests += 1
            self.recovery['remaining'] -= 1
        if phase == 'candidate_probe':
            self.probes_left -= 1
            self.probe_evidence = list(dict.fromkeys([*self.probe_evidence, *new_evidence]))[-64:]
        for name, receipt in zip(names, receipts):
            if name == 'apply_edits':
                if receipt.get('ok'):
                    if has_candidate and self.first_legal_edit_request is None:
                        self.first_legal_edit_request = request
                    if self.recovery:
                        self.recoveries_resolved += 1
                    self.recovery = None
                    self.recovery_evidence = []
                else:
                    self._start_recovery(receipt)
            elif phase == 'candidate_decision' and name == 'record_hypothesis':
                ids = set(receipt.get('support_ids', [])) | set(receipt.get('counter_ids', []))
                if (self.evidence_renewals < MAX_EVIDENCE_RENEWALS and receipt.get('ok')
                        and receipt.get('next_probe') and ids.intersection(self.probe_evidence)):
                    self.probes_left = FOCUSED_PROBE_REQUESTS
                    self.probe_evidence = []
                    self.evidence_renewals += 1
                else:
                    self.plan_available = False
            elif self.recovery and receipt.get('ok'):
                if phase == 'edit_recovery_read' and self._read_addresses_refusal(name, receipt):
                    self.recovery['route'] = 'retry'
                if phase == 'edit_recovery_rethink' and name in PROBE_TOOLS:
                    self.recovery['route'] = 'retry'
                if phase in {'edit_recovery_read', 'edit_recovery_rethink'}:
                    self.recovery_evidence.extend(receipt.get('evidence_ids', []))
        self.recovery_evidence = list(dict.fromkeys(self.recovery_evidence))[-16:]
        if self.recovery and self.recovery['remaining'] <= 0:
            self.exhausted = list(dict.fromkeys([*self.exhausted, *self.recovery['keys']]))[-32:]
            self.recovery = None
            self.recovery_evidence = []
            if self.first_legal_edit_request is None:
                if self.focus_started_at is None:
                    self.focus_started_at = self.answered + 1
                self.probes_left = 0

    def report(self):
        return {key: getattr(self, key) for key in
                ('first_legal_edit_request', 'focus_started_at', 'evidence_renewals',
                 'recoveries_started', 'recoveries_resolved', 'recovery_requests', 'refusals')}

    def export(self):
        return deepcopy(vars(self))

    @classmethod
    def restore(cls, data):
        state = cls(data['threshold'])
        if set(data) != set(vars(state)):
            raise ValueError('invalid_candidate_progress')
        state.__dict__.update(deepcopy(data))
        state.refusals = Counter(state.refusals)
        return state
