import hashlib
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
from src.file_tools import Files


class LocalEditTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.path=self.root/'file'
        self.path.write_bytes(b'alpha beta\ngamma delta\n')
        self.files=Files(self.root)

    def version(self):return self.files.read('file')['version_id']
    def edit(self,old='alpha',new='ALPHA',version=None):
        return self.files.edit('file',version or self.version(),[{'old_text':old,'new_text':new}])
    def rejected(self,code,action):
        before=self.path.read_bytes();before_hash=hashlib.sha256(before).hexdigest()
        with self.assertRaisesRegex(ValueError,code):action()
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(),before_hash)

    def test_read_retains_fields_and_stable_normalized_version(self):
        first=self.files.read('file');second=self.files.read('./file')
        self.assertEqual(first['version_id'],second['version_id'])
        self.assertEqual(first,self.files.read('file'))
        self.assertTrue(first['complete']);self.assertEqual(first['sha256'],hashlib.sha256(self.path.read_bytes()).hexdigest())

    def test_unique_replacement_returns_diff_hashes_and_new_version(self):
        old=self.version();before=self.path.read_bytes();result=self.edit(version=old)
        self.assertTrue(result['success']);self.assertTrue(result['changed'])
        self.assertEqual(self.path.read_bytes(),before.replace(b'alpha',b'ALPHA'))
        self.assertEqual(result['after_hash'],hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.assertEqual(result['before_hash'],hashlib.sha256(before).hexdigest())
        self.assertNotEqual(result['version_id'],old)
        self.assertIn('-alpha beta',result['diff']);self.assertIn('+ALPHA beta',result['diff'])
        self.rejected('unknown_version',lambda:self.edit('beta','BETA',old))

    def test_versions_are_instance_bound_even_for_identical_files(self):
        first=self.version();other=Files(self.root);other.read('file')
        self.rejected('unknown_version',lambda:other.edit('file',first,[{'old_text':'alpha','new_text':'x'}]))

    def test_version_cannot_be_reused_for_another_path(self):
        (self.root/'other').write_bytes(self.path.read_bytes());token=self.version()
        self.rejected('version_path_mismatch',lambda:self.files.edit('other',token,[{'old_text':'alpha','new_text':'x'}]))
        self.assertEqual((self.root/'other').read_bytes(),self.path.read_bytes())

    def test_external_change_is_stale_and_preserved(self):
        token=self.version();self.path.write_bytes(b'external change\n')
        self.rejected('stale_version',lambda:self.edit(version=token))

    def test_reread_after_external_change_invalidates_previous_token(self):
        token=self.version();self.path.write_bytes(b'changed\n');fresh=self.version()
        self.assertNotEqual(token,fresh)
        self.rejected('unknown_version',lambda:self.edit('changed','x',token))

    def test_no_change_reuses_version_and_does_not_replace_file(self):
        token=self.version()
        with patch('src.file_tools.os.replace') as replace:
            result=self.edit('alpha','alpha',token)
        replace.assert_not_called();self.assertFalse(result['changed'])
        self.assertEqual(result['version_id'],token);self.assertEqual(result['diff'],'')

    def test_all_replacements_match_original_version_not_sequential_results(self):
        self.path.write_bytes(b'AA BB\n')
        self.files.edit('file',self.version(),[{'old_text':'AA','new_text':'BB'},{'old_text':'BB','new_text':'AA'}])
        self.assertEqual(self.path.read_bytes(),b'BB AA\n')

    def test_later_mismatch_prevents_all_writes(self):
        token=self.version()
        self.rejected('old_text_not_found',lambda:self.files.edit('file',token,[
            {'old_text':'alpha','new_text':'ok'},{'old_text':'missing','new_text':'bad'}]))

    def test_ambiguous_match_and_overlapping_occurrences_are_rejected(self):
        self.path.write_bytes(b'aaaa\n')
        self.rejected('ambiguous_match',lambda:self.edit('aa','bb'))

    def test_overlapping_distinct_replacements_are_rejected(self):
        self.path.write_bytes(b'abcdef\n');token=self.version()
        self.rejected('overlapping_replacements',lambda:self.files.edit('file',token,[
            {'old_text':'abc','new_text':'X'},{'old_text':'bcd','new_text':'Y'}]))

    def test_invalid_replacement_shapes_never_write(self):
        token=self.version()
        for invalid in ([],None,'text',[{}],[{'old_text':'','new_text':'x'}],
                        [{'old_text':'alpha','new_text':7}],
                        [{'old_text':'alpha','new_text':'x','extra':'not allowed'}]):
            with self.subTest(invalid=invalid):
                self.rejected('invalid_replacements',lambda:self.files.edit('file',token,invalid))

    def test_partial_edit_cannot_bypass_blank_or_large_shrinkage_guard(self):
        self.rejected('suspicious_shrinkage',lambda:self.edit(self.path.read_bytes().decode(),''))
        self.path.write_bytes(b'line\n'*200);token=self.version();old=self.path.read_bytes().decode()
        self.rejected('suspicious_shrinkage',lambda:self.edit(old,'line\n',token))

    def test_large_file_edit_preserves_all_unmodified_bytes(self):
        lines=[('symbol_%05d '%i+'a'*62+'\r\n').encode() for i in range(4131)]
        before=b''.join(lines);self.assertGreater(len(before),313000);self.path.write_bytes(before)
        changed=lines[2000].replace(b'symbol_',b'renamed_')
        result=self.edit(lines[2000].decode(),changed.decode())
        self.assertEqual(self.path.read_bytes(),b''.join(lines[:2000])+changed+b''.join(lines[2001:]))
        self.assertLess(len(result['diff']),2000)

    def test_utf8_crlf_final_newline_and_permissions_are_preserved(self):
        before='中文\r\nalpha beta\r\n结尾没有换行'.encode();self.path.write_bytes(before);self.path.chmod(0o755)
        original_mode=stat.S_IMODE(self.path.stat().st_mode)
        self.edit('alpha','ALPHA')
        self.assertEqual(self.path.read_bytes(),before.replace(b'alpha',b'ALPHA'))
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode),original_mode)

    def test_precommit_change_is_detected_and_external_content_survives(self):
        token=self.version();real=os.chmod
        def chmod(path,mode):
            real(path,mode)
            if Path(path).name.startswith('.evident-'):self.path.write_bytes(b'external before commit\n')
        with patch('src.file_tools.os.chmod',side_effect=chmod):
            with self.assertRaisesRegex(ValueError,'stale_version'):self.edit(version=token)
        self.assertEqual(self.path.read_bytes(),b'external before commit\n')
        self.assertEqual(list(self.root.glob('.evident-*')),[])

    def test_failed_atomic_replace_preserves_original_and_cleans_temporary_file(self):
        token=self.version()
        with patch('src.file_tools.os.replace',side_effect=OSError('injected atomic failure')):
            with self.assertRaisesRegex(OSError,'injected'):self.edit(version=token)
        self.assertEqual(self.path.read_bytes(),b'alpha beta\ngamma delta\n')
        self.assertEqual(list(self.root.glob('.evident-*')),[])

    def test_failed_postwrite_verification_restores_bytes_and_mode(self):
        token=self.version();before=self.path.read_bytes();self.path.chmod(0o755)
        before_mode=stat.S_IMODE(self.path.stat().st_mode)
        real=Path.read_bytes;injected=[]
        def read(path):
            data=real(path)
            if path==self.path and data!=before and not injected:
                injected.append(True);raise OSError('injected verification failure')
            return data
        with patch.object(Path,'read_bytes',read):
            with self.assertRaisesRegex(OSError,'injected'):self.edit(version=token)
        self.assertTrue(injected);self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode),before_mode)
        self.assertEqual(list(self.root.glob('.evident-*')),[])

    def test_legacy_write_invalidates_version_and_keeps_legacy_guards(self):
        read=self.files.read('file')
        self.files.replace('file','changed\n',read['sha256'])
        self.rejected('unknown_version',lambda:self.edit('changed','x',read['version_id']))
        with self.assertRaisesRegex(ValueError,'stale_hash_read_current_file'):
            self.files.replace('file','bad',read['sha256'])

    def test_invalid_paths_remain_rejected(self):
        token=self.version()
        for name in ('../escape','/etc/passwd','.git/config','sub/../../escape','sub\\file'):
            with self.subTest(name=name):
                self.rejected('unsafe_path|relative_posix_path_required',lambda:self.files.edit(name,token,[{'old_text':'alpha','new_text':'x'}]))

    def test_legacy_non_utf8_file_is_rejected_before_any_write(self):
        before=b'\xff\xfe binary';self.path.write_bytes(before)
        with self.assertRaises(UnicodeError):
            self.files.replace('file','valid text',hashlib.sha256(before).hexdigest())
        self.assertEqual(self.path.read_bytes(),before)

    def test_external_non_utf8_change_is_reported_as_stale_version(self):
        token=self.version();self.path.write_bytes(b'\xffexternal')
        self.rejected('stale_version',lambda:self.edit(version=token))

    @unittest.skipIf(os.name=='nt','POSIX link restrictions checked on WSL')
    def test_symlink_and_hardlink_remain_rejected(self):
        token=self.version();(self.root/'soft').symlink_to(self.path);os.link(self.path,self.root/'hard')
        for name,code in (('soft','symlink_not_allowed'),('hard','hardlink_not_allowed')):
            with self.subTest(name=name):
                self.rejected(code,lambda:self.files.edit(name,token,[{'old_text':'alpha','new_text':'x'}]))


if __name__=='__main__':unittest.main()
