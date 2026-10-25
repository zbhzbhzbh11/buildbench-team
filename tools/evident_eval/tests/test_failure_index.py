"""T2 tests: source records, never a prefilled context store, drive the index."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


def crash_parser(record, sequence):
    os._exit(23)


def stuck_parser(record, sequence):
    time.sleep(60)


def later_stuck_parser(record, sequence):
    if sequence > 2:
        time.sleep(60)
    from tools.evident_eval.trace_capture import parse_record
    return parse_record(record, sequence)


class BrokenSink:
    def write(self, record):
        raise OSError('secret-value-never-log')


class ExitSink:
    def write(self, record):
        os._exit(29)


class StuckSink:
    def write(self, record):
        time.sleep(60)


class FileSink:
    def __init__(self, path):
        self.path = path

    def write(self, record):
        with open(self.path, 'ab') as stream:
            stream.write(record.payload + b'\n')


def command(pid=10, program='/usr/bin/ld', args='"ld", "one.o", "-o", "out"', env='"PATH=/usr/bin"'):
    return f'{pid} execve("{program}", [{args}], [{env}]) = 0\n'.encode()


def noisy_pipe_source(fd):
    noise = b'10 openat(AT_FDCWD, "/' + b'x' * 60000 + b'", O_RDONLY) = 3\n'
    with os.fdopen(fd, 'wb') as stream:
        for _ in range(300):
            stream.write(noise)
        stream.write(command(args='"ld", "last.o"'))
        stream.write(b'10 +++ exited with 1 +++\n')


class FailureIndexTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.failure_index'), 'bounded failure index module missing')
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.trace_capture'), 'bounded trace capture module missing')
        from tools.evident_eval import failure_index, trace_capture
        self.f, self.t = failure_index, trace_capture

    def capture(self, records, **kwargs):
        session = self.t.TraceSession('request-A', **kwargs)
        self.addCleanup(session.close)
        session.consume_chunks(iter(records))
        return session.snapshot()

    def test_source_link_failure_survives_noise_and_detailed_quota(self):
        def source():
            for _ in range(20000):
                yield b'10 openat(AT_FDCWD, "/install/noise", O_RDONLY) = 3\n'
            yield command()
            yield b'10 +++ exited with 1 +++\n'
        result = self.capture(source(), detail_capacity=1, detail_sink=StuckSink())
        candidate = result['failures'][0]
        context = result['contexts'][candidate['context_id']]
        self.assertEqual(context['program'], '/usr/bin/ld')
        self.assertEqual(context['exec_sequence'], 20001)
        self.assertEqual(candidate['sequence'], 20002)
        self.assertEqual(candidate['exit_code'], 1)
        self.assertGreater(result['capture']['detail_dropped_records'], 0)
        self.assertLessEqual(result['capture']['detail_queue_peak'], 1)
        self.assertEqual(result['capture']['records'], 20002)

    def test_wrapper_and_grep_are_candidates_with_uncertainty(self):
        result = self.capture([command(10), b'10 +++ exited with 1 +++\n', command(11, '/usr/bin/make', '"make"'), b'11 +++ exited with 2 +++\n', command(12, '/usr/bin/grep', '"grep", "absent", "file"'), b'12 +++ exited with 1 +++\n'])
        self.assertEqual(len(result['failures']), 3)
        self.assertTrue(all(f['confidence'] == 'unassociated' for f in result['failures']))
        self.assertEqual([f['role'] for f in result['failures']], ['linker', 'build_tool', 'unknown'])

    def test_signal_is_separate_from_role_and_phase(self):
        result = self.capture([command(10, '/usr/bin/cc1', '"cc1", "-c", "x.c"'), b'10 +++ killed by SIGSEGV (core dumped) +++\n', command(11, '/src/check', '"check"'), b'11 +++ killed by SIGSEGV +++\n', command(12, '/bin/mystery', '"mystery"'), b'12 +++ killed by SIGABRT +++\n'])
        failures = result['failures']
        self.assertEqual((failures[0]['phase'], failures[0]['role']), ('compile', 'compiler'))
        self.assertEqual((failures[1]['phase'], failures[1]['role']), ('unknown', 'unknown'))
        self.assertEqual(failures[2]['signal'], 'SIGABRT')
        self.assertFalse(any(f['kind'] == 'test_crash' for f in failures))

    def test_nested_roots_clone_and_directory_are_observed_but_not_proven_complete(self):
        result = self.capture([b'10 chdir("/jail") = 0\n', b'10 chroot("/jail") = 0\n', b'10 chdir("/inner") = 0\n', b'10 chroot("/inner") = 0\n', b'10 chdir("/src") = 0\n', b'10 clone(child_stack=NULL, flags=SIGCHLD) = 11\n', command(11), b'11 +++ exited with 1 +++\n'], initial_cwd='/', initial_root='/')
        context = result['contexts'][result['failures'][0]['context_id']]
        self.assertEqual((context['root'], context['cwd']), ('/jail/inner', '/src'))
        self.assertIsNotNone(context['parent_context_id'])
        self.assertIn('pid_start_ticks_unknown', context['missing_context'])
        self.assertIn('namespace_unknown', context['missing_context'])
        self.assertIn('descriptor_context_unknown', context['missing_context'])
        self.assertFalse(context['context_complete'])
        self.assertFalse(context['replay_allowed'])

    def test_unfinished_resumed_and_namespace_clone_have_explicit_gaps(self):
        result = self.capture([b'10 chdir("/work" <unfinished ...>\n', b'10 <... chdir resumed>) = 0\n', b'10 clone(child_stack=NULL, flags=CLONE_NEWNS|SIGCHLD) = 11\n', command(11), b'11 +++ exited with 1 +++\n'])
        context = result['contexts'][result['failures'][0]['context_id']]
        self.assertIn('unfinished_record', context['missing_context'])
        self.assertIn('namespace_changed', context['missing_context'])
        self.assertEqual(result['capture']['gap_records'], 2)

    def test_context_eviction_never_aliases_an_old_failure_id(self):
        records = []
        for pid in range(80):
            records.extend([command(pid + 1), f'{pid + 1} +++ exited with 1 +++\n'.encode()])
        result = self.capture(records, context_budget=1800, summary_budget=100000)
        self.assertLessEqual(result['context_bytes'], 1800)
        self.assertLessEqual(result['summary_bytes'], 100000)
        self.assertEqual(len(result['failures']), 64)
        self.assertEqual(result['candidate_evictions'], 16)
        self.assertGreater(result['context_evictions'], 0)
        missing = [f for f in result['failures'] if f['context_id'] not in result['contexts']]
        self.assertTrue(missing)
        self.assertTrue(all('context_evicted' in f['missing_context'] for f in missing))
        self.assertEqual(len(set(f['context_id'] for f in result['failures'])), 64)

    def test_pid_reuse_and_request_identity_do_not_share_context(self):
        data = [command(), b'10 +++ exited with 1 +++\n', command(), b'10 +++ exited with 2 +++\n']
        a = self.capture(data)
        other = self.t.TraceSession('request-B')
        self.addCleanup(other.close)
        other.consume_chunks(data)
        ids = [f['context_id'] for f in a['failures']] + [f['context_id'] for f in other.snapshot()['failures']]
        self.assertEqual(len(set(ids)), 4)

    def test_oversize_and_partial_records_never_persist_raw_prefix(self):
        secret = b'CANARY-SUPER-SECRET'
        result = self.capture([b'10 execve("/bin/ld", ["--token", "' + secret + b'X' * 70000, b'"], []) = 0\n', command(11), b'11 +++ exited with 1 +++\n', b'12 execve("' + secret])
        rendered = json.dumps(result).encode()
        self.assertNotIn(secret, rendered)
        self.assertEqual(result['capture']['oversize_records'], 1)
        self.assertEqual(result['capture']['partial_records'], 1)
        self.assertLessEqual(result['capture']['framer_peak_bytes'], 65536)
        self.assertEqual(result['failures'][0]['sequence'], 3)
        self.assertIn('source_gap', result['failures'][0]['missing_context'])

    def test_credentials_removed_before_all_detail_and_index_channels(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / 'detail')
            secret = 'CANARY-SUPER-SECRET'
            result = self.capture([command(args='"ld", "--token", "' + secret + '", "' + secret + '"', env='"PATH=/usr/bin", "SECRET_TOKEN=' + secret + '"'), b'10 +++ exited with 1 +++\n', ('parser exception ' + secret + '\n').encode()], detail_sink=FileSink(path))
            for _ in range(100):
                if Path(path).exists() and Path(path).stat().st_size:
                    break
                time.sleep(.01)
            self.assertNotIn(secret, json.dumps(result))
            self.assertNotIn(secret, Path(path).read_text())
            context = next(iter(result['contexts'].values()))
            self.assertNotIn('SECRET_TOKEN', context['environment'])
            self.assertIn('argv_redacted', context['missing_context'])

    def test_large_argv_is_not_executable_or_larger_than_context_limit(self):
        result = self.capture([command(args='"ld", "' + 'a' * 20000 + '"'), b'10 +++ exited with 1 +++\n'])
        context = next(iter(result['contexts'].values()))
        self.assertLessEqual(len(json.dumps(context, sort_keys=True, separators=(',', ':')).encode()), 8192)
        self.assertIn('argv_truncated', context['missing_context'])
        self.assertFalse(context['replay_allowed'])

    def test_duplicate_source_sequence_cannot_create_another_context(self):
        state = self.f.ContextStore('dedup')
        event = self.t.parse_record(command().rstrip(), 1)
        first = self.f.record_process_event(event, state)
        second = self.f.record_process_event(event, state)
        self.assertEqual(first.context_id, second.context_id)
        self.assertTrue(second.duplicate)
        self.assertEqual(len(state.snapshot()['contexts']), 1)

    def test_log_reference_updates_only_explicit_matching_candidate(self):
        session = self.t.TraceSession('log')
        self.addCleanup(session.close)
        session.consume_chunks([command(10, '/src/check', '"check"'), b'10 +++ killed by SIGSEGV +++\n'])
        candidate = session.snapshot()['failures'][0]
        ref = self.f.LogReference('build.log', 23, 24, context_id=candidate['context_id'], phase='test', role='test', signature='test failed')
        found = self.f.identify_failure(ref, session.state)
        self.assertEqual(len(found), 1)
        self.assertEqual((found[0].phase, found[0].role, found[0].confidence), ('test', 'test', 'correlated'))
        self.assertEqual(found[0].log_refs[0]['line_start'], 23)
        self.assertEqual(self.f.identify_failure(self.f.LogReference('build.log', 1, 1), session.state), [])

    def test_detail_record_offer_happens_after_context_update_with_byte_accounting(self):
        session = self.t.TraceSession('topology')
        self.addCleanup(session.close)
        observed = []
        def offer(record):
            snapshot = session.state.snapshot()
            observed.append((record, snapshot))
            return False
        session.detail_offer = offer
        session.consume_chunks([command(), b'10 +++ exited with 1 +++\n'])
        record, result = observed[-1]
        self.assertEqual(record.source_sequence, 2)
        self.assertEqual(record.input_bytes, 25)
        self.assertEqual(record.sanitized_bytes, len(record.payload))
        self.assertEqual(result['failures'][0]['sequence'], 2)

    @unittest.skipUnless(os.name == 'posix', 'native fd source is Linux only')
    def test_real_pipe_source_drains_after_parser_crash_hang_and_detail_fault(self):
        for parser in (crash_parser, stuck_parser):
            with self.subTest(parser=parser.__name__):
                read_fd, write_fd = os.pipe()
                session = self.t.TraceSession('fault', parser=parser, parser_timeout=.1, detail_sink=BrokenSink())
                self.addCleanup(session.close)
                session.start(read_fd)
                child = subprocess.Popen([sys.executable, '-c', 'import os,sys; fd=int(sys.argv[1]); os.write(fd,b"10 chdir(\\\"/x\\\") = 0\\n"*10000); os.close(fd)', str(write_fd)], pass_fds=(write_fd,))
                os.close(write_fd)
                self.assertEqual(child.wait(timeout=8), 0)
                self.assertTrue(session.wait(3))
                result = session.snapshot()
                self.assertEqual(result['capture']['records'], 10000)
                self.assertIn(result['capture']['parser_status'], ('failed', 'timeout'))
                self.assertGreater(result['capture']['gap_records'], 0)
                self.assertFalse(result['capture']['observation_complete'])
                self.assertFalse(session.reader_alive)

    def test_detail_write_error_and_block_do_not_lose_later_failure(self):
        for sink in (BrokenSink(), StuckSink()):
            with self.subTest(sink=type(sink).__name__):
                start = time.monotonic()
                result = self.capture([command(), b'10 +++ exited with 1 +++\n'], detail_sink=sink, detail_capacity=1)
                self.assertEqual(result['failures'][0]['exit_code'], 1)
                self.assertLess(time.monotonic() - start, 3)

    def test_verified_direct_context_does_not_upgrade_descendants(self):
        result = self.capture([b'10 clone(child_stack=NULL, flags=SIGCHLD) = 11\n', command(11), b'11 +++ exited with 1 +++\n'], verified_direct_context={'pid': 10, 'start_ticks': 123, 'namespace': 'verified-mnt', 'cwd': '/src', 'root': '/'})
        context = result['contexts'][result['failures'][0]['context_id']]
        self.assertIsNone(context['start_ticks'])
        self.assertIsNone(context['namespace'])
        self.assertFalse(context['context_complete'])

    def test_unknown_directory_fd_cannot_leave_observed_cwd_trusted(self):
        result = self.capture([b'10 chdir("/src") = 0\n', b'10 fchdir(7) = 0\n', command(), b'10 +++ exited with 1 +++\n'], initial_root='/')
        context = result['contexts'][result['failures'][0]['context_id']]
        self.assertIsNone(context['cwd'])
        self.assertIn('directory_fd_unknown', context['missing_context'])

    def test_source_sequence_gap_downgrades_existing_candidates(self):
        state = self.f.ContextStore('sequence')
        for number, raw in ((1, command()), (2, b'10 +++ exited with 1 +++'), (4, command(11))):
            self.f.record_process_event(self.t.parse_record(raw.rstrip(), number), state)
        self.assertIn('source_gap', state.snapshot()['failures'][0]['missing_context'])

    def test_pid_start_ticks_observed_event_cannot_upgrade_basic_proof(self):
        state = self.f.ContextStore('ticks')
        event = self.t.parse_record(command().rstrip(), 1)
        event.start_ticks = 123456
        self.f.record_process_event(event, state)
        context = next(iter(state.snapshot()['contexts'].values()))
        self.assertEqual(context['start_ticks'], 123456)
        self.assertNotIn('pid_start_ticks_unknown', context['missing_context'])
        self.assertFalse(context['context_complete'])

    def test_parser_hang_downgrades_prior_observations_and_drains_remaining_records(self):
        result = self.capture([command(), b'10 +++ exited with 1 +++\n', b'11 chdir("/x") = 0\n', command(12)], parser=later_stuck_parser, parser_timeout=.1)
        self.assertEqual(result['capture']['parser_status'], 'timeout')
        self.assertEqual(result['capture']['records'], 4)
        self.assertEqual(result['capture']['gap_records'], 2)
        self.assertIn('critical_parser_unavailable', result['failures'][0]['missing_context'])

    @unittest.skipUnless(os.name == 'posix', 'native fd source is Linux only')
    def test_real_source_over_detail_limit_then_failure_is_indexed_with_blocked_sink(self):
        read_fd, write_fd = os.pipe()
        session = self.t.TraceSession('large-source', detail_sink=StuckSink(), detail_capacity=1)
        self.addCleanup(session.close)
        session.start(read_fd)
        script = 'import sys; from tools.evident_eval.tests.test_failure_index import noisy_pipe_source; noisy_pipe_source(int(sys.argv[1]))'
        child = subprocess.Popen([sys.executable, '-c', script, str(write_fd)], pass_fds=(write_fd,))
        os.close(write_fd)
        self.assertEqual(child.wait(timeout=10), 0)
        self.assertTrue(session.wait(3))
        result = session.snapshot()
        self.assertGreater(result['capture']['input_bytes'], 16 * 1024 * 1024)
        self.assertEqual(result['capture']['records'], 302)
        self.assertEqual(result['failures'][0]['sequence'], 302)
        context = result['contexts'][result['failures'][0]['context_id']]
        self.assertEqual(context['argv'], ['ld', 'last.o'])
        self.assertEqual(context['exec_sequence'], 301)
        self.assertLessEqual(result['capture']['detail_queue_peak'], 1)

    @unittest.skipUnless(os.name == 'posix', 'native fd source is Linux only')
    def test_cancel_idle_observer_reader_is_bounded(self):
        read_fd, write_fd = os.pipe()
        self.addCleanup(os.close, write_fd)
        session = self.t.TraceSession('cancel')
        session.start(read_fd)
        start = time.monotonic()
        session.close()
        self.assertLess(time.monotonic() - start, 2)
        self.assertFalse(session.reader_alive)
        self.assertIn('capture_cancelled', session.snapshot()['missing_context'])

    def test_context_pool_exceeds_default_six_mib_without_unbounded_pid_map(self):
        def source():
            for pid in range(1800):
                yield command(pid + 1, args='"ld", "' + 'x' * 3400 + '"')
            yield b'1800 +++ exited with 1 +++\n'
        result = self.capture(source())
        self.assertLessEqual(result['context_bytes'], 6 * 1024 * 1024)
        self.assertGreater(result['context_evictions'], 0)
        self.assertEqual(result['failures'][0]['exit_code'], 1)
        self.assertLessEqual(len(result['contexts']), 1800)

    def test_parser_start_failure_downgrades_and_consumes_source(self):
        result = self.capture([command(), b'10 +++ exited with 1 +++\n'], parser=lambda raw, seq: None)
        self.assertEqual(result['capture']['parser_status'], 'startup_failed')
        self.assertEqual(result['capture']['gap_records'], 2)
        self.assertEqual(result['capture']['records'], 2)

    def test_detail_start_failure_does_not_stop_critical_index(self):
        result = self.capture([command(), b'10 +++ exited with 1 +++\n'], detail_sink=lambda value: None)
        self.assertEqual(result['failures'][0]['exit_code'], 1)
        self.assertEqual(result['capture']['detail_status'], 'startup_failed')

    def test_detail_worker_crash_is_visible_and_later_critical_failure_survives(self):
        session = self.t.TraceSession('sink-crash', detail_sink=ExitSink(), detail_capacity=1)
        self.addCleanup(session.close)
        def source():
            yield command()
            deadline = time.monotonic() + 3
            while session.detail_process.exitcode is None and time.monotonic() < deadline:
                time.sleep(.01)
            yield b'10 +++ exited with 1 +++\n'
        session.consume_chunks(source())
        result = session.snapshot()
        self.assertEqual(result['failures'][0]['exit_code'], 1)
        self.assertEqual(result['capture']['detail_status'], 'worker_exited')
        self.assertGreater(result['capture']['detail_unconfirmed_records'], 0)

    def test_late_duplicate_sequence_never_points_to_reused_pid(self):
        state = self.f.ContextStore('late-duplicate')
        first_event = self.t.parse_record(command().rstrip(), 1)
        original = self.f.record_process_event(first_event, state)
        self.f.record_process_event(self.t.parse_record(b'10 +++ exited with 1 +++', 2), state)
        replacement = self.f.record_process_event(self.t.parse_record(command().rstrip(), 3), state)
        duplicate = self.f.record_process_event(first_event, state)
        self.assertEqual(duplicate.context_id, original.context_id)
        self.assertNotEqual(duplicate.context_id, replacement.context_id)

    def test_fix1_argv_only_secret_repeats_are_redacted_in_all_event_channels(self):
        for sensitive in ('flag', 'assignment', 'url'):
            with self.subTest(sensitive=sensitive), tempfile.TemporaryDirectory() as tmp:
                secret = 'ARGV-ONLY-CANARY-DO-NOT-PERSIST'
                if sensitive == 'flag':
                    args = ['ld', secret, '--token', secret, secret]
                elif sensitive == 'assignment':
                    args = ['ld', secret, '--password=' + secret, secret]
                else:
                    args = ['ld', secret, 'https://user:' + secret + '@example.invalid/data', secret]
                record = command(program='/opt/' + secret + '/ld', args=', '.join(json.dumps(x) for x in args), env='')
                path = str(Path(tmp) / 'detail')
                session = self.t.TraceSession('argv-only', detail_sink=FileSink(path), initial_cwd='/' + secret + '/src', initial_root='/' + secret)
                self.addCleanup(session.close)
                session.consume_chunks([record, b'10 +++ exited with 1 +++\n'])
                deadline = time.monotonic() + 3
                while session.snapshot()['capture']['detail_written_records'] < 2 and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertEqual(session.snapshot()['capture']['detail_written_records'], 2)
                from dataclasses import asdict
                self.assertNotIn(secret, json.dumps(asdict(self.t.parse_record(record.rstrip(), 1))))
                self.assertNotIn(secret, json.dumps(session.snapshot()))
                self.assertNotIn(secret, Path(path).read_text())
                self.assertNotIn(secret, json.dumps([session.state.initial_cwd, session.state.initial_root]))
                self.assertNotIn(secret, json.dumps(self.f.seal_failure_records({'build_id': 'safe'}, session.state)))

    def test_fix1_argv_secret_repeated_in_allowlisted_environment_is_redacted(self):
        secret = 'ARGV-ENV-CANARY-DO-NOT-PERSIST'
        result = self.capture([command(args='"ld", "--token", "' + secret + '", "' + secret + '"', env='"PATH=/' + secret + '/bin", "LANG=' + secret + '"'), b'10 +++ exited with 1 +++\n'])
        self.assertNotIn(secret, json.dumps(result))

    def test_fix1_shared_fs_changes_and_later_exec_cannot_restore_known_paths(self):
        for syscall in ('chdir("/b")', 'chroot("/b")', 'fchdir(7)'):
            with self.subTest(syscall=syscall):
                result = self.capture([b'10 chdir("/a") = 0\n', b'10 clone(child_stack=NULL, flags=CLONE_FS|SIGCHLD) = 11\n', ('11 ' + syscall + ' = 0\n').encode(), b'10 chdir("/apparently-known") = 0\n', command(), b'10 +++ exited with 1 +++\n', command(11), b'11 +++ exited with 2 +++\n'], initial_root='/')
                for candidate in result['failures']:
                    context = result['contexts'][candidate['context_id']]
                    self.assertIsNone(context['cwd'])
                    self.assertIsNone(context['root'])
                    self.assertIn('shared_fs_unknown', context['missing_context'])
                    self.assertIn('shared_fs_unknown', candidate['missing_context'])

    def test_fix1_plain_clone_keeps_independent_observed_paths(self):
        result = self.capture([b'10 chdir("/a") = 0\n', b'10 clone(child_stack=NULL, flags=SIGCHLD) = 11\n', b'11 chdir("/b") = 0\n', command(), b'10 +++ exited with 1 +++\n', command(11), b'11 +++ exited with 2 +++\n'], initial_root='/')
        by_pid = {c['pid']: c for c in result['contexts'].values()}
        self.assertEqual((by_pid[10]['cwd'], by_pid[10]['root']), ('/a', '/'))
        self.assertEqual((by_pid[11]['cwd'], by_pid[11]['root']), ('/b', '/'))
        self.assertNotIn('shared_fs_unknown', by_pid[10]['missing_context'])
        self.assertNotIn('shared_fs_unknown', by_pid[11]['missing_context'])

    def test_fix1_repeated_legal_chroot_paths_obey_final_context_size_limit(self):
        session = self.t.TraceSession('root-budget', initial_root='/', initial_cwd='/')
        self.addCleanup(session.close)
        observed = []
        def source():
            for _ in range(12):
                yield ('10 chroot("/' + 'x' * 1000 + '") = 0\n').encode()
                observed.append(session.snapshot())
            yield command()
            yield b'10 +++ exited with 1 +++\n'
        session.consume_chunks(source())
        final = session.snapshot()
        observed.append(final)
        for snapshot in observed:
            for context in snapshot['contexts'].values():
                self.assertLessEqual(len(self.f.encoded(context)), 8192)
        context = final['contexts'][final['failures'][0]['context_id']]
        self.assertIsNone(context['root'])
        self.assertIn('root_truncated', context['missing_context'])
        self.assertNotIn('argv_truncated', context['missing_context'])
        self.assertGreater(final['context_field_truncations'], 0)
        self.assertLessEqual(final['context_bytes'], 6 * 1024 * 1024)
        self.assertGreaterEqual(final['context_bytes'], len(self.f.encoded(final['contexts'])))

    def test_fix1_oversized_direct_proof_cannot_escape_final_context_bound(self):
        result = self.capture([command(), b'10 +++ exited with 1 +++\n'], verified_direct_context={'pid': 10, 'start_ticks': 123, 'namespace': 'n' * 20000})
        candidate = result['failures'][0]
        context = result['contexts'].get(candidate['context_id'])
        if context is not None:
            self.assertLessEqual(len(self.f.encoded(context)), 8192)
            self.assertIn('direct_launch_verified_truncated', context['missing_context'])
            self.assertNotIn('argv_truncated', context['missing_context'])
        else:
            self.assertIn('context_evicted', candidate['missing_context'])
            self.assertGreater(result['context_size_evictions'], 0)

    def test_fix2_short_secrets_and_literal_markers_never_expand_redactor_output(self):
        for original in ('d' * 64, '[redacted]', 'prefix/[redacted]/d'):
            with self.subTest(original=original):
                value = original
                for secret in ('d', '[redacted]') * 6:
                    old_bytes = len(value.encode())
                    value = self.t.redact_string(value, (secret,))
                    self.assertLessEqual(len(value.encode()), old_bytes)

    def test_fix2_repeated_scrubbing_clears_templates_proof_contexts_and_candidates(self):
        for secret in ('d', '[redacted]'):
            with self.subTest(secret=secret):
                session = self.t.TraceSession('fix2-bounded-scrub', initial_cwd='/' + secret, initial_root='/' + secret,
                    verified_direct_context={'pid': 999, 'start_ticks': 123, 'namespace': secret})
                self.addCleanup(session.close)
                observed_templates = []
                def source():
                    yield command(11, program='/opt/' + secret + '/tool', args=json.dumps(secret))
                    yield b'11 +++ exited with 1 +++\n'
                    for _ in range(12):
                        yield command(program='/bin/tool', args='"tool", "--token", ' + json.dumps(secret), env='')
                        snapshot = session.snapshot()
                        templates = [session.state.initial_cwd, session.state.initial_root, session.state.direct]
                        observed_templates.append(len(self.f.encoded(templates)))
                        self.assertIsNone(session.state.initial_cwd)
                        self.assertIsNone(session.state.initial_root)
                        self.assertLessEqual(observed_templates[-1], 8192)
                        self.assertNotIn(secret, json.dumps(session.state.direct))
                        for context in snapshot['contexts'].values():
                            self.assertLessEqual(len(self.f.encoded(context)), 8192)
                            self.assertIsNone(context['cwd'])
                            self.assertIsNone(context['root'])
                        prior_candidate = snapshot['failures'][0]
                        self.assertIsNone(prior_candidate['program'])
                        self.assertNotIn(secret, json.dumps(prior_candidate['argv']))
                session.consume_chunks(source())
                self.assertEqual(len(observed_templates), 12)
                self.assertEqual(len(set(observed_templates)), 1)
                self.assertEqual(session.snapshot()['capture']['records'], 14)
                self.assertIn('context_values_redacted', session.snapshot()['missing_context'])

    def test_fix2_initial_templates_have_explicit_bounds_before_first_event(self):
        session = self.t.TraceSession('fix2-initial-bounds', initial_cwd='x' * 20000, initial_root='y' * 20000,
            verified_direct_context={'pid': 999, 'start_ticks': 123, 'namespace': 'z' * 20000})
        self.addCleanup(session.close)
        self.assertLessEqual(len(self.f.encoded([session.state.initial_cwd, session.state.initial_root, session.state.direct])), 3 * 8192)
        self.assertIsNone(session.state.initial_cwd)
        self.assertIsNone(session.state.initial_root)
        self.assertIn('initial_cwd_truncated', session.state.global_missing)
        self.assertIn('initial_root_truncated', session.state.global_missing)
        self.assertIn('direct_launch_verified_truncated', session.state.global_missing)
        session.consume_chunks([command(), b'10 +++ exited with 1 +++\n'])
        self.assertEqual(session.snapshot()['failures'][0]['exit_code'], 1)

    def test_seal_has_identity_and_independent_result_unknown(self):
        session = self.t.TraceSession('seal')
        self.addCleanup(session.close)
        session.consume_chunks([command(), b'10 +++ exited with 1 +++\n'])
        sealed = self.f.seal_failure_records({'build_id': 'build-A'}, session.state)
        self.assertEqual(sealed['identity'], {'build_id': 'build-A'})
        self.assertEqual(sealed['target_result'], 'not_observed_on_this_channel')


if __name__ == '__main__':
    unittest.main()
