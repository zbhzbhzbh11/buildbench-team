"""Generic syntax fixtures only; no Case repair or ABI answer is embedded here."""
import hashlib
import json
import pathlib
import stat
import tempfile
import unittest
from unittest.mock import patch

import test_controller as fixture
from test_controller import Sequence, call, response
from src.controller import AutoRepairClient
from src.file_tools import Files


VALID = ('Description: generic change\n--- a/unit.txt\n+++ b/unit.txt\n'
         '@@ -1,2 +1,3 @@\n first\n-old\n+new\n+extra\n')
BAD = VALID.replace('@@ -1,2 +1,3 @@', '@@ -1,2 +1,2 @@')


class PatchFormat(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.files = Files(self.root)

    def write(self, name='debian/patches/fix.patch', content=VALID):
        p = self.root/name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content.encode('utf-8'))
        p.chmod(0o751)
        return p

    def change(self, p, content, partial=False):
        before = p.read_bytes()
        name = p.relative_to(self.root).as_posix()
        expected = hashlib.sha256(before).hexdigest()
        if partial:
            return self.files.replace_text(name, before.decode('utf-8'), content, expected)
        return self.files.replace(name, content, expected)

    def reject(self, content, pattern='patch_format_', name='debian/patches/fix.patch', old=VALID):
        reason = ''
        for partial in (False, True):
            with self.subTest(partial=partial):
                p = self.write(name, old)
                before = p.read_bytes()
                mode = stat.S_IMODE(p.stat().st_mode)
                with self.assertRaisesRegex(ValueError, pattern) as caught:
                    self.change(p, content, partial)
                reason = str(caught.exception)
                self.assertEqual(p.read_bytes(), before)
                self.assertEqual(stat.S_IMODE(p.stat().st_mode), mode)
                self.assertEqual(list(p.parent.glob('.evident-*')), [])
                self.assertLessEqual(len(str(caught.exception)), 300)
                self.assertNotIn('+extra', str(caught.exception))
                self.assertNotIn(str(self.root), str(caught.exception))
        return reason

    def accept(self, content, name='debian/patches/fix.patch'):
        for partial in (False, True):
            with self.subTest(partial=partial):
                p = self.write(name)
                try:
                    receipt = self.change(p, content, partial)
                except ValueError as exc:
                    self.fail('valid fixture rejected: '+str(exc))
                self.assertTrue(receipt['success'])
                self.assertEqual(p.read_bytes(), content.encode('utf-8'))
                self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o751)

    def test_extra_hunk_body_is_rejected_before_both_writes(self):
        reason = self.reject(BAD)
        self.assertIn('fix.patch', reason)
        self.assertIn('hunk line 4', reason)
        self.assertRegex(reason, r'expected[^\n]*2/2')
        self.assertRegex(reason, r'actual[^\n]*2/3')

    def test_body_after_already_satisfied_counts_is_not_ignored(self):
        self.reject(VALID+' trailing\n')
        self.reject(VALID+'+trailing\n')
        self.reject(VALID+'-trailing\n')

    def test_short_hunk_and_early_next_hunk_are_rejected(self):
        self.reject(VALID.replace('+extra\n', ''))
        self.reject(VALID.replace('+extra\n', '@@ -8 +8 @@\n-a\n+b\n'))

    def test_cutoff_without_physical_final_hunk_newline_is_rejected(self):
        self.reject(VALID.removesuffix('\n'))

    def test_broken_or_removed_file_and_hunk_markers_are_rejected(self):
        for content in (VALID.replace('--- a/unit.txt\n', ''),
                        VALID.replace('+++ b/unit.txt\n', ''),
                        VALID.replace('@@ -1,2 +1,3 @@', '@@ broken @@'),
                        'Description: all diff markers removed\n'):
            with self.subTest(content=content):
                self.reject(content)

    def test_orphan_and_duplicate_no_newline_markers_are_rejected(self):
        marker = '\\ No newline at end of file\n'
        self.reject(marker+VALID)
        self.reject(VALID+marker+marker)
        self.reject(VALID+'\n'+marker)

    def test_unprefixed_body_or_arbitrary_trailer_is_not_accepted(self):
        self.reject(VALID.replace(' first\n', 'first\n'))
        self.reject(VALID+'arbitrary trailing explanation\n')

    def test_valid_context_and_omitted_counts_preserve_bytes(self):
        self.accept('--- old\n+++ new\n@@ -4 +4 @@ function\n-before\n+after\n')
        self.accept('--- old\n+++ new\n@@ -1,3 +1,3 @@\n first\n-old\n+new\n last\n')

    def test_valid_zero_length_addition_and_deletion(self):
        self.accept('--- /dev/null\n+++ b/new\n@@ -0,0 +1,2 @@\n+one\n+two\n')
        self.accept('--- a/old\n+++ /dev/null\n@@ -1,2 +0,0 @@\n-one\n-two\n')

    def test_valid_multi_file_multi_hunk_git_and_index_scaffolding(self):
        self.accept('diff --git a/a b/a\nindex abc1234..def5678 100644\n'
                    '--- a/a\n+++ b/a\n@@ -1 +1 @@\n-a\n+b\n'
                    '@@ -7,2 +7,2 @@\n x\n-y\n+z\n'
                    'Index: dir/b\n==========================\n'
                    '--- dir/b.orig\t2000-01-01\n+++ dir/b\t2000-01-02\n'
                    '@@ -0,0 +1 @@\n+new\n')

    def test_valid_gnu_diff_scaffolding_between_files(self):
        self.accept('diff -urN old/a new/a\n--- old/a\n+++ new/a\n'
                    '@@ -1 +1 @@\n-a\n+b\n'
                    'diff -urN old/b new/b\n--- old/b\n+++ new/b\n'
                    '@@ -1 +1 @@\n-x\n+y\n')

    def test_valid_dep3_and_mail_headers_and_explicit_mail_footer(self):
        self.accept('Description: generic\n continuation\nAuthor: Example\n'
                    'Forwarded: no\nLast-Update: 2000-01-01\n\n'+VALID)
        self.accept('From 012345 Mon Sep 17 00:00:00 2001\nFrom: Example\n'
                    'Date: Mon, 1 Jan 2001 00:00:00 +0000\nSubject: [PATCH] generic\n'
                    '\n---\n unit.txt | 3 ++-\n 1 file changed\n\n'+VALID+'-- \n2.39.2\n')

    def test_valid_no_newline_marker_after_each_side(self):
        self.accept('--- a/a\n+++ b/a\n@@ -1 +1 @@\n-old\n'
                    '\\ No newline at end of file\n+new\n'
                    '\\ No newline at end of file\n')
        self.accept('--- a/a\n+++ b/a\n@@ -1 +1 @@\n-old\n+new\n'
                    '\\ No newline at end of file')

    def test_empty_and_context_only_hunks_are_rejected(self):
        self.reject('--- a/a\n+++ b/a\n@@ -0,0 +0,0 @@\n')
        self.reject('--- a/a\n+++ b/a\n@@ -1 +1 @@\n same\n')

    def test_mail_footer_cannot_hide_another_diff(self):
        self.reject(VALID+'-- \n2.39.2\n'+BAD)

    def test_physical_lf_not_unicode_or_control_line_separators(self):
        self.accept('--- a/a\n+++ b/a\n@@ -1 +1 @@\n-old\u2028text\vmore\fend\n+new\u0085text\n')
        self.accept(VALID.replace('\n', '\r\n'))

    def test_body_lines_resembling_file_headers_remain_body(self):
        self.accept('--- a/a\n+++ b/a\n@@ -1 +1 @@\n--- a/literal\n+++ b/literal\n')

    def test_active_extensionless_quilt_patch_cannot_erase_markers(self):
        self.write('debian/patches/series', '# note\nnested/fix -p1 # option\n')
        self.reject(BAD, name='debian/patches/nested/fix')
        self.reject('Description: markers removed\n', name='debian/patches/nested/fix')

    def test_readme_listed_in_series_is_an_active_patch(self):
        self.write('debian/patches/series', 'README -p1\n')
        self.reject(BAD, name='debian/patches/README')
        self.reject('Description: markers removed\n', name='debian/patches/README')

    def test_old_strong_unified_signature_survives_marker_destruction(self):
        self.reject('Description: markers removed\n', name='fix-without-suffix')

    def test_extensionless_mail_patch_is_identified_from_original_signature(self):
        old=('From 0123456789abcdef Mon Sep 17 00:00:00 2001\n'
             'From: Example\nSubject: [PATCH] generic\n\nGeneric commit message.\n\n'
             '---\n unit.txt | 3 ++-\n 1 file changed\n\n'+VALID+'-- \n2.39.2\n')
        self.reject('Description: markers removed\n', name='mail-without-suffix', old=old)

    def test_new_suffix_patch_is_checked_without_original_signature(self):
        self.reject(BAD, name='new.diff', old='Description: to be filled\n')

    def test_ordinary_source_diff_strings_and_isolated_at_markers_are_not_patches(self):
        for name, old, new in (
            ('source.cpp', '// @@ -1 +1 @@\nint value = 1;\n', '// @@ text\nint value = 2;\n'),
            ('source.py', 'sample = """\n'+VALID+'"""\n', 'sample = """\n'+BAD+'"""\n'),
            ('README', VALID, BAD), ('debian/patches/README', VALID, BAD),
            ('debian/patches/series', 'fix\n', 'fix\n# @@ metadata\n')):
            with self.subTest(name=name):
                p=self.write(name, old)
                self.assertTrue(self.change(p, new)['success'])
                self.assertEqual(p.read_bytes(), new.encode())

    def test_unsupported_patch_dialects_are_explicit(self):
        for content in ('diff --cc a\n@@@ -1,1 -1,1 +1,1 @@@\n',
                        'diff --git a/a b/a\nGIT binary patch\nliteral 1\nA\n',
                        'Binary files a/a and b/a differ\n',
                        '*** old\n--- new\n***************\n*** 1 ****\n! a\n'):
            with self.subTest(content=content):
                self.reject(content, pattern='patch_format_unsupported')

    def test_unchanged_even_invalid_patch_does_not_write(self):
        for partial in (False, True):
            p=self.write(content=BAD)
            with patch('src.file_tools.os.replace', side_effect=AssertionError('unexpected write')):
                receipt=self.change(p, BAD, partial)
            self.assertFalse(receipt['changed'])
            self.assertEqual(p.read_bytes(), BAD.encode())

    def test_stale_hash_and_policy_guards_still_precede_format(self):
        p=self.write();before=p.read_bytes()
        with self.assertRaisesRegex(ValueError, 'stale_hash'):
            self.files.replace('debian/patches/fix.patch', BAD, 'stale')
        files=Files(self.root, {'allowed_paths':['*'], 'forbidden_paths':['debian/patches/*']})
        with self.assertRaisesRegex(ValueError, 'patch_policy_write_forbidden'):
            files.replace('debian/patches/fix.patch', BAD, hashlib.sha256(before).hexdigest())
        self.assertEqual(p.read_bytes(), before)


