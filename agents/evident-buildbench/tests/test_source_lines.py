import hashlib
import json
import os
import pathlib
import tempfile
import unittest
from src.file_tools import Files, tree_hash


class SourceLines(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=pathlib.Path(self.tmp.name);self.files=Files(self.root)

    def write(self, raw, name='source.cc'):
        path=self.root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw);return path

    def test_partial_range_has_full_byte_hash_and_separate_original_line_numbers(self):
        raw=b'first\nsecond\nthird\nfourth\n';self.write(raw);before=tree_hash(self.root)
        result=self.files.read_lines('source.cc',2,3)
        self.assertEqual(result['sha256'],hashlib.sha256(raw).hexdigest())
        self.assertNotEqual(result['sha256'],hashlib.sha256(b'second\nthird\n').hexdigest())
        self.assertEqual(result['total_lines'],4)
        self.assertEqual(result['returned_range'],{'start':2,'end':3})
        self.assertEqual([(r['line'],r['text']) for r in result['lines']],[(2,'second\n'),(3,'third\n')])
        self.assertTrue(result['partial']);self.assertFalse(result['complete']);self.assertTrue(result['range_complete'])
        self.assertEqual(result['omitted_ranges'],[[1,1],[4,4]])
        self.assertNotIn('content',result)
        self.assertEqual(tree_hash(self.root),before)

    def test_empty_file_and_end_beyond_eof_are_explicit(self):
        self.write(b'')
        empty=self.files.read_lines('source.cc',1,10)
        self.assertEqual(empty['total_lines'],0);self.assertEqual(empty['lines'],[])
        self.assertIsNone(empty['returned_range']);self.assertTrue(empty['complete'])
        self.assertTrue(empty['end_clamped_to_eof'])
        self.write(b'a\nb')
        result=self.files.read_lines('source.cc',1,200)
        self.assertTrue(result['complete']);self.assertTrue(result['end_clamped_to_eof'])
        self.assertEqual(result['returned_range'],{'start':1,'end':2})
        self.assertEqual(result['lines'][-1]['text'],'b')

    def test_crlf_unicode_and_non_lf_unicode_separators_preserve_physical_source_lines(self):
        raw='中文\u2028inside\r\nβeta\r\nlast'.encode('utf-8');self.write(raw)
        result=self.files.read_lines('source.cc',1,3)
        self.assertEqual(result['total_lines'],3)
        self.assertEqual([r['text'] for r in result['lines']],['中文\u2028inside\r\n','βeta\r\n','last'])
        self.assertTrue(result['complete']);self.assertEqual(result['sha256'],hashlib.sha256(raw).hexdigest())

    def test_row_limit_and_total_json_budget_are_visible(self):
        self.write(b'x\n'*1000)
        result=self.files.read_lines('source.cc',1,1000)
        self.assertLessEqual(len(result['lines']),200)
        self.assertLessEqual(len(json.dumps(result,ensure_ascii=False)),12000)
        self.assertTrue(result['truncated']);self.assertFalse(result['range_complete']);self.assertFalse(result['complete'])
        last=result['returned_range']['end'];self.assertEqual(result['omitted_ranges'],[[last+1,1000]])
        self.assertIn('read_file_lines_tool',result['guidance'])

    def test_long_line_is_a_marked_prefix_not_fabricated_file_text(self):
        raw=('a'*30000+' END\nnext\n').encode();self.write(raw)
        result=self.files.read_lines('source.cc',1,2);row=result['lines'][0]
        self.assertLessEqual(len(json.dumps(result,ensure_ascii=False)),12000)
        self.assertFalse(row['text_complete']);self.assertTrue(result['truncated'])
        self.assertEqual(row['text'],('a'*30000+' END\n')[:row['char_range'][1]])
        self.assertLessEqual(len(row['text']),2000)
        self.assertNotIn('truncated',row['text'])
        self.assertIn('get_file_content_tool',result['guidance'])

    def test_non_utf8_escapes_are_unambiguous_json_safe_and_read_only(self):
        raw=b'// literal \\xff; invalid \xff\r\nint value = 1;\n';path=self.write(raw)
        result=self.files.read_lines('source.cc',1,2)
        self.assertFalse(result['editable']);self.assertIn('byte',result['encoding'])
        self.assertEqual(result['lines'][0]['text'],'// literal \\\\xff; invalid \\xff\r\n')
        json.dumps(result,ensure_ascii=False).encode('utf-8')
        self.assertEqual(result['sha256'],hashlib.sha256(raw).hexdigest())
        with self.assertRaisesRegex(ValueError,'non_utf8_file_is_read_only'):
            self.files.replace_text('source.cc','value = 1','value = 2',result['sha256'])
        self.assertEqual(path.read_bytes(),raw)

    def test_invalid_ranges_paths_and_oversized_path_are_rejected(self):
        self.write(b'one\ntwo\n')
        for start,end in ((0,1),(2,1),(-1,2),(True,1),(1,None),(3,3),(1,2**100)):
            with self.subTest(start=start,end=end):
                with self.assertRaises(ValueError):self.files.read_lines('source.cc',start,end)
        for path in ('../outside','/etc/passwd','.git/config','source\\cc','x'*5000):
            with self.assertRaises(ValueError):self.files.read_lines(path,1,1)

    @unittest.skipIf(os.name=='nt','POSIX symlink/hardlink permissions tested on Linux')
    def test_symlink_and_hardlink_reads_reuse_existing_guards(self):
        self.write(b'one\n');(self.root/'link').symlink_to(self.root/'source.cc')
        with self.assertRaisesRegex(ValueError,'symlink'):self.files.read_lines('link',1,1)
        (self.root/'link').unlink();os.link(self.root/'source.cc',self.root/'hard')
        with self.assertRaisesRegex(ValueError,'hardlink'):self.files.read_lines('hard',1,1)

    def test_partial_hash_supports_unique_edit_and_stale_hash_still_fails(self):
        path=self.write(b'header\nint value = 1;\nfooter\n');mode=path.stat().st_mode
        result=self.files.read_lines('source.cc',2,2)
        edit=self.files.replace_text('source.cc','value = 1','value = 2',result['sha256'])
        self.assertTrue(edit['changed']);self.assertEqual(path.read_bytes(),b'header\nint value = 2;\nfooter\n')
        self.assertEqual(path.stat().st_mode,mode)
        with self.assertRaisesRegex(ValueError,'stale_hash_read_current_file'):
            self.files.replace_text('source.cc','value = 2','value = 3',result['sha256'])

    def test_partial_view_does_not_bypass_existing_full_file_fragment_guard(self):
        raw=b'keep this line\n'*400;path=self.write(raw)
        partial=self.files.read_lines('source.cc',1,1)
        with self.assertRaisesRegex(ValueError,'suspicious_full_file_replacement'):
            self.files.replace('source.cc',partial['lines'][0]['text'],partial['sha256'])
        self.assertEqual(path.read_bytes(),raw)
        self.assertEqual(self.files.read('source.cc'),{'path':'source.cc','content':raw.decode(),
            'sha256':hashlib.sha256(raw).hexdigest(),'bytes':len(raw),'complete':True})


if __name__=='__main__':unittest.main()
