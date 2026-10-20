import unittest
from tools.evident_eval.queue_health import serious_pause_reason

def channel(code=502,reason='HTTPError'):
    return {'model_status':'model_error','stop_reason':reason,
            'transport_http_statuses':[] if code is None else [code]}

class SeriousQueueHealth(unittest.TestCase):
    def test_output_and_candidate_failures_continue(self):
        for row in [{'model_status':'model_error','stop_reason':'response_output_limit'},
                    {'model_status':'model_error','stop_reason':'invalid_call_format'},
                    {'model_status':'completed','package_build_status':'build_failed'}]:
            self.assertIsNone(serious_pause_reason(row))

    def test_isolated_channel_failure_continues_without_extra_retries(self):
        for row in [channel(429),channel(502),channel(None,'RequestExpired'),channel(413),channel(422)]:
            self.assertIsNone(serious_pause_reason(row))

    def test_second_consecutive_terminal_channel_failure_pauses(self):
        self.assertEqual(serious_pause_reason(channel(502),channel(429)),
                         'consecutive_case_channel_failures')

    def test_work_timeout_or_normal_case_breaks_channel_failure_streak(self):
        for previous in [{'model_status':'completed'},
                         {'model_status':'timed_out','stop_reason':'work_deadline'},
                         {'model_status':'model_error','stop_reason':'response_output_limit'}]:
            self.assertIsNone(serious_pause_reason(channel(),previous))

    def test_auth_quota_or_route_errors_pause_immediately(self):
        for code in [401,402,403,404,405,415]:
            self.assertEqual(serious_pause_reason(channel(code)),
                             'authentication_quota_or_endpoint_failure')

    def test_recovered_http_error_does_not_change_content_error_classification(self):
        self.assertIsNone(serious_pause_reason({'model_status':'model_error',
            'stop_reason':'response_output_limit','transport_http_statuses':[429]},channel()))

    def test_budget_environment_and_cleanup_failures_are_immediate(self):
        for status in ['budget_exhausted','environment_error']:
            self.assertEqual(serious_pause_reason({'model_status':status}),'budget_or_execution_failure')
        self.assertEqual(serious_pause_reason({'model_status':'model_error',
            'stop_reason':'response_output_limit','agent_process':{'cleanup_error':'owned container remains'}}),
            'cleanup_failure')

    def test_source_build_or_ordinary_work_timeout_does_not_pause(self):
        for status in ['build_failed','timed_out','completed','stagnated']:
            self.assertIsNone(serious_pause_reason({'model_status':status}))

if __name__=='__main__':unittest.main()
