import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from src.file_tools import Files


@unittest.skipIf(os.name=='nt','POSIX symlink behavior is verified in WSL')
class ReadLinks(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name);self.root=self.base/'repo';self.root.mkdir()
        (self.root/'src').mkdir();self.target=self.root/'src/code.c'
        self.target.write_text('int useful_symbol = 1;\n')
        (self.root/'alias.c').symlink_to('src/code.c')
        self.files=Files(self.root)

    def test_internal_file_alias_read_returns_canonical_edit_path_and_version(self):
        alias=self.files.read('alias.c');direct=self.files.read('src/code.c')
        self.assertEqual(alias['content'],self.target.read_text())
        self.assertEqual(alias['resolved_path'],'src/code.c')
        self.assertEqual(alias['version_id'],direct['version_id'])
        self.assertEqual(alias['sha256'],hashlib.sha256(self.target.read_bytes()).hexdigest())

    def test_directory_alias_can_be_read_listed_and_searched(self):
        (self.root/'linked').symlink_to('src',target_is_directory=True)
        self.assertEqual(self.files.read('linked/code.c')['resolved_path'],'src/code.c')
        self.assertEqual(self.files.list('linked')[0]['path'],'src/code.c')
        hits=self.files.search('useful_symbol','linked')['hits']
        self.assertEqual([(h['path'],h['line']) for h in hits],[('src/code.c',1)])

    def test_searching_file_alias_and_alias_chain_finds_content(self):
        (self.root/'alias2.c').symlink_to('alias.c')
        self.assertEqual(self.files.search('useful_symbol','alias2.c')['hits'][0]['path'],'src/code.c')

    def test_read_permission_does_not_allow_writing_through_alias(self):
        read=self.files.read('alias.c')
        with self.assertRaisesRegex(ValueError,'symlink_not_allowed'):
            self.files.edit('alias.c',read['version_id'],[{'old_text':'1','new_text':'2'}])
        with self.assertRaisesRegex(ValueError,'symlink_not_allowed'):
            self.files.replace('alias.c','new',read['sha256'])
        result=self.files.edit(read['resolved_path'],read['version_id'],[{'old_text':'1','new_text':'2'}])
        self.assertTrue(result['changed']);self.assertTrue((self.root/'alias.c').is_symlink())
        self.assertEqual(self.target.read_text(),'int useful_symbol = 2;\n')

    def test_external_file_and_directory_aliases_are_rejected_and_not_searched(self):
        outside=self.base/'outside';outside.mkdir();(outside/'secret').write_text('OUTSIDE_MARKER')
        (self.root/'external').symlink_to(outside,target_is_directory=True)
        (self.root/'external-file').symlink_to(outside/'secret')
        for name in ('external/secret','external-file'):
            for operation in (lambda:self.files.read(name),lambda:self.files.search('OUTSIDE_MARKER',name)):
                with self.subTest(name=name),self.assertRaisesRegex(ValueError,'path_escape'):operation()
        with self.assertRaisesRegex(ValueError,'path_escape'):self.files.list('external')
        self.assertEqual(self.files.search('OUTSIDE_MARKER')['hits'],[])

    def test_alias_into_protected_metadata_is_rejected(self):
        for folder in ('.git','.pc'):
            (self.root/folder).mkdir();(self.root/folder/'private').write_text('PROTECTED_MARKER')
            name='hidden-'+folder[1:];(self.root/name).symlink_to(folder+'/private')
            with self.assertRaisesRegex(ValueError,'unsafe_path'):self.files.read(name)
        self.assertEqual(self.files.search('PROTECTED_MARKER')['hits'],[])

    def test_broken_and_cyclic_aliases_do_not_break_recursive_search(self):
        (self.root/'broken').symlink_to('missing')
        (self.root/'loop-a').symlink_to('loop-b');(self.root/'loop-b').symlink_to('loop-a')
        (self.root/'src/back').symlink_to('..',target_is_directory=True)
        for name in ('broken','loop-a'):
            with self.subTest(name=name),self.assertRaises((ValueError,OSError)):self.files.read(name)
        hits=self.files.search('useful_symbol')['hits']
        self.assertEqual([(h['path'],h['line']) for h in hits],[('src/code.c',1)])

    def test_retargeting_alias_outside_is_checked_on_every_read(self):
        self.files.read('alias.c');(self.base/'outside').write_text('secret')
        (self.root/'alias.c').unlink();(self.root/'alias.c').symlink_to(self.base/'outside')
        with self.assertRaisesRegex(ValueError,'path_escape'):self.files.read('alias.c')

    def test_hardlink_read_restriction_is_unchanged(self):
        os.link(self.target,self.root/'hard')
        with self.assertRaisesRegex(ValueError,'hardlink_not_allowed'):self.files.read('hard')


if __name__=='__main__':unittest.main()
