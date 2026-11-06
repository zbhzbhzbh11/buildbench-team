"""Independent trial validation with a scripted transport and real receipt checks."""
import json
from pathlib import Path
import tempfile
import unittest

from tools import evidence_trial_validate as adapter


class TrialValidationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=adapter.local_path('D:/竞赛/build-bench/tmp'))
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bridge, authority = adapter.load_runner()
        self.guard = authority.HostSerialGuard(self.root/'host.lock', self.root/'host.json')
        self.probe_type = authority.HostProbe
        self.case = self.bridge.DIGEST
        route = adapter.TRUSTED_REQUESTS[self.case]
        config = {'route_request': route, 'ssh': {'host': adapter.VM_HOST, 'key_path': adapter.VM_KEY}}
        workspace = self.root/'workspace'
        (workspace/'input').mkdir(parents=True)
        (workspace/'input/case.json').write_text(json.dumps({'case_id': self.case}), encoding='utf-8')
        package = self.root/'export/source-package'; package.mkdir(parents=True)
        archive = package.parent/'candidate.tar'; archive.write_bytes(b'synthetic verified native archive')
        dsc = package/'r-cran-digest_0.6.32-1.dsc'; dsc.write_bytes(b'synthetic DSC')
        source = package/'r-cran-digest_0.6.32.orig.tar.gz'; source.write_bytes(b'synthetic attachment')
        tree_hash = 'a'*64
        delivery = {'status': 'verified', 'source_origin': 'candidate', 'candidate_hash': tree_hash,
                    'dsc': str(dsc), 'dsc_sha256': adapter.sha(dsc),
                    'source_files': [{'name': source.name, 'bytes': source.stat().st_size, 'sha256': adapter.sha(source)}]}
        exported = {'status':'exported','source_origin':'candidate','case_id':self.case,'source_tree_sha256':tree_hash,
                    'changed_paths':['input/src/digest.c'],'archive_path':str(archive),'archive_sha256':adapter.sha(archive),
                    'source_package': {'delivery': delivery}}
        self.request = self.root/'request.json'
        self.value = {'case_id': self.case, 'candidate_sha256': tree_hash, 'contract_sha256': adapter.digest(config),
                      'export':exported,'workspace':str(workspace),'config':config,'receipt_path':str(self.root/'validator-receipt.json')}
        self.save_request()
        self.dispatched = self.observed = 0
        self.interrupt = False
        self.tests_ran = True

    def save_request(self):
        self.request.write_text(json.dumps(self.value, ensure_ascii=False), encoding='utf-8')

    def build_receipt(self, request, directory):
        names = ['build.log', 'check.log', 'r-cran-digest_0.6.32-1_arm64.deb', 'r-cran-digest_0.6.32-1.dsc']
        files = []
        for name in names:
            path = directory/name
            payload = name.encode()
            if name == 'build.log' and self.tests_ran:
                payload = (b'[   1s] dh_auto_test -O--buildsystem=R\n'
                           b'[   2s] ** testing if installed package can be loaded from temporary location\n'
                           b'[   3s] ** testing if installed package can be loaded from final location\n'
                           b'[   4s] * DONE (digest)\n')
            path.write_bytes(payload)
            files.append({'path':name,'bytes':path.stat().st_size,'sha256':adapter.sha(path)})
        raw = {key:request[key] for key in ('attempt_id','case_id','round','candidate_hash','dsc_sha256','source_files')}
        raw.update(schema='evident-vm-receipt-v1', feedback_source='local_development',
            request_sha256=self.bridge.request_digest(request), vm_uuid=self.bridge.VM_UUID, engine_id=self.bridge.ENGINE,
            image_id=request['route']['image_id'], script_sha256=request['route']['script_sha256'],
            immutable_case_verified=True, input_verified=True, log_complete=True, status='passed', phase='build',
            returncode=0, check_returncode=0, build_exit_code=0, files=files, log='build.log', check_log='check.log',
            artifacts=files[2:], final_probe={'complete':True,'processes':[],'containers':[]},
            validator_result={'status':'succeeded','artifact_validation_passed':True}, started_at=10, ended_at=20)
        (directory/'receipt.json').write_text(json.dumps(raw), encoding='utf-8')
        return raw

    def execute(self, request, files, directory):
        self.dispatched += 1
        if self.interrupt:
            raise TimeoutError('scripted transport interruption')
        return self.build_receipt(request, directory)

    def recover(self, request, directory):
        self.observed += 1
        return self.build_receipt(request, directory)

    def recover_guest(self, request):
        pass  # The scripted terminal is already quiescent.

    def probe(self, request):
        identity = {key:request[key] for key in ('attempt_id','case_id','round','candidate_hash')}
        return self.probe_type(identity=identity, processes=(), containers=(), complete=True, source='host_transport')

    def run_trial(self):
        return adapter.validate(self.request, transport_factory=lambda _vm:self, guard=self.guard)

    def test_success_uses_bound_artifacts_and_same_request_never_rebuilds(self):
        result = self.run_trial()
        self.assertEqual(result['outcome'], 'success')
        self.assertTrue(result['artifact_validation_passed'])
        self.assertTrue(result['artifacts_passed'])
        self.assertTrue(result['required_tests_passed'])
        self.assertTrue(result['patch_policy_verified'])
        self.assertEqual(result['candidate_sha256'], self.value['candidate_sha256'])
        self.assertEqual(result['build_seconds'], 10)
        self.assertEqual(self.run_trial(), result)
        self.assertEqual((self.dispatched, self.observed), (1, 0))

    def test_interrupted_attempt_is_observed_without_second_dispatch(self):
        self.interrupt = True
        self.assertEqual(self.run_trial()['outcome'], 'unverified')
        self.assertEqual(self.run_trial()['outcome'], 'success')
        self.assertEqual((self.dispatched, self.observed), (1, 1))

    def test_zero_exit_without_required_test_evidence_is_unverified(self):
        self.tests_ran = False
        result = self.run_trial()
        self.assertEqual(result['outcome'], 'unverified')
        self.assertFalse(result['required_tests_passed'])
        self.assertTrue(result['artifacts_passed'])

    def test_xsimd_ctest_requires_complete_doctest_case_and_assertion_counts(self):
        log = self.root/'xsimd.log'
        log.write_text(
            '1: [doctest] test cases:   12 |  12 passed | 0 failed | 0 skipped\n'
            '1: [doctest] assertions:   49 |  49 passed | 0 failed |\n'
            '100% tests passed, 0 tests failed out of 1\n', encoding='utf-8')
        passed, evidence = adapter.required_test_evidence(adapter.XSIMD, log)
        self.assertTrue(passed)
        self.assertEqual(evidence['counts'], {'test_cases':12,'assertions':49,'ctest_passed':1})
        log.write_text(log.read_text().replace('0 skipped', '1 skipped'), encoding='utf-8')
        self.assertFalse(adapter.required_test_evidence(adapter.XSIMD, log)[0])

    def test_changed_source_attachment_blocks_before_intent_or_dispatch(self):
        package = self.root/'export/source-package'
        (package/'r-cran-digest_0.6.32.orig.tar.gz').write_bytes(b'replaced after export')
        with self.assertRaisesRegex(ValueError, 'attachment_changed'):
            self.run_trial()
        self.assertFalse((self.root/'vm-request.json').exists())
        self.assertEqual(self.dispatched, 0)

    def test_derived_profile_rebinds_only_worker_verified_source_refs(self):
        profile = {'case_id':self.case,'image_id':self.bridge.DIGEST_IMAGE,
                   'expected_current_input_files':[{'path':'old.dsc','sha256':'f'*64}]}
        script = '/opt/buildbench-results/runner-vm-v1/evidence-decision-had-derived-20261106/run-profile.sh'
        original = json.loads(json.dumps(profile))
        source = {'name':'new.dsc','bytes':23,'sha256':'a'*64}
        request = {'schema':'evident-vm-request-v1','attempt_id':'b'*32,'case_id':self.case,
                   'candidate_hash':'c'*64,'dsc_sha256':source['sha256'], 'source_files':[source],
                   'route':{'script':script,'image_id':self.bridge.DIGEST_IMAGE}}
        bound = adapter.bind_candidate_profile(profile,request,self.case,'b'*32,script)
        self.assertEqual(profile, original)
        self.assertEqual(bound, {**original,'expected_current_input_files':[
            {'path':'new.dsc','bytes':23,'sha256':'a'*64,'mode':420}]})
        request['source_files'][0]['name'] = '../new.dsc'
        with self.assertRaisesRegex(ValueError,'profile_source_reference_invalid'):
            adapter.bind_candidate_profile(profile,request,self.case,'b'*32,script)

    def test_historical_fixed24_route_requires_candidate_aware_deployment(self):
        config = {**self.value['config'], 'route_request':adapter.TRUSTED_REQUESTS[adapter.NODE]}
        with self.assertRaisesRegex(ValueError, 'candidate_aware_profile_required'):
            adapter.route_configuration(adapter.NODE, config, self.bridge)
