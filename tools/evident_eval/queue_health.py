"""Queue health, separate from a candidate's repair/build outcome."""

def requires_pause(result):
    # Output exhaustion is a terminal failure of one episode, not a broken
    # transport. Preserve it and move on without retrying that Case.
    model_fault = (result['model_status'] == 'model_error'
                   and result.get('stop_reason') != 'response_output_limit')
    # Exhausted transport retries and unknown model faults still pause.
    # Recovered errors remain in the trace and budget reservations.
    return bool(model_fault or result['model_status'] in ('budget_exhausted', 'environment_error')
                or result.get('agent_process', {}).get('cleanup_error'))
