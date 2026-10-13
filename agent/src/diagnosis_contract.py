"""Shared failure-stage values and bounded, actionable refusal facts."""
import re

FAILURE_STAGES = ('unknown','environment','dependency','configure','compile','link','test','package')


def refusal(code, field='diagnosis', *, allowed_values=None, required_fields=None, category='request'):
    result={'error_code':code,'field':field,'retryable':True,'rejection_category':category,
            'suggested_next_action':'Correct the indicated field using observed evidence, or finish with the limitation.'}
    if allowed_values is not None:result['allowed_values']=list(allowed_values)
    if required_fields is not None:result['required_fields']=list(required_fields)
    return result


def log_visibility_refusal(data, visible_lines):
    """Locate rejected references without treating their IDs as observed facts.

    Called only after the existing visibility check fails. Match that check's
    explicit list and supporting/opposing parser, including its range behavior.
    Never return model prose or manufacture source/evidence recovery state.
    """
    missing = set()
    fields = []

    def locate(field, references):
        omitted = set(references) - visible_lines
        if omitted:
            missing.update(omitted)
            fields.append(field)

    locate('diagnosis.log_lines', data.get('log_lines', []))
    for name in ('supporting_evidence', 'opposing_evidence'):
        for index, item in enumerate(data.get(name, [])):
            field = f'diagnosis.{name}[{index}]'
            if isinstance(item, str):
                locate(field, (int(n) for n in re.findall(r'\blog(?:\s+line)?\s*[:#]?\s*(\d+)\b', item, re.I)))
            elif isinstance(item, dict) and 'line' in item:
                locate(field + '.line', [item['line']])
    result = refusal('log_reference_not_model_visible', fields[0] if fields else 'diagnosis.log_lines')
    result.update(missing_log_lines=sorted(missing)[:20], missing_log_line_count=len(missing),
        log_reference_fields=fields[:8], omitted_log_reference_fields=max(0, len(fields) - 8))
    result['suggested_next_action'] = ('Correct the indicated citations using numbered log text currently displayed, '
        'or read the missing original lines through a permitted evidence action in the current repair_workflow; '
        'finish with the limitation if unavailable. These line IDs are rejected references, not evidence. '
        'The rejected diagnosis and its gap IDs were not registered.')
    return result


def schema_correction(result, schema, location, *, misplaced_field=None):
    """Describe how to resubmit a rejected diagnosis, never supply new values."""
    if not location.startswith('diagnosis'):
        return result
    correction={'action':'record_diagnosis','submit_alone':True,'field':location,
                'rejected_gaps_registered':False}
    expected_type=schema.get('type')
    if expected_type is not None:
        correction['expected_type']=expected_type
    constraints={key:schema[key] for key in ('minLength','maxLength','minItems','maxItems','minimum','maximum')
                 if key in schema}
    if constraints:
        correction['constraints']=constraints
    missing=result.get('required_fields')
    if missing:
        correction['required_fields']=list(missing)
        enums={field:child['enum'] for field in missing
               if (child:=schema.get('properties',{}).get(field,{})).get('enum')}
        if enums:
            correction['allowed_values']=enums
    result['schema_correction']=correction
    result['suggested_next_action']='Resubmit record_diagnosis alone with the indicated field type and observed evidence, or finish. Reuse current source fragments and numbered log lines already displayed; reread only an omitted or changed range, or evidence for a registered/new independent gap. No rejected gaps were registered; reading with their IDs cannot correct this schema error.'
    if misplaced_field is not None:
        correction['misplaced_field']=misplaced_field
        result['suggested_next_action']=f'{misplaced_field} belongs inside {location}; remove the top-level field. '+result['suggested_next_action']
    return result


def diagnosis_refusal(reason):
    code=reason.split(':')[0]
    workflow_fields={'active_gap_required':'evidence.gap_id','gap_id_mismatch':'evidence.gap_id',
        'new_gap_must_be_open':'evidence.new_gap.status','active_gap_limit':'evidence.new_gap',
        'evidence_action_does_not_match_gap_target':'evidence',
        'gap_evidence_requires_judgment_update':'evidence',
        'diagnosis_checkpoint_required':'diagnosis'}
    if code in workflow_fields:
        result=refusal(code,workflow_fields[code],category='precondition')
        result['suggested_next_action']='Follow the current repair_workflow: use only registered open evidence.gap_id values with their exact targets, correct the diagnosis using observed citations, or finish with the limitation. A current candidate with no open gaps may use apply_edits alone.'
        return result
    if reason in ('Unknown diagnosis stage','unknown_diagnosis_stage'):
        return refusal('unknown_diagnosis_stage','diagnosis.stage',allowed_values=FAILURE_STAGES)
    if reason=='candidate_plan_required':
        return refusal(reason,'diagnosis.candidate_plan',required_fields=['candidate_plan'])
    if reason=='inline_edit_requires_candidate_decision':
        return refusal(reason,'diagnosis.next_action',allowed_values=['candidate'])
    fields={'invalid_structured_diagnosis':'diagnosis','duplicate_gap_id':'diagnosis.gaps',
        'gap_target_not_locatable':'diagnosis.gaps.target','gap_resolution_required':'diagnosis.gaps.resolution',
        'fill_gap_requires_open_question':'diagnosis.gaps','candidate_mechanism_effect_and_risk_required':'diagnosis.candidate_plan',
        'edit_does_not_match_candidate_plan':'diagnosis.candidate_plan.changes',
        'candidate_original_not_model_visible':'diagnosis.candidate_plan.changes.old_text',
        'candidate_requires_failure_and_source_citations':'diagnosis.source_evidence',
        'log_reference_not_model_visible':'diagnosis.log_lines'}
    if reason in fields:return refusal(reason,fields[reason])
    conditions={
        'Source SHA-256 precondition is stale':('stale_source','edits.expected_sha256','precondition'),
        'Source evidence is stale or was not observed':('stale_source_evidence','diagnosis.source_evidence','precondition'),
        'Current model context omits edit source; read the exact current range again before editing':('edit_original_not_visible','edits.old_text','precondition'),
        'Full replacement requires observation of the complete current source':('incomplete_source_coverage','edits.content','precondition'),
        'Local edit requires one exact unique nonempty match':('nonunique_original','edits.old_text','precondition'),
        'Local edit lacks observation of matching current source':('edit_original_not_observed','edits.old_text','precondition'),
        'Potential build/test bypass rejected':('policy_rejected','edits','policy'),
        'Protected path':('protected_path','edits.path','policy'),
        'Metadata is read-only':('protected_path','edits.path','policy')}
    if reason in conditions:
        code,field,category=conditions[reason]
        return refusal(code,field,category=category)
    if any(reason.startswith(x) for x in ('Test assertions','Test discovery','Test assertion','Build/test override','Logs, archives','Edit is outside')):
        return refusal('policy_rejected','edits',category='policy')
    # Reasons generated inside the Agent are safe; use fixed schema fields,
    # never model-provided values or raw transport exceptions in guidance.
    return refusal('tool_precondition_rejected','edits',category='precondition')