class PatchFeedback(unittest.TestCase):
    setUp = fixture.Controller.setUp

    def file(self):
        p=self.ctx.repo/'fix.patch';p.write_bytes(VALID.encode());return p

    def edit(self, content=BAD):
        return call('modify_file_tool', {'file_path':'fix.patch','new_content':content,
                    'expected_hash':hashlib.sha256(VALID.encode()).hexdigest()}, 'bad')

    def client(self, provider, rounds=4):
        return AutoRepairClient(self.ctx,provider,max_rounds=rounds,delivery_policy='after_delivery',
                                feedback_backend=lambda _:self.fail('build forbidden'))

    def test_bad_then_corrected_edit_uses_existing_error_feedback_and_hash(self):
        p=self.file()
        provider=Sequence([response(self.edit()), response(call('replace_text_tool', {
            'file_path':'fix.patch','old_text':'+new\n','new_text':'+corrected\n',
            'expected_hash':hashlib.sha256(VALID.encode()).hexdigest()},'correct')),
            response(call('finish',{'summary':'syntax fixture only; unverified'},'finish'))])
        client=self.client(provider);result=client.run()
        feedback=json.loads(provider.requests[1][-1]['output'])
        self.assertFalse(feedback['success']);self.assertIn('patch_format_', feedback['reason'])
        self.assertIn('hunk line 4', feedback['reason']);self.assertIn('2/3', feedback['reason'])
        self.assertLessEqual(len(feedback['reason']),300)
        self.assertEqual(p.read_bytes(), VALID.replace('+new\n','+corrected\n').encode())
        self.assertEqual(len(client.state.history),1)
        self.assertEqual(result['stop_reason'],'model_finish');self.assertEqual(result['build_attempts'],0)
        self.assertEqual(result['build_status'],'unverified');self.assertEqual(len(provider.requests),3)

    def test_format_rejection_consumes_existing_round_cap_without_extra_loop(self):
        p=self.file();provider=Sequence([response(self.edit()),response(call('finish',{'summary':'limit'},'end'))])
        result=self.client(provider,rounds=2).run()
        self.assertEqual(p.read_bytes(),VALID.encode())
        self.assertEqual(result['candidate_status'],'unchanged')
        self.assertEqual(result['build_attempts'],0);self.assertEqual(len(provider.requests),2)
        self.assertEqual(result['stop_reason'],'model_finish')

    def test_truncated_bad_call_is_discarded_before_existing_partial_recovery(self):
        p=self.file()
        incomplete={'status':'incomplete','incomplete_details':{'reason':'max_output_tokens'},'output':[self.edit()],
                    'usage':{'input_tokens':20,'output_tokens':16000}}
        provider=Sequence([incomplete,response(call('replace_text_tool',{'file_path':'fix.patch',
            'old_text':'+new\n','new_text':'+corrected\n','expected_hash':hashlib.sha256(VALID.encode()).hexdigest()},'correct')),
            response(call('finish',{'summary':'mechanical fixture'},'end'))])
        result=self.client(provider).run()
        self.assertEqual(p.read_bytes(),VALID.replace('+new\n','+corrected\n').encode())
        self.assertEqual(result['stop_reason'],'model_finish');self.assertEqual(len(provider.requests),3)
        self.assertFalse(any(x.get('call_id')=='bad' for x in provider.requests[1]))
        self.assertEqual(result['build_attempts'],0)


if __name__=='__main__':unittest.main()
