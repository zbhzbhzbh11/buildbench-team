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
        phase = context.workflow.get('workflow_phase','locate')
        desired = min(2048, self.cap)
        if phase == 'candidate' and context.sources:
            largest = max((len(x['content'].encode('utf-8')) for s in context.sources.values() for x in s['fragments']), default=0)
            desired = min(self.cap, max(1024, largest+512))
        if phase in ('check','finalize') or remaining_calls <= 1 or remaining_tokens < 12000:
            phase, desired = 'finalize', min(self.cap, 1024)
        if context.last_error == 'output_incomplete':
            phase = 'protocol_correction'
            desired = min(self.cap, max(1024, self.previous_output*2))
        return phase, max(512, desired)

    def plan(self, provider, prompt, context, case_budget, ledger, *, stage, input_price,
             output_price, pricing_basis, remaining_calls):
        summary = case_budget.summary()
        phase, output = self.output(context, summary['remaining_tokens'], remaining_calls)
        recommendation = ('Inspect a concrete missing source/log range; record judgment at the checkpoint.' if phase in ('locate','fill_gap') else
                          'Use observed exact current fragments for a justified local edit, or finish with missing evidence.' if phase == 'candidate' else
                          'Finish coherently or make a small justified candidate from existing current evidence; stop low-value exploration.')
        status = {'remaining_calls': remaining_calls, 'remaining_tokens': summary['remaining_tokens'],
                  'known_actual_tokens': summary['known_actual_tokens'], 'unknown_reserved_tokens': summary['unknown_reserved_tokens'],
                  'remaining_seconds': round(summary['remaining_seconds'], 1), 'phase': phase,
                  'recommendation': recommendation, 'workflow_phase':context.workflow.get('workflow_phase','locate')}
        # Future requests are soft planning estimates from the actual minimal
        # payload; no hypothetical HTTP/usage records are reserved in either ledger.
        minimum_history,_=context.rebuild(2,status)
        minimum_bytes=len(provider.prepare(prompt,minimum_history,512))
        # A simple candidate may carry its diagnosis in apply_edits. Estimate
        # that supported combined request plus finish, without mandating an
        # extra paid diagnosis-only turn.
        followup_outputs=([min(self.cap,4096),min(self.cap,1024)] if phase in ('locate','fill_gap','diagnose') else [min(self.cap,1024)])
        planned_followup=sum(len(provider.prepare(prompt,minimum_history,x))+512+x for x in followup_outputs)
        status['planned_followup_reservation']={'estimated_tokens':planned_followup,'estimated_calls':len(followup_outputs),
            'stages':(['diagnosis_and_candidate_with_inline_diagnosis','finalize'] if len(followup_outputs)==2 else ['finalize']),
            'minimal_payload_bytes':minimum_bytes,'basis':'actual current minimal payload; future evidence/usage unknown',
            'soft_only':True,'fits_remaining_tokens':planned_followup<=summary['remaining_tokens']}
        if phase in ('locate','fill_gap') and planned_followup>summary['remaining_tokens']:
            context.workflow['workflow_phase']='diagnose'
            context.workflow['checkpoint_reason']='Minimal edit/finalization request estimates approach remaining budget; make an explicit decision early.'
            phase='diagnose'
            status['phase']='diagnose'
            status['recommendation']='Record a concise evidence-bound judgment and candidate or missing discriminator now; preserve edit and finalization room.'
            status['workflow_phase']='diagnose'
        adjustments = []
        history, detail = context.rebuild(0, status)
        original = len(provider.prepare(prompt, history, output))
        body = b''
        code = None
        # Build actual payload every time; never reserve the rejected candidates.
        for level in range(3):
            if level:
                if level == 2:
                    # Context receives the actual history bytes left after fixed
                    # prompt/schema framing and the unchanged hard reservation.
                    # Soft future room can request stronger compaction but must
                    # never become a new reason to reject a legal request.
                    fixed = len(provider.prepare(prompt,[],output))
                    hard_history = summary['remaining_tokens']-512-output-fixed+2
                    soft_history = hard_history-planned_followup
                    status['context_history_byte_limit']=max(0,soft_history if soft_history>0 else hard_history)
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
                if level == 2 or detail.get('retained_recent_tool_group') or len(body)+512+output+planned_followup<=summary['remaining_tokens']:
                    break
                # A fit current request can still exhaust the room for a simple
                # candidate and finish. Try the next local compaction first.
                continue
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
                   'not_sent_reason': code,'workflow_phase':context.workflow.get('workflow_phase','locate'),
                   'planned_followup_reservation':status['planned_followup_reservation'],**detail}
        return Plan(body if code is None else None, history, output, metrics, code)
