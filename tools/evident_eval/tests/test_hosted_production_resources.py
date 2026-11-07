import unittest

from tools.evident_eval import hosted_round_driver


class ProductionResources(unittest.TestCase):
    def setUp(self):
        self.switches = {
            'BB_AGENT_DECISION_EVIDENCE_SELECTION': '0',
            'BB_AGENT_JOINT_DELIVERY_PROJECTION': '1',
        }
        self.trial = {
            'BB_AGENT_TOKEN_LIMIT': '480000', 'BB_AGENT_MAX_ATTEMPTS': '30',
            'BB_AGENT_MAX_SECONDS': '1200', 'BB_AGENT_MAX_OUTPUT': '16000',
            'BB_AGENT_MODEL_TIMEOUT': '600', 'BB_AGENT_CONTEXT_BYTES': '120000',
            **self.switches,
        }

    def test_production_environment_replaces_only_inherited_cumulative_limits(self):
        corrected = hosted_round_driver.production_agent_environment(self.trial, self.switches)
        self.assertEqual(corrected, {
            **self.trial, 'BB_AGENT_TOKEN_LIMIT': str(2**63-1), 'BB_AGENT_MAX_ATTEMPTS': str(2**63-1),
        })
        self.assertEqual(self.trial['BB_AGENT_MAX_ATTEMPTS'], '30')
        self.assertEqual(self.trial['BB_AGENT_TOKEN_LIMIT'], '480000')

    def test_wrong_switch_or_case_deadline_is_not_normalized_away(self):
        for key in ('BB_AGENT_JOINT_DELIVERY_PROJECTION', 'BB_AGENT_MAX_SECONDS', 'BB_AGENT_MAX_OUTPUT'):
            with self.subTest(key=key):
                with self.assertRaisesRegex(ValueError, 'hosted_production_resource_identity_changed'):
                    hosted_round_driver.production_agent_environment({**self.trial, key:'31'}, self.switches)
