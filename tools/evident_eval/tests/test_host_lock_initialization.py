"""Synthetic lock files only; never load a ledger, credentials, or a provider."""
import concurrent.futures
import os
import pathlib
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from tools.evident_eval import vm_authority as authority


class HostLockInitialization(unittest.TestCase):
    def fixture(self):
        # Keep all Windows fixtures on the checkout's D: volume.
        temporary = tempfile.TemporaryDirectory(dir=pathlib.Path(__file__).resolve().parents[3])
        self.addCleanup(temporary.cleanup)
        return pathlib.Path(temporary.name) / 'synthetic.lock'

    def test_initialization_write_is_inside_current_thread_lock_ownership(self):
        """Injected ownership invariant, not a replay of CRT append timing."""
        path = self.fixture()
        key = os.path.normcase(str(path.resolve()))
        original_open = pathlib.Path.open
        observations = []

        class CheckedStream:
            def __init__(self, stream): self.stream = stream
            def __getattr__(self, name): return getattr(self.stream, name)
            def __enter__(self): self.stream.__enter__(); return self
            def __exit__(self, *args): return self.stream.__exit__(*args)
            def write(self, data):
                held = getattr(authority._HELD_LOCKS, 'paths', {})
                owned = held.get(key, (None,))[0] == os.getpid()
                observations.append(owned)
                if not owned:
                    raise AssertionError('initialization_write_before_byte_zero_ownership')
                return self.stream.write(data)

        def opened(actual, *args, **kwargs):
            stream = original_open(actual, *args, **kwargs)
            return CheckedStream(stream) if actual == path else stream

        with patch.object(pathlib.Path, 'open', opened):
            with authority.host_lock(path, blocking=True): pass
        self.assertEqual(observations, [True])
        self.assertEqual(path.read_bytes(), b'0')

    def test_failed_initialization_releases_os_lock_and_thread_reentry_state(self):
        for failure in ('write', 'flush'):
            with self.subTest(failure=failure):
                path = self.fixture()
                key = os.path.normcase(str(path.resolve()))
                original_open = pathlib.Path.open

                class BrokenStream:
                    def __init__(self, stream): self.stream = stream
                    def __getattr__(self, name): return getattr(self.stream, name)
                    def __enter__(self): self.stream.__enter__(); return self
                    def __exit__(self, *args): return self.stream.__exit__(*args)
                    def write(self, data):
                        if failure == 'write': raise OSError('synthetic_initialize_write_failed')
                        return self.stream.write(data)
                    def flush(self):
                        self.stream.flush()
                        if failure == 'flush': raise OSError('synthetic_initialize_flush_failed')

                def opened(actual, *args, **kwargs):
                    stream = original_open(actual, *args, **kwargs)
                    return BrokenStream(stream) if actual == path else stream

                with patch.object(pathlib.Path, 'open', opened):
                    with self.assertRaisesRegex(OSError, 'synthetic_initialize_' + failure + '_failed'):
                        with authority.host_lock(path, blocking=True): self.fail('yield after failed initialization')
                self.assertNotIn(key, getattr(authority._HELD_LOCKS, 'paths', {}))
                # A distinct fd probes the real OS lock, independently of reentry state.
                with path.open('r+b', buffering=0) as probe:
                    if os.name == 'nt':
                        import msvcrt
                        probe.seek(0); msvcrt.locking(probe.fileno(), msvcrt.LK_NBLCK, 1)
                        probe.seek(0); msvcrt.locking(probe.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(probe.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        fcntl.flock(probe.fileno(), fcntl.LOCK_UN)
                with authority.host_lock(path, blocking=True): pass

    @unittest.skipUnless(os.name == 'nt', 'Windows byte locks beyond EOF')
    def test_windows_empty_byte_owner_blocks_contender_until_release(self):
        import msvcrt
        path = self.fixture()
        path.write_bytes(b'')
        finished = threading.Event()
        outcome = []
        with path.open('r+b', buffering=0) as owner:
            msvcrt.locking(owner.fileno(), msvcrt.LK_NBLCK, 1)
            self.assertEqual(os.fstat(owner.fileno()).st_size, 0)

            def contender():
                try:
                    with authority.host_lock(path, blocking=True, timeout=2): outcome.append('entered')
                except BaseException as exc: outcome.append(type(exc).__name__)
                finally: finished.set()

            thread = threading.Thread(target=contender)
            thread.start()
            try:
                self.assertFalse(finished.wait(0.05), 'must wait for the existing byte-zero owner')
            finally:
                owner.seek(0); msvcrt.locking(owner.fileno(), msvcrt.LK_UNLCK, 1)
                thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(outcome, ['entered'])
        self.assertEqual(path.read_bytes(), b'0')

    def test_concurrent_first_initialization_and_nested_reentry_remain_exclusive(self):
        path = self.fixture()
        barrier = threading.Barrier(8, timeout=3)
        state_guard = threading.Lock()
        active = maximum = 0

        def worker(_):
            nonlocal active, maximum
            barrier.wait()
            for _ in range(8):
                with authority.host_lock(path, blocking=True, timeout=3):
                    with authority.host_lock(path, blocking=True):
                        with state_guard:
                            active += 1; maximum = max(maximum, active)
                        time.sleep(0.0005)
                        with state_guard: active -= 1

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(worker, range(8)))
        self.assertEqual((active, maximum), (0, 1))
        self.assertEqual(path.read_bytes(), b'0')


if __name__ == '__main__': unittest.main()
