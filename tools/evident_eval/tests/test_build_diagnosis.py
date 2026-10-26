import copy
import unittest

from tools.evident_eval import build_diagnosis as d


def raw(**changes):
    value = dict(status='build_failed', returncode=2, phase='package_build',
        launched=True, reached_real_build=True, dependency_preflight_passed=True,
        log_complete=True, receipt_complete=True, identity_matches=True,
        log='compiler failed', evidence=[{'path':'build.log','sha256':'a'*64}],
        artifacts_verified=False, necessary_checks_passed=False)
    value.update(changes)
    return value


class DiagnosisTests(unittest.TestCase):
    def test_rust_error_codes_and_symbols_contract_require_complete_package_context(self):
        for text in ('error[E0308]: mismatched types\nexpected pointer, found pointer',
                     'dpkg-gensymbols: error: some symbols or patterns disappeared in the symbols file'):
            with self.subTest(text=text):
                result=d.diagnose(raw(log=text))
                self.assertEqual(result['category'],'source_failure')
                self.assertTrue(result['trusted_feedback'])
                self.assertEqual(d.diagnose(raw(log=text,reached_real_build=False))['category'],'undetermined')

    def test_pass_ignores_recovered_or_historical_error_words(self):
        value = raw(status='success', returncode=0, artifacts_verified=True,
                    necessary_checks_passed=True, log='old qemu: internal error\nretry recovered\nPASS')
        before = copy.deepcopy(value)
        self.assertEqual(d.diagnose(value)['category'], 'passed')
        self.assertEqual(value, before)

    def test_only_bound_complete_source_feedback_allows_next_round(self):
        value = raw(log='ld: relocation R_X86_64_PC32 against stderr can not be used when making a shared object; recompile with -fPIC')
        result = d.diagnose(value)
        self.assertEqual(result['category'], 'source_failure')
        self.assertTrue(result['trusted_feedback'])
        self.assertTrue(result['uncertainties'])
        for key in ('identity_matches','log_complete','receipt_complete'):
            result = d.diagnose({**value,key:False})
            self.assertEqual(result['category'], 'runner_blocked')
            self.assertFalse(result['trusted_feedback'])

    def test_ordinary_crashes_missing_commands_and_timeouts_remain_undetermined(self):
        for text in ('Segmentation fault', 'missing.h: No such file or directory',
                     'foo: command not found', 'FAILED tests', 'qemu appeared in an old note'):
            with self.subTest(text=text):
                self.assertEqual(d.diagnose(raw(log=text))['category'], 'undetermined')
        self.assertEqual(d.diagnose(raw(status='timeout',returncode=124))['category'], 'undetermined')

    def test_explicit_environment_failure_never_drives_agent(self):
        for phase,code in (('dependency_preflight','dependency_missing'),
                           ('extract','qemu_internal_crash'),('package_build','qemu_internal_crash')):
            result=d.diagnose(raw(phase=phase, failure_code=code))
            self.assertEqual(result['category'],'environment_blocked')
            self.assertFalse(result['trusted_feedback'])
        result=d.diagnose(raw(log='qemu: uncaught target signal 11 (Segmentation fault)'))
        self.assertEqual(result['category'],'undetermined')

    def test_candidate_introduced_command_error_is_source_rule_failure(self):
        result=d.diagnose(raw(failure_code='missing_command',command_origin='candidate_change',
                             log='debian/rules: made-up-command: command not found'))
        self.assertEqual(result['category'],'source_failure')
        self.assertTrue(result['trusted_feedback'])
        self.assertEqual(d.diagnose(raw(failure_code='missing_command'))['category'],'undetermined')

    def test_runner_transfer_and_configuration_mismatch_are_separate_from_source(self):
        for code in ('transfer_failed','archive_failed','receipt_missing','candidate_mismatch','configuration_mismatch'):
            result=d.diagnose(raw(failure_code=code,log='WinError 1314' if code=='transfer_failed' else ''))
            self.assertEqual(result['category'],'runner_blocked')
            self.assertFalse(result['trusted_feedback'])

    def test_normal_test_failure_requires_structured_phase_and_result(self):
        self.assertEqual(d.diagnose(raw(failure_code='test_assertion',phase='test'))['category'],'source_failure')
        self.assertEqual(d.diagnose(raw(failure_code='test_assertion',phase='extract'))['category'],'undetermined')
        self.assertEqual(d.diagnose(raw(failure_code='test_crash',phase='test'))['category'],'undetermined')

    def test_claimed_success_with_missing_required_artifacts_is_not_passed(self):
        self.assertEqual(d.diagnose(raw(status='success',returncode=0))['category'],'undetermined')

    def test_structured_contradictions_and_unknown_schema_do_not_guess(self):
        self.assertEqual(d.diagnose(raw(status='success',returncode=2,
            artifacts_verified=True,necessary_checks_passed=True))['category'],'undetermined')
        result=d.adapt_legacy({'schema':'unrecognized','status':'passed'})
        self.assertEqual(result['category'],'undetermined')

    def test_failed_pre_package_bootstrap_is_environment_without_claiming_qemu_root_cause(self):
        result=d.diagnose(raw(status='infrastructure_error',phase='build_infrastructure',
                             reached_real_build=False,log='tar: Cannot mkdir: Function not implemented'))
        self.assertEqual(result['category'],'environment_blocked')
        self.assertIn('root cause',' '.join(result['uncertainties']))

    def test_explicit_qemu_internal_signal_differs_from_target_signal(self):
        self.assertEqual(d.diagnose(raw(phase='test',returncode=-11,
            log='qemu-old: QEMU internal SIGSEGV {code=MAPERR, addr=0x20}'))['category'],'environment_blocked')
        self.assertEqual(d.diagnose(raw(phase='test',returncode=139,
            log='recovered error: x not declared\nSegmentation fault'))['category'],'undetermined')
        self.assertEqual(d.diagnose(raw(phase='test',returncode=139,failure_code='test_assertion'))['category'],'undetermined')


if __name__=='__main__':unittest.main()
