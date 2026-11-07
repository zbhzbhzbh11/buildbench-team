"""Only temporary native fixtures; no model, network or production writes."""
from collections import Counter
from copy import deepcopy
import os
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch

from tools import evidence_release_budget as budget
from tools.tests.test_evidence_parallel_budget import ParallelBudgetTests


@unittest.skipUnless(os.name == 'posix', 'native lease fixture')
class NativeLeaseCacheTests(unittest.TestCase):
    def setUp(self):
        self.f = ParallelBudgetTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.request, self.claim = self.f.claim(0, 0)
        self.f.claim(1, 1)

    def test_repeated_real_reference_graph_is_hashed_once_per_lease(self):
        counts = Counter()
        original = budget.file_reference
        def counted(path):
            counts[str(path)] += 1
            return original(path)
        with patch.object(budget, 'file_reference', counted):
            with self.f.lease(observe_only=True):
                for _ in range(3):
                    self.assertTrue(self.f.gate.snapshot()['parallel_dispatch_allowed'])
            self.assertLessEqual(max(counts.values()), 1, counts)
            first = counts.copy()
            with self.f.lease(observe_only=True):
                self.f.gate.snapshot()
            self.assertGreater(counts[self.f.policy['path']], first[self.f.policy['path']])

    def test_same_size_mtime_content_replacement_is_rejected_in_same_and_next_lease(self):
        policy = budget.read_json(Path(self.f.policy['path']))[1]
        target = Path(policy['authorization_evidence']['path'])
        original = target.read_bytes(); info = target.stat()
        altered = original.replace(b'no production', b'NO production')
        self.assertEqual(len(original), len(altered))
        with self.f.lease(observe_only=True):
            self.f.gate.snapshot()
            target.write_bytes(altered)
            os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
            self.assertFalse(self.f.gate.snapshot()['parallel_dispatch_allowed'])
        with self.f.lease(observe_only=True):
            self.assertFalse(self.f.gate.snapshot()['parallel_dispatch_allowed'])

    def test_cached_policy_never_caches_state_account_stop_or_process_liveness(self):
        with self.f.lease(observe_only=True):
            first = self.f.gate.snapshot()
            state = budget.read_json(self.f.gate.state_path)[1]
            wait = deepcopy(first['parallel_account_wait'])
            wait.update(status='waiting', epoch=1, code='runner_account_network_error')
            state['parallel_admission']['account_wait'] = wait
            budget.write_state(self.f.gate.state_path, state)
            self.assertEqual(self.f.gate.snapshot()['parallel_account_wait']['epoch'], 1)
            self.f.live.pop(self.f.workers[1]['pid'])
            self.assertIn('parallel_active_claim_owner_unavailable', self.f.gate.snapshot()['parallel_blocking_reasons'])
            (self.f.gate.root/'STOP').write_text('fixture STOP')
            self.assertIn('shared_STOP_present', self.f.gate.snapshot()['parallel_blocking_reasons'])

    def test_two_threads_with_slow_immutable_metadata_rotate_original_native_lock(self):
        other = self.f.fixture.gate(self.f.gate.authorization_path)
        original = budget.file_reference
        acquired = threading.Event(); finished = threading.Event(); errors = []; counts = Counter()
        def slow(path):
            if str(path) == self.f.policy['path']:
                counts[threading.get_ident()] += 1
                time.sleep(.06)
            return original(path)
        def first():
            try:
                with self.f.gate.lease('runner200', successor_authorization_sha256='b'*64, observe_only=True):
                    acquired.set()
                    for _ in range(8): self.f.gate.snapshot()
            except BaseException as error: errors.append(error)
            finally: finished.set()
        with patch.object(budget, 'file_reference', slow):
            worker = threading.Thread(target=first); worker.start()
            self.assertTrue(acquired.wait(2))
            deadline = time.monotonic()+10
            while True:
                try:
                    with other.lease('runner200', successor_authorization_sha256='b'*64, observe_only=True):
                        other.observe_parallel_registration(self.f.policy)
                    break
                except budget.ReleaseBudgetBlocked as error:
                    if str(error) != 'budget lease held by another writer' or time.monotonic() >= deadline:
                        raise
                    time.sleep(.005)
            worker.join(3)
        self.assertTrue(finished.is_set()); self.assertEqual(errors, [])
        self.assertEqual(sorted(counts.values()), [1, 1])


if __name__ == '__main__': unittest.main()
