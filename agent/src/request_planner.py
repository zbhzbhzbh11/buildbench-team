"""At most three local preflights; the accepted bytes are the bytes sent."""
from __future__ import annotations

from dataclasses import dataclass

from .common import digest


@dataclass
class Plan:
    body: bytes | None
    history: list
    max_output: int
    metrics: dict
    code: str | None


class RequestPlanner:
    def __init__(self, max_output):
        if type(max_output) is not int or not 512 <= max_output <= 16000:
            raise ValueError('formal_output_cap_out_of_range')
        self.configured_cap = max_output
        self.cap = min(max_output,4096)
        self.previous_output = min(2048, self.cap)

    def output(self, context, remaining_tokens, remaining_calls):
        phase = 'evidence'
        desired = min(2048, self.cap)
        step = context.diagnosis.get('next_step', '').lower()
        if any(word in step for word in ('edit', 'patch', 'repair', '修改', '补丁', '编辑')) and context.sources:
            phase = 'candidate'
            largest = max((len(x['content'].encode('utf-8')) for s in context.sources.values() for x in s['fragments']), default=0)
            desired = min(self.cap, max(1024, largest+512))
        if context.candidate.get('modified_paths') or remaining_calls <= 2 or remaining_tokens < 12000:
            phase, desired = 'finalize', min(self.cap, 1024)
        if context.last_error == 'output_incomplete':
            phase = 'protocol_correction'
            desired = min(self.cap, max(1024, self.previous_output*2))
        return phase, max(512, desired)

    def plan(self, provider, prompt, context, case_budget, ledger, *, stage, input_price,
             output_price, pricing_basis, remaining_calls):
        summary = case_budget.summary()
        phase, output = self.output(context, summary['remaining_tokens'], remaining_calls)
        recommendation = ('Inspect a concrete missing source/log range; preserve room for an edit and finish.' if phase == 'evidence' else
                          'Use observed exact current fragments for a justified local edit, or finish with missing evidence.' if phase == 'candidate' else
                          'Finish coherently or make a small justified candidate from existing current evidence; stop low-value exploration.')
        status = {'remaining_calls': remaining_calls, 'remaining_tokens': summary['remaining_tokens'],
                  'known_actual_tokens': summary['known_actual_tokens'], 'unknown_reserved_tokens': summary['unknown_reserved_tokens'],
                  'remaining_seconds': round(summary['remaining_seconds'], 1), 'phase': phase,
                  'recommendation': recommendation, 'soft_edit_and_finish_space_tokens': 2048}
        adjustments = []
        history, detail = context.rebuild(0, status)
        original = len(provider.prepare(prompt, history, output))
        body = b''
        code = None
        # Build actual payload every time; never reserve the rejected candidates.
        for level in range(3):
            if level:
                history, detail = context.rebuild(level, status)
            if level == 2:
                # Compute the largest safe output for this exact minimal context.
                minimum_body = provider.prepare(prompt, history, 512)
                available = summary['remaining_tokens']-len(minimum_body)-512-3
                output = min(output, max(512, available))
                cost = ledger.preview(provider.capabilities.provider, stage, len(minimum_body), output,
                                      input_price, output_price, pricing_basis)
                if not cost['fits'] and cost['code'] == 'next_request_cost_reservation_insufficient':
                    output = 512
            body = provider.prepare(prompt, history, output)
            case = case_budget.preview(len(body), output)
            global_preview = ledger.preview(provider.capabilities.provider, stage, len(body), output,
                                            input_price, output_price, pricing_basis)
            code = case['code'] or global_preview['code']
            adjustments.append({'level': level, 'input_bytes': len(body), 'input_estimate_tokens': len(body)+512,
                                'max_output': output, 'reserved_tokens': len(body)+512+output, 'code': code,
                                **detail})
            if case['fits'] and global_preview['fits']:
                break
            if code not in ('next_request_reservation_insufficient', 'next_request_cost_reservation_insufficient'):
                break
        self.previous_output = output
        metrics = {'sent': False, 'phase': phase, 'original_input_bytes': original, 'input_bytes': len(body),
                   'configured_output_cap': self.configured_cap, 'stage_output_cap': self.cap,
                   'input_estimate_tokens': len(body)+512, 'max_output': output,
                   'reserved_tokens': len(body)+512+output, 'remaining_tokens_before': summary['remaining_tokens'],
                   'known_actual_tokens_before': summary['known_actual_tokens'],
                   'unknown_reserved_tokens_before': summary['unknown_reserved_tokens'],
                   'body_sha256': digest(body), 'adjustments': adjustments, 'adjustment_steps': len(adjustments)-1,
                   'not_sent_reason': code, **detail}
        return Plan(body if code is None else None, history, output, metrics, code)
