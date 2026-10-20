import unittest
from tools.evident_eval.queue_health import requires_pause


class QueueHealth(unittest.TestCase):
    def test_recovered_429s_do_not_discard_the_next_case(self):
        for count in (3, 11):
            with self.subTest(count=count):
                self.assertFalse(requires_pause({'model_status':'completed',
                    'transport_error_count':count,'transport_http_statuses':[429]*count,
                    'package_build_status':'build_failed'}))

    def test_expected_work_timeout_after_recovered_errors_is_not_channel_failure(self):
        self.assertFalse(requires_pause({'model_status':'timed_out',
            'stop_reason':'work_deadline','transport_error_count':3}))

    def test_exhausted_transport_retries_still_pause(self):
        self.assertTrue(requires_pause({'model_status':'model_error',
            'stop_reason':'HTTPError','transport_error_count':3}))

    def test_archived_output_limit_is_a_case_failure_not_queue_failure(self):
        # v43 popgen: two incomplete16000-token responses, zero transport errors.
        self.assertFalse(requires_pause({'model_status':'model_error',
            'stop_reason':'response_output_limit','transport_error_count':0,
            'package_build_status':'build_failed'}))

    def test_output_limit_after_recovered_http_errors_still_is_case_local(self):
        self.assertFalse(requires_pause({'model_status':'model_error',
            'stop_reason':'response_output_limit','transport_error_count':3,
            'transport_http_statuses':[429,429,429]}))

    def test_output_limit_does_not_hide_cleanup_failure(self):
        self.assertTrue(requires_pause({'model_status':'model_error',
            'stop_reason':'response_output_limit',
            'agent_process':{'cleanup_error':'owned container remains'}}))

    def test_unknown_model_failures_are_not_silently_ignored(self):
        for reason in (None,'response_incomplete','HTTPError','RequestExpired'):
            self.assertTrue(requires_pause({'model_status':'model_error','stop_reason':reason}))

    def test_budget_environment_and_cleanup_failures_still_pause(self):
        for status in ('budget_exhausted','environment_error'):
            self.assertTrue(requires_pause({'model_status':status}))
        self.assertTrue(requires_pause({'model_status':'timed_out',
            'agent_process':{'cleanup_error':'owned container remains'}}))

    def test_build_quality_and_model_repair_failures_do_not_select_samples(self):
        for status in ('completed','build_failed','stagnated','timed_out'):
            self.assertFalse(requires_pause({'model_status':status,
                'package_build_status':'build_failed','quality':{'status':'review_required'}}))


if __name__=='__main__':unittest.main()
