import unittest
from tools.evident_eval.runner import provider_parameters,provider_environment


class DeepSeekRunProfile(unittest.TestCase):
    def test_frozen_prices_and_shared_budget_reach_unmodified_provider_via_configuration(self):
        config={'provider':{'name':'deepseek','model':'deepseek-flash','protocol':'responses'},'budget':{'limit_cny':100},
                'pricing':{'currency':'CNY','uncached_input_cny_per_m':1,'cached_input_cny_per_m':0.02,'output_cny_per_m':4}}
        parameters=provider_parameters(config)
        self.assertEqual(parameters['input_cny_per_m'],'1')
        env=provider_environment(config,'offline-fixture')
        self.assertEqual(env['EVIDENT_BUDGET_LIMIT_CNY'],'100')
        self.assertEqual(env['DEEPSEEK_CACHED_INPUT_CNY_PER_M'],'0.02')

    def test_different_model_cannot_be_silently_described_as_flash(self):
        with self.assertRaisesRegex(ValueError,'provider_config'):
            provider_parameters({'provider':{'name':'deepseek','model':'other-model'}})
