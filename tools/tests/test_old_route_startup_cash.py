"""Free startup admission uses the same anchored cash basis as each request."""
from types import SimpleNamespace
import unittest
from tools import old_route_execute as bootstrap

class StartupCashTests(unittest.TestCase):
    def test_anchored_startup_uses_verified_effective_cash_not_raw_balance(self):
        context=SimpleNamespace(policy={'cash_opening':{'sha256':'x'}})
        snapshot=dict(combined_remaining_cny='160',cash_commitments_cny='45',cash_effective_cny='48',cash_admission_known=True)
        self.assertEqual(str(bootstrap.startup_cash_headroom(context,{'cash_cny':'80'},snapshot)),'3')

    def test_zero_effective_cash_does_not_fall_back_to_available_balance(self):
        context=SimpleNamespace(policy={'cash_opening':{'sha256':'x'}})
        snapshot=dict(combined_remaining_cny='160',cash_commitments_cny='45',cash_effective_cny='0',cash_admission_known=True)
        self.assertEqual(str(bootstrap.startup_cash_headroom(context,{'cash_cny':'80'},snapshot)),'-45')

    def test_missing_fresh_cash_basis_refuses_startup(self):
        context=SimpleNamespace(policy={'cash_opening':{'sha256':'x'}})
        snapshot=dict(combined_remaining_cny='160',cash_commitments_cny='45',cash_effective_cny=None,cash_admission_known=False)
        with self.assertRaisesRegex(ValueError,'startup cash admission unknown'):
            bootstrap.startup_cash_headroom(context,{'cash_cny':'80'},snapshot)

    def test_shared_200_remaining_is_still_the_lower_bound(self):
        context=SimpleNamespace(policy={'cash_opening':{'sha256':'x'}})
        snapshot=dict(combined_remaining_cny='1',cash_commitments_cny='45',cash_effective_cny='80',cash_admission_known=True)
        self.assertEqual(str(bootstrap.startup_cash_headroom(context,{'cash_cny':'80'},snapshot)),'1')

    def test_old_group_keeps_original_cash_basis(self):
        context=SimpleNamespace(policy={})
        snapshot=dict(combined_remaining_cny='160',cash_commitments_cny='78')
        self.assertEqual(str(bootstrap.startup_cash_headroom(context,{'cash_cny':'80'},snapshot)),'2')

if __name__=='__main__':unittest.main()
