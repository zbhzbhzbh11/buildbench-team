import hashlib
import pathlib
import tempfile
import unittest

from src.file_tools import Files


class LocalEdits(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=pathlib.Path(self.temp.name);self.path=self.root/'long.py'
        self.original=('unchanged line\r\n'*2000)+'unique old\r\n'+'tail\r\n'
        self.path.write_bytes(self.original.encode());self.path.chmod(0o755);self.files=Files(self.root)

    def test_large_file_small_edit_preserves_other_bytes_and_mode(self):
        result=self.files.apply_edits('long.py',self.files.read('long.py')['sha256'],[{'old_text':'unique old','new_text':'unique fixed'}])
        self.assertEqual(self.path.read_bytes(),self.original.replace('unique old','unique fixed').encode())
        self.assertEqual(self.path.stat().st_mode&0o111,0o111)
        self.assertTrue(result['changed'])

    def test_ambiguous_stale_and_overlapping_edits_are_atomic(self):
        h=self.files.read('long.py')['sha256']
        cases=[('0'*64,[{'old_text':'unique old','new_text':'x'}]),
               (h,[{'old_text':'unchanged line','new_text':'x'}]),
               (h,[{'old_text':'unique old','new_text':'x'},{'old_text':'old','new_text':'y'}]),
               (h,[{'old_text':'unique old','new_text':'x'},{'old_text':'missing','new_text':'y'}])]
        for version,edits in cases:
            with self.subTest(edits=edits),self.assertRaises(ValueError):self.files.apply_edits('long.py',version,edits)
            self.assertEqual(self.path.read_bytes(),self.original.encode())

    def test_multiple_edits_are_matched_against_original_not_inserted_text(self):
        result=self.files.apply_edits('long.py',self.files.read('long.py')['sha256'],[
            {'old_text':'unique old','new_text':'tail unique'}, {'old_text':'tail\r\n','new_text':'final\r\n'}])
        self.assertEqual(self.path.read_bytes(),self.original.replace('unique old','tail unique').replace('tail\r\n','final\r\n').encode())
        self.assertEqual(result['edits_applied'],2)

    def test_new_files_and_unsafe_paths_remain_forbidden(self):
        for name in ['../escape','new.py','.git/config']:
            with self.assertRaises((ValueError,OSError)):
                self.files.apply_edits(name,'0'*64,[{'old_text':'x','new_text':'y'}])
