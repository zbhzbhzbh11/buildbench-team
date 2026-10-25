import copy
import unittest
from tools.evident_eval import locked_builder


class ObsStatus(unittest.TestCase):
    # Minimal, literal fields from the real original libunwind OBS receipts.
    result = {'status':'failed','build_exit_code':1,'timed_out':False,
              'artifact_validation_passed':False}
    diagnostics = {'dependency_preflight':{'passed':True},
                   'execution':{'launched':True,'reached_real_build':True,
                                'stage':'package_build','resolver_unresolved_count':0}}

    def test_real_package_failure_is_not_mislabeled_environment_error(self):
        self.assertEqual(locked_builder.backend_status(self.result,self.diagnostics),'build_failed')

    def test_dependency_failure_remains_environment_error(self):
        diagnostics=copy.deepcopy(self.diagnostics)
        diagnostics['dependency_preflight']['passed']=False
        self.assertEqual(locked_builder.backend_status(self.result,diagnostics),'environment_error')

    def test_missing_or_unreached_build_cannot_prove_package_failure(self):
        self.assertEqual(locked_builder.backend_status(self.result,{}),'environment_error')
        diagnostics=copy.deepcopy(self.diagnostics)
        diagnostics['execution']['reached_real_build']=False
        self.assertEqual(locked_builder.backend_status(self.result,diagnostics),'environment_error')

    def test_timeout_flag_takes_precedence(self):
        result={**self.result,'timed_out':True}
        self.assertEqual(locked_builder.backend_status(result,self.diagnostics),'timeout')

    def test_successful_compile_with_failed_artifacts_is_not_build_failure(self):
        result={**self.result,'build_exit_code':0}
        self.assertEqual(locked_builder.backend_status(result,self.diagnostics),'invalid_artifacts')

    def test_unknown_status_stays_environment_error(self):
        self.assertEqual(locked_builder.backend_status({'status':'unknown'},self.diagnostics),'environment_error')

