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


def serious_pause_reason(result, previous=None):
    """v45: isolated Case failures continue; shared failures stop paid work."""
    if result.get('agent_process', {}).get('cleanup_error'):
        return 'cleanup_failure'
    if result['model_status'] in ('budget_exhausted', 'environment_error'):
        return 'budget_or_execution_failure'
    def channel_failure(row):
        return bool(row and row.get('model_status') == 'model_error'
                    and row.get('stop_reason') in ('HTTPError', 'URLError',
                        'RequestExpired', 'TimeoutError', 'ConnectionError', 'OSError'))
    if not channel_failure(result):return None
    codes=result.get('transport_http_statuses') or []
    if result.get('stop_reason') == 'HTTPError' and codes and codes[-1] in (401,402,403,404,405,415):
        return 'authentication_quota_or_endpoint_failure'
    if channel_failure(previous):return 'consecutive_case_channel_failures'
    return None
