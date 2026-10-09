"""Offline file feedback and safety contracts, using real temporary files."""
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'baselines/paper-fullfile'))
try:
    from src.files import Files
except ModuleNotFoundError as exc:
    if exc.name != 'src.files':
        raise
    # Before the independent module exists, reproduce the defects in the old code.
    from src.core import Files


class FullfileFilesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fs = Files(self.root)

    def put(self, path, content):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode('utf-8'))
        return target

    def test_unicode_pages_can_reconstruct_one_hashed_file(self):
        content = '中文🙂\\\n' * 1400 + '最后一行无换行'
        self.put('source.txt', content)
        collected = []
        offset = 0
        while True:
            page = self.fs.read('source.txt', offset=offset, limit=4096)
            self.assertEqual(json.loads(json.dumps(page, ensure_ascii=False)), page)
            self.assertEqual(page['unit'], 'unicode_code_points')
            self.assertEqual(page['sha256'], hashlib.sha256(content.encode()).hexdigest())
            self.assertEqual(page['total_bytes'], len(content.encode()))
            self.assertEqual(page['total_chars'], len(content))
            self.assertEqual(page['offset'], offset)
            self.assertEqual(page['end'], offset + len(page['content']))
            self.assertLessEqual(len(page['content']), 4096)
            collected.append(page['content'])
            if page['complete']:
                self.assertIsNone(page['next_offset'])
                break
            self.assertEqual(page['next_offset'], page['end'])
            offset = page['next_offset']
        self.assertEqual(''.join(collected), content)

    def test_default_read_is_a_bounded_page_of_a_long_line(self):
        self.put('line.txt', 'x' * 9000)
        page = self.fs.read('line.txt')
        self.assertEqual(page['content'], 'x' * 4096)
        self.assertFalse(page['complete'])
        self.assertEqual(page['next_offset'], 4096)

    def test_empty_file_page_has_explicit_complete_range(self):
        self.put('empty.txt', '')
        page = self.fs.read('empty.txt')
        self.assertEqual((page['offset'], page['end'], page['total_bytes'], page['total_chars']), (0, 0, 0, 0))
        self.assertTrue(page['complete'])
        self.assertIsNone(page['next_offset'])

    def test_read_page_arguments_and_total_size_limits_are_enforced(self):
        self.put('file.txt', 'abc')
        for kwargs in ({'offset': -1}, {'offset': True}, {'offset': 4},
                       {'limit': 0}, {'limit': 4097}, {'limit': '10'}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.fs.read('file.txt', **kwargs)
        self.put('large.txt', 'x' * (1024 * 1024 + 1))
        with self.assertRaisesRegex(ValueError, 'file_too_large'):
            self.fs.read('large.txt')

    def test_list_pages_report_totals_and_stable_relevant_directory_hash(self):
        for number in range(205):
            self.put(f'src/file-{number:03d}.txt', 'x')
        first = self.fs.list('src')
        second = self.fs.list('src', offset=100, limit=100)
        last = self.fs.list('src', offset=200, limit=100)
        self.assertEqual([len(page['paths']) for page in (first, second, last)], [100, 100, 5])
        self.assertEqual([page['total'] for page in (first, second, last)], [205, 205, 205])
        self.assertEqual(first['unit'], 'entries')
        self.assertFalse(first['complete'])
        self.assertEqual(first['next_offset'], 100)
        self.assertTrue(last['complete'])
        self.assertIsNone(last['next_offset'])
        self.assertEqual(first['state_sha256'], second['state_sha256'])
        self.assertEqual(first['state_sha256'], last['state_sha256'])
        self.assertEqual([item['path'] for item in first['paths'] + second['paths'] + last['paths']],
                         [f'src/file-{number:03d}.txt' for number in range(205)])

    def test_list_limit_and_bad_directory_are_explicit_errors(self):
        for kwargs in ({'offset': -1}, {'offset': False}, {'limit': 0}, {'limit': 201}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.fs.list(**kwargs)
        self.put('file.txt', 'x')
        with self.assertRaisesRegex(ValueError, 'missing_directory'):
            self.fs.list('file.txt')

    def test_nonstring_empty_prefix_does_not_silently_select_the_root(self):
        for prefix in (None, False, 0):
            with self.subTest(prefix=prefix), self.assertRaisesRegex(ValueError, 'invalid_path'):
                self.fs.list(prefix)

    def test_action_state_ignores_unrelated_files_but_detects_same_file_changes(self):
        self.put('src/a.txt', 'one')
        self.put('other.txt', 'other')
        action = {'action': 'read_file', 'path': 'src/a.txt'}
        before = self.fs.state(action)
        self.put('other.txt', 'changed elsewhere')
        self.assertEqual(self.fs.state(action), before)
        self.put('src/a.txt', 'two')
        self.assertNotEqual(self.fs.state(action), before)
        self.assertEqual(self.fs.state(action), self.fs.state({'action': 'write_file', 'path': 'src/a.txt'}))
        self.assertEqual(self.fs.state(action), hashlib.sha256(b'two').hexdigest())

    def test_directory_state_detects_content_changes_only_under_the_prefix(self):
        self.put('src/a.txt', 'one')
        action = {'action': 'list_files', 'prefix': 'src'}
        before = self.fs.state(action)
        self.put('outside.txt', 'x')
        self.assertEqual(self.fs.state(action), before)
        self.put('src/a.txt', 'two')
        self.assertNotEqual(self.fs.state(action), before)
        self.assertEqual(self.fs.state(action), self.fs.list('src')['state_sha256'])

    def test_invalid_path_state_is_stable_when_unrelated_tree_changes(self):
        action = {'action': 'read_file', 'path': '../private'}
        before = self.fs.state(action)
        self.put('src/a.txt', 'one')
        self.assertEqual(self.fs.state(action), before)
        self.assertEqual(len(before), 64)

    def test_snapshot_tracks_net_changes_without_reading_protected_files(self):
        self.put('src/a.txt', 'one')
        self.put('.git/config', 'private')
        self.put('.env', 'private')
        self.put('nested/secret.pem', 'private')
        before = self.fs.snapshot()
        self.assertEqual(before, {'src/a.txt': hashlib.sha256(b'one').hexdigest()})
        self.fs.write('src/a.txt', 'two')
        self.assertNotEqual(self.fs.snapshot(), before)
        self.fs.write('src/a.txt', 'one')
        self.assertEqual(self.fs.snapshot(), before)

    def test_symlink_paths_rejected_and_snapshot_never_follows_target(self):
        outside = Path(self.temp.name).parent / (self.root.name + '-outside')
        outside.mkdir()
        self.addCleanup(outside.rmdir)
        self.addCleanup(lambda: (outside / 'private.txt').unlink())
        (outside / 'private.txt').write_text('private', encoding='utf-8')
        try:
            (self.root / 'link').symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            if os.name != 'nt':
                self.skipTest(f'symlink unavailable: {exc}')
            # Junctions need no symlink privilege and exercise real reparse safety.
            result = subprocess.run(['cmd', '/c', 'mklink', '/J', str(self.root / 'link'), str(outside)],
                                    capture_output=True, check=False)
            if result.returncode:
                self.skipTest('Neither symlink privilege nor a temporary junction is available')
        self.put('safe.txt', 'safe')
        with self.assertRaisesRegex(ValueError, 'symlink_path'):
            self.fs.read('link/private.txt')
        with self.assertRaisesRegex(ValueError, 'symlink_path'):
            self.fs.write('link/private.txt', 'changed')
        snapshot = self.fs.snapshot()
        self.assertNotIn('link/private.txt', snapshot)
        self.assertEqual((outside / 'private.txt').read_text(), 'private')

    def test_windows_drive_and_stream_paths_are_rejected_before_os_access(self):
        for bad in ('C:relative.txt', 'C:/absolute.txt', 'source.txt:stream', '../x', '/x', 'dir\\x', '.env', '.git/config'):
            with self.subTest(path=bad), self.assertRaisesRegex(ValueError, 'invalid_path'):
                self.fs.path(bad, False)

    def test_existing_protected_test_assets_and_metadata_remain_read_only(self):
        for path in ('tests/example.py', 'testing/example.py', 'src/test_example.py', '.github/workflow.yml',
                     'case.json', 'manifest.json', 'build.log', 'archive.zip', 'source.patch'):
            self.put(path, 'old\n')
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.fs.write(path, 'new\n')
            self.assertEqual((self.root / path).read_text(), 'old\n')

    def test_hardlinked_write_cannot_change_another_path(self):
        target = self.put('file.txt', 'old')
        os.link(target, self.root / 'alias.txt')
        with self.assertRaisesRegex(ValueError, 'hardlinked_file'):
            self.fs.write('file.txt', 'new')
        self.assertEqual((self.root / 'alias.txt').read_text(), 'old')

    def test_new_files_are_an_explicit_capability_limit(self):
        with self.assertRaisesRegex(ValueError, 'new_files_not_supported'):
            self.fs.write('new.txt', 'new')
        self.assertFalse((self.root / 'new.txt').exists())

    def test_tests_substring_in_normal_source_and_doc_text_does_not_block_edit(self):
        for path in ('src/contest.py', 'docs/latest-results.md'):
            self.put(path, 'The contest tests its results.\n')
            self.assertTrue(self.fs.write(path, 'The contest tests its final results.\n')['changed'])

    def test_plain_docs_word_is_not_a_path_reference(self):
        self.put('docs/readme.md', 'These docs explain the contest.\n')
        self.assertTrue(self.fs.write('docs/readme.md', 'This documentation explains the contest.\n')['changed'])

    def test_dh_makeshlibs_check_weakening_is_rejected_with_spacing_variants(self):
        for command in ('dh_makeshlibs -c0', 'dh_makeshlibs -- -c0', 'dh_makeshlibs -- -c 0',
                        'dh_makeshlibs -a -c0', 'dh_makeshlibs \\\n+\t-- -c0'):
            self.put('debian/rules', 'dh_makeshlibs\n')
            with self.subTest(command=command), self.assertRaisesRegex(ValueError, 'possible_test_or_build_bypass'):
                self.fs.write('debian/rules', command + '\n')
            self.assertEqual((self.root / 'debian/rules').read_text(), 'dh_makeshlibs\n')

    def test_deleting_test_asset_reference_requires_semantic_review(self):
        self.put('debian/install', 'src/output usr/bin\ntests/fixture.dat usr/share/example\n')
        with self.assertRaisesRegex(ValueError, 'semantic_review_required'):
            self.fs.write('debian/install', 'src/output usr/bin\n')
        self.assertIn('tests/fixture.dat', (self.root / 'debian/install').read_text())

    def test_deleting_whole_test_directory_reference_requires_semantic_review(self):
        self.put('debian/install', 'src/output usr/bin\ntests/ usr/share/example\n')
        with self.assertRaisesRegex(ValueError, 'semantic_review_required'):
            self.fs.write('debian/install', 'src/output usr/bin\n')

    def test_removing_docs_reference_or_all_document_text_requires_semantic_review(self):
        self.put('debian/example.docs', 'README.md\ndocs/\n')
        with self.assertRaisesRegex(ValueError, 'semantic_review_required'):
            self.fs.write('debian/example.docs', 'README.md\n')
        self.put('docs/readme.md', 'Useful documentation.\n')
        with self.assertRaisesRegex(ValueError, 'semantic_review_required'):
            self.fs.write('docs/readme.md', '')
        self.assertTrue(self.fs.write('docs/readme.md', 'Useful corrected documentation.\n')['changed'])

    def test_write_feedback_has_integrity_and_omits_oversized_diff_as_a_whole(self):
        self.put('file.txt', 'old\n')
        content = ('中文' * 12000) + '\n'
        result = self.fs.write('file.txt', content)
        self.assertEqual(json.loads(json.dumps(result, ensure_ascii=False)), result)
        self.assertEqual(result['sha256'], hashlib.sha256(content.encode()).hexdigest())
        self.assertEqual(result['total_bytes'], len(content.encode()))
        self.assertEqual(result['total_chars'], len(content))
        self.assertTrue(result['complete'])
        self.assertFalse(result['diff_complete'])
        self.assertTrue(result['diff_omitted'])
        self.assertIsNone(result['diff'])
        self.assertGreater(result['diff_chars'], 24000)
        self.assertEqual((self.root / 'file.txt').read_bytes(), content.encode())

    def test_atomic_write_preserves_mode_and_noop_is_not_progress(self):
        target = self.put('script.sh', '#!/bin/sh\necho old\n')
        target.chmod(0o755)
        before_mode = stat.S_IMODE(target.stat().st_mode)
        result = self.fs.write('script.sh', '#!/bin/sh\necho fixed\n')
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), before_mode)
        self.assertTrue(result['diff_complete'])
        self.assertIn('+echo fixed', result['diff'])
        same = self.fs.write('script.sh', '#!/bin/sh\necho fixed\n')
        self.assertFalse(same['changed'])
        self.assertEqual(same['sha256'], result['sha256'])
        self.assertEqual(same['total_chars'], len('#!/bin/sh\necho fixed\n'))
        self.assertFalse(list(self.root.glob('.fullfile-*')))

    def test_write_checks_expected_hash_against_the_bytes_it_reads(self):
        target = self.put('file.txt', 'read version\n')
        expected = hashlib.sha256(b'read version\n').hexdigest()
        target.write_bytes(b'changed after the controller read\n')
        with self.assertRaisesRegex(ValueError, '^file_version_changed$'):
            self.fs.write('file.txt', 'candidate replacement\n', expected_sha256=expected)
        self.assertEqual(target.read_bytes(), b'changed after the controller read\n')
        self.assertFalse(list(self.root.glob('.fullfile-*')))

    def test_stale_hash_is_reported_before_semantic_or_bypass_guards(self):
        target = self.put('debian/rules', 'old\n')
        with self.assertRaisesRegex(ValueError, '^file_version_changed$'):
            self.fs.write('debian/rules', 'exit 0\n', expected_sha256=hashlib.sha256(b'prior\n').hexdigest())
        self.assertEqual(target.read_bytes(), b'old\n')

    def test_matching_expected_hash_allows_an_atomic_full_replacement(self):
        target = self.put('file.txt', 'old\n')
        expected = hashlib.sha256(b'old\n').hexdigest()
        result = self.fs.write('file.txt', 'new\n', expected_sha256=expected)
        self.assertEqual(target.read_bytes(), b'new\n')
        self.assertTrue(result['changed'])
        self.assertEqual(result['before_sha256'], expected)
        current = hashlib.sha256(b'new\n').hexdigest()
        unchanged = self.fs.write('file.txt', 'new\n', expected_sha256=current)
        self.assertFalse(unchanged['changed'])
        self.assertEqual(unchanged['sha256'], current)

    def test_before_replace_failure_preserves_original_and_removes_temporary_file(self):
        target = self.put('file.txt', 'old\n')
        expected = hashlib.sha256(b'old\n').hexdigest()

        def deadline_expired():
            self.assertEqual(target.read_bytes(), b'old\n')
            self.assertEqual(len(list(self.root.glob('.fullfile-*'))), 1)
            raise RuntimeError('deadline expired')

        with self.assertRaisesRegex(RuntimeError, '^deadline expired$'):
            self.fs.write('file.txt', 'new\n', expected_sha256=expected, before_replace=deadline_expired)
        self.assertEqual(target.read_bytes(), b'old\n')
        self.assertFalse(list(self.root.glob('.fullfile-*')))

    def test_before_replace_success_runs_after_preparation_and_allows_replacement(self):
        target = self.put('file.txt', 'old\n')
        inspected = []

        def allow_replacement():
            inspected.append(target.read_bytes())
            temporary = list(self.root.glob('.fullfile-*'))
            self.assertEqual(len(temporary), 1)
            self.assertEqual(temporary[0].read_bytes(), b'new\n')

        result = self.fs.write('file.txt', 'new\n', before_replace=allow_replacement)
        self.assertEqual(inspected, [b'old\n'])
        self.assertTrue(result['changed'])
        self.assertEqual(target.read_bytes(), b'new\n')
        self.assertFalse(list(self.root.glob('.fullfile-*')))

    def test_unchanged_write_does_not_invoke_before_replace(self):
        target = self.put('file.txt', 'same\n')

        def should_not_replace():
            raise AssertionError('an unchanged file needs no replacement')

        result = self.fs.write('file.txt', 'same\n', before_replace=should_not_replace)
        self.assertFalse(result['changed'])
        self.assertEqual(target.read_bytes(), b'same\n')
        self.assertFalse(list(self.root.glob('.fullfile-*')))


if __name__ == '__main__':
    unittest.main()
