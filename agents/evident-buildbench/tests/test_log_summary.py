import hashlib
import json
import pathlib
import re
import tempfile
import unittest
from src.debian_tools import log_excerpt


class LogSummary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log = pathlib.Path(self.tmp.name)/'build.log'

    def write(self, lines):
        self.log.write_bytes(('\n'.join(lines)+'\n').encode('utf-8'))

    def test_explicit_cmake_traceback_linker_and_permission_failures_survive_early_log(self):
        for failure in ('CMake Error at CMakeLists.txt:12 (find_package):',
                        'Traceback (most recent call last):',
                        'ValueError: unsupported ABI',
                        '/usr/bin/ld: relocation R_AARCH64_ADR_PREL_PG_HI21 out of range',
                        'ld.lld: undefined symbol: required_api',
                        'bash: ./generate: Permission denied',
                        'cp: cannot create regular file: Read-only file system'):
            with self.subTest(failure=failure):
                self.write([failure]+['ordinary build output']*300)
                result = log_excerpt(self.log)
                self.assertIn('1: '+failure, result['excerpt'])
                self.assertGreater(result['failure_candidates'], 0)

    def test_warnings_examples_and_plain_error_word_are_not_failure_candidates(self):
        self.write(['warning: error: shown in documentation',
                    'Example: CMake Error: this is a documentation sample',
                    'print("ValueError: demonstration")',
                    'The word error and ordinary warnings are mentioned here.', 'error']+['normal']*100)
        result = log_excerpt(self.log)
        self.assertEqual(result['failure_candidates'], 0)
        self.assertNotIn('1: warning', result['excerpt'])

    def test_overlap_windows_do_not_repeat_lines_and_line_numbers_are_original(self):
        lines = ['normal '+str(i) for i in range(30)]
        lines[10:13] = ['error: one', 'CMake Error: two', 'FAILED: three']
        self.write(lines)
        result = log_excerpt(self.log)
        numbered = re.findall(r'^(\d+): (.*)$', result['excerpt'], re.M)
        self.assertEqual([int(n) for n, _ in numbered], list(range(1, 31)))
        self.assertEqual([text for _, text in numbered], lines)
        self.assertFalse(result['truncated'])

    def test_remote_windows_show_gaps_and_keep_original_cause_and_end_result(self):
        lines = ['ordinary']*4000
        lines[0] = 'fatal error: ORIGINAL_CAUSE'
        lines[1000] = 'CMake Error at FindThing.cmake:22 (message):'
        lines[2000] = 'error: ORIGINAL_LINK_CAUSE'
        lines[-1] = 'make: *** [all] Error 2'
        self.write(lines)
        result = log_excerpt(self.log)
        for needle in ('1: fatal error: ORIGINAL_CAUSE', '1001: CMake Error',
                       '2001: error: ORIGINAL_LINK_CAUSE', '4000: make: *** [all] Error 2'):
            self.assertIn(needle, result['excerpt'])
        self.assertTrue(result['truncated'])
        self.assertTrue(result['omitted_ranges'])
        self.assertIn('omitted', result['excerpt'])
        self.assertLessEqual(len(json.dumps(result, ensure_ascii=False)), 16000)

    def test_many_new_signals_do_not_evict_original_early_and_late_errors(self):
        self.write(['fatal error: ORIGINAL_FIRST']+
                   ['CMake Error at file.cmake:'+str(i) for i in range(600)]+
                   ['error: ORIGINAL_LAST']+['normal']*300)
        result = log_excerpt(self.log)
        self.assertIn('1: fatal error: ORIGINAL_FIRST', result['excerpt'])
        self.assertIn('602: error: ORIGINAL_LAST', result['excerpt'])

    def test_legacy_error_inside_many_new_signals_keeps_legacy_priority(self):
        self.write(['CMake Error at setup.cmake:'+str(i) for i in range(50)]+
                   ['error: ORIGINAL_ONLY_COMPILER_ERROR']+
                   ['CMake Error at finish.cmake:'+str(i) for i in range(100)]+['normal']*300)
        result = log_excerpt(self.log)
        self.assertIn('51: error: ORIGINAL_ONLY_COMPILER_ERROR', result['excerpt'])

    def test_long_lines_are_bounded_visible_and_precise_read_log_is_complete(self):
        long = 'fatal error: '+('x'*20000)+' END_OF_ORIGINAL_LINE'
        self.write([long]*100)
        result = log_excerpt(self.log)
        self.assertLessEqual(len(json.dumps(result, ensure_ascii=False)), 16000)
        self.assertTrue(result['truncated'])
        self.assertTrue(result['truncated_lines'])
        self.assertIn('line truncated', result['excerpt'])
        exact = log_excerpt(self.log, start=2, end=2)
        self.assertEqual(exact['excerpt'], '2: '+long)
        self.assertFalse(exact['summary_only'])
        self.assertEqual(exact['sha256'], hashlib.sha256(self.log.read_bytes()).hexdigest())

    def test_long_traceback_preserves_opening_and_terminal_exception(self):
        self.write(['Traceback (most recent call last):']+
                   ['  File "build.py", line 10, in build']*500+
                   ['ModuleNotFoundError: No module named target_api']+['ordinary']*300)
        result = log_excerpt(self.log)
        self.assertIn('1: Traceback (most recent call last):', result['excerpt'])
        self.assertIn('502: ModuleNotFoundError:', result['excerpt'])
        self.assertEqual(result['path'], str(self.log))
        self.assertEqual(result['total_lines'], 802)

    def test_normal_short_log_and_exact_ranges_keep_all_text(self):
        self.write(['compile ok', 'link ok', 'all done'])
        result = log_excerpt(self.log)
        self.assertEqual(result['excerpt'], '1: compile ok\n2: link ok\n3: all done')
        self.assertEqual(result['failure_candidates'], 0)
        self.assertFalse(result['truncated'])
        exact = log_excerpt(self.log, start=1, end=2)
        self.assertEqual(exact['excerpt'], '1: compile ok\n2: link ok')
        with self.assertRaises(ValueError):
            log_excerpt(self.log, start=0, end=2)


if __name__ == '__main__':
    unittest.main()
