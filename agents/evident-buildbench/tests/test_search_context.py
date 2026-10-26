import hashlib
import json
import os
import pathlib
import tempfile
import unittest
from src.file_tools import Files,tree_hash


class SearchContext(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=pathlib.Path(self.tmp.name);self.files=Files(self.root)

    def write(self,name,raw):
        p=self.root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(raw);return p

    def test_nearby_hits_merge_context_without_duplicate_original_line_numbers(self):
        raw=b'#if TARGET\nint before;\nneedle();\nint between;\nneedle();\nint after;\n#endif\nend\n'
        self.write('a.c',raw);before=tree_hash(self.root);r=self.files.search('needle')
        self.assertEqual(r['hits'],[{'path':'a.c','line':3,'text':'needle();'},{'path':'a.c','line':5,'text':'needle();'}])
        self.assertEqual(r['total_match_count'],2);self.assertTrue(r['scan_complete'])
        self.assertEqual(len(r['context_windows']),1);w=r['context_windows'][0]
        self.assertEqual((w['start'],w['end']),(1,8))
        self.assertEqual([line['line'] for line in w['lines']],list(range(1,9)))
        self.assertEqual(w['lines'][0]['text'],'#if TARGET')
        self.assertEqual(w['sha256'],hashlib.sha256(raw).hexdigest())
        self.assertEqual(tree_hash(self.root),before)

    def test_cross_file_order_and_literal_case_insensitive_semantics_are_preserved(self):
        self.write('b.cc',b'Foo[0]\n');self.write('a.cc',b'foo[0]\n');self.write('foo[0].txt',b'not a content match\n')
        r=self.files.search('FOO[0]')
        self.assertEqual([(h['path'],h['line'],h['text']) for h in r['hits']],[('a.cc',1,'foo[0]'),('b.cc',1,'Foo[0]')])
        self.assertEqual([w['path'] for w in r['context_windows']],['a.cc','b.cc'])
        self.assertEqual(self.files.search('foo.*')['hits'],[])

    def test_many_hits_are_bounded_with_unknown_total_when_scan_stops(self):
        self.write('many.c',b'int needle;\n'*500)
        r=self.files.search('needle')
        self.assertEqual(len(r['hits']),100)
        self.assertTrue(r['hits_truncated']);self.assertTrue(r['truncated'])
        self.assertFalse(r['scan_complete']);self.assertIsNone(r['total_match_count'])
        self.assertEqual(r['matches_observed'],100)
        self.assertLessEqual(sum(len(w['lines']) for w in r['context_windows']),120)
        self.assertLessEqual(len(json.dumps(r,ensure_ascii=False)),32000)
        self.assertIn('read_file_lines_tool',r['guidance'])

    def test_long_matching_lines_keep_the_actual_match_and_mark_source_slice(self):
        original='a'*20000+'NEEDLE'+'b'*20000
        self.write('long.c',(original+'\n').encode())
        r=self.files.search('needle');hit=r['hits'][0]
        self.assertIn('NEEDLE',hit['text']);self.assertTrue(hit['text_truncated'])
        a,b=hit['char_range'];self.assertEqual(hit['text'],original[a:b])
        self.assertTrue(hit['match_complete']);self.assertLessEqual(len(hit['text']),1000)
        self.assertTrue(r['truncated']);self.assertLessEqual(len(json.dumps(r,ensure_ascii=False)),32000)

    def test_extremely_long_literal_match_is_not_silently_presented_as_complete(self):
        self.write('long.c',('x'*5000+'\n').encode())
        r=self.files.search('x'*3000);hit=r['hits'][0]
        self.assertFalse(hit['match_complete']);self.assertTrue(hit['text_truncated'])
        self.assertEqual(hit['matched_char_range'],[0,3000])
        self.assertLessEqual(len(json.dumps(r,ensure_ascii=False)),32000)

    def test_non_utf8_content_and_metadata_cannot_overflow_response(self):
        for i in range(80):self.write('bad-%03d.c'%i,b'// invalid \xff\n')
        r=self.files.search('absent')
        self.assertEqual(r['hits'],[]);self.assertEqual(r['total_match_count'],0)
        self.assertTrue(r['scan_complete']);self.assertTrue(r['non_utf8_metadata_truncated'])
        self.assertGreater(r['non_utf8_files_omitted_count'],0)
        self.assertLessEqual(len(json.dumps(r,ensure_ascii=False)),32000)
        self.write('zzz.c',b'// \xff\n'+b'needle \xff literal \\xff\n'*120)
        r=self.files.search('needle');self.assertTrue(r['hits'])
        self.assertFalse(r['hits'][0]['editable']);self.assertIn('\\xff',r['hits'][0]['text'])
        json.dumps(r,ensure_ascii=False).encode('utf-8')
        self.assertLessEqual(len(json.dumps(r,ensure_ascii=False)),32000)

    def test_zero_matches_and_repeated_searches_are_stable(self):
        p=self.write('a.c',b'#if PLATFORM\nneedle();\n#endif\n')
        zero=self.files.search('unrelated');self.assertEqual(zero['hits'],[])
        self.assertEqual(zero['context_windows'],[]);self.assertEqual(zero['total_match_count'],0)
        first=self.files.search('needle');os.utime(p,None)
        self.assertEqual(self.files.search('needle'),first)

    def test_short_non_utf8_hits_are_not_displaced_by_context_expansion(self):
        self.write('source.cc',b'// \xff\n'+b'int needle;\n'*120)
        r=self.files.search('needle')
        self.assertEqual(len(r['hits']),100)
        self.assertEqual([h['line'] for h in r['hits']],list(range(2,102)))
        self.assertLessEqual(len(json.dumps(r,ensure_ascii=False)),32000)

    def test_unicode_expanding_lowercase_keeps_original_match_offsets(self):
        original='İ'*100+'a'*3000+'NEEDLE'
        self.write('unicode.c',(original+'\n').encode())
        r=self.files.search('needle');hit=r['hits'][0]
        a,b=hit['char_range'];self.assertEqual(hit['text'],original[a:b]);self.assertIn('NEEDLE',hit['text'])
        self.assertEqual(hit['matched_char_range'],[3100,3106])

    @unittest.skipIf(os.name=='nt','POSIX long paths and hardlinks tested on Linux')
    def test_unsafe_or_oversized_paths_are_not_silently_counted_as_complete_scan(self):
        path=self.write('source.c',b'needle\n');os.link(path,self.root/'hard.c')
        r=self.files.search('needle');self.assertEqual(r['hits'],[])
        self.assertFalse(r['scan_complete']);self.assertIsNone(r['total_match_count'])
        self.assertGreaterEqual(r['skipped_files']['unsafe_path'],2)
        path.unlink();(self.root/'hard.c').unlink()
        long='/'.join(['x'*100]*12)+'/file.c';self.write(long,b'needle\n')
        r=self.files.search('needle');self.assertFalse(r['scan_complete']);self.assertGreater(r['skipped_files']['path_limit'],0)
        self.assertLessEqual(len(json.dumps(r,ensure_ascii=False)),32000)


if __name__=='__main__':unittest.main()
