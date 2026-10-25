"""Real filesystem gates, synthetic process boundary; no Case/VM/model execution."""
import json
import unittest
from unittest.mock import patch
from tools.evident_eval.tests import test_vm_worker as fixtures
from tools.evident_eval import vm_worker as worker

E='launchpad-noble-amd64-arm64-ectrans-50e45e72102d'
P='launchpad-resolute-arm64-amd64-pybigwig-56ac842288ce'

class PilotWorker(unittest.TestCase):
    def setUp(self):
        fixtures.VMWorker.setUp(self)
        self.capacity=patch.object(worker,'check_guest_resources',return_value=dict(
            free_bytes=16*2**30,mem_available_bytes=3*2**30))
        self.capacity.start();self.addCleanup(self.capacity.stop)
    def worker(self):return worker
    def change(self,cid,kind):
        self.request.update(case_id=cid)
        self.request['route'].update(kind=kind,image_id=fixtures.CORE_IMAGE)
        case=self.original/self.request['route']['case_relative'];p=case/'manifest.json';m=json.loads(p.read_text());m.update(case_id=cid)
        m['build'].update(timeout_seconds=3600,architecture='aarch64' if kind=='ectrans' else 'x86_64')
        p.write_text(json.dumps(m));self.request['route']['case_inventory']=fixtures.inventory(case)
        self.executor.actual_image=fixtures.CORE_IMAGE;self.executor.result['case_id']=cid;self.executor.diagnostics['case_id']=cid

    def test_ARM64_official_script_receives_case_and_preserves_job_budget(self):
        self.change(E,'ectrans')
        result=worker.execute(self.request,self.job,executor=self.executor)
        self.assertEqual(result['status'],'passed',result)
        self.assertEqual(self.executor.budgets,[300,4200])
        for argv in self.executor.calls:
            self.assertEqual(argv[argv.index('--case')+1],E)
            self.assertEqual(argv[1],str(self.original/'run.sh'))

    def test_native_route_uses_proof_and_3600_instead_of_Core_14400(self):
        fixtures.VMWorker.core_route(self)
        self.change(P,'pybigwig')
        result=worker.execute(self.request,self.job,executor=self.executor)
        self.assertEqual(result['status'],'passed',result)
        self.assertTrue(result['native_proof_sha256'])
        self.assertEqual(self.executor.budgets,[300,4200])
        self.assertTrue(all(argv[argv.index('--case')+1]==P for argv in self.executor.calls))

    def test_native_proof_mismatch_stops_before_any_process(self):
        fixtures.VMWorker.core_route(self);self.change(P,'pybigwig')
        self.request['route']['native_proof']['sha256']='0'*64
        result=worker.execute(self.request,self.job,executor=self.executor)
        self.assertNotEqual(result['status'],'passed');self.assertEqual(self.executor.calls,[])

    def test_CMake_invalid_imported_path_is_source_feedback_after_environment_passes(self):
        self.change(E,'ectrans')
        self.executor.build_exit=1
        self.executor.result.update(status='failed',build_exit_code=1,artifact_validation_passed=False)
        self.executor.diagnostics['execution'].update(stage='package_build')
        self.executor.validator_log=b'CMake Error in src/CMakeLists.txt:\nImported target "fiat" includes non-existent path\n "/build/fiat/src/include"\nin its INTERFACE_INCLUDE_DIRECTORIES.\n'
        result=worker.execute(self.request,self.job,executor=self.executor)
        self.assertEqual(result['status'],'source_failure',result)

    def test_non_PIC_link_error_is_source_feedback_after_environment_passes(self):
        fixtures.VMWorker.core_route(self);self.change(P,'pybigwig')
        self.executor.build_exit=1
        self.executor.result.update(status='failed',build_exit_code=1,artifact_validation_passed=False)
        self.executor.diagnostics['execution'].update(stage='package_build')
        self.executor.validator_log=b'/usr/bin/ld: libBigWig.a(bwRead.o): relocation R_X86_64_PC32 against symbol `stderr@@GLIBC_2.2.5\' can not be used when making a shared object; recompile with -fPIC\n'
        result=worker.execute(self.request,self.job,executor=self.executor)
        self.assertEqual(result['status'],'source_failure',result)

    def test_source_error_does_not_override_actual_QEMU_failure(self):
        self.change(E,'ectrans');self.executor.build_exit=1
        self.executor.result.update(status='failed',build_exit_code=1,artifact_validation_passed=False)
        self.executor.diagnostics['execution'].update(stage='package_build')
        self.executor.validator_log=b'QEMU internal SIGSEGV\nCMake Error: Imported target includes non-existent path INTERFACE_INCLUDE_DIRECTORIES\n'
        result=worker.execute(self.request,self.job,executor=self.executor)
        self.assertEqual(result['status'],'environment_failure');self.assertFalse(result['actionable'])

    def test_capacity_refusal_never_runs_check_or_build(self):
        self.change(E,'ectrans')
        with patch.object(worker,'check_guest_resources',side_effect=worker.Refused('pilot_guest_resource_insufficient')):
            result=worker.execute(self.request,self.job,executor=self.executor)
        self.assertNotEqual(result['status'],'passed');self.assertEqual(self.executor.calls,[])

    def failed_ectrans(self,log):
        self.change(E,'ectrans');self.executor.build_exit=1
        self.executor.result.update(status='failed',build_exit_code=1,artifact_validation_passed=False)
        self.executor.diagnostics['execution'].update(stage='package_build')
        self.executor.validator_log=log
        return worker.execute(self.request,self.job,executor=self.executor)

    def test_new_normal_test_assertion_is_actionable_not_environment_failure(self):
        result=self.failed_ectrans(b'Traceback (most recent call last):\nAssertionError: expected 1 got 2\nFAILED (failures=1)\n')
        self.assertEqual(result['status'],'source_failure');self.assertTrue(result['actionable'])

    def test_new_missing_install_file_packaging_error_is_actionable(self):
        result=self.failed_ectrans(b'dh_missing: error: missing files, aborting\n')
        self.assertEqual(result['status'],'source_failure');self.assertTrue(result['actionable'])

    def test_unrecognized_package_failure_stays_unclassified_and_not_actionable(self):
        result=self.failed_ectrans(b'dh_auto_test: error: make returned exit code 139\n')
        self.assertEqual(result['status'],'unknown_failure');self.assertFalse(result['actionable'])
        self.assertEqual(result.get('failure_attribution'),'unclassified')

if __name__=='__main__':unittest.main()
