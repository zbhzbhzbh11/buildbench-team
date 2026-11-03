"""Lexical relation hints across source/generator/consumer boundaries."""
import unittest
from unittest.mock import patch
from src.common import AgentError
from src.tests import test_058_analysis as fixture


class RelationTests(unittest.TestCase):
    setUp=fixture.Analysis058Tests.setUp
    put=fixture.Analysis058Tests.put
    tools=fixture.Analysis058Tests.tools

    def test_missing_generated_c_leads_to_template_build_rule_and_consumer(self):
        self.put('input/binding.pyx','cdef int convert(int value):\n    return value\n')
        self.put('input/CMakeLists.txt','add_custom_command(OUTPUT binding.c COMMAND cython binding.pyx -o binding.c)\n')
        self.put('input/wrapper.c','#include "binding.c"\n')
        tools=self.tools()
        self.assertTrue(hasattr(tools,'inspect_relations'))
        r=tools.inspect_relations('binding.c')
        self.assertFalse(r['artifact_present'])
        kinds={k for x in r['sites'] for k in x['kinds']}
        self.assertTrue({'generation_input','generation_rule','reference'}<=kinds)
        self.assertFalse(tools._observed)
        self.assertFalse(r['semantic_relation_verified'])

    def test_definitions_declarations_and_consumers_are_distinguished_as_hints(self):
        self.put('a.h','extern int convert(int);\n')
        self.put('a.c','int convert(int v) { return v; }\n')
        self.put('b.py','def convert(v):\n    return v\n\nx = convert(1)\n')
        r=self.tools().inspect_relations('convert')
        self.assertTrue(any('definition' in x['kinds'] for x in r['sites']))
        self.assertTrue(any('declaration' in x['kinds'] for x in r['sites']))
        self.assertTrue(any('reference' in x['kinds'] for x in r['sites']))
        self.assertIsNone(r['artifact_present'])

    def test_all_matches_page_and_source_hash_changes_after_modification(self):
        self.put('a.rs','\n'.join('fn f%d() { convert(); }'%i for i in range(45)))
        tools=self.tools();r=tools.inspect_relations('convert',limit=7);items=r['sites']
        while r['next_offset'] is not None:
            r=tools.inspect_relations('convert',offset=r['next_offset'],limit=7);items+=r['sites']
        self.assertEqual(len(items),45)
        self.put('a.rs','fn main() { convert(); }\n')
        r=tools.inspect_relations('convert')
        self.assertNotEqual(items[0]['sha256'],r['sites'][0]['sha256'])

    def test_ambiguous_artifact_and_unicode_locations_remain_explicit(self):
        self.put('a/generated.c','// 中文\nint x;\n');self.put('b/generated.c','int y;\n')
        r=self.tools().inspect_relations('generated.c')
        self.assertTrue(r['artifact_present']);self.assertTrue(r['ambiguous_artifact'])
        self.assertEqual(len(r['artifact_paths']),2)

    def test_unreadable_and_excluded_files_are_not_reported_as_complete_scan(self):
        self.put('a.c','int convert(void);\n');self.put('bad.c','bad')
        (self.repo/'bad.c').write_bytes(b'\xff')
        (self.repo/'image.bin').write_bytes(b'\x00')
        r=self.tools().inspect_relations('convert')
        self.assertFalse(r['scan_complete'])
        self.assertEqual(r['excluded_nontext_paths'],1)
        self.assertTrue(r['warnings'])

    def test_relation_filter_and_literal_query_do_not_execute_code(self):
        self.put('a.py','def convert(v):\n    return convert(v)\n')
        with patch('subprocess.Popen',side_effect=AssertionError('No execution')):
            r=self.tools().inspect_relations('convert',relation='definition')
        self.assertEqual(len(r['sites']),1)
        with self.assertRaises(AgentError):self.tools().inspect_relations('',relation='all')


if __name__=='__main__':unittest.main()
