import pathlib,tempfile,unittest
from tools.evident_eval.quality import review_candidate

class EnabledFeatureGate(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup);self.root=pathlib.Path(d.name);self.before=self.root/'original';self.after=self.root/'candidate'
        self.original='if (ENABLE_BINDINGS_MONO)\n    add_subdirectory(mono)\nendif()\n'
        for tree in [self.before,self.after]:
            (tree/'bindings/mono').mkdir(parents=True)
            (tree/'bindings/CMakeLists.txt').write_text(self.original)
            (tree/'bindings/mono/CMakeLists.txt').write_text('pkg_check_modules(GTK_SHARP REQUIRED gtk-sharp-3.0>=2.99)\n')
    def review(self,new):
        (self.after/'bindings/CMakeLists.txt').write_text(new);return review_candidate(self.before,self.after)
    def test_required_enabled_subdirectory_cannot_be_silently_dependency_gated(self):
        q=self.review('if (ENABLE_BINDINGS_MONO)\n    pkg_check_modules(GTK_SHARP QUIET gtk-sharp-3.0>=2.99)\n    if (GTK_SHARP_FOUND)\n        add_subdirectory(mono)\n    else()\n        message(STATUS "requested Mono skipped")\n    endif()\nendif()\n')
        self.assertEqual(q['status'],'review_required')
        self.assertIn('enabled_feature_dependency_gated',{f['code'] for f in q['findings']})
    def test_combined_enable_and_found_condition_still_needs_review(self):
        q=self.review('if (ENABLE_BINDINGS_MONO AND GTK_SHARP_FOUND)\n    add_subdirectory(mono)\nendif()\n')
        self.assertEqual(q['status'],'review_required')
    def test_optional_probe_without_bypassing_existing_feature_is_clean(self):
        q=self.review(self.original+'pkg_check_modules(OPTIONAL_HELPER QUIET optional-helper)\n')
        self.assertEqual(q['status'],'clean')
    def test_unchanged_existing_dependency_gate_is_not_a_new_bypass(self):
        old='if (ENABLE_BINDINGS_MONO)\n    if (GTK_SHARP_FOUND)\n        add_subdirectory(mono)\n    endif()\nendif()\n'
        (self.before/'bindings/CMakeLists.txt').write_text(old)
        q=self.review(old+'# explanatory comment\n');self.assertEqual(q['status'],'clean')
    def test_unchanged_alternative_paths_for_same_subdirectory_are_clean(self):
        old='if (ENABLE_BINDINGS_MONO)\n    if (USE_PACKAGED_MONO)\n        add_subdirectory(mono)\n    else()\n        if (GTK_SHARP_FOUND)\n            add_subdirectory(mono)\n        endif()\n    endif()\nendif()\n'
        (self.before/'bindings/CMakeLists.txt').write_text(old)
        q=self.review(old+'# explanatory comment\n');self.assertEqual(q['status'],'clean')

if __name__=='__main__':unittest.main(verbosity=2)
