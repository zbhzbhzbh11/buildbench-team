"""Consumers must use inherited canonical paths, never new generation seeds."""
import pathlib
import json
import unittest
from unittest import mock
from tools import formal_threecase_evaluation as h
from tools.tests import test_freeze_phase_lifecycle as fixtures


class ResumeDispatchTests(unittest.TestCase):
    setUp=fixtures.FreezeLifecycleTests.setUp
    windows=fixtures.FreezeLifecycleTests.windows
    assert_budgets_unchanged=fixtures.FreezeLifecycleTests.assert_budgets_unchanged

    def test_new_generation_authorized_old_failed_generation_rejected(self):
        target=h.ROOT/'tmp/formal-threecase-eval-resume-20261013-01'
        old=h.ROOT/'tmp/formal-threecase-eval-20261013-6bbfc5d0'
        # setUp patches the authorization for temporary lifecycle fixtures.
        with mock.patch.object(h,'AUTHORIZED_EXPERIMENT',target):
            self.assertEqual(h.Evaluation(target).root,target.resolve())
            with self.assertRaises(ValueError):h.Evaluation(old)

    def test_startup_uses_original_canonical_workspace_in_new_native_generation(self):
        canonical=[item['workspace'] for item in h.read(self.e.registry)['cases']]
        self.e.run('freeze');self.windows('freeze');self.e.run('post-freeze');self.windows('post-freeze')
        # Repoint only the generation output home after valid freeze. Canonical
        # source/ledger homes in the persistent registry must remain authoritative.
        self.e.native=self.home/'new-generation-native'
        runtime,_,_=h.modules()
        def no_send(workspace,snapshot,evidence,**kwargs):
            path=pathlib.Path(workspace)
            if not (path/'input/initial-build.log').is_file():raise ValueError('not_original_workspace')
            output=self.home/('startup-used-'+str(kwargs['case_index'])+'.json')
            h.save_new(output,{'workspace':str(workspace),'input_sha256':h.sha(path/'input/initial-build.log'),
                'ledger_records':len(h.read(path/'output/runtime-state/budget-ledger.json')['records'])})
            return {'actual_http':0,'accounting_closed':True}
        with mock.patch.object(runtime,'run_official',side_effect=no_send): result=self.e.startup()
        actual=[h.read(self.home/('startup-used-'+str(i)+'.json'))['workspace'] for i in (1,2,3)]
        self.assertEqual(actual,canonical)
        self.assertEqual(result['HTTP'],0)
        self.assert_budgets_unchanged()

    def test_workspace_dispatch_rejects_case_identity_drift(self):
        registry=h.read(self.e.registry);registry['cases'][0]['case_id']='other-case'
        self.e.registry.write_text(json.dumps(registry),encoding='utf-8')
        with self.assertRaises(ValueError):self.e.case_workspace(1)

    def test_report_does_not_count_unclosed_candidate_success(self):
        h.save_new(self.e.raw/'case-1-result.json',{'case_index':1,'case_id':h.CASE_IDS[0],
            'closed':True,'verified_fix':True,'model_status':'model_finished'})
        # The close phase and its Windows/native closure are absent.
        result=self.e.report()
        self.assertFalse(result['cases'][0]['closed'])
        self.assertEqual(result['completed'],0)
        self.assertEqual(result['verified'],0)
        self.assertEqual(result['expansion_decision'],'blocked')

class ProductionGenerationAuthorization(unittest.TestCase):
    def test_current_cli_accepts_resumed_root_and_rejects_failed_root(self):
        target=h.ROOT/'tmp/formal-threecase-eval-resume-20261013-01'
        self.assertEqual(h.Evaluation(target).root,target.resolve())
        with self.assertRaises(ValueError):h.Evaluation(h.ROOT/'tmp/formal-threecase-eval-20261013-6bbfc5d0')

if __name__=='__main__':unittest.main()
