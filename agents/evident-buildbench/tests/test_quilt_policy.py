"""Regressions for corrupting an existing quilt patch through either writer."""
import hashlib
import json
import os
import pathlib
import stat
import tempfile
import unittest

from src.file_tools import Files, tree_hash


PATCH = (b'Description: use library\nForwarded: not-needed\n\n'
         b'--- a/setup.py\n+++ b/setup.py\n@@ -1 +1 @@\n-libs=[]\n+libs=["BigWig"]\n')


def quilt_tree(root, patch=PATCH, name='old'):
    (root/'debian/source').mkdir(parents=True)
    (root/'debian/source/format').write_bytes(b'3.0 (quilt)\n')
    (root/'debian/patches').mkdir()
    (root/'debian/patches/series').write_text(name+'\n', encoding='utf-8')
    (root/'debian/patches'/name).write_bytes(patch)
    (root/'setup.py').write_bytes(b'libs=["BigWig"]\n')
    return 'debian/patches/'+name


class QuiltWrites(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=pathlib.Path(self.tmp.name);self.name=quilt_tree(self.root)
        self.files=Files(self.root)

    def reject(self, name, replacement, code, full=False):
        current=self.files.read(name);before=tree_hash(self.root)
        mode=stat.S_IMODE((self.root/name).stat().st_mode)
        with self.assertRaisesRegex(ValueError, code):
            if full:self.files.replace(name,replacement,current['sha256'])
            else:self.files.edit(name,current['version_id'],[{'old_text':current['content'],'new_text':replacement}])
        self.assertEqual(tree_hash(self.root),before)
        self.assertEqual(self.files.read(name),current)
        self.assertEqual(stat.S_IMODE((self.root/name).stat().st_mode),mode)

    def test_bad_hunk_and_valid_body_change_rejected_by_both_writers(self):
        for full in (False,True):
            for new in (PATCH.replace(b'+libs=',b'+# comment one\n+# comment two\n+libs='),
                        PATCH.replace(b'+libs=["BigWig"]',b'+libs=["m"]')):
                with self.subTest(full=full,new=new):
                    self.reject(self.name,new.decode(),'quilt_patch_body_protected',full)

    def test_metadata_allowed_and_mixed_change_atomic(self):
        current=self.files.read(self.name)
        new=current['content'].replace('Forwarded: not-needed','Forwarded: https://example.invalid/review')
        result=self.files.replace(self.name,new,current['sha256']);self.assertTrue(result['changed'])
        self.assertTrue((self.root/self.name).read_bytes().endswith(PATCH.split(b'--- a/',1)[1]))
        self.reject(self.name,new.replace('library','new description').replace('+libs=','+other='),
                    'quilt_patch_body_protected')

    def test_source_edit_allowed_without_touching_old_patch(self):
        read=self.files.read('setup.py')
        self.files.edit('setup.py',read['version_id'],[{'old_text':'BigWig','new_text':'m'}])
        self.assertEqual((self.root/'setup.py').read_bytes(),b'libs=["m"]\n')
        self.assertEqual((self.root/self.name).read_bytes(),PATCH)

    def test_control_files_cannot_disable_protection_and_noop_is_not_rejection(self):
        self.reject('debian/patches/series','other\n','quilt_control_file_protected')
        self.reject('debian/source/format','3.0 (native)\n','quilt_control_file_protected',True)
        current=self.files.read(self.name)
        self.assertFalse(self.files.replace(self.name,current['content'],current['sha256'])['changed'])

    def test_metadata_cannot_inject_another_diff(self):
        self.reject(self.name,'--- a/setup.py\n+++ b/setup.py\n@@ -1 +1 @@\n-x\n+y\n'+PATCH.decode(),
                    'quilt_patch_body_protected')

    def test_indented_diff_in_metadata_cannot_change_another_source(self):
        injected=b'--- a/other.py\n+++ b/other.py\n@@ -1 +1 @@\n-old\n+injected\n'
        context=(b'*** a/other.py\n--- b/other.py\n***************\n*** 1 ****\n! old\n'
                 b'--- 1 ----\n! injected\n')
        (self.root/'other.py').write_bytes(b'old\n')
        for body in (injected,context):
            for indent in (b' ',b'\t',b'  '):
                with self.subTest(indent=indent,body=body):
                    candidate=b''.join(indent+line for line in body.splitlines(keepends=True))+PATCH
                    self.reject(self.name,candidate.decode(),'quilt_patch_body_protected',True)

    def test_malformed_initial_patch_readonly_even_for_metadata(self):
        (self.root/self.name).write_bytes(PATCH.replace(b'@@ -1 +1 @@',b'@@ -1 +1,20 @@'))
        files=Files(self.root);read=files.read(self.name)
        with self.assertRaisesRegex(ValueError,'quilt_patch_format_unsupported'):
            files.replace(self.name,read['content'].replace('not-needed','no'),read['sha256'])

    def test_body_boundaries_mail_separator_git_multifile_and_crlf(self):
        for prefix in (b'Description: old\n---\n',b'From: Test <test@example.invalid>\nSubject: old\n\n'):
            for body in (PATCH[PATCH.index(b'--- a/'):],
                         b'diff --git a/setup.py b/setup.py\nindex 1111111..2222222 100644\n'+PATCH[PATCH.index(b'--- a/'):]):
                for ending in (b'\n',b'\r\n'):
                    raw=(prefix+body+body.replace(b'setup.py',b'other.py')).replace(b'\n',ending)
                    (self.root/self.name).write_bytes(raw);files=Files(self.root);read=files.read(self.name)
                    changed=raw.replace(b'old',b'updated',1).decode()
                    files.replace(self.name,changed,read['sha256'])
                    read=files.read(self.name)
                    with self.assertRaisesRegex(ValueError,'quilt_patch_body_protected'):
                        files.replace(self.name,read['content'].replace('+libs=','+changed='),read['sha256'])

    def test_unknown_patch_file_and_unlisted_diff_cannot_bypass_policy(self):
        extra=self.root/'debian/patches/unlisted';extra.write_bytes(PATCH)
        unknown=self.root/'debian/patches/opaque';unknown.write_bytes(b'not a supported patch\n')
        self.files=Files(self.root)
        self.reject('debian/patches/unlisted',PATCH.decode().replace('+libs=','+other='),'quilt_patch_body_protected')
        self.reject('debian/patches/opaque','different\n','quilt_patch_format_unsupported')

    def test_policy_does_not_activate_for_nonquilt(self):
        (self.root/'debian/source/format').write_bytes(b'3.0 (native)\n');files=Files(self.root)
        read=files.read(self.name);files.replace(self.name,read['content'].replace('+libs=','+other='),read['sha256'])

    def test_original_pybigwig_first_edit_rejected_without_invalidating_read(self):
        fixture=pathlib.Path(__file__).parent/'fixtures/pybigwig-quilt'
        original=(fixture/'original.patch').read_bytes()
        self.assertEqual(hashlib.sha256(original).hexdigest(),'f8e11c45cc4c7135c73c738a29c0024e50b80d6da8b3c49daaa15805faa084e2')
        (self.root/self.name).write_bytes(original);files=Files(self.root);read=files.read(self.name)
        recorded=json.loads((fixture/'first-edit.json').read_text())['arguments']['replacements']
        with self.assertRaisesRegex(ValueError,'quilt_patch_body_protected'):
            files.edit(self.name,read['version_id'],recorded)
        self.assertEqual(files.read(self.name),read)

    def test_official_envelope_keeps_original_policy_and_returns_logical_source_paths(self):
        from src.quilt_policy import QuiltPolicy
        from src.workspace_files import OfficialWorkspaceFiles
        name=quilt_tree(self.root/'input');policy=QuiltPolicy(self.root,source_prefix='input')
        files=OfficialWorkspaceFiles(self.root,quilt_policy=policy);read=files.read('input/'+name)
        with self.assertRaisesRegex(ValueError,'quilt_patch_body_protected') as caught:
            files.replace('input/'+name,read['content'].replace('+libs=','+other='),read['sha256'])
        self.assertEqual(caught.exception.paths,['input/setup.py'])
        self.assertIs(files.quilt_policy,policy)
        with self.assertRaisesRegex(ValueError,'official_write_outside_input'):
            outside=files.read('setup.py');files.replace('setup.py','other\n',outside['sha256'])

    def test_current_version_link_and_original_body_survive_metadata_rounds(self):
        from src.workspace_files import OfficialWorkspaceFiles
        first=self.files.read(self.name)
        changed=self.files.replace(self.name,first['content'].replace('not-needed','no'),first['sha256'])
        with self.assertRaisesRegex(ValueError,'unknown_version'):
            self.files.edit(self.name,first['version_id'],[{'old_text':'libs','new_text':'other'}])
        self.reject(self.name,PATCH.decode().replace('library','later').replace('+libs=','+other='),'quilt_patch_body_protected')
        try:(self.root/'patch-alias').symlink_to(self.root/self.name)
        except OSError:self.skipTest('symlink privilege unavailable')
        with self.assertRaisesRegex(ValueError,'symlink_not_allowed'):
            self.files.replace('patch-alias','bad',changed['after_hash'])

    @unittest.skipUnless(os.name=='nt','Windows path alias regression')
    def test_windows_case_and_trailing_dot_aliases_cannot_bypass_protection(self):
        self.reject('DEBIAN/patches/old',PATCH.decode().replace('+libs=','+other='),'quilt_patch_body_protected',True)
        self.reject('DEBIAN/SOURCE/FORMAT','3.0 (native)\n','quilt_control_file_protected',True)
        self.reject('debian/patches/series.','other\n','quilt_control_file_protected',True)


if __name__=='__main__':unittest.main()
