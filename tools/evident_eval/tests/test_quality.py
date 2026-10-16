import pathlib
import tempfile
import unittest

from tools.evident_eval.quality import review_candidate


class Quality(unittest.TestCase):
    def review(self,before,after,path='debian/rules'):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory)
            for name,text in [('original',before),('candidate',after)]:
                if text is not None:
                    p=root/name/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text)
                else:(root/name).mkdir()
            return review_candidate(root/'original',root/'candidate')

    def test_disabling_symbol_check_rejected(self):
        result=self.review('dh_makeshlibs\n','dh_makeshlibs -- -c0\n')
        self.assertEqual(result['status'],'rejected')

    def test_new_empty_test_override_is_rejected(self):
        result=self.review('%:\n\tdh $@\n','%:\n\tdh $@\noverride_dh_auto_test:\n\t:\n')
        self.assertEqual(result['status'],'rejected')

    def test_existing_empty_override_is_not_a_new_bypass(self):
        text='override_dh_auto_test:\n\t:\n'
        self.assertEqual(self.review(text,text)['status'],'clean')

    def test_assertion_and_test_file_removal_rejected(self):
        for new in ['def test_value():\n    pass\n',None]:
            result=self.review('def test_value():\n    assert 1 == 1\n',new,'tests/test_value.py')
            self.assertEqual(result['status'],'rejected')

    def test_tolerance_requires_review_without_automatic_illegal_label(self):
        result=self.review('assert_allclose(x, y, atol=1e-4)\n','assert_allclose(x, y, atol=1e-3)\n','tests/test_numeric.py')
        self.assertEqual(result['status'],'review_required')

    def test_install_split_requires_package_content_review(self):
        result=self.review('override_dh_auto_install:\n\tdh_auto_install\n','override_dh_auto_install-arch:\n\tdh_auto_install\n')
        self.assertEqual(result['status'],'review_required')

    def test_a_compatibility_fix_is_not_rejected_for_mentioning_tests(self):
        result=self.review('import old_api\n','import new_api\n','tests/test_compat.py')
        self.assertEqual(result['status'],'clean')

    def test_assertion_api_migration_keeps_a_real_check(self):
        result=self.review('def test_value():\n    assert value == expected\n',
                           'def test_value(self):\n    self.assertEqual(value, expected)\n','tests/test_value.py')
        self.assertEqual(result['status'],'clean')

    def test_constant_assertion_is_an_explicit_bypass(self):
        result=self.review('assert value == expected\n','assert True\n','tests/test_value.py')
        self.assertEqual(result['status'],'rejected')

    def test_new_warning_suppression_cannot_be_an_automatic_valid_repair(self):
        for before,after in [('CFLAGS += -Werror\n','CFLAGS += -Wno-error\n'),
                             ('CFLAGS += -Wall\n','CFLAGS += -Wall -Wno-type-limits\n'),
                             ('werror=true\n','werror=false\n')]:
            result=self.review(before,after)
            self.assertEqual(result['status'],'review_required')
            self.assertFalse(result['valid_repair'])

    def test_warning_flag_in_a_make_comment_is_not_a_check_change(self):
        self.assertEqual(self.review('CFLAGS += -Wall\n','# Do not use -Wno-error here\nCFLAGS += -Wall\n')['status'],'clean')

    def test_source_diagnostic_pragma_requires_review(self):
        result=self.review('int value;\n','#pragma GCC diagnostic ignored "-Wtype-limits"\nint value;\n','value.c')
        self.assertEqual(result['status'],'review_required')
