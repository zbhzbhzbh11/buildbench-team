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
        self.recovery = self.root / 'recovery'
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
            RECOVERY_OUTPUT_ROOT=self.recovery,
            PROJECT_LEDGER=self.project, PROJECT_BASELINE_COUNT=2,
            PROJECT_BASELINE_SHA256=hashlib.sha256(encoded(self.baseline)).hexdigest(),
        )
        overrides.start()
        self.addCleanup(overrides.stop)
        self.clock = lambda: datetime(2026, 11, 6, 12, tzinfo=timezone.utc)

    def gate(self, authorization=None):
        return budget.ReleaseBudget(self.authority, self.release, authorization or self.auth, clock=self.clock)

    def new_period_authorization(self, **updates):
        previous = self.auth.read_bytes()
        project = self.project.read_bytes()
        auth = json.loads(previous)
        auth.update(
            schema='evidence-release-budget-authorization-v2',
            previous_authorization_sha256=hashlib.sha256(previous).hexdigest(),
            legacy_project_policy='frozen_opening_no_active_cap',
            legacy_opening={
                'ledger_sha256': hashlib.sha256(project).hexdigest(),
                'records_sha256': hashlib.sha256(encoded(json.loads(project)['records'])).hexdigest(),
                'record_count': 2, 'settled_count': 1, 'settled_cny': '134.99209340',
                'unknown_count': 1, 'unknown_reserved_cny': '38.901192',
            },
        )
        auth.update(updates)
        path = self.root / 'authorized-v2.json'
        path.write_bytes(encoded(auth))
        return path

    def migrate(self, gate, new_auth):
        return gate.migrate_authorization(
            new_auth,
            expected_state_sha256=hashlib.sha256(gate.state_path.read_bytes()).hexdigest(),
            expected_authorization_sha256=hashlib.sha256(new_auth.read_bytes()).hexdigest(),
        )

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

    def test_migration_keeps_original_native_lock_and_preserves_old_project_as_history(self):
        new_auth = self.new_period_authorization()
        old = self.gate()
        with old.lease():
            lock_before = old.lock_path.stat()
            old_project = self.project.read_bytes()
            previous_state = old.state_path.read_bytes()
            result = self.migrate(old, new_auth)
            self.assertEqual(result['previous_state_sha256'], hashlib.sha256(previous_state).hexdigest())
            self.assertEqual(self.project.read_bytes(), old_project)
        lock_after = old.lock_path.stat()
        self.assertEqual((lock_before.st_dev, lock_before.st_ino), (lock_after.st_dev, lock_after.st_ino))
        with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'identity'):
            with old.lease():
                self.fail('v1 authorization reopened migrated authority')
        self.project.unlink()
        migrated = self.gate(new_auth)
        with migrated.lease():
            snapshot = migrated.snapshot()
            self.assertEqual(snapshot['combined_remaining_cny'], '120')
            self.assertIsNone(snapshot['project_remaining_cny'])
            self.assertFalse(snapshot['legacy_project_gate_active'])
            self.assertEqual(snapshot['legacy_opening']['settled_cny'], '134.99209340')
            self.assertEqual(snapshot['legacy_opening']['unknown_reserved_cny'], '38.901192')
            self.assertEqual(migrated.project_remaining(), Decimal('5'))

    def test_v2_cannot_initialize_or_replace_a_live_authority_without_migration(self):
        new_auth = self.new_period_authorization()
        with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'migration'):
            with self.gate(new_auth).lease():
                self.fail('v2 initialized an independent authority')
        self.assertFalse(self.authority.exists())
        old = self.gate()
        with old.lease():
            original = old.state_path.read_bytes()
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'migration'):
                old.migrate_authorization(new_auth, expected_state_sha256='0' * 64,
                                          expected_authorization_sha256=hashlib.sha256(new_auth.read_bytes()).hexdigest())
            self.assertEqual(old.state_path.read_bytes(), original)

    def test_migration_preserves_release_and_runner_charges_reserves_and_owner(self):
        new_auth = self.new_period_authorization()
        old = self.gate()
        with old.lease():
            with patch.object(budget, 'TrialProxy'):
                old.trial_proxy(object(), lambda: self.fail('read credential'))
            ledger = self.release_ledger()
            release_raw = ledger.read_bytes()
            terminal, digest = self.terminal(ledger)
            old.handoff(terminal, expected_sha256=digest, successor_authorization_sha256='b' * 64)
        usage = {'prompt_tokens': 100000, 'completion_tokens': 0, 'total_tokens': 100000,
                 'prompt_cache_hit_tokens': 0, 'prompt_cache_miss_tokens': 100000}
        with old.lease('runner200', successor_authorization_sha256='b' * 64):
            old.reserve_runner('c' * 64, account_balance_cny='64.42', max_seconds=600)
            old.settle_runner('c' * 64, usage=usage, response_sha256='d' * 64)
            old.reserve_runner('e' * 64, account_balance_cny='64.42', max_seconds=600)
            old.mark_runner_unknown('e' * 64)
            before = json.loads(old.state_path.read_bytes())
            self.migrate(old, new_auth)
            after = json.loads(old.state_path.read_bytes())
            for key in ('lock', 'owner', 'release_claimed', 'handoff', 'runner_intents'):
                self.assertEqual(after[key], before[key])
            self.assertEqual(ledger.read_bytes(), release_raw)
        migrated = self.gate(new_auth)
        with migrated.lease('runner200', successor_authorization_sha256='b' * 64):
            snapshot = migrated.snapshot()
            self.assertEqual(snapshot['combined_remaining_cny'], '117.574848')
            self.assertEqual(snapshot['runner_reserved_cny'], '2.225152')
            self.assertEqual(snapshot['runner_spent_cny'], '0.1')
            self.assertEqual(snapshot['release_spent_cny'], '0.1')
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'unresolved'):
                migrated.reserve_runner('f' * 64, account_balance_cny='64.42', max_seconds=600)

    def test_migrated_runner_has_no_old_cap_gate_but_keeps_account_and_valley_checks(self):
        new_auth = self.new_period_authorization()
        old = self.gate()
        with old.lease():
            with patch.object(budget, 'TrialProxy'):
                old.trial_proxy(object(), lambda: self.fail('read credential'))
            terminal, digest = self.terminal(self.release_ledger())
            old.handoff(terminal, expected_sha256=digest, successor_authorization_sha256='b' * 64)
        with old.lease('runner200', successor_authorization_sha256='b' * 64):
            self.migrate(old, new_auth)
        self.project.unlink()
        current = [datetime(2026, 11, 9, 2, 0, tzinfo=timezone.utc)]
        self.clock = lambda: current[0]
        migrated = self.gate(new_auth)
        with migrated.lease('runner200', successor_authorization_sha256='b' * 64):
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'offpeak'):
                migrated.reserve_runner('a' * 64, account_balance_cny='64.42', max_seconds=600)
            current[0] = datetime(2026, 11, 9, 12, 0, tzinfo=timezone.utc)
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'insufficient'):
                migrated.reserve_runner('a' * 64, account_balance_cny='41.126343', max_seconds=600)
            migrated.reserve_runner('a' * 64, account_balance_cny='41.126344', max_seconds=600)
            self.assertEqual(migrated.snapshot()['runner_reserved_cny'], '2.225152')

    def test_migration_rebinds_only_to_fresh_recovery_runtime_and_preserves_original_stop(self):
        stop = self.release / 'STOP'
        stop.write_bytes(b'{"status":"blocked_before_dispatch"}\n')
        original_stop = stop.read_bytes()
        new_auth = self.new_period_authorization(
            release_runtime=str(self.recovery),
            release_runtime_rebind={'previous_release_runtime': str(self.release),
                                    'previous_stop_sha256': hashlib.sha256(original_stop).hexdigest(),
                                    'previous_stop_bytes': len(original_stop)},
        )
        old = self.gate()
        with old.lease():
            self.migrate(old, new_auth)
        self.assertEqual(stop.read_bytes(), original_stop)
        self.assertFalse(self.recovery.exists())
        gate = budget.ReleaseBudget(self.authority, self.recovery, new_auth, clock=self.clock)
        with gate.lease():
            self.assertEqual(gate.snapshot()['combined_remaining_cny'], '120')
            self.assertEqual(gate.snapshot()['owner'], 'release061')
            self.assertEqual(gate.project_remaining(), Decimal('5'))
            self.assertEqual(gate.release_ledger, self.recovery / 'model-proxy/trial-ledger.json')
            stop.write_bytes(b'changed')
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'STOP'):
                gate.project_remaining()

    def test_rebind_refuses_changed_stop_or_prior_release_claim(self):
        stop = self.release / 'STOP'
        original_stop = b'{"status":"blocked_before_dispatch"}\n'
        stop.write_bytes(original_stop)
        new_auth = self.new_period_authorization(
            release_runtime=str(self.recovery),
            release_runtime_rebind={'previous_release_runtime': str(self.release),
                                    'previous_stop_sha256': hashlib.sha256(original_stop).hexdigest(),
                                    'previous_stop_bytes': len(original_stop)},
        )
        old = self.gate()
        with old.lease():
            before = old.state_path.read_bytes()
            stop.write_bytes(b'changed')
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'STOP'):
                self.migrate(old, new_auth)
            self.assertEqual(old.state_path.read_bytes(), before)
            stop.write_bytes(original_stop)
            with patch.object(budget, 'TrialProxy'):
                old.trial_proxy(object(), lambda: self.fail('read credential'))
            before = old.state_path.read_bytes()
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'unclaimed'):
                self.migrate(old, new_auth)
            self.assertEqual(old.state_path.read_bytes(), before)
        self.assertFalse(self.recovery.exists())


if __name__ == '__main__':
    unittest.main()
