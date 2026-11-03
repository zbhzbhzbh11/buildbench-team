import tempfile
import unittest
from pathlib import Path
from src.error_coverage import ErrorCoverage


class Store:
    baseline = {'input/debian/libother.symbols':{}}
    def baseline_content(self, path):
        return b'libother.so.1 libother1 #MINVER#\n one@Base 1.0\n two@Base 1.0\n'


class Tools:
    store = Store()
    def __init__(self, optional=False, source=False):
        self.optional,self.source = optional,source
    def candidate(self):
        return {'modified_paths':['input/debian/libother.symbols'] + (['input/core.c'] if self.source else [])}
    def _text(self,path):
        text = self.store.baseline_content(path).decode().replace(' one@',' (optional)one@')
        if self.optional:text=text.replace(' two@',' (optional)two@')
        return text.encode(),text,'a'*64


class CoverageTests(unittest.TestCase):
    def coverage(self, text):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        p=Path(temp.name)/'build.log';p.write_text(text,encoding='utf-8')
        return ErrorCoverage(p)

    def test_missing_items_are_deduplicated_but_keep_all_log_lines(self):
        c=self.coverage(' #MISSING: 2.0# one@Base 1.0\n #MISSING: 2.0# two@Base 1.0\n #MISSING: 2.0# one@Base 1.0\n')
        items=c.audit(Tools())['items']
        self.assertEqual(len(items),2)
        self.assertEqual(items[0]['log_lines'],[1,3])
        self.assertEqual(items[1]['status'],'unchanged_required')

    def test_changed_metadata_requires_semantic_review_never_verified(self):
        result=self.coverage('#MISSING: 2# one@Base 1.0\n#MISSING: 2# two@Base 1.0\n').audit(Tools(optional=True))
        self.assertEqual(result['unchanged_required'],[])
        self.assertTrue(all(x['status']=='changed_requires_review' for x in result['items']))
        self.assertFalse(result['repair_verified'])

    def test_source_emission_change_prevents_false_incomplete_repair_claim(self):
        result=self.coverage('#MISSING: 2# two@Base 1.0\n').audit(Tools(source=True))
        self.assertEqual(result['unchanged_required'],[])
        self.assertEqual(result['items'][0]['status'],'needs_semantic_review')

    def test_unfamiliar_error_is_not_claimed_fixed_by_word_in_diff(self):
        result=self.coverage('src/alien.x:8: error: lunar boundary mismatch\n').audit(Tools())
        self.assertEqual(result['items'][0]['status'],'needs_semantic_review')
        self.assertFalse(result['repair_verified'])

    def test_build_rule_change_may_restore_symbol_emission(self):
        class BuildChange(Tools):
            def candidate(self):
                return {'modified_paths':['input/debian/rules']}
        result=self.coverage('#MISSING: 2# two@Base 1.0\n').audit(BuildChange())
        self.assertEqual(result['unchanged_required'],[])

    def test_many_errors_are_bounded_and_explicitly_incomplete(self):
        result=self.coverage(''.join(f'#MISSING: 2# s{i}@Base 1\n' for i in range(300))).audit(Tools())
        self.assertLessEqual(len(result['items']),128)
        self.assertTrue(result['truncated'])

    def test_other_arch_template_does_not_create_a_false_unresolved_error(self):
        class TwoStore(Store):
            baseline={'input/debian/libother.symbols.amd64':{},'input/debian/libother.symbols.arm64':{}}
        tools=Tools(optional=True)
        tools.store=TwoStore()
        tools.candidate=lambda:{'modified_paths':['input/debian/libother.symbols.amd64']}
        result=self.coverage('#MISSING: 2# one@Base 1.0\n').audit(tools)
        self.assertEqual(len(result['items'][0]['source_entries']),1)
        self.assertEqual(result['unchanged_required'],[])

    def test_hidden_error_after_truncated_physical_line_marks_incomplete_scan(self):
        result=self.coverage('x'*5000+' error: unseen diagnostic\n').audit(Tools())
        self.assertTrue(result['truncated'])

    def test_readme_noise_does_not_clear_unchanged_required_entry(self):
        tools=Tools()
        tools.candidate=lambda:{'modified_paths':['input/debian/libother.symbols','input/README.md']}
        result=self.coverage('#MISSING: 2# one@Base 1.0\n#MISSING: 2# two@Base 1.0\n').audit(tools)
        self.assertEqual(result['unchanged_required'],['E2'])
