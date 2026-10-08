import unittest
from unittest.mock import patch

from tools.analysis_and_repair.ad import anomaly_detector


class AnomalyBudgetTests(unittest.TestCase):
    def test_rules_mode_detects_package_failure_without_model_call(self):
        with patch.dict("os.environ", {"EVIDENT_LAD_MODE": "rules"}), \
             patch.object(anomaly_detector, "_get_client", side_effect=AssertionError("model called")):
            self.assertTrue(anomaly_detector.detect_anomaly_with_llm(
                ["[ 166s] error: Bad exit status from rpm-tmp (%check)"], []))
            self.assertTrue(anomaly_detector.detect_anomaly_with_llm(
                ["E AttributeError: assertEquals"], []))
            self.assertFalse(anomaly_detector.detect_anomaly_with_llm(
                ["[ 10s] Installing python313-pytest", "[ 11s] Nothing to do."], []))


if __name__ == "__main__":
    unittest.main()
