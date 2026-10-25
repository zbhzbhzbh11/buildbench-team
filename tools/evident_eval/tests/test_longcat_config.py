import os
import unittest
from unittest.mock import patch

from tools.evident_eval import runner


class LongCatRunConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.config = {
            "provider": {
                "name": "longcat",
                "model": "LongCat-2.0",
                "protocol": "responses",
                "endpoint": "https://api.longcat.chat/openai/v1/responses",
            },
            "pricing": {
                "currency": "CNY",
                "uncached_input_cny_per_m": 2,
                "cached_input_cny_per_m": 0.04,
                "output_cny_per_m": 8,
            },
        }

    def test_runner_uses_run_scoped_longcat_and_never_falls_back_to_deepseek(self):
        with patch.dict(os.environ, {"LONGCAT_API_KEY": "longcat-test", "DEEPSEEK_API_KEY": "must-not-use"}, clear=True):
            self.assertEqual(runner.credentials(self.config), "longcat-test")
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "must-not-use"}, clear=True):
            with self.assertRaisesRegex(ValueError, "credential_unavailable"):
                runner.credentials(self.config)

    def test_runner_passes_only_responses_endpoint_and_longcat_rates(self):
        values = runner.provider_parameters(self.config)
        self.assertEqual(values, {
            "endpoint": "https://api.longcat.chat/openai/v1/responses",
            "model": "LongCat-2.0",
            "input_cny_per_m": "2",
            "cached_input_cny_per_m": "0.04",
            "output_cny_per_m": "8",
        })
        env = runner.provider_environment(self.config, "longcat-test")
        self.assertEqual(env["EVIDENT_PROVIDER"], "longcat")
        self.assertNotIn("DEEPSEEK_API_KEY", env)

    def test_runner_rejects_unknown_protocol_and_changed_price(self):
        with self.assertRaisesRegex(ValueError, "provider_config_invalid"):
            runner.provider_parameters({**self.config, "provider": {**self.config["provider"], "protocol": "chat_completions"}})
        with self.assertRaisesRegex(ValueError, "provider_pricing_invalid"):
            runner.provider_parameters({**self.config, "pricing": {**self.config["pricing"], "output_cny_per_m": 20}})


if __name__ == "__main__":
    unittest.main()
