"""Cash deadline covers GET, Native entry and Native body, not sleep alone."""
from contextlib import contextmanager
from datetime import timedelta
import unittest
from tools import old_route_gateway as gateway
from tools.tests import test_old_route_cash_wait as fixtures


class CashWaitDeadlineTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.GatewayCashWaitTests();self.f.setUp();self.addCleanup(self.f.doCleanups)

    def advance(self,seconds):
        self.f.elapsed+=seconds;self.f.base.now+=timedelta(seconds=seconds)

    def test_fresh_GET_crossing_120_deadline_never_posts_or_reserves(self):
        f=self.f;f.mode='never';getter=f.obj._account_getter
        def delayed_get(key):
            if f.elapsed>=118:self.advance(3);f.waiting=False
            return getter(key)
        f.obj._account_getter=delayed_get
        with self.assertRaises(gateway.OldRouteBlocked):f.obj.handle_request(f.base.payload)
        self.assertEqual(f.elapsed,121);self.assertEqual(f.base.posts,[])
        self.assertEqual(f.base.native.rows,{})

    def test_durable_sending_body_crossing_deadline_is_unknown_without_POST(self):
        f=self.f;f.mode='never';prepare=f.base.native.prepare_send
        def slow_prepare(*args):
            if f.elapsed>=118:self.advance(3);f.waiting=False
            return prepare(*args)
        f.base.native.prepare_send=slow_prepare
        with self.assertRaises(gateway.OldRouteUncertain):f.obj.handle_request(f.base.payload)
        self.assertEqual(f.elapsed,121);self.assertEqual(f.base.posts,[])
        self.assertEqual(len(f.base.native.rows),1)
        row=next(iter(f.base.native.rows.values()))
        self.assertEqual(row['status'],'unknown');self.assertEqual(row['reserve_cny'],gateway.RESERVE)

    def test_first_drain_observation_time_counts_toward_original_cash_deadline(self):
        f=self.f;lease=f.obj._lease_factory;observed=[False]
        @contextmanager
        def slow_observer(authority,drain=False):
            if drain and not observed[0]:observed[0]=True;self.advance(121)
            context=lease(authority,drain=drain) if lease else authority.lease(drain=drain)
            with context as value:yield value
        f.obj._lease_factory=slow_observer
        with self.assertRaises(gateway.OldRouteBlocked):f.obj.handle_request(f.base.payload)
        self.assertTrue(observed[0]);self.assertEqual(f.base.posts,[]);self.assertEqual(f.base.native.rows,{})


if __name__=='__main__':unittest.main()
