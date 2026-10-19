"""Queue health, separate from a candidate's repair/build outcome."""

def requires_pause(result):
    # Exhausted transport retries surface as model_error. Recovered HTTP
    # errors remain in the trace/ledger and must not select Cases out.
    return bool(result['model_status'] in ('model_error', 'budget_exhausted', 'environment_error')
                or result.get('agent_process', {}).get('cleanup_error'))
