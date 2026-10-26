import hashlib
import os
import pathlib
import stat
import tempfile
import unittest
from unittest.mock import patch

from src.file_tools import Files


class PartialEdit(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.path = self.root / 'source.cc'
        self.path.write_bytes(b'// context\r\nint value = 1;\r\n// tail\r\n')
        self.files = Files(self.root)

    def replace(self, old='int value = 1;', new='int value = 2;', **kwargs):
        return self.files.replace_text('source.cc', old, new,
                                       kwargs.get('expected_hash', hashlib.sha256(self.path.read_bytes()).hexdigest()))

    def assert_rejected_unchanged(self, message, old, new, **kwargs):
        before = self.path.read_bytes()
        mode = self.path.stat().st_mode
        with self.assertRaisesRegex(ValueError, message):
            self.replace(old, new, **kwargs)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.path.stat().st_mode, mode)

    def test_small_edit_preserves_exact_utf8_crlf_and_non_target_bytes(self):
        raw = '// 中文\r\nint value = 1;\r\n// untouched\\xff\r\n'.encode('utf-8')
        self.path.write_bytes(raw)
        receipt = self.replace()
        expected = '// 中文\r\nint value = 2;\r\n// untouched\\xff\r\n'.encode('utf-8')
        self.assertEqual(self.path.read_bytes(), expected)
        self.assertEqual(receipt['before_hash'], hashlib.sha256(raw).hexdigest())
        self.assertEqual(receipt['after_hash'], hashlib.sha256(expected).hexdigest())
        self.assertTrue(receipt['success'])
        self.assertTrue(receipt['changed'])
        self.assertEqual(receipt['status'], 'modified')
        self.assertIn('-int value = 1;', receipt['diff'])
        self.assertIn('+int value = 2;', receipt['diff'])

    def test_large_file_only_requires_small_old_and_new_text(self):
        prefix = ''.join('symbol_%04d padding_%s\r\n' % (i, 'x' * 60) for i in range(3344)).encode()
        raw = prefix[:90000] + b'unique_target@Base 1.0\r\n' + prefix[90000:]
        self.path.write_bytes(raw)
        receipt = self.replace('unique_target@Base 1.0', 'unique_target@Base 1.1')
        self.assertEqual(self.path.read_bytes(), raw[:90000] + b'unique_target@Base 1.1\r\n' + prefix[90000:])
        self.assertLess(len(receipt['diff']), 2048)

    def test_unchanged_edit_has_explicit_status_and_no_write(self):
        raw = self.path.read_bytes()
        with patch('src.file_tools.os.replace', side_effect=AssertionError('unexpected write')):
            receipt = self.replace('int value = 1;', 'int value = 1;')
        self.assertFalse(receipt['changed'])
        self.assertEqual(receipt['status'], 'unchanged')
        self.assertEqual(receipt['diff'], '')
        self.assertEqual(self.path.read_bytes(), raw)

    def test_wrong_hash_is_rejected(self):
        self.assert_rejected_unchanged('stale_hash', 'int value = 1;', 'new', expected_hash='stale')

    def test_no_match_is_rejected(self):
        self.assert_rejected_unchanged('old_text_not_found', 'missing', 'new')

    def test_multiple_matches_are_rejected(self):
        self.path.write_bytes(b'needle,needle\n')
        self.assert_rejected_unchanged('old_text_not_unique', 'needle', 'new')

    def test_overlapping_matches_are_rejected(self):
        self.path.write_bytes(b'ababa\n')
        self.assert_rejected_unchanged('old_text_not_unique', 'aba', 'new')

    def test_empty_old_text_is_rejected(self):
        self.assert_rejected_unchanged('old_text_must_be_nonempty_string', '', 'new')

    def test_non_string_arguments_are_rejected(self):
        for old, new, message in ((None, 'new', 'old_text_must_be_nonempty_string'),
                                  ('int value = 1;', None, 'content_must_be_string')):
            with self.subTest(old=old, new=new):
                self.assert_rejected_unchanged(message, old, new)

    def test_non_utf8_is_read_only(self):
        self.path.write_bytes(b'// invalid \xff\r\nint value = 1;\r\n')
        self.assert_rejected_unchanged('non_utf8_file_is_read_only', 'int value = 1;', 'new')

    def test_unencodable_new_text_is_rejected_without_write(self):
        raw = self.path.read_bytes()
        with self.assertRaises(UnicodeEncodeError):
            self.replace(new='\ud800')
        self.assertEqual(self.path.read_bytes(), raw)

    def test_unsafe_and_reserved_paths_are_rejected(self):
        before = self.path.read_bytes()
        for name in ('../source.cc', '/etc/passwd', 'dir/../../source.cc', '.git/config',
                     '.pc/patch/source.cc', 'dir/.git/config', 'dir\\source.cc'):
            with self.subTest(path=name):
                with self.assertRaises(ValueError):
                    self.files.replace_text(name, 'old', 'new', hashlib.sha256(before).hexdigest())
        self.assertEqual(self.path.read_bytes(), before)

    def test_patch_policy_guards_tests_symbols_and_functional_sources(self):
        files = Files(self.root, {'allowed_paths': ['*'], 'forbidden_paths': ['tests/*', '*.symbols', 'protected/*']})
        for name in ('tests/test.cc', 'debian/library.symbols', 'protected/feature.cc'):
            with self.subTest(path=name):
                target = self.root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b'old\n')
                with self.assertRaisesRegex(ValueError, 'patch_policy_write_forbidden'):
                    files.replace_text(name, 'old', 'new', hashlib.sha256(b'old\n').hexdigest())
                self.assertEqual(target.read_bytes(), b'old\n')

    def test_patch_policy_rejects_path_outside_allowlist(self):
        files = Files(self.root, {'allowed_paths': ['debian/*'], 'forbidden_paths': []})
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, 'patch_policy_write_forbidden'):
            files.replace_text('source.cc', 'int value = 1;', 'new', hashlib.sha256(before).hexdigest())
        self.assertEqual(self.path.read_bytes(), before)

    @unittest.skipIf(os.name == 'nt', 'link permissions tested on Linux')
    def test_symlink_and_hardlink_are_rejected(self):
        (self.root / 'symbolic').symlink_to(self.path)
        (self.root / 'hard').hardlink_to(self.path)
        before = self.path.read_bytes()
        for name in ('symbolic', 'hard', 'source.cc'):
            with self.subTest(path=name):
                with self.assertRaisesRegex(ValueError, '(symlink|hardlink)_not_allowed'):
                    self.files.replace_text(name, 'int value = 1;', 'new', hashlib.sha256(before).hexdigest())
        self.assertEqual(self.path.read_bytes(), before)

    def test_file_mode_is_preserved(self):
        self.path.chmod(0o754)
        mode = stat.S_IMODE(self.path.stat().st_mode)
        self.replace()
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), mode)

    def test_failed_atomic_replace_preserves_bytes_and_removes_temp_file(self):
        before = self.path.read_bytes()
        with patch('src.file_tools.os.replace', side_effect=OSError('disk fault')):
            with self.assertRaisesRegex(OSError, 'disk fault'):
                self.replace()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.root.glob('.evident-*')), [])

    def test_failed_permission_copy_preserves_bytes_and_removes_temp_file(self):
        before = self.path.read_bytes()
        with patch('src.file_tools.os.chmod', side_effect=PermissionError('permission fault')):
            with self.assertRaises(PermissionError):
                self.replace()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.root.glob('.evident-*')), [])

    def test_postwrite_verification_failure_restores_bytes_and_mode(self):
        before = self.path.read_bytes()
        self.path.chmod(0o754)
        mode = stat.S_IMODE(self.path.stat().st_mode)
        real_read = pathlib.Path.read_bytes
        calls = []
        def read(path):
            if path == self.path:
                calls.append(1)
                if len(calls) == 3:  # hash helper, write read, postwrite verification
                    raise OSError('verification fault')
            return real_read(path)
        with patch.object(pathlib.Path, 'read_bytes', read):
            with self.assertRaisesRegex(OSError, 'verification fault'):
                self.replace()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), mode)
        self.assertEqual(list(self.root.glob('.evident-*')), [])

    def test_empty_result_cannot_bypass_full_file_guard(self):
        old = self.path.read_bytes().decode()
        self.assert_rejected_unchanged('empty_full_file_replacement', old, '')

    def test_large_partial_deletion_cannot_bypass_full_file_guard(self):
        raw = b'first\n' + b'padding\n' * 200
        self.path.write_bytes(raw)
        self.assert_rejected_unchanged('suspicious_full_file_replacement', 'padding\n' * 200, '')

    def test_repeated_partial_edits_cannot_shrink_below_initial_baseline(self):
        lines = ['symbol_%03d\n' % i for i in range(200)]
        self.path.write_bytes(''.join(lines).encode())
        self.replace(''.join(lines[:80]), '')  # 60 percent remains, first edit is allowed
        remaining = self.path.read_bytes()
        self.assert_rejected_unchanged('suspicious_full_file_replacement', ''.join(lines[80:130]), '')
        self.assertEqual(self.path.read_bytes(), remaining)

    def test_full_file_and_partial_edits_share_initial_baseline(self):
        lines = ['symbol_%03d\n' % i for i in range(200)]
        for first, second in (('full', 'partial'), ('partial', 'full'), ('full', 'full')):
            with self.subTest(first=first, second=second):
                self.path.write_bytes(''.join(lines).encode())
                self.files = Files(self.root)
                if first == 'full':
                    self.files.replace('source.cc', ''.join(lines[80:]), hashlib.sha256(self.path.read_bytes()).hexdigest())
                else:
                    self.replace(''.join(lines[:80]), '')
                before = self.path.read_bytes()
                with self.assertRaisesRegex(ValueError, 'suspicious_full_file_replacement'):
                    if second == 'full':
                        self.files.replace('source.cc', ''.join(lines[130:]), hashlib.sha256(before).hexdigest())
                    else:
                        self.replace(''.join(lines[80:130]), '')
                self.assertEqual(self.path.read_bytes(), before)

    def test_restoring_original_does_not_reset_initial_baseline(self):
        lines = ['symbol_%03d\n' % i for i in range(200)]
        raw = ''.join(lines).encode()
        self.path.write_bytes(raw)
        self.replace(''.join(lines[:80]), '')
        self.files.replace('source.cc', raw.decode(), hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.replace(''.join(lines[:80]), '')
        self.assert_rejected_unchanged('suspicious_full_file_replacement', ''.join(lines[80:130]), '')

    def test_partial_diff_is_bounded_even_for_long_lines(self):
        self.path.write_bytes(b'x' * 30000 + b'\nmarker\n' + b'z' * 30000 + b'\n')
        receipt = self.replace('marker', 'changed')
        self.assertLessEqual(len(receipt['diff']), 8192)
        self.assertTrue(receipt['diff_truncated'])

    def test_legacy_full_file_diff_remains_complete(self):
        self.path.write_bytes(b'x' * 10000 + b'\n')
        receipt = self.files.replace('source.cc', 'y' * 10000 + '\n', hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.assertGreater(len(receipt['diff']), 20000)
        self.assertTrue(receipt['changed'])


if __name__ == '__main__':
    unittest.main()
