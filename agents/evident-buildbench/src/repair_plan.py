"""Repair records are advice; identity and source delivery remain hard gates."""
import copy


def validate_repair_record(record, valid_reference):
    problems = []
    for name in ('repair_id','issue_id','hypothesis','original_failure','expected_observation'):
        if not record.get(name): problems.append(dict(reason='missing:'+name, disposition='advise'))
    for ref in record.get('evidence_refs', []):
        if not valid_reference(ref): problems.append(dict(reason='invalid_evidence:'+ref, disposition='advise'))
    for prerequisite in record.get('prerequisites', []):
        if prerequisite.get('claimed_exists') and prerequisite.get('state') == 'absent':
            problems.append(dict(reason='prerequisite_contradiction', name=prerequisite.get('name'), disposition='advise'))
    return problems


def reconcile_observations(record, feedback, valid_reference):
    results=[]
    for expected in record.get('expected_observation', []):
        result = dict(observation_id=expected['observation_id'], status='unknown',
                      validation_id=feedback.get('validation_id'), evidence_refs=[])
        source = feedback.get('observations', {}).get(expected['observation_id'], {})
        refs = source.get('evidence_refs', [])
        if (record.get('candidate_hash') == feedback.get('candidate_hash') and
                feedback.get('status') != 'candidate_rejected' and source.get('stage_executed') and
                refs and all(valid_reference(r) for r in refs) and source.get('status') in ('observed','contradicted')):
            result.update(status=source['status'], evidence_refs=refs, interpretation='evidence_linked_claim')
        results.append(result)
    return results


def record_transition(previous, current, checks, valid_reference):
    result = dict(classification='unknown', explanations=[], previous=copy.deepcopy(previous), current=copy.deepcopy(current))
    if current.get('status') == 'candidate_rejected':
        result['classification']='preflight_rejected'; return result
    if current.get('status') in ('environment_error','timeout','unverified'):
        return result
    if all(current.get(k) and current.get(k)==previous.get(k) for k in ('stage','signature')):
        if current.get('object') != previous.get('object'): return result
        result['classification']='same_failure'
        for branch in ('change_not_effective','command_not_as_expected','coverage_incomplete','hypothesis_contradicted'):
            value=checks.get(branch,{})
            refs=value.get('evidence_refs',[])
            prerequisites = branch!='hypothesis_contradicted' or all(value.get(k) for k in
                ('change_effective','trial_prerequisites_checked','falsification_condition_met'))
            if prerequisites and value.get('confirmed') and refs and all(valid_reference(r) for r in refs):
                result['explanations'].append(branch)
        if not result['explanations']: result['explanations']=['unknown']
    # A different error alone establishes neither progress nor regression.
    return result
