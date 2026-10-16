import pathlib
import tempfile
import unittest
from decimal import Decimal

from src.provider import Provider,IncompleteResponse,provider_from_environment,parse_response


class DeepSeekConfiguration(unittest.TestCase):
    def test_prices_are_configuration_without_replacing_provider_exception_class(self):
        with tempfile.TemporaryDirectory() as directory:
            provider=provider_from_environment(None,pathlib.Path(directory),{
                'EVIDENT_PROVIDER':'deepseek','DEEPSEEK_API_KEY':'offline-fixture',
                'DEEPSEEK_INPUT_CNY_PER_M':'1','DEEPSEEK_CACHED_INPUT_CNY_PER_M':'0.02','DEEPSEEK_OUTPUT_CNY_PER_M':'4'},mode='development')
            self.assertIs(type(provider),Provider)
            self.assertEqual(provider.input_cny_per_m,Decimal('1'))
            self.assertEqual(provider.cached_input_cny_per_m,Decimal('0.02'))
            self.assertEqual(provider.output_cny_per_m,Decimal('4'))
            with self.assertRaises(IncompleteResponse):parse_response({'status':'incomplete','incomplete_details':{'reason':'max_output_tokens'}})
