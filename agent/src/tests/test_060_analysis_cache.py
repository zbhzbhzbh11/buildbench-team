"""Deterministic analysis reuse never grants source edit permissions."""
import unittest


class AnalysisCacheTests(unittest.TestCase):
    def test_revision_and_arguments_bound_results_and_copies_are_isolated(self):
        from src.analysis_cache import AnalysisCache
        cache=AnalysisCache();called=[]
        def analyze():called.append(1);return {'facts':['observed rule'],'grants_source_observation':False}
        first=cache.get('inspect_build',{},'version-a',analyze)
        first['facts'].append('caller mutation')
        second=cache.get('inspect_build',{},'version-a',analyze)
        self.assertEqual(second['facts'],['observed rule']);self.assertEqual(len(called),1)
        self.assertTrue(second['analysis_cache']['hit'])
        cache.get('inspect_build',{'offset':1},'version-a',analyze)
        cache.get('inspect_build',{},'version-b',analyze)
        self.assertEqual(len(called),3)
        cache.invalidate()
        self.assertEqual(cache.report()['entries'],0)

    def test_restore_and_oversized_results_remain_bounded(self):
        from src.analysis_cache import AnalysisCache
        cache=AnalysisCache()
        for n in range(40):cache.get('inspect_build',{'page':n},'v',lambda:{'text':'x'*10000})
        clone=AnalysisCache();clone.restore(cache.export())
        self.assertLessEqual(clone.report()['entries'],16)
        self.assertLessEqual(clone.report()['bytes'],262144)
        clone.get('inspect_build',{},'v',lambda:{'text':'x'*100000})
        self.assertLessEqual(clone.report()['bytes'],262144)
