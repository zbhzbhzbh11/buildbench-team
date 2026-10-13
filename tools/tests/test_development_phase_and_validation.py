"""Offline production wrapper and candidate-cap compatibility tests."""
import json
import sys
import unittest
from tools.tests import test_threecase_phase_wrapper as wrapper_fixture
from tools import threecase_evaluation_validation as validation


@unittest.skipUnless(wrapper_fixture.PWSH, 'PowerShell unavailable; offline wrapper needs pwsh')
class DevelopmentWrapperTests(unittest.TestCase):
    ps = wrapper_fixture.PhaseWrapperFixtures.ps
    def test_round_contract_is_one_wire_argument(self):
        result = self.ps("""
$TaskRoundContractNative='/mnt/d/竞赛/build-bench/tmp/agent-development-loop-20261013-01/rounds/round-0001/contract.json'
$p=Get-ThreeCaseProcessInfo '/mnt/d/竞赛/build-bench/tmp/agent-development-loop-20261013-01/rounds/round-0001' 'model' 1
@{argv=@($p.ArgumentList);shell=$p.UseShellExecute}|ConvertTo-Json -Compress
""")
        self.assertFalse(result['shell'])
        self.assertEqual(['--round-contract', '/mnt/d/竞赛/build-bench/tmp/agent-development-loop-20261013-01/rounds/round-0001/contract.json'], result['argv'][-2:])


class DevelopmentMeterTests(unittest.TestCase):
    def state(self):
        return dict(schema_version='agent-development-build-meter.1', development=True,
            loop_id='loop', round_id='round-0001', case_id='first', build_calls=0,
            max_build_calls=6, max_concurrency=1, attempts=[], round_attempts=[], active_or_uncertain=False)

    def check(self, state):
        meter = type('Meter', (), {'summary': lambda _: state})()
        return validation.candidate_meter_check(meter, 'first')

    def test_development_meter_does_not_recount_three_old_original_builds(self):
        self.assertEqual(self.check(self.state())['build_calls'], 0)

    def test_prior_round_candidate_is_counted_globally_and_current_once(self):
        state = self.state()
        prior = dict(kind='candidate', round_id='round-0000', case_id='first', cleanup_confirmed=True,
            status='build_failed', identity=json.dumps({'case_id':'first'}))
        state.update(attempts=[prior], build_calls=1)
        self.assertEqual(self.check(state)['build_calls'], 1)
        current = {**prior, 'round_id':'round-0001'}
        state.update(attempts=[prior, current], round_attempts=[current], build_calls=2)
        with self.assertRaises(validation.ValidationHardStop): self.check(state)

    def test_wrong_cap_unclosed_attempt_and_untrusted_round_projection_fail(self):
        for field, value in (('max_build_calls',7), ('active_or_uncertain',True),
                             ('round_attempts',[{'kind':'candidate'}]), ('build_calls',1)):
            state = self.state(); state[field] = value
            with self.subTest(field=field), self.assertRaises(validation.ValidationHardStop): self.check(state)
