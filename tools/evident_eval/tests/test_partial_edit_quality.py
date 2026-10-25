"""Cumulative host quality checks remain effective with controller partial edits.

These are synthetic offline protection checks, not package repair evidence.
"""
import hashlib
import json
import pathlib
import shutil
import tempfile
import unittest

from tools.evident_eval.quality import review_candidate
from tools.evident_eval.tests.test_success_trace_replay import load_agent


ROOT = pathlib.Path(__file__).resolve().parents[3]


class PartialEditQualityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.agent = load_agent(ROOT/'agents/evident-buildbench', '_partial_quality_agent')

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = pathlib.Path(self.temporary.name)
        original = self.root/'original'
        fixtures = {
            'tests/test_feature.py': 'def test_feature():\n    assert feature() == 1\n    assert other() == 2\n',
            'debian/rules': '#!/usr/bin/make -f\n%:\n\tdh $@\noverride_dh_auto_test:\n\tdh_auto_test\noverride_dh_makeshlibs:\n\tdh_makeshlibs -c4\n',
            'debian/libprobe.symbols.amd64': 'libprobe.so.1 libprobe1 #MINVER#\n foo@Base 1\n bar@Base 1\n baz@Base 1\n',
            'CMakeLists.txt': 'set(BUILD_TESTING ON)\nset(ENABLE_FEATURE ON)\nadd_subdirectory(tests)\n',
        }
        for name, text in fixtures.items():
            path = original/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')
        workspace = self.root/'workspace'
        shutil.copytree(original, workspace/'work/repo')
        (workspace/'input').mkdir()
        (workspace/'output').mkdir()
        (workspace/'input/case.json').write_text(json.dumps({'case_id': 'synthetic-partial-quality',
            'platform': {'source_arch': 'amd64', 'target_arch': 'riscv64'}}), encoding='utf-8')
        (workspace/'input/initial-build.log').write_text('synthetic failure\n', encoding='utf-8')
        context = self.agent['case_adapter'].CaseContext.load(workspace, 'development')
        self.client = self.agent['controller'].AutoRepairClient(context, None, delivery_policy='after_delivery')
        self.original = original
        self.candidate = context.repo

    def replace(self, name, old, new):
        path = self.candidate/name
        result = self.client.dispatch('replace_text_tool', json.dumps({'file_path': name,
            'expected_hash': hashlib.sha256(path.read_bytes()).hexdigest(), 'old_text': old, 'new_text': new}))
        self.assertTrue(result.get('success'), result)

    def check(self, codes, status):
        review = review_candidate(self.original, self.candidate)
        self.assertEqual(review['status'], status, review)
        self.assertTrue(set(codes).issubset({row['code'] for row in review['findings']}), review)
        self.assertFalse(review['valid_repair'])

    def test_multiple_assertion_removals_compare_against_original(self):
        self.replace('tests/test_feature.py', '    assert feature() == 1\n', '')
        self.replace('tests/test_feature.py', '    assert other() == 2\n', '    pass\n')
        self.check(['assertions_removed'], 'rejected')

    def test_multiple_test_disabling_edits_remain_rejected(self):
        self.replace('CMakeLists.txt', 'BUILD_TESTING ON', 'BUILD_TESTING OFF')
        self.replace('debian/rules', '\tdh_auto_test\n', '\ttrue\n')
        self.check(['test_configuration_disabled', 'empty_test_override'], 'rejected')

    def test_multiple_symbols_weakening_edits_require_abi_review(self):
        self.replace('debian/libprobe.symbols.amd64', ' foo@Base 1\n', '')
        self.replace('debian/libprobe.symbols.amd64', ' bar@Base 1\n', ' (optional)bar@Base 1\n')
        self.check(['symbol_coverage_changed'], 'review_required')

    def test_symbols_check_disable_is_rejected_after_other_partial_edit(self):
        self.replace('debian/libprobe.symbols.amd64', ' baz@Base 1\n', ' (arch=amd64)baz@Base 1\n')
        self.replace('debian/rules', 'dh_makeshlibs -c4', 'dh_makeshlibs -c0')
        self.check(['symbol_coverage_changed', 'symbol_check_disabled'], 'rejected')

    def test_feature_switch_disable_is_flagged_after_multiple_edits(self):
        self.replace('CMakeLists.txt', 'set(ENABLE_FEATURE ON)', 'set(ENABLE_FEATURE OFF)')
        self.replace('CMakeLists.txt', 'add_subdirectory(tests)', '# retained test directory reference\nadd_subdirectory(tests)')
        self.check(['feature_configuration_disabled'], 'review_required')


if __name__ == '__main__':
    unittest.main()
