"""Virtual-time Native-entry contention tests; no file lock, HTTP or Agent."""
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from tools import old_route_authority as module


class NativeBlocked(RuntimeError):pass
class OtherBlocked(NativeBlocked):pass


class Clock:
    def __init__(self):self.now=0.;self.sleeps=[]
    def monotonic(self):return self.now
    def sleep(self,seconds):self.sleeps.append(seconds);self.now+=seconds


class FakeBudget:
    def __init__(self,clock,busy_until=0,error=None):
        self.clock=clock;self.busy_until=busy_until;self.error=error
        self.root=Path('/nonexistent-old-route-test-authority')
        self.enters=self.successful_enters=self.exits=self.state_reads=0;self.modes=[]
    @contextmanager
    def lease(self,owner,**kwargs):
        self.enters+=1;self.modes.append(kwargs)
        if self.error:raise self.error
        if self.clock.now<self.busy_until:raise NativeBlocked('budget lease held by another writer')
        self.successful_enters+=1
        try:yield self
        finally:self.exits+=1
    def _state(self,*args,**kwargs):self.state_reads+=1;return {}


class DrainWaitTests(unittest.TestCase):
    def authority(self,*,busy_until=0,error=None):
        clock=Clock();budget=FakeBudget(clock,busy_until,error)
        authority=object.__new__(module.Authority)
        authority.budget=budget;authority.group_ref={};authority.drain=False
        authority.n=SimpleNamespace(RUNNER_OWNER='runner200',ReleaseBudgetBlocked=NativeBlocked)
        authority._json=lambda reference:dict(successor_grant_sha256='f'*64)
        authority._context=lambda state:None
        return authority,budget,clock
    @contextmanager
    def virtual(self,clock):
        with patch.object(module.time,'monotonic',clock.monotonic),patch.object(module.time,'sleep',clock.sleep):yield

    def test_funded_drain_enters_after_45s_and_body_runs_exactly_once(self):
        authority,budget,clock=self.authority(busy_until=45);body=[]
        with self.virtual(clock):
            with authority.lease(drain=True):body.append('once')
        self.assertEqual(body,['once']);self.assertEqual(budget.successful_enters,1)
        self.assertEqual(budget.exits,1);self.assertEqual(budget.state_reads,1)
        self.assertGreaterEqual(clock.now,45);self.assertLess(clock.now,46)
        self.assertTrue(all(m['drain_only'] is True for m in budget.modes))

    def test_normal_entry_still_stops_at_30s_without_body(self):
        authority,budget,clock=self.authority(busy_until=45);body=[]
        with self.virtual(clock),self.assertRaises(RuntimeError) as caught:
            with authority.lease():body.append('unexpected')
        self.assertIsInstance(caught.exception,module.AuthorityBlocked)
        self.assertEqual(caught.exception.code,'old_route_native_lease_wait_exhausted')
        self.assertEqual(caught.exception.as_dict()['wait_scope'],'native_authority')
        self.assertEqual(body,[]);self.assertEqual(budget.successful_enters,0)
        self.assertGreaterEqual(clock.now,30);self.assertLess(clock.now,30.1)
        self.assertTrue(all(m['drain_only'] is False for m in budget.modes))

    def test_drain_entry_remains_bounded_at_120s(self):
        authority,budget,clock=self.authority(busy_until=150);body=[]
        with self.virtual(clock),self.assertRaises(RuntimeError) as caught:
            with authority.lease(drain=True):body.append('unexpected')
        self.assertIsInstance(caught.exception,module.AuthorityBlocked)
        self.assertEqual(body,[]);self.assertEqual(budget.successful_enters,0)
        self.assertGreaterEqual(clock.now,120);self.assertLess(clock.now,120.1)

    def test_body_busy_exception_is_never_retried(self):
        authority,budget,clock=self.authority();body=[]
        with self.virtual(clock),self.assertRaises(NativeBlocked):
            with authority.lease(drain=True):
                body.append('once');raise NativeBlocked('budget lease held by another writer')
        self.assertEqual(body,['once']);self.assertEqual(budget.enters,1)
        self.assertEqual(budget.exits,1);self.assertEqual(clock.sleeps,[])

    def test_other_entry_error_or_busy_subclass_is_never_retried(self):
        for error in (NativeBlocked('authority identity changed'),OtherBlocked('budget lease held by another writer')):
            with self.subTest(error=type(error).__name__):
                authority,budget,clock=self.authority(error=error)
                with self.virtual(clock),self.assertRaises(type(error)):
                    with authority.lease(drain=True):self.fail('body must not run')
                self.assertEqual(budget.enters,1);self.assertEqual(clock.sleeps,[])


if __name__=='__main__':unittest.main()
