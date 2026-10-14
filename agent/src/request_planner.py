"""Freeze legal requests and preserve capacity for a real finish-only request."""
from __future__ import annotations

from dataclasses import dataclass
from copy import deepcopy
import json

from .common import digest
from .context_manager import encoded, merged


@dataclass
class Plan:
    body: bytes | None
    history: list
    max_output: int
    metrics: dict
    code: str | None
    allowed_tools: tuple | None = None


class RequestPlanner:
    def __init__(self, max_output):
        if type(max_output) is not int or not 512 <= max_output <= 16000:
            raise ValueError('formal_output_cap_out_of_range')
        self.configured_cap = max_output
        self.cap = min(max_output,4096)
        self.previous_output = min(2048, self.cap)

    @staticmethod
    def correction_scope(context, workflow=None):
        """Narrow a schema retry when current sources and cited logs are visible.

        The refused diagnosis is not used as a candidate or evidence. A new
        essential question can still be registered by a legal diagnosis; the
        next request then restores its read tools.
        """
        pending = context.workflow.get('schema_correction')
        semantic = False
        if not isinstance(pending, dict):
            pending = context.workflow.get('diagnosis_correction')
            semantic = isinstance(pending, dict)
        if (not isinstance(pending, dict) or pending.get('action') != 'record_diagnosis'
                or not context.sources or context.last_error == 'output_incomplete'
                or context.workflow.get('workflow_phase') in ('check', 'finalize')
                or context.diagnosis.get('status') == 'stale_after_source_change'
                or workflow is not None and workflow.pending_recovery):
            return None
        if any(g.get('status') in ('open', 'still_open') for g in context.workflow.get('gaps', [])):
            # An accepted question remains open until a legal judgment updates it.
            # Narrow only after its real, current, visible discriminator receipt;
            # status strings and rejected model arguments cannot establish readiness.
            if (workflow is None or not workflow._gap_judgment_ready(context)
                    or workflow.request_action_scope(context) != ('record_diagnosis', 'apply_edits', 'finish')):
                return None
        if semantic:
            references = pending.get('required_source_references')
            if (pending.get('reuse_visible_evidence') is not True
                    or not isinstance(references, list) or not 1 <= len(references) <= 8):
                return None
            # Refusal arguments are only correction hints. Recheck the actual
            # selected model view instead of accepting them as source facts.
            for ref in references:
                path = ref.get('path') if isinstance(ref, dict) else None
                state = context.sources.get(path, {})
                if (not state or context.current_versions.get(path) != state['sha256']
                        or ref.get('sha256') != state['sha256']):
                    return None
                required = ref.get('model_visible_ranges')
                visible = merged([[p['offset'], p['end_offset']] for p in context.visible.get(path, [])])
                if (not isinstance(required, list) or not required
                        or any(not isinstance(pair, list) or len(pair) != 2
                            or any(type(value) is not int for value in pair)
                            or not 0 <= pair[0] < pair[1]
                            or not any(a <= pair[0] and b >= pair[1] for a, b in visible)
                            for pair in required)):
                    return None
        else:
            for path, state in context.sources.items():
                if context.current_versions.get(path) != state['sha256']:
                    return None
                visible = merged([[p['offset'], p['end_offset']] for p in context.visible.get(path, [])])
                if any(not any(a <= start and b >= end for a, b in visible)
                        for start, end in state['observed_ranges']):
                    return None
        # Surrounding historical log lines are not required to correct a typed
        # field. New facts still require a legal diagnosis/gap and another turn;
        # actual diagnosis and edit validation never treats omitted text as read.
        if not context._cited_log_lines().issubset(context.visible_log_lines):
            return None
        return ('record_diagnosis', 'apply_edits', 'finish')

    def output(self, context, remaining_tokens, remaining_calls):
        phase = context.workflow.get('workflow_phase','locate')
        desired = min(2048, self.cap)
        if phase == 'candidate' and context.sources:
            largest = max((len(x['content'].encode('utf-8')) for s in context.sources.values() for x in s['fragments']), default=0)
            desired = min(self.cap, max(1024, largest+512))
        if phase in ('check','finalize') or remaining_calls is not None and remaining_calls <= 1 or remaining_tokens < 12000:
            phase, desired = 'finalize', min(self.cap, 1024)
        if context.last_error == 'output_incomplete' and (remaining_calls is None or remaining_calls > 0):
            phase = 'protocol_correction'
            desired = min(self.cap, max(1024, self.previous_output*2))
        return phase, max(512, desired)

    def plan(self, provider, prompt, context, case_budget, ledger, *, stage, input_price,
             output_price, pricing_basis, remaining_calls, workflow=None):
        options = dict(stage=stage, input_price=input_price, output_price=output_price,
            pricing_basis=pricing_basis, remaining_calls=remaining_calls, workflow=workflow)
        planning_view = getattr(ledger, 'planning_view', None)
        if callable(planning_view):
            # All variants are unsent estimates of one request. The original
            # ledger remains responsible for fresh reserve/send/settle checks.
            # A view expires when this plan returns, including on failure.
            with planning_view() as preview:
                selected = self._plan_requests(provider, prompt, context, case_budget, preview, **options)
        else:
            selected = self._plan_requests(provider, prompt, context, case_budget, ledger, **options)
        # Unsent normal/finish estimates must not reset the previous request's
        # output cap and suppress the next bounded truncation retry.
        if selected.code is None:
            self.previous_output = selected.max_output
        return selected

    def _plan_requests(self, provider, prompt, context, case_budget, ledger, *, stage, input_price,
                       output_price, pricing_basis, remaining_calls, workflow=None):
        options = dict(stage=stage, input_price=input_price, output_price=output_price,
            pricing_basis=pricing_basis, remaining_calls=remaining_calls)
        normal = self._plan(provider, prompt, context, case_budget, ledger,
            **options, workflow=workflow)
        if normal.metrics['finalize_reason'] or normal.code not in (None, 'next_request_reservation_insufficient',
                'next_request_cost_reservation_insufficient'):
            return normal
        # This is an actual serialized finish request from today's evidence,
        # not a guarantee about future evidence or tokenizer/provider usage.
        # Work on a copy so an estimate cannot enlarge/change visible evidence.
        def finish_probe(current):
            return deepcopy(self)._plan(provider, prompt, deepcopy(context), case_budget, ledger,
                **options, workflow=deepcopy(workflow), finalize_reason='token_capacity',
                preceding=current if current.code is None else None)
        finish = finish_probe(normal)
        # The history ceiling for a normal request needs the actual compact
        # finish reservation, rather than the full normal schema's soft future
        # estimate. Rebuild/scope/serialize both requests again before deciding.
        for _ in range(3):
            reserved = finish.metrics['reserved_tokens']
            normal = self._plan(provider, prompt, context, case_budget, ledger,
                **options, workflow=workflow, following=finish)
            finish = finish_probe(normal)
            if finish.metrics['reserved_tokens'] == reserved:
                break
        # Completed gap evidence can support an inline candidate, but its larger
        # schema may not fit beside finish. Keep a lawful judgment-only path;
        # schema/source correction retains its existing three-tool contract.
        paired_cost = ledger.preview(provider.capabilities.provider, stage,
            normal.metrics['input_bytes'] + finish.metrics['input_bytes'] + 512,
            normal.max_output + finish.max_output, input_price, output_price, pricing_basis)
        if (normal.metrics.get('request_scope_reason') == 'gap_judgment_ready'
                and (normal.code is not None or normal.metrics['reserved_tokens'] + finish.metrics['reserved_tokens']
                    > normal.metrics['remaining_tokens_before'] or not paired_cost['fits'])):
            for _ in range(3):
                reserved = finish.metrics['reserved_tokens']
                normal = self._plan(provider, prompt, context, case_budget, ledger,
                    **options, workflow=workflow, following=finish, judgment_fallback=True)
                finish = finish_probe(normal)
                if finish.metrics['reserved_tokens'] == reserved:
                    break
        combined_tokens = normal.metrics['reserved_tokens'] + finish.metrics['reserved_tokens']
        combined = ledger.preview(provider.capabilities.provider, stage,
            normal.metrics['input_bytes'] + finish.metrics['input_bytes'] + 512,
            normal.max_output + finish.max_output, input_price, output_price, pricing_basis)
        fits_tokens = combined_tokens <= normal.metrics['remaining_tokens_before']
        capacity = {'normal_request_fits': normal.code is None,
            'normal_request_reserved_tokens': normal.metrics['reserved_tokens'],
            'normal_request_body_sha256': normal.metrics['body_sha256'],
            'normal_request_code': normal.code,
            'normal_adjustments': normal.metrics['adjustments'],
            'finish_request_fits': finish.code is None,
            'finish_request_reserved_tokens': finish.metrics['reserved_tokens'],
            'finish_request_body_sha256': finish.metrics['body_sha256'],
            'finish_request_code': finish.code,
            'finish_probe_adjustments': finish.metrics['adjustments'],
            'normal_and_finish_reserved_tokens': combined_tokens,
            'normal_and_finish_fit_tokens': fits_tokens,
            'normal_and_finish_fit_cost': combined['fits'],
            'normal_and_finish_reserved_cny': combined['reserved_cny'],
            'basis': 'actual frozen current normal and finish-subset requests; future evidence and usage unknown',
            'soft_only': True}
        if normal.code is None and fits_tokens and combined['fits']:
            normal.metrics['finish_capacity'] = capacity
            return normal
        reason = ('token_capacity' if not fits_tokens or normal.code == 'next_request_reservation_insufficient'
            else 'cost_capacity')
        # Rebuild against the real context and authoritative workflow before
        # selecting its bytes; any additional state is charged in full again.
        final = self._plan(provider, prompt, context, case_budget, ledger,
            **options, workflow=workflow, finalize_reason=reason,
            history_byte_limit=finish.metrics['context_history_byte_limit'])
        capacity.update(finish_request_fits=final.code is None,
            finish_request_reserved_tokens=final.metrics['reserved_tokens'],
            finish_request_body_sha256=final.metrics['body_sha256'], finish_request_code=final.code)
        combined_tokens = normal.metrics['reserved_tokens'] + final.metrics['reserved_tokens']
        combined = ledger.preview(provider.capabilities.provider, stage,
            normal.metrics['input_bytes'] + final.metrics['input_bytes'] + 512,
            normal.max_output + final.max_output, input_price, output_price, pricing_basis)
        capacity.update(normal_and_finish_reserved_tokens=combined_tokens,
            normal_and_finish_fit_tokens=combined_tokens <= normal.metrics['remaining_tokens_before'],
            normal_and_finish_fit_cost=combined['fits'],
            normal_and_finish_reserved_cny=combined['reserved_cny'])
        final.metrics['finish_capacity'] = capacity
        return final

    def _plan(self, provider, prompt, context, case_budget, ledger, *, stage, input_price,
             output_price, pricing_basis, remaining_calls, workflow=None, finalize_reason=None, preceding=None,
             following=None, history_byte_limit=None, judgment_fallback=False):
        def transition(new_phase, reason):
            if workflow is not None:
                pending = {key:deepcopy(context.workflow[key]) for key in ('schema_correction','diagnosis_correction')
                    if key in context.workflow}
                if 'diagnosis_correction' in pending:
                    if new_phase == 'finalize':
                        pending['diagnosis_correction']['deferred_until_resumed'] = True
                    else:
                        pending['diagnosis_correction'].pop('deferred_until_resumed', None)
                workflow.transition(new_phase, reason)
                context.workflow = {**workflow.state(), **pending}
            else:
                from .repair_workflow import RepairWorkflow
                view = RepairWorkflow()
                view.transition(new_phase, reason)
                actions = view.state()['expected_next_actions']
                context.workflow.update(workflow_phase=new_phase, checkpoint_reason=reason,
                    expected_next_actions=actions)
        summary = case_budget.summary()
        other_request = preceding or following
        request_room = summary['remaining_tokens'] - (other_request.metrics['reserved_tokens'] if other_request else 0)
        phase, output = self.output(context, summary['remaining_tokens'], remaining_calls)
        finalize_reason = finalize_reason or ('last_call' if remaining_calls == 1 else None)
        allowed_tools = ('finish',) if finalize_reason else None
        if finalize_reason:
            phase = 'finalize'
            if context.last_error != 'output_incomplete':
                output = 512
            reason = ('Last remaining model request: finish alone with explicit limitations.'
                if finalize_reason == 'last_call' else
                'Current request capacity approaches the remaining Token or cost budget: finish alone with explicit limitations.')
            transition('finalize', reason)
        recommendation = ('Inspect a concrete missing source/log range; record judgment at the checkpoint.' if phase in ('locate','fill_gap') else
                          'Use observed exact current fragments for a justified local edit, or finish with missing evidence.' if phase == 'candidate' else
                          'Finish coherently or make a small justified candidate from existing current evidence; stop low-value exploration.')
        if finalize_reason:
            recommendation = 'Call finish alone now; summarize the current candidate or missing evidence, with explicit unverified limitations.'
        status = {'remaining_calls': remaining_calls, 'remaining_tokens': summary['remaining_tokens'],
                  'known_actual_tokens': summary['known_actual_tokens'], 'unknown_reserved_tokens': summary['unknown_reserved_tokens'],
                  'remaining_seconds': round(summary['remaining_seconds'], 1), 'phase': phase,
                  'recommendation': recommendation,
                  'workflow_phase':'finalize' if finalize_reason else context.workflow.get('workflow_phase','locate')}
        if finalize_reason:
            status['allowed_tools'] = list(allowed_tools)
            status['finalize_reason'] = finalize_reason
        def prepare(history, cap):
            nonlocal allowed_tools
            if not finalize_reason:
                # Recompute after this precise rebuild, never from a receipt or
                # a previous request's visible coverage. Compression can reopen
                # necessary reads; version-bound candidates protect originals.
                scope = self.correction_scope(context, workflow)
                reason = (('diagnosis_source_correction' if context.workflow.get('diagnosis_correction')
                    and not context.workflow.get('schema_correction') else 'diagnosis_schema_correction') if scope else None)
                if scope is None and workflow is not None:
                    # A schema refusal or truncated response is not evidence.
                    # Reuse only the workflow's independently validated scope:
                    # necessary reads, ready judgment or an existing candidate.
                    scope = workflow.request_action_scope(context)
                    reason = workflow.request_action_scope_reason(context) if scope else None
                    if scope == ('record_diagnosis', 'apply_edits', 'finish') and reason == 'gap_judgment_ready':
                        # Omitted uncited history can prevent the narrow check.
                        # A trusted ready scope still serves pending correction;
                        # it must not enter the ordinary two-tool gap-budget path.
                        for marker, correction_reason in (
                                ('schema_correction', 'diagnosis_schema_correction'),
                                ('diagnosis_correction', 'diagnosis_source_correction')):
                            pending = context.workflow.get(marker)
                            if isinstance(pending, dict) and pending.get('action') == 'record_diagnosis':
                                reason = correction_reason
                                break
                if judgment_fallback and reason == 'gap_judgment_ready':
                    scope = ('record_diagnosis','finish')
                    reason = 'gap_judgment_budget'
                allowed_tools = scope
                status.pop('allowed_tools', None)
                status.pop('request_scope_reason', None)
                if scope:
                    status.update(allowed_tools=list(scope), request_scope_reason=reason)
                if history:
                    facts = json.loads(history[0]['content'])
                    for key in ('allowed_tools', 'request_scope_reason'):
                        facts['budget'].pop(key, None)
                    facts['initial']['available_tools'] = list(scope) if scope else list(provider.specs)
                    if scope:
                        # Request-specific guidance must match its wire tools,
                        # not the workflow's broader checkpoint suggestions.
                        facts['repair_workflow']['expected_next_actions'] = list(scope)
                        if reason == 'first_source_execution':
                            advice = ('Read one directly relevant current source from first_source_execution.targets; '
                                'omit evidence for this first read. Path hints are observed names, not registered gap IDs. '
                                'Or record_diagnosis alone with a legitimate essential gap, or finish with limitations.')
                        elif reason == 'gap_evidence':
                            advice = 'Use the accepted gap and exact target with gap_id/reason; update diagnosis or finish.'
                        elif reason == 'gap_judgment_ready':
                            advice = ('The exact gap evidence is visible. Update diagnosis alone, apply a legal inline candidate '
                                'alone, or finish; reads do not replace the required judgment.')
                        elif reason == 'gap_judgment_budget':
                            advice = ('Gap evidence is visible; inline-edit plus finish exceeds budget. '
                                'Record a lawful judgment/candidate plan or finish.')
                        elif reason == 'gap_judgment_required':
                            advice = ('The accepted gap read window is exhausted. Update record_diagnosis alone from the actual '
                                'observations and resolve or revise the exact gaps, apply_edits alone with a strictly lawful '
                                'inline candidate diagnosis from current visible originals, or finish. The same reads cannot '
                                'run again in this window; a new necessary fact still requires a legitimate revised diagnosis.')
                        elif reason == 'diagnosis_checkpoint':
                            advice = ('Record an evidence-bound diagnosis alone, apply_edits alone with a strictly legal inline diagnosis, '
                                'or finish. Current source originals are visible. For a new essential fact, register its precise open gap '
                                'in a lawful diagnosis; the following request can expose that evidence tool.')
                        elif reason == 'source_completion':
                            advice = ('Prefer an evidence-bound diagnosis or local candidate from current visible originals. '
                                'An omitted previously observed current range can be rehydrated with read_file without evidence. '
                                'For a never-read range or independent fact, record a precise legitimate open gap first; '
                                'do not invent gap IDs. Existing source, read-window and transaction limits still apply.')
                        elif reason == 'candidate_check':
                            advice = ('The candidate has an actual committed edit and is unverified. Read only necessary current-source '
                                'consistency ranges, propose a justified related change through the existing guards, '
                                'or finish with the actual committed state and independent build limitations.')
                        elif reason == 'diagnosis_source_correction':
                            advice = ('Correct the indicated diagnosis source citation from the currently visible exact path, '
                                'hash and range hints. The rejected diagnosis, gaps and candidate were not accepted. '
                                'Resubmit record_diagnosis alone, apply_edits alone with a strictly legal inline candidate '
                                'diagnosis and current visible old_text, or finish. A new essential fact still needs a lawful gap.')
                        else:
                            advice = ('Correct the indicated schema field and resubmit record_diagnosis alone from visible evidence. '
                                if reason == 'diagnosis_schema_correction' else
                                'Use the accepted plan and exact current source for apply_edits alone. ')
                            advice += ('For a new essential fact, revise diagnosis with its precise open gap; the next request can read. '
                                'Supply new_text/content; nothing is applied automatically. Finish remains unverified.')
                        advice += ' Available tools: ' + ', '.join(scope) + '.'
                        facts['budget'].update(allowed_tools=list(scope), request_scope_reason=reason, recommendation=advice)
                    history[0]['content'] = encoded(facts)
            options = {'allowed_tools': allowed_tools} if allowed_tools else {}
            return provider.prepare(prompt, history, cap, **options)
        def combined_preview(body, cap):
            if other_request is None:
                return True, {'fits': True, 'code': None}
            fits_tokens = other_request.metrics['reserved_tokens'] + len(body) + 512 + cap <= summary['remaining_tokens']
            cost = ledger.preview(provider.capabilities.provider, stage,
                other_request.metrics['input_bytes'] + len(body) + 512,
                other_request.max_output + cap, input_price, output_price, pricing_basis)
            return fits_tokens, cost
        def freeze(history, cap):
            # Include this exact request in the soft estimate. Updating numeric
            # lengths converges after framing digits settle; no ledger changes.
            body = prepare(history, cap)
            future = status.get('planned_followup_reservation')
            if future is not None:
                facts = json.loads(history[0]['content'])
                for _ in range(4):
                    current = len(body)+512+cap
                    totals = {'current_request_estimated_tokens':current,
                        'total_estimated_tokens':current+future['estimated_tokens'],
                        'total_estimated_calls':1+future['estimated_calls'],
                        'fits_remaining_tokens':current+future['estimated_tokens']<=summary['remaining_tokens'],
                        'fits_remaining_calls':remaining_calls is None or 1+future['estimated_calls']<=remaining_calls}
                    future.update(totals)
                    if 'planned_followup_reservation' not in facts['budget']:
                        # Pressure compaction omits this soft public forecast;
                        # preserve exact totals in metrics without restoring it.
                        return body
                    facts['budget']['planned_followup_reservation'].update(totals)
                    history[0]['content'] = encoded(facts)
                    updated = prepare(history, cap)
                    if len(updated) == len(body):
                        return updated
                    body = updated
            return body
        # Future requests are soft planning estimates from the actual minimal
        # payload; no hypothetical HTTP/usage records are reserved in either ledger.
        minimum_history,_=context.rebuild(2,status)
        minimum_bytes=len(prepare(minimum_history,512))
        # A simple candidate may carry its diagnosis in apply_edits. Estimate
        # that supported combined request plus finish, without mandating an
        # extra paid diagnosis-only turn.
        followup_outputs=([] if finalize_reason else [min(self.cap,4096),min(self.cap,1024)]
            if phase in ('locate','fill_gap','diagnose') else [min(self.cap,1024)])
        if remaining_calls is not None:
            available_followups = max(0,remaining_calls-1)
            followup_outputs = followup_outputs[-available_followups:] if available_followups else []
        planned_followup=sum(len(prepare(minimum_history,x))+512+x for x in followup_outputs)
        status['planned_followup_reservation']={'estimated_tokens':planned_followup,'estimated_calls':len(followup_outputs),
            'stages':(['diagnosis_and_candidate_with_inline_diagnosis','finalize'] if len(followup_outputs)==2 else ['finalize'] if followup_outputs else []),
            'minimal_payload_bytes':minimum_bytes,'basis':'actual current minimal payload; future evidence/usage unknown',
            'soft_only':True,'fits_remaining_tokens':minimum_bytes+512+output+planned_followup<=summary['remaining_tokens'],
            'fits_remaining_calls':remaining_calls is None or 1+len(followup_outputs)<=remaining_calls}
        # A soft future estimate cannot preempt a lawful accepted gap-evidence
        # window. Its current request and independent finish
        # remain subject to the unchanged Token, cost, time and read-window gates.
        if (phase in ('locate','fill_gap') and planned_followup>summary['remaining_tokens']
                and status.get('request_scope_reason') != 'gap_evidence'):
            transition('diagnose','Minimal edit/finalization request estimates approach remaining budget; make an explicit decision early.')
            phase='diagnose'
            status['phase']='diagnose'
            status['recommendation']='Record a concise evidence-bound judgment and candidate or missing discriminator now; preserve edit and finalization room.'
            status['workflow_phase']='diagnose'
        adjustments = []
        history, detail = context.rebuild(0, status)
        original = len(freeze(history, output))
        body = b''
        code = None
        def rebuild_minimum():
            # Scope is chosen from this current evidence view. The final wire
            # below is checked again because rebuilding may change the scope.
            fixed = len(prepare([],output))
            hard_history = request_room-512-output-fixed+2
            soft_history = hard_history-planned_followup
            status['context_history_byte_limit']=max(0,hard_history if following else
                soft_history if soft_history>0 else hard_history)
            if history_byte_limit is not None:
                # The selected finish is charged alone; only the probe's
                # context ceiling carries over from its unsent normal pair.
                status['context_history_byte_limit']=min(status['context_history_byte_limit'],history_byte_limit)
            return context.rebuild(2, status)
        # Build actual payload every time; never reserve the rejected candidates.
        # The finish probe is compact. Rebuilding the selected finish at level
        # zero used to expand it again and spend nearly the remaining balance.
        # Keep exactly the same compact policy for probe and selected bytes.
        for level in ((2,) if finalize_reason else range(3)):
            if level:
                if level == 2:
                    # Context receives the actual history bytes left after fixed
                    # prompt/schema framing and the unchanged hard reservation.
                    # Soft future room can request stronger compaction but must
                    # never become a new reason to reject a legal request.
                    history, detail = rebuild_minimum()
                else:
                    history, detail = context.rebuild(level, status)
            if level == 2:
                if (not finalize_reason and output > 512
                        and detail.get('bounded_recent_failure_group_bytes',0)
                        and not detail.get('retained_recent_failure_group')):
                    # Prefer the exact bounded retry receipt/call pairs to a
                    # larger output cap. Their whole body is charged again.
                    output = 512
                    history, detail = rebuild_minimum()
                # Compute the largest safe output for this exact minimal context.
                minimum_body = freeze(history, 512)
                available = request_room-len(minimum_body)-512-3
                output = min(output, max(512, available))
                cost = ledger.preview(provider.capabilities.provider, stage, len(minimum_body), output,
                                      input_price, output_price, pricing_basis)
                _, combined_cost = combined_preview(minimum_body, output)
                if (not cost['fits'] and cost['code'] == 'next_request_cost_reservation_insufficient' or
                        not combined_cost['fits'] and combined_cost['code'] == 'next_request_cost_reservation_insufficient'):
                    output = 512
            body = freeze(history, output)
            if level == 2:
                # freeze() adds actual numeric follow-up totals; a rebuild can
                # also change wire schemas. Charge that real framing growth in
                # the history ceiling, then reserialize instead of assuming the
                # pre-freeze context length was the final request length.
                for _ in range(3):
                    excess = len(body)+512+output-request_room
                    ceiling = status['context_history_byte_limit']
                    if excess <= 0 or ceiling <= 0:
                        break
                    status['context_history_byte_limit']=max(0,ceiling-excess)
                    history, detail = context.rebuild(2,status)
                    updated = freeze(history,output)
                    if len(updated) >= len(body):
                        body = updated
                        break
                    body = updated
            case = case_budget.preview(len(body), output)
            global_preview = ledger.preview(provider.capabilities.provider, stage, len(body), output,
                                            input_price, output_price, pricing_basis)
            code = case['code'] or global_preview['code']
            fits_combined_tokens, combined_cost = combined_preview(body, output)
            adjustments.append({'level': level, 'input_bytes': len(body), 'input_estimate_tokens': len(body)+512,
                                'max_output': output, 'reserved_tokens': len(body)+512+output, 'code': code,
                                **({'preceding_and_request_fit_tokens': fits_combined_tokens,
                                    'preceding_and_request_fit_cost': combined_cost['fits']} if preceding else {}),
                                **detail})
            if case['fits'] and global_preview['fits']:
                # A finish probe must fit beside the normal frozen request,
                # even when its uncompressed body independently fits now.
                if (fits_combined_tokens and combined_cost['fits'] and
                        (level == 2 or detail.get('retained_recent_tool_group') or
                         len(body)+512+output+planned_followup<=summary['remaining_tokens'])) or level == 2:
                    break
                # A fit current request can still exhaust the room for a simple
                # candidate and finish. Try the next local compaction first.
                continue
            if code not in ('next_request_reservation_insufficient', 'next_request_cost_reservation_insufficient'):
                break
        metrics = {'sent': False, 'phase': phase, 'original_input_bytes': original, 'input_bytes': len(body),
                   'configured_output_cap': self.configured_cap, 'stage_output_cap': self.cap,
                   'input_estimate_tokens': len(body)+512, 'max_output': output,
                   'reserved_tokens': len(body)+512+output, 'remaining_tokens_before': summary['remaining_tokens'],
                   'known_actual_tokens_before': summary['known_actual_tokens'],
                   'unknown_reserved_tokens_before': summary['unknown_reserved_tokens'],
                   'body_sha256': digest(body), 'adjustments': adjustments, 'adjustment_steps': len(adjustments)-1,
                   'not_sent_reason': code,'workflow_phase':'finalize' if finalize_reason else context.workflow.get('workflow_phase','locate'),
                   'allowed_tools':list(allowed_tools) if allowed_tools else None,
                   'request_scope_reason':status.get('request_scope_reason'),
                   'finish_history_reserved_tokens':following.metrics['reserved_tokens'] if following else None,
                   'context_history_byte_limit':status.get('context_history_byte_limit'),
                   'finalize_reason':finalize_reason,
                   'planned_followup_reservation':status['planned_followup_reservation'],**detail}
        return Plan(body if code is None else None, history, output, metrics, code, allowed_tools)
