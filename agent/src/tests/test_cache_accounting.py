import tempfile
import unittest
from pathlib import Path
from src.budget import Ledger, BudgetError
from src.providers import Provider


class CacheAccountingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.path=Path(self.tmp.name)/'ledger.json'

    def test_valid_cache_is_settled_at_explicit_price_and_restart_keeps_it(self):
        ledger=Ledger(self.path,cached_input_prices={'deepseek':'.04'})
        ident=ledger.reserve('deepseek','case1',1000,512,2,8,'fixture')
        ledger.settle(ident,{'prompt_tokens':1000,'completion_tokens':100,'cached_tokens':800})
        self.assertAlmostEqual(ledger.summary()['cost_cny'],.001232)
        self.assertAlmostEqual(Ledger(self.path,cached_input_prices={'deepseek':'.04'}).summary()['cost_cny'],.001232)
        with self.assertRaises(BudgetError):Ledger(self.path,cached_input_prices={'deepseek':'.01'}).reserve('deepseek','case1',1000,512,2,8,'fixture')

    def test_absent_or_invalid_cache_uses_uncached_rate(self):
        for cached in (None,-1,True,1001,'800'):
            ledger=Ledger(self.path.with_name(str(cached)+'.json'),cached_input_prices={'deepseek':'.04'})
            ident=ledger.reserve('deepseek','case1',1000,512,2,8,'fixture')
            ledger.settle(ident,{'prompt_tokens':1000,'completion_tokens':100,'cached_tokens':cached})
            self.assertAlmostEqual(ledger.summary()['cost_cny'],.0028)

    def test_provider_preserves_valid_cache_metadata(self):
        from src.direct_controller import specs
        p=Provider('https://api.deepseek.com','fixture','fixture',provider_id='deepseek',protocol='responses',mode='native',parameters={},tool_specs=specs())
        self.assertEqual(p._usage({'usage':{'input_tokens':1000,'output_tokens':10,'input_tokens_details':{'cached_tokens':900}}})['cached_tokens'],900)


if __name__=='__main__':unittest.main()
