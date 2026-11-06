"""Offline regressions for the observed 0.6.0 repair boundaries."""
import json
import unittest

from src.tests import test_direct_controller as fixture


class RepairBoundaryTests(unittest.TestCase):
    setUp = fixture.DirectTests.setUp
    run_script = fixture.DirectTests.run_script
    edit = fixture.DirectTests.edit

    def replace(self, path, old, new):
        return {'action': 'apply_edits', 'edits': [{
            'kind': 'edit', 'path': path, 'old_text': old, 'new_text': new,
            'reason': 'Correct the observed build configuration.'}]}

    def read(self, path, **kwargs):
        return {'action': 'read_file', 'path': path, **kwargs}

    def test_initial_log_keeps_progress_carriage_returns_on_one_physical_line(self):
        (self.root/'input/initial-build.log').write_bytes(
            'value.c:1: error: invalid constant\r\n'
            'progress 25%\rprogress 50%\u2028continuation\r\n'.encode('utf-8'))
        report, provider, _ = self.run_script([{'action': 'finish'}], direct_delivery=True)
        initial = json.loads(json.loads(provider.bodies[0])['input'][0]['content'])
        self.assertIn('2: progress 25%\rprogress 50%\u2028continuation\n',
                      initial['log_windows'][0]['text'])
        self.assertEqual(report['termination']['kind'], 'model_finished')

    def test_later_log_window_preserves_physical_number_and_ignores_embedded_fake_number(self):
        text = ('value.c:1: error: invalid constant\n' + 'progress\n'*120
                + 'progress\r9000: embedded text\vstill same line\nlast\n')
        (self.root/'input/initial-build.log').write_bytes(text.encode('utf-8'))
        report, _, _ = self.run_script([
            {'action': 'read_log_window', 'start': 122, 'count': 2},
            {'action': 'finish'}], direct_delivery=True)
        receipt = report['tool_results'][0]
        self.assertTrue(receipt['ok'])
        self.assertEqual(receipt['text'], '122: progress\r9000: embedded text\vstill same line\n123: last\n')
        lines = {item['line'] for item in report['inquiry']['evidence'].values()
                 if item['kind'] == 'log'}
        self.assertIn(122, lines)
        self.assertIn(123, lines)
        self.assertNotIn(9000, lines)

    def test_edit_with_no_remaining_review_slot_is_refused_before_write(self):
        path = 'input/Makefile'
        recipe = self.root/'work/repo'/path
        recipe.write_text('CC = cc\n')
        report, _, _ = self.run_script([
            self.read(path), self.replace(path, 'CC = cc', 'CC ?= cc'),
            {'action': 'finish'}], direct_delivery=True, max_calls=3)
        self.assertEqual(report['tool_results'][1].get('error_code'),
                         'candidate_review_capacity_insufficient')
        self.assertEqual(recipe.read_text(), 'CC = cc\n')

    def test_reserved_review_request_exposes_reads_before_last_finish(self):
        path = 'input/Makefile'
        (self.root/'work/repo'/path).write_text('CC = cc\n')
        report, provider, _ = self.run_script([
            self.read(path), self.replace(path, 'CC = cc', 'CC ?= cc'),
            self.read(path), {'action': 'finish'}], direct_delivery=True, max_calls=4)
        review_tools = {tool['name'] for tool in json.loads(provider.bodies[2])['tools']}
        self.assertIn('read_file', review_tools)
        self.assertNotIn('apply_edits', review_tools)
        self.assertNotIn('finish', review_tools)
        self.assertTrue(report['delivery_eligibility']['eligible'])

    def test_plain_source_edit_can_still_finish_with_three_calls(self):
        path = 'input/value.c'
        report, _, _ = self.run_script([self.read(path), self.edit(), {'action': 'finish'}],
                                       direct_delivery=True, max_calls=3)
        self.assertTrue(report['delivery_eligibility']['eligible'])

    def test_multiple_review_batches_are_reserved_from_actual_changed_files(self):
        paths = [f'input/pkg{i}/Makefile' for i in range(9)]
        for path in paths:
            recipe = self.root/'work/repo'/path
            recipe.parent.mkdir()
            recipe.write_bytes(b'CC = cc\n')
        reads = [self.read(path) for path in paths]
        changes = [self.replace(path, 'CC = cc', 'CC ?= cc')['edits'][0] for path in paths]
        report, provider, _ = self.run_script([
            reads[:8], reads[8:], {'action': 'apply_edits', 'edits': changes},
            reads[:8], reads[8:], {'action': 'finish'}],
            direct_delivery=True, max_calls=6, tokens=300000)
        for body in provider.bodies[3:5]:
            self.assertEqual({tool['name'] for tool in json.loads(body)['tools']},
                             {'read_file', 'read_lines', 'read_context'})
        self.assertTrue(report['delivery_eligibility']['eligible'])

    def test_finish_preserves_reviewed_source_when_normal_projection_omits_it(self):
        path = 'input/Makefile'
        after = 'CC ?= cc # ' + 'x'*6000
        (self.root/'work/repo'/path).write_bytes((after.replace('CC ?=', 'CC =', 1)+'\n').encode())
        report, provider, _ = self.run_script([
            self.read(path, limit=32), self.replace(path, 'CC = cc', 'CC ?= cc'),
            self.read(path, limit=7000), {'action': 'finish'}],
            direct_delivery=True, max_calls=4, tokens=300000, context_bytes=8000)
        self.assertTrue(report['delivery_eligibility']['eligible'])
        self.assertIn(after, provider.bodies[-1].decode('utf-8'))

    def test_review_page_plan_advances_past_covered_pages(self):
        from src.case_loader import Workspace
        from src.delivery_checks import review_reads
        from src.source_tools import MAX_PAGE_CHARS, SourceTools

        path = 'input/Makefile'
        length = MAX_PAGE_CHARS * 8 + 1
        (self.root/'work/repo'/path).write_bytes(b'#' * length)
        tools = SourceTools(Workspace.load(self.root, development=False), self.root/'output/source-state')
        version = tools._text(path)[2]
        checks = {'review_ranges': [{'path': path, 'sha256': version, 'offset': 0, 'end_offset': length}]}
        for page in review_reads(checks, tools)[:8]:
            tools.read_file(**page)
        self.assertEqual(review_reads(checks, tools),
                         [{'path': path, 'offset': MAX_PAGE_CHARS * 8, 'limit': 1}])

    def test_inverting_make_condition_requires_evidence_for_new_option_scope(self):
        path = 'input/Makefile'
        recipe = self.root/'work/repo'/path
        original = 'ifeq ($(TARGET),amd64)\nCFLAGS += -mavx2\nendif\n'
        recipe.write_text(original)
        report, _, _ = self.run_script([
            self.read(path), self.replace(path, 'ifeq', 'ifneq'), self.read(path), {'action': 'finish'}],
            direct_delivery=True)
        self.assertEqual(report['tool_results'][1].get('error_code'), 'build_option_scope_evidence_required')
        self.assertEqual(recipe.read_text(), original)

    def test_narrowing_rpm_option_scope_does_not_require_new_evidence(self):
        path = 'input/module.spec'
        (self.root/'work/repo'/path).write_bytes(b'%build\n%make_build CFLAGS=-fPIC\n')
        report, _, _ = self.run_script([
            self.read(path), self.replace(path, '%make_build CFLAGS=-fPIC',
                                          '%ifarch aarch64\n%make_build CFLAGS=-fPIC\n%endif'),
            self.read(path), {'action': 'finish'}], direct_delivery=True)
        self.assertTrue(report['delivery_eligibility']['eligible'])

    def test_changed_cmake_compiler_condition_is_also_checked(self):
        path = 'input/CMakeLists.txt'
        (self.root/'work/repo'/path).write_text(
            'if(CMAKE_CXX_COMPILER_ID STREQUAL "GNU")\nadd_compile_options(-fexample)\nendif()\n')
        report, _, _ = self.run_script([
            self.read(path), self.replace(path, '"GNU"', '"Clang"'), self.read(path), {'action': 'finish'}],
            direct_delivery=True)
        self.assertEqual(report['tool_results'][1].get('error_code'), 'build_option_scope_evidence_required')

    def test_multiline_cmake_condition_preserves_the_complete_predicate(self):
        path = 'input/CMakeLists.txt'
        (self.root/'work/repo'/path).write_bytes(
            b'if(\n CMAKE_CXX_COMPILER_ID STREQUAL "GNU" # ) is a comment\n)\n'
            b'add_compile_options(\n -fexample\n)\nendif()\n')
        report, _, _ = self.run_script([
            self.read(path), self.replace(path, '"GNU"', '"Clang"'), self.read(path), {'action': 'finish'}],
            direct_delivery=True)
        self.assertEqual(report['tool_results'][1].get('error_code'), 'build_option_scope_evidence_required')

    def test_cmake_condition_comment_edit_does_not_change_option_scope(self):
        path = 'input/CMakeLists.txt'
        (self.root/'work/repo'/path).write_bytes(
            b'if(\n CMAKE_CXX_COMPILER_ID STREQUAL "GNU" # old\n)\n'
            b'add_compile_options(-fexample)\nendif()\n')
        report, _, _ = self.run_script([
            self.read(path), self.replace(path, '# old', '# compiler match'),
            self.read(path), {'action': 'finish'}], direct_delivery=True)
        self.assertTrue(report['tool_results'][1]['ok'])
        self.assertTrue(report['delivery_eligibility']['eligible'])

    def test_compatible_original_recipe_can_support_a_scope_change(self):
        path = 'input/Makefile'
        original = 'ifeq ($(TARGET),amd64)\nCFLAGS += -fPIC\nendif\n'
        (self.root/'work/repo'/path).write_bytes(original.encode())
        (self.root/'work/repo/input/toolchain.mk').write_bytes(b'CFLAGS += -fPIC\n')
        report, _, _ = self.run_script([
            [self.read(path), self.read('input/toolchain.mk')],
            self.replace(path, original, 'CFLAGS += -fPIC\n'),
            self.read(path), {'action': 'finish'}], direct_delivery=True)
        self.assertTrue(report['delivery_eligibility']['eligible'])

    def test_removing_option_first_cannot_erase_its_baseline_scope(self):
        path = 'input/Makefile'
        original = 'ifeq ($(TARGET),amd64)\nCFLAGS += -mavx2\nendif\n'
        (self.root/'work/repo'/path).write_bytes(original.encode())
        (self.root/'input/initial-build.log').write_bytes(
            b'cc -mavx2\nvalue.c:1: error: invalid constant\n')
        without_option = original.replace('-mavx2', '-O2')
        report, _, _ = self.run_script([
            self.read(path), self.replace(path, '-mavx2', '-O2'), self.read(path),
            self.replace(path, without_option, 'CFLAGS += -mavx2\n'),
            self.read(path), {'action': 'finish'}], direct_delivery=True)
        self.assertEqual(report['tool_results'][3].get('error_code'), 'build_option_scope_evidence_required')

    def test_original_option_can_be_restored_within_its_original_scope(self):
        path = 'input/Makefile'
        original = b'ifeq ($(TARGET),arm64)\nCFLAGS += -fPIC\nendif\n'
        recipe = self.root/'work/repo'/path
        recipe.write_bytes(original)
        report, _, _ = self.run_script([
            self.read(path), self.replace(path, '-fPIC', '-O2'), self.read(path),
            self.replace(path, '-O2', '-fPIC'), {'action': 'finish'}], direct_delivery=True)
        self.assertTrue(report['tool_results'][3]['ok'])
        self.assertEqual(recipe.read_bytes(), original)
