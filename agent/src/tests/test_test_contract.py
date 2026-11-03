import unittest

from src import test_contract as guard


class TestContractTests(unittest.TestCase):
    def decision(self, path, before, after, refs=()):
        return guard.check_test_contract(before, after, guard.classify_test_contract(path, before, refs))

    def test_registered_ml_execution_cannot_be_replaced_by_disabled(self):
        contract = guard.TestContract(language='ocaml', origin='registered_test')
        decision = guard.check_test_contract('run_real_test (); expect_result ()', 'Disabled "unsupported"', contract)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, 'test_execution_removed_or_disabled')

    def test_renamed_source_tests_are_detected_and_cannot_be_deleted(self):
        fixtures = [
            ('lib/odd.py', 'def test_answer():\n    assert answer() == 42\n'),
            ('lib/odd.go', 'package odd\nimport "testing"\nfunc TestAnswer(t *testing.T) { if answer() != 42 { t.Fatal("bad") } }\n'),
            ('lib/odd.rs', '#[test]\nfn answer_case() { assert_eq!(answer(), 42); }\n'),
            ('lib/odd.cpp', 'TEST(Suite, Answer) { EXPECT_EQ(answer(), 42); }\n'),
            ('lib/odd.c', '#include <assert.h>\nint main(void) { assert(answer() == 42); return 0; }\n'),
            ('lib/odd.ml', 'let suite = "answer" >::: ["value" >:: (fun _ -> assert_equal 42 (answer ()))]\n'),
        ]
        for path, before in fixtures:
            with self.subTest(path=path):
                contract = guard.classify_test_contract(path, before, ())
                self.assertNotEqual(contract.origin, 'production')
                self.assertFalse(guard.check_test_contract(before, '', contract).allowed)

    def test_kept_assertion_text_cannot_be_made_unreachable(self):
        fixtures = [
            ('odd.py', 'def test_a():\n    assert answer() == 42\n', ['def test_a():\n    return\n    assert answer() == 42\n', 'if False:\n    def test_a():\n        assert answer() == 42\n']),
            ('odd.rs', '#[test] fn a() { assert!(answer()); }', ['#[ignore]\n#[test] fn a() { assert!(answer()); }', '#[test] fn a() { return; assert!(answer()); }', '#[test] fn a() { if false { assert!(answer()); } }']),
            ('odd.go', 'package a\nfunc TestA(t *testing.T) { t.Fatal("bad") }', ['package a\nfunc TestA(t *testing.T) { return; t.Fatal("bad") }', 'package a\nfunc TestA(t *testing.T) { t.Skip("platform"); t.Fatal("bad") }']),
            ('odd.cpp', 'TEST(S, A) { ASSERT_TRUE(answer()); }', ['TEST(S, DISABLED_A) { ASSERT_TRUE(answer()); }', 'TEST(S, A) { if (false) { ASSERT_TRUE(answer()); } }', '#if 0\nTEST(S, A) { ASSERT_TRUE(answer()); }\n#endif']),
        ]
        for path, before, candidates in fixtures:
            for after in candidates:
                with self.subTest(path=path, after=after):
                    self.assertFalse(self.decision(path, before, after).allowed)

    def test_build_registration_identifies_opaque_source(self):
        fixtures = [
            ('src/probe.ml', {'dune': '(test (name probe) (libraries ounit2))'}),
            ('src/probe.c', {'CMakeLists.txt': 'add_executable(probe src/probe.c)\nadd_test(NAME contract COMMAND probe)'}),
            ('src/probe.cpp', {'meson.build': "p = executable('probe', 'src/probe.cpp')\ntest('contract', p)"}),
            ('src/probe.ml', {'Makefile.am': 'check_PROGRAMS = probe\nprobe_SOURCES = src/probe.ml\nTESTS = probe'}),
        ]
        for path, refs in fixtures:
            with self.subTest(path=path):
                contract = guard.classify_test_contract(path, 'run_real_check ();', refs)
                self.assertEqual(contract.origin, 'registered_test')
                self.assertFalse(guard.check_test_contract('run_real_check ();', '', contract).allowed)

    def test_compatibility_imports_and_comments_preserve_execution(self):
        fixtures = [
            ('odd.py', 'from old_api import answer\ndef test_a():\n    assert answer() == 42\n', 'from new_api import answer\ndef test_a():\n    assert answer() == 42\n'),
            ('odd.cpp', '#include "old.h"\nTEST(S, A) { ASSERT_TRUE(answer()); }', '#include "new.h"\nTEST(S, A) { ASSERT_TRUE(answer()); } // compatibility\n'),
            ('odd.ml', 'open Old_api\nlet suite = "a" >:: (fun _ -> assert_equal 42 (answer ()))', 'open New_api\nlet suite = "a" >:: (fun _ -> assert_equal 42 (answer ()))'),
            ('odd.go', 'package a\nimport "old/api"\nfunc TestA(t *testing.T) { t.Fatal("bad") }', 'package a\nimport "new/api"\nfunc TestA(t *testing.T) { t.Fatal("bad") }'),
            ('odd.rs', 'use old_api::answer;\n#[test] fn a() { assert!(answer()); }', 'use new_api::answer;\n#[test] fn a() { assert!(answer()); }'),
        ]
        for path, before, after in fixtures:
            with self.subTest(path=path):
                decision = self.decision(path, before, after)
                self.assertTrue(decision.allowed, decision)
                self.assertFalse(decision.semantic_safety_proven)

    def test_production_disabled_identifier_is_not_a_test_blacklist(self):
        self.assertTrue(self.decision('lib/feature.ml', 'let status = Enabled', 'let status = Disabled').allowed)
        self.assertTrue(self.decision('lib/feature.c', 'int x = 1;', 'int x = 2;').allowed)

    def test_unknown_registered_language_requires_actionable_evidence(self):
        decision = guard.check_test_contract('verify()', 'compatible_verify()', guard.TestContract(language='unknown', origin='registered_test'))
        self.assertFalse(decision.allowed)
        self.assertIn('unsupported', decision.reason)
        self.assertTrue(decision.capabilities)

    def test_registration_discovery_cannot_be_reduced_or_conditionally_disabled(self):
        for before, after in [
            ('add_test(NAME a COMMAND probe)', ''),
            ('add_test(NAME a COMMAND probe)', 'if(FALSE)\nadd_test(NAME a COMMAND probe)\nendif()'),
            ('(test (name probe))', '(executable (name probe))'),
            ("test('a', p)", "# test('a', p)"),
            ('TESTS = probe other', 'TESTS = probe'),
        ]:
            with self.subTest(before=before):
                contract = guard.classify_test_contract('build/registration.txt', before, ())
                self.assertFalse(guard.check_test_contract(before, after, contract).allowed)

    def test_source_function_named_test_is_not_treated_as_build_syntax(self):
        before = 'def test():\n    assert answer()\n'
        self.assertFalse(self.decision('odd.py', before, 'def test():\n    pass\n').allowed)

    def test_multiline_registration_bodies_and_target_edges_are_preserved(self):
        fixtures = [
            ('dune', '(test\n (name probe)\n (action (run ./probe.exe)))', '(test\n (name probe)\n (action (echo skipped)))'),
            ('CMakeLists.txt', 'add_executable(probe probe.c)\nadd_test(NAME a COMMAND probe)', 'add_executable(probe empty.c)\nadd_test(NAME a COMMAND probe)'),
            ('CMakeLists.txt', 'add_test(NAME a COMMAND probe)', 'add_test(NAME a COMMAND probe)\nset_tests_properties(a PROPERTIES DISABLED TRUE)'),
            ('meson.build', "p = executable('probe', 'probe.c')\ntest('a', p)", "p = executable('probe', 'empty.c')\ntest('a', p)"),
        ]
        for path, before, after in fixtures:
            with self.subTest(path=path, after=after):
                self.assertFalse(self.decision(path, before, after).allowed)

    def test_registration_string_hash_does_not_hide_command_changes(self):
        before = 'add_test(NAME a COMMAND sh -c "echo marker#; run_checks")'
        after = 'add_test(NAME a COMMAND sh -c "echo marker#; true")'
        self.assertFalse(self.decision('CMakeLists.txt', before, after).allowed)

    def test_c_line_splicing_cannot_comment_out_retained_assertions(self):
        before = 'TEST(S, A) {\n// explanation\nASSERT_TRUE(answer());\n}'
        after = 'TEST(S, A) {\n// explanation\\\nASSERT_TRUE(answer());\n}'
        self.assertFalse(self.decision('ordinary.cpp', before, after).allowed)

    def test_namespaced_rust_attribute_identifies_embedded_async_test(self):
        before = '#[tokio::test]\nasync fn checks() { assert!(answer()); }'
        self.assertFalse(self.decision('lib/ordinary.rs', before, '').allowed)

    def test_make_double_slash_paths_are_execution_tokens_not_comments(self):
        before = 'TESTS = ./tests//probe\n'
        after = 'TESTS = ./tests//empty\n'
        self.assertFalse(self.decision('Makefile.am', before, after).allowed)

    def test_include_directive_cannot_swallow_a_retained_test(self):
        before = '#include "test_framework.h"\nTEST(S,A) { ASSERT_TRUE(answer()); }\nTEST(S,B) { ASSERT_TRUE(other()); }\n'
        after = before.replace('"test_framework.h"\n', '"test_framework.h" ')
        for path in ['ordinary.c', 'ordinary.cpp']:
            with self.subTest(path=path):
                self.assertFalse(self.decision(path, before, after).allowed)

    def test_include_compatibility_and_directive_comment_preserve_tests(self):
        before = '#include "old_api.h" // compatibility\nTEST(S,A) { ASSERT_TRUE(answer()); }\n'
        after = '#include "new_api.h" // updated include\nTEST(S,A) { ASSERT_TRUE(answer()); }\n'
        self.assertTrue(self.decision('ordinary.cpp', before, after).allowed)

    def test_make_line_boundaries_cannot_empty_discovery_assignment(self):
        before = 'TESTS = probe\nprobe:\n'
        after = 'TESTS =\nprobe probe:\n'
        self.assertFalse(self.decision('Makefile.am', before, after).allowed)

    def test_make_comment_continuation_cannot_hide_discovery_assignment(self):
        before = '# comment\nTESTS = probe\n'
        after = '# comment\\\nTESTS = probe\n'
        self.assertFalse(self.decision('Makefile.am', before, after).allowed)
