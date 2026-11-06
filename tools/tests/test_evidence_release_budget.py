"""Native exclusive budget authority tests with synthetic local financial records."""

from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools import evidence_release_budget as budget


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()


@unittest.skipUnless(os.name == 'posix', 'native POSIX lock and permission checks')
class ReleaseBudgetTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.authority = self.root / 'authority'
        self.release = self.root / 'release'
        self.release.mkdir(mode=0o700)
        self.project = self.root / 'project.json'
        self.baseline = [
            {'id': 'old-charge', 'status': 'settled', 'cost_cny': '134.99209340'},
            {'id': 'old-unknown', 'status': 'unsettled', 'reservation_cny': '38.901192'},
        ]
        self.project_data = {'schema': 'evident.budget.v1', 'run_id': budget.PROJECT_RUN_ID,
                             'limit_cny': 200, 'records': list(self.baseline)}
        self.project.write_bytes(encoded(self.project_data))
        self.auth = self.root / 'authorized.json'
        self.auth.write_bytes(encoded({
            'schema': 'evidence-release-budget-authorization-v1',
            'authority_id': 'evidence-release061-runner200-20261106',
            'release_scope': 'evidence-decision-release061-five-case',
            'combined_cap_cny': '120', 'release_cap_cny': '5', 'legacy_cap_cny': '200',
            'offpeak_only': True, 'authority_root': str(self.authority), 'release_runtime': str(self.release),
            'project_ledger': str(self.project), 'external_project_committed_cny': '2.54451888',
            'source_thread': 'synthetic-offline-test', 'issued_at': '2026-11-06T01:00:00+00:00',
        }))
        overrides = patch.multiple(
            budget, AUTHORITY_ROOT=self.authority, RELEASE_OUTPUT_ROOT=self.release,
            PROJECT_LEDGER=self.project, PROJECT_BASELINE_COUNT=2,
            PROJECT_BASELINE_SHA256=hashlib.sha256(encoded(self.baseline)).hexdigest(),
        )
        overrides.start()
        self.addCleanup(overrides.stop)
        self.clock = lambda: datetime(2026, 11, 6, 12, tzinfo=timezone.utc)

    def gate(self):
        return budget.ReleaseBudget(self.authority, self.release, self.auth, clock=self.clock)

    def release_ledger(self, *, unknown=False):
        ledger = self.release / 'model-proxy' / 'trial-ledger.json'
        ledger.parent.mkdir(exist_ok=True)
        usage = {'prompt_tokens': 100000, 'completion_tokens': 0, 'total_tokens': 100000,
                 'prompt_cache_hit_tokens': 0, 'prompt_cache_miss_tokens': 100000}
        intent = {'arm': 'case-1', 'status': 'unknown' if unknown else 'settled', 'reserve_cny': '2.225152'}
        if not unknown:
            intent.update(actual_cny='0.1', usage=usage, settlement_tier='off_peak')
        ledger.write_bytes(encoded({
            'schema': 'evidence-had-trial-ledger.1', 'limit_cny': '10', 'peak_allowed': False,
            'requested_model': 'deepseek-flash', 'model_version': 'DeepSeek-V4.1-Flash-1017',
            'simulation_only': False, 'arms': {'case-1': {'status': 'ended'}},
            'intents': {'a' * 64: intent}, 'halt_reason': 'transport_unknown' if unknown else None,
        }))
        return ledger

    def terminal(self, ledger):
        path = self.release / 'budget-handoff-terminal.json'
        path.write_bytes(encoded({
            'schema': 'evidence-release-budget-terminal-v1',
            'scope': 'evidence-decision-release061-five-case', 'status': 'completed',
            'ledger_sha256': hashlib.sha256(ledger.read_bytes()).hexdigest(),
        }))
        return path, hashlib.sha256(path.read_bytes()).hexdigest()

    def test_release_cap_combines_with_current_old_project_and_preserves_history(self):
        gate = self.gate()
        with gate.lease():
            self.assertEqual(gate.project_remaining(), Decimal('5'))
            self.assertEqual(gate.snapshot()['project_remaining_cny'], '23.56219572')
            self.project_data['records'].append({'id': 'new', 'status': 'reserved', 'reservation_cny': '20'})
            self.project.write_bytes(encoded(self.project_data))
            self.assertEqual(gate.project_remaining(), Decimal('3.56219572'))
            self.project_data['records'][1] = {'id': 'old-unknown', 'status': 'settled', 'cost_cny': '0'}
            self.project.write_bytes(encoded(self.project_data))
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'historical'):
                gate.project_remaining()

    def test_lease_is_exclusive_and_pinned_to_exact_authorization(self):
        first, second = self.gate(), self.gate()
        with first.lease():
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'held'):
                with second.lease():
                    self.fail('concurrent writer admitted')
        self.auth.write_bytes(self.auth.read_bytes() + b'\n')
        with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'identity'):
            with self.gate().lease():
                self.fail('altered authorization admitted')

    def test_same_authority_cannot_be_recreated_at_an_alternate_native_path(self):
        alternative = self.root / 'another-authority'
        authorization = json.loads(self.auth.read_bytes())
        authorization['authority_root'] = str(alternative)
        self.auth.write_bytes(encoded(authorization))
        with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'canonical'):
            budget.ReleaseBudget(alternative, self.release, self.auth, clock=self.clock)
        self.assertFalse(alternative.exists())

    def test_trial_proxy_reused_with_offpeak_gate_and_one_durable_claim(self):
        gate = self.gate()
        with gate.lease(), patch.object(budget, 'TrialProxy') as proxy:
            result = gate.trial_proxy(object(), lambda: self.fail('read credential'))
            self.assertIs(result, proxy.return_value)
            self.assertIs(proxy.call_args.kwargs['peak_allowed'], False)
            self.assertEqual(proxy.call_args.args[3](), Decimal('5'))
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'claimed'):
                gate.trial_proxy(object(), lambda: self.fail('read credential'))

    def test_partial_offpeak_window_does_not_consume_release_claim(self):
        current = [datetime(2026, 11, 6, 5, 45, tzinfo=timezone.utc)]
        self.clock = lambda: current[0]
        gate = self.gate()
        with gate.lease(), patch.object(budget, 'TrialProxy') as proxy:
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'full offpeak'):
                gate.trial_proxy(object(), lambda: self.fail('read credential'))
            proxy.assert_not_called()
            current[0] = datetime(2026, 11, 6, 12, tzinfo=timezone.utc)
            self.assertIs(gate.trial_proxy(object(), lambda: self.fail('read credential')),
                          proxy.return_value)

    def test_unknown_release_reservation_is_kept_and_blocks_handoff(self):
        gate = self.gate()
        with gate.lease():
            with patch.object(budget, 'TrialProxy'):
                gate.trial_proxy(object(), lambda: self.fail('read credential'))
            ledger = self.release_ledger(unknown=True)
            terminal, digest = self.terminal(ledger)
            self.assertEqual(gate.snapshot()['release_reserved_cny'], '2.225152')
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'unresolved'):
                gate.handoff(terminal, expected_sha256=digest, successor_authorization_sha256='b' * 64)
        with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'owner'):
            with self.gate().lease('runner200', successor_authorization_sha256='b' * 64):
                self.fail('successor entered without handoff')

    def test_explicit_handoff_preserves_release_spend_and_runner_unknown_holds(self):
        gate = self.gate()
        with gate.lease():
            with patch.object(budget, 'TrialProxy'):
                gate.trial_proxy(object(), lambda: self.fail('read credential'))
            ledger = self.release_ledger()
            terminal, digest = self.terminal(ledger)
            gate.handoff(terminal, expected_sha256=digest, successor_authorization_sha256='b' * 64)
        with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'owner'):
            with self.gate().lease():
                self.fail('release reacquired after handoff')
        with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'successor authorization'):
            with self.gate().lease('runner200', successor_authorization_sha256='c' * 64):
                self.fail('wrong successor authorization admitted')
        gate = self.gate()
        with gate.lease('runner200', successor_authorization_sha256='b' * 64):
            self.assertEqual(gate.snapshot()['combined_remaining_cny'], '119.9')
            self.assertEqual(gate.snapshot()['project_remaining_cny'], '23.46219572')
            gate.reserve_runner('c' * 64, account_balance_cny='64.42', max_seconds=600)
            gate.mark_runner_unknown('c' * 64)
            self.assertEqual(gate.snapshot()['runner_reserved_cny'], '2.225152')
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'unresolved'):
                gate.reserve_runner('d' * 64, account_balance_cny='64.42', max_seconds=600)


if __name__ == '__main__':
    unittest.main()
