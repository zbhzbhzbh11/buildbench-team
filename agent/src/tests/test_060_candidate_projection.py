"""Candidate summaries retain complete facts and complete small diff units."""
import difflib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from src.common import json_bytes
from src.source_tools import SourceTools


class CandidateProjectionTests(unittest.TestCase):
    def overview(self, candidate, limit=20000):
        self.assertIsNotNone(importlib.util.find_spec('src.candidate_projection'),
                             'Candidate projection helper is not implemented')
        from src.candidate_projection import candidate_overview, overview_bytes
        result = candidate_overview(candidate, limit)
        if result is not None:
            expected = len(json_bytes([{'role': 'user', 'content': json.dumps(result, ensure_ascii=False)}]))
            self.assertEqual(overview_bytes(result), expected)
            self.assertLessEqual(expected, limit)
            self.assertEqual(result['candidate_sha256'], candidate.get('candidate_sha256'))
            self.assertEqual(result['target_build'], 'unverified')
            self.assertFalse(result['grants_source_observation'])
        return result

    def candidate(self, paths=('input/value.c',), diff='', changes=None):
        if changes is None:
            changes = [{'path': path, 'kind': 'modify',
                        'before': {'sha256': 'a' * 64, 'mode': 420},
                        'after': {'sha256': 'b' * 64, 'mode': 420}} for path in paths]
        return {'candidate_sha256': 'c' * 64, 'modified_paths': list(paths),
                'changes': changes, 'diff': diff, 'verification_status': 'unverified'}

    def diff(self, before, after, path='input/value.c', create=False, delete=False):
        return ''.join(difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                        fromfile='/dev/null' if create else 'a/' + path,
                        tofile='/dev/null' if delete else 'b/' + path))

    def test_no_modifications_returns_none(self):
        self.assertIsNone(self.overview(self.candidate(paths=(), changes=[])))

    def test_minimum_identity_too_large_returns_none(self):
        self.assertIsNone(self.overview(self.candidate(), 10))

    def test_change_metadata_preserves_create_delete_and_modify(self):
        changes = [
            {'path': 'input/new.c', 'kind': 'create', 'before': None,
             'after': {'sha256': 'n' * 64, 'mode': 420}},
            {'path': 'input/old.c', 'kind': 'delete',
             'before': {'sha256': 'o' * 64, 'mode': 420}, 'after': None},
            {'path': 'input/value.c', 'kind': 'modify',
             'before': {'sha256': 'a' * 64, 'mode': 420},
             'after': {'sha256': 'b' * 64, 'mode': 493}},
        ]
        result = self.overview(self.candidate(paths=[c['path'] for c in changes], changes=changes))
        self.assertEqual(result['changes'], changes)
        self.assertEqual(result['modified_paths_total'], 3)
        self.assertEqual(result['omitted_paths'], 0)

    def test_missing_before_after_does_not_invent_change_kind(self):
        candidate = self.candidate(changes=[{'path': 'input/value.c'}])
        result = self.overview(candidate)
        self.assertEqual(result['changes'], [{'path': 'input/value.c', 'kind': 'unknown'}])

    def test_paths_without_changes_still_show_complete_unknown_records(self):
        candidate = self.candidate(paths=['input/only-path.c'], changes=[])
        result = self.overview(candidate)
        self.assertEqual(result['changes'], [{'path': 'input/only-path.c', 'kind': 'unknown'}])
        self.assertEqual(result['modified_paths_total'], 1)

    def test_changes_without_modified_paths_still_count_as_modifications(self):
        candidate = self.candidate()
        candidate['modified_paths'] = []
        result = self.overview(candidate)
        self.assertEqual(result['modified_paths_total'], 1)
        self.assertEqual(result['changes'][0]['path'], 'input/value.c')

    def test_real_candidate_diff_keeps_complete_create_delete_modify_hunks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'repo/input').mkdir(parents=True)
            (root / 'repo/input/value.c').write_bytes(b'int value = 1;\n')
            (root / 'repo/input/remove.c').write_bytes(b'int old;\n')
            tools = SourceTools(root / 'repo', root / 'state')
            (root / 'repo/input/value.c').write_bytes(b'int value = 2;\n')
            (root / 'repo/input/remove.c').unlink()
            (root / 'repo/input/new.c').write_bytes(b'int added;\n')
            candidate = tools.candidate()
            result = self.overview(candidate)
            fragments = result['diff_fragments']
            self.assertEqual({f['path'] for f in fragments}, set(candidate['modified_paths']))
            self.assertEqual(len([f for f in fragments if f['kind'] == 'hunk']), 3)
            self.assertEqual(''.join(f['text'] for f in fragments), candidate['diff'])
            self.assertEqual(result['diff_fragments_omitted'], 0)
            self.assertEqual(result['diff_unparsed'], 0)

    def test_multiple_small_hunks_include_file_headers_for_each(self):
        before = ''.join(f'line {i}\n' for i in range(30))
        after = before.replace('line 1\n', 'changed 1\n').replace('line 25\n', 'changed 25\n')
        diff = self.diff(before, after)
        result = self.overview(self.candidate(diff=diff))
        fragments = result['diff_fragments']
        self.assertEqual(len(fragments), 2)
        for fragment in fragments:
            self.assertTrue(fragment['text'].startswith('--- a/input/value.c\n+++ b/input/value.c\n@@ '))
            self.assertTrue(fragment['text'].endswith('\n'))
            self.assertEqual(fragment['kind'], 'hunk')

    def test_fake_file_header_inside_removed_source_remains_hunk_content(self):
        before = '-- a/input/fake.c\n++ b/input/fake.c\nunchanged\n'
        diff = self.diff(before, 'actual replacement\nunchanged\n')
        result = self.overview(self.candidate(diff=diff))
        self.assertEqual(result['diff_fragments'], [{'path': 'input/value.c', 'kind': 'hunk', 'text': diff}])
        self.assertEqual(result['diff_unparsed'], 0)

    def test_unterminated_real_difflib_output_is_omitted_as_ambiguous(self):
        diff = self.diff('old', 'new')
        self.assertTrue(diff.endswith('-old+new'))
        result = self.overview(self.candidate(diff=diff))
        self.assertEqual(result['diff_fragments'], [])
        self.assertGreater(result['diff_unparsed'], 0)

    def test_wrong_hunk_line_counts_are_not_presented_as_complete(self):
        diff = '--- a/input/value.c\n+++ b/input/value.c\n@@ -1,2 +1,2 @@\n-old\n+new\n'
        result = self.overview(self.candidate(diff=diff))
        self.assertEqual(result['diff_fragments'], [])
        self.assertGreater(result['diff_unparsed'], 0)

    def test_header_without_hunk_is_marked_unparsed(self):
        diff = '--- a/input/value.c\n+++ b/input/value.c\n'
        result = self.overview(self.candidate(diff=diff))
        self.assertEqual(result['diff_fragments'], [])
        self.assertGreater(result['diff_unparsed'], 0)

    def test_unterminated_context_line_glued_to_mode_is_not_complete_hunk(self):
        diff = self.diff('old\ntail', 'new\ntail') + 'mode input/value.c: 420 -> 493\n'
        result = self.overview(self.candidate(diff=diff))
        self.assertEqual(result['diff_fragments'], [])
        self.assertGreater(result['diff_unparsed'], 0)

    def test_unterminated_context_line_glued_to_next_file_is_not_complete_hunk(self):
        first = self.diff('old\ntail', 'new\ntail')
        second = self.diff('one\n', 'two\n', path='input/second.c')
        result = self.overview(self.candidate(paths=['input/value.c', 'input/second.c'], diff=first + second))
        self.assertEqual(result['diff_fragments'], [])
        self.assertGreater(result['diff_unparsed'], 0)

    def test_unicode_line_separator_is_source_content_not_an_extra_diff_line(self):
        # Exercise LF framing independently of the producer's splitlines.
        framed = '--- a/input/value.c\n+++ b/input/value.c\n@@ -1 +1 @@\n-old\u2028content\n+new\u2028content\n'
        result = self.overview(self.candidate(diff=framed))
        self.assertEqual(result['diff_fragments'][0]['text'], framed)

    def test_mode_only_and_binary_records_are_complete_separate_units(self):
        diff = 'mode input/value.c: 420 -> 493\nBinary difference: input/blob.c\n'
        result = self.overview(self.candidate(paths=['input/value.c', 'input/blob.c'], diff=diff))
        self.assertEqual(result['diff_fragments'], [
            {'path': 'input/value.c', 'kind': 'mode', 'text': 'mode input/value.c: 420 -> 493\n'},
            {'path': 'input/blob.c', 'kind': 'binary', 'text': 'Binary difference: input/blob.c\n'}])
        self.assertEqual(result['diff_unparsed'], 0)

    def test_large_hunk_is_omitted_without_half_lines_or_preventing_small_hunk(self):
        huge = self.diff('old\n', 'x' * 6000 + '\n', path='input/large.c')
        small = self.diff('one\n', 'two\n', path='input/small.c')
        result = self.overview(self.candidate(paths=['input/large.c', 'input/small.c'], diff=huge + small), 1800)
        self.assertEqual(result['diff_fragments'], [{'path': 'input/small.c', 'kind': 'hunk', 'text': small}])
        self.assertEqual(result['diff_fragments_omitted'], 1)
        self.assertEqual(result['diff_unparsed'], 0)

    def test_long_path_is_omitted_whole_and_short_later_path_can_fit(self):
        long_path = 'input/' + '长' * 2000 + '.c'
        result = self.overview(self.candidate(paths=[long_path, 'input/short.c']), 1100)
        self.assertEqual(result['changes'][0]['path'], 'input/short.c')
        self.assertEqual(result['modified_paths_total'], 2)
        self.assertEqual(result['omitted_paths'], 1)
        self.assertNotIn('长', json.dumps(result, ensure_ascii=False))

    def test_optional_hashes_do_not_evict_later_small_path_records(self):
        result = self.overview(self.candidate(paths=['input/a.c', 'input/b.c', 'input/c.c']), 650)
        self.assertEqual([record['path'] for record in result['changes']],
                         ['input/a.c', 'input/b.c', 'input/c.c'])
        self.assertEqual(result['omitted_paths'], 0)

    def test_multibyte_diff_budget_uses_wire_bytes_and_never_slices_text(self):
        diff = self.diff('原值\n', '新值' * 100 + '\n')
        candidate = self.candidate(diff=diff)
        full = self.overview(candidate)
        full_size = len(json_bytes([{'role': 'user', 'content': json.dumps(full, ensure_ascii=False)}]))
        reduced = self.overview(candidate, full_size - 1)
        self.assertIsNotNone(reduced)
        self.assertIn(reduced['diff_fragments'], ([], full['diff_fragments']))
        if reduced['diff_fragments']:
            self.assertEqual(reduced['diff_fragments'][0]['text'], diff)
        else:
            self.assertEqual(reduced['diff_fragments_omitted'], 1)


if __name__ == '__main__':
    unittest.main()
