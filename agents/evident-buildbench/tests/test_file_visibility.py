import hashlib
import json
import os
import pathlib
import tempfile
import unittest

from src.file_tools import Files, tree_hash


class FileVisibility(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.files = Files(self.root)

    def write(self, name, raw):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return path

    def test_non_utf8_read_exposes_full_content_and_original_byte_hash(self):
        raw = b'// comment \xff\xfe\r\nvoid implementation(void);\r\n'
        self.write('source.cc', raw)
        before = tree_hash(self.root)
        result = self.files.read('source.cc')
        self.assertEqual(result['content'], '// comment \\xff\\xfe\r\nvoid implementation(void);\r\n')
        self.assertEqual(result['sha256'], hashlib.sha256(raw).hexdigest())
        self.assertEqual(result['bytes'], len(raw))
        self.assertTrue(result['complete'])
        self.assertFalse(result['editable'])
        self.assertIn('byte', result['encoding'])
        self.assertIn('UTF-8', result['warning'])
        self.assertEqual(tree_hash(self.root), before)

    def test_byte_escapes_are_distinct_from_literal_backslashes_and_json_safe(self):
        self.write('source.cc', b'// literal \\xff; invalid \xff; utf8 \xe4\xb8\xad\n')
        result = self.files.read('source.cc')
        self.assertEqual(result['content'], '// literal \\\\xff; invalid \\xff; utf8 \u4e2d\n')
        json.dumps(result, ensure_ascii=False).encode('utf-8')
        self.assertNotIn('\ufffd', result['content'])

    def test_search_finds_ascii_definition_after_non_utf8_comments(self):
        self.write('source.cc', b'// \xd3\xeb\r\n// context\r\nvoid implementation(void);\r\n')
        result = self.files.search('IMPLEMENTATION')
        self.assertEqual(len(result['hits']), 1)
        hit = result['hits'][0]
        self.assertEqual((hit['path'], hit['line'], hit['text']),
                         ('source.cc', 3, 'void implementation(void);'))
        self.assertFalse(hit['editable'])
        self.assertIn('byte', hit['encoding'])
        self.assertIn('UTF-8', hit['warning'])
        self.assertEqual([item['path'] for item in result['non_utf8_files']], ['source.cc'])
        self.assertFalse(result['truncated'])

    def test_search_exposes_invalid_bytes_in_matching_line(self):
        self.write('source.cc', b'int needle; // \xff literal \\xff\n')
        result = self.files.search('needle', 'source.cc')
        self.assertEqual(result['hits'][0]['text'], 'int needle; // \\xff literal \\\\xff')
        json.dumps(result, ensure_ascii=False).encode('utf-8')

    def test_search_does_not_silently_hide_non_utf8_files_with_no_hits(self):
        self.write('source.cc', b'// invalid \xff\n')
        result = self.files.search('absent')
        self.assertEqual(result['hits'], [])
        self.assertEqual([item['path'] for item in result['non_utf8_files']], ['source.cc'])
        self.assertIn('UTF-8', result['non_utf8_files'][0]['warning'])

    def test_search_matches_literal_content_instead_of_synthetic_byte_escapes(self):
        self.write('source.cc', b'// \xff\n// literal \\xff\n')
        result = self.files.search('\\xff')
        self.assertEqual([hit['line'] for hit in result['hits']], [2])

    def test_non_utf8_replace_refuses_before_changing_original_bytes_or_mode(self):
        raw = b'// invalid \xff\nint value = 1;\n'
        path = self.write('source.cc', raw)
        path.chmod(0o754)
        mode = path.stat().st_mode
        before = tree_hash(self.root)
        with self.assertRaisesRegex(ValueError, 'non_utf8_file_is_read_only'):
            self.files.replace('source.cc', '// converted\nint value = 2;\n',
                               hashlib.sha256(raw).hexdigest())
        self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(path.stat().st_mode, mode)
        self.assertEqual(tree_hash(self.root), before)

    def test_non_utf8_escaped_read_cannot_be_written_back_as_utf8(self):
        raw = b'// invalid \xff\nint value = 1;\n'
        path = self.write('source.cc', raw)
        result = self.files.read('source.cc')
        with self.assertRaisesRegex(ValueError, 'non_utf8_file_is_read_only'):
            self.files.replace('source.cc', result['content'], result['sha256'])
        self.assertEqual(path.read_bytes(), raw)

    def test_non_utf8_stale_hash_is_still_rejected_before_any_write(self):
        raw = b'// invalid \xff\n'
        path = self.write('source.cc', raw)
        with self.assertRaisesRegex(ValueError, 'stale_hash_read_current_file'):
            self.files.replace('source.cc', 'replacement\n', 'stale')
        self.assertEqual(path.read_bytes(), raw)

    def test_utf8_read_search_and_complete_edit_keep_existing_contract(self):
        raw = '// \u4e2d\u6587 literal \\xff\r\nint Value = 1;\r\n'.encode('utf-8')
        path = self.write('source.cc', raw)
        path.chmod(0o754)
        mode = path.stat().st_mode
        result = self.files.read('source.cc')
        self.assertEqual(result, {'path': 'source.cc', 'content': raw.decode('utf-8'),
                                 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw),
                                 'complete': True})
        search=self.files.search('value')
        self.assertEqual(search['hits'],[{'path':'source.cc','line':2,'text':'int Value = 1;'}])
        self.assertFalse(search['truncated']);self.assertTrue(search['scan_complete'])
        self.assertEqual(search['total_match_count'],1)
        self.assertEqual(search['context_windows'][0]['lines'],[
            {'line':1,'text':'// 中文 literal \\xff'},{'line':2,'text':'int Value = 1;'}])
        self.assertEqual(search['context_windows'][0]['sha256'],hashlib.sha256(raw).hexdigest())
        receipt = self.files.replace('source.cc', result['content'].replace('= 1', '= 2'),
                                     result['sha256'])
        self.assertTrue(receipt['changed'])
        self.assertEqual(path.read_bytes(), raw.replace(b'= 1', b'= 2'))
        self.assertEqual(path.stat().st_mode, mode)
        self.assertEqual(receipt['after_hash'], hashlib.sha256(path.read_bytes()).hexdigest())

    def test_non_utf8_search_preserves_hit_limit_and_metadata(self):
        self.write('source.cc', b'// \xff\n' + b'int needle;\n' * 120)
        result = self.files.search('needle')
        self.assertEqual(len(result['hits']), 100)
        self.assertTrue(result['truncated'])
        self.assertEqual([item['path'] for item in result['non_utf8_files']], ['source.cc'])

    @unittest.skipIf(os.name == 'nt', 'link permissions tested on Linux')
    def test_non_utf8_does_not_bypass_symlink_or_path_guards(self):
        raw = b'// needle \xff\n'
        self.write('source.cc', raw)
        (self.root / 'link').symlink_to(self.root / 'source.cc')
        for name in ('link', '../source.cc', '/etc/passwd', '.git/config'):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    self.files.read(name)
                with self.assertRaises(ValueError):
                    self.files.search('needle', name)
                with self.assertRaises(ValueError):
                    self.files.replace(name, 'new', hashlib.sha256(raw).hexdigest())
        self.assertEqual([hit['path'] for hit in self.files.search('needle')['hits']], ['source.cc'])

    def test_non_utf8_write_policy_is_still_enforced(self):
        raw = b'// invalid \xff\n'
        path = self.write('source.cc', raw)
        files = Files(self.root, {'allowed_paths': ['debian/*'], 'forbidden_paths': []})
        with self.assertRaisesRegex(ValueError, 'patch_policy_write_forbidden'):
            files.replace('source.cc', 'new', hashlib.sha256(raw).hexdigest())
        self.assertEqual(path.read_bytes(), raw)


if __name__ == '__main__':
    unittest.main()
