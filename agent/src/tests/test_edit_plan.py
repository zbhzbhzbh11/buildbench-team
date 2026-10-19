import hashlib
import unittest

try:
    from src.edit_plan import prepare_local_edit_group
except ImportError:
    prepare_local_edit_group = None
from src.common import AgentError


class EditPlanTests(unittest.TestCase):
    def prepare(self, text, ranges, edits):
        self.assertIsNotNone(prepare_local_edit_group)
        version = hashlib.sha256(text.encode()).hexdigest()
        return prepare_local_edit_group(text, version, ranges,
            [dict(expected_sha256=version, **edit) for edit in edits])

    def test_disjoint_original_ranges_preserve_unobserved_gap(self):
        result = self.prepare('abc----def', [(0, 3), (7, 10)], [
            dict(old_text='def', new_text='D'), dict(old_text='abc', new_text='ABCDE')])
        self.assertEqual(result.content, 'ABCDE----D')
        self.assertEqual(result.changed_ranges, ((0, 3), (7, 10)))

    def test_rejects_unread_nonunique_and_overlapping_original_ranges(self):
        cases = [('abc----def', [(0, 3)], [('abc', 'A'), ('def', 'D')]),
                 ('abcabc', [(0, 6)], [('abc', 'A')]),
                 ('abcdef', [(0, 6)], [('abc', 'A'), ('cde', 'C')]),
                 ('aaa', [(0, 3)], [('aa', 'A')])]
        for text, ranges, replacements in cases:
            with self.subTest(text=text), self.assertRaises(AgentError):
                self.prepare(text, ranges, [dict(old_text=a, new_text=b) for a, b in replacements])

    def test_crlf_unicode_and_original_not_sequential_matching(self):
        text = '甲🙂\r\n----\r\n乙'
        result = self.prepare(text, [(0, 2), (10, 11)], [
            dict(old_text='甲🙂', new_text='乙🙂'), dict(old_text='乙', new_text='终')])
        self.assertEqual(result.content, '乙🙂\r\n----\r\n终')

    def test_duplicate_match_feedback_counts_all_original_matches(self):
        for text, old in [('abcabcabc', 'abc'), ('aaaa', 'aa')]:
            with self.subTest(text=text), self.assertRaises(AgentError) as caught:
                self.prepare(text, [(0, len(text))], [dict(old_text=old, new_text='X')])
            self.assertEqual(caught.exception.matches, 3)

    def test_stale_per_edit_hash_and_mismatched_content_version_rejected(self):
        self.assertIsNotNone(prepare_local_edit_group)
        version = hashlib.sha256(b'abc').hexdigest()
        for content, expected in [('abc', '0' * 64), ('abcd', version)]:
            with self.subTest(content=content), self.assertRaises(AgentError):
                prepare_local_edit_group(content, version, [(0, len(content))],
                    [dict(expected_sha256=expected, old_text='abc', new_text='ABC')])
        with self.assertRaises(AgentError):
            prepare_local_edit_group('abc', version, [(0, 3)], [
                dict(expected_sha256=version, old_text='a', new_text='A'),
                dict(expected_sha256='0' * 64, old_text='c', new_text='C')])
