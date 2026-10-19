"""Navigation must return useful source without inventing edit authority."""
import unittest
from src.source_context import select_context


class ContextTests(unittest.TestCase):
    def test_python_complete_decorated_function_not_a_tiny_hit(self):
        text = '@cache\ndef convert(value):\n    return value + 1\n\ndef unrelated():\n    pass\n'
        result = select_context(text, 'pkg/api.py', 'value + 1')
        self.assertEqual(text[result['offset']:result['end_offset']], '@cache\ndef convert(value):\n    return value + 1\n')
        self.assertTrue(result['scope_complete'])
        self.assertEqual(result['boundary'], 'python_ast')

    def test_c_braces_in_strings_and_comments_do_not_end_function(self):
        text = 'int before;\nint work(int n) {\n  char *s = "}"; /* } */\n  return n + 1;\n}\nint after;\n'
        result = select_context(text, 'lib/run.c', 'return n')
        self.assertIn('int work', text[result['offset']:result['end_offset']])
        self.assertNotIn('int after', text[result['offset']:result['end_offset']])
        self.assertEqual(result['boundary_confidence'],'heuristic')
        self.assertFalse(result['scope_complete'])

    def test_ocaml_declaration_includes_entire_binding(self):
        text = 'let convert x =\n  match x with\n  | Input -> "int"\n  | File -> "FILE *"\n\nlet unrelated = 4\n'
        result = select_context(text, 'src/emitter.ml', 'File ->')
        shown = text[result['offset']:result['end_offset']]
        self.assertIn('let convert', shown)
        self.assertNotIn('let unrelated', shown)
        self.assertEqual(result['boundary'], 'declaration_heuristic')

    def test_truncation_is_explicit_and_anchor_is_shown(self):
        text = 'def large():\n' + ''.join(f'    value{i} = {i}\n' for i in range(500)) + '    return value499\n'
        result = select_context(text, 'large.py', 'return value499', limit=300)
        self.assertLessEqual(result['end_offset'] - result['offset'], 300)
        self.assertFalse(result['scope_complete'])
        self.assertIn('return value499', text[result['offset']:result['end_offset']])

    def test_unknown_syntax_is_marked_as_window_not_a_proven_function(self):
        result = select_context('header\nneedle\ntail\n', 'rules.custom', 'needle')
        self.assertEqual(result['boundary'], 'line_window')
        self.assertFalse(result['scope_complete'])

    def test_unicode_and_crlf_offsets_slice_actual_text(self):
        text = '# 中文\r\ndef 演示():\r\n    return "你好"\r\n'
        result = select_context(text, 'unicode.py', '你好')
        self.assertEqual(text[result['offset']:result['end_offset']], 'def 演示():\r\n    return "你好"\r\n')

    def test_ambiguous_query_requires_explicit_occurrence(self):
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            select_context('def a():\n return 1\ndef b():\n return 1\n', 'a.py', 'return 1')
        result = select_context('def a():\n return 1\ndef b():\n return 1\n', 'a.py', 'return 1', occurrence=2)
        self.assertEqual(result['offset'], 19)

    def test_missing_query_and_bad_limit_fail_without_fabricated_text(self):
        for kw in ({'query':'missing'}, {'query':'x','limit':0}, {'query':'x','occurrence':False}):
            with self.assertRaises(ValueError):
                select_context('x', 'a.py', **kw)

    def test_decorator_hit_returns_its_function(self):
        text='@cache\ndef work():\n    return 3\n'
        r=select_context(text,'a.py','cache')
        self.assertEqual(r['boundary'],'python_ast')

    def test_multiline_c_header_is_not_lost(self):
        text='int before;\nint convert(\n int value\n)\n{\n return value;\n}\n'
        r=select_context(text,'a.c','return value')
        self.assertTrue(text[r['offset']:r['end_offset']].startswith('int convert('))

    def test_rust_function_is_preferred_over_nested_if_block(self):
        text='fn choose(x: i32) -> i32 {\n if x > 0 {\n  return x;\n }\n 0\n}\n'
        r=select_context(text,'lib.rs','return x')
        self.assertEqual(text[r['offset']:r['end_offset']],text)

    def test_template_and_raw_strings_do_not_terminate_the_caller(self):
        for path,text in [
            ('a.ts','function f() {\n const s = `literal } text`;\n return 1;\n}\n'),
            ('a.cpp','int f() {\n auto s = R"tag(literal " } text)tag";\n return 1;\n}\n')]:
            r=select_context(text,path,'const s' if path.endswith('.ts') else 'auto s')
            self.assertIn('return 1;',text[r['offset']:r['end_offset']])

    def test_ocaml_comments_cannot_become_fake_declaration_boundaries(self):
        text='let real x =\n (* comment\nlet fake = 1\n *)\n x + 2\nlet next = 3\n'
        r=select_context(text,'a.ml','x + 2')
        self.assertEqual(r['offset'],0)

    def test_unparsed_language_never_claims_parser_complete_scope(self):
        r=select_context('int f() { return 1; }','a.c','return 1')
        self.assertFalse(r['scope_complete'])
