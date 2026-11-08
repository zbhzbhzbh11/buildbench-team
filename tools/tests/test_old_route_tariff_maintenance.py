"""Free maintenance lifecycle fixtures; no provider, Agent, real ledger or scheduler."""
import hashlib
import importlib.util
import json
import multiprocessing
import os
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timezone

SOURCE = Path(__file__).parents[1] / 'old_route_tariff_maintenance.py'


def load():
    if not SOURCE.exists():
        raise AssertionError('durable tariff maintenance state machine is not implemented')
    spec = importlib.util.spec_from_file_location('maintenance_fixture_module', SOURCE)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(value, sort_keys=True).encode()
    path.write_bytes(raw)
    return dict(path=str(path), bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())


class Hooks:
    def __init__(self, root):
        self.root = Path(root)
        self.observation = dict(child_status='alive', workers_dead=False, claims_closed=False,
            fees_reconciled=False, original_lock_available=False, reserved_or_sending=False,
            unresolved_intents=False, remaining_work=True, admission_ready=True,
            next_offpeak_at=None, evidence={'fixture': True})
        self.fail_refresh = False
        self.rates = dict(cache_hit='0.02', input='1', output='4')
        self.reconcile_status = 'unknown'
        self.spawn_crash = False
        self.fail_prepare = False
        self.proof_end = '2026-11-08T04:00:00+00:00'
        self.offpeak_end = '2026-11-08T03:00:00+00:00'
        self.contract_enabled = True

    def record(self, name, value):
        path = self.root / (name + '.jsonl')
        with path.open('a', encoding='utf8') as stream:
            stream.write(json.dumps(value, sort_keys=True) + '\n')

    def calls(self, name):
        path = self.root / (name + '.jsonl')
        return [] if not path.exists() else [json.loads(v) for v in path.read_text().splitlines()]

    def observe(self, now, child):
        value = dict(self.observation)
        if child.get('new_child'):
            value['child_status'] = 'alive'
        return value

    def refresh(self, now, refresh_id):
        self.record('refresh', {'id': refresh_id})
        if self.fail_refresh:
            raise OSError('public GET unavailable')
        document = dict(observed_at=now, rates=self.rates, immutable=True)
        reference = write(self.root / ('proof-' + refresh_id + '.json'), document)
        return dict(reference=reference, rates=self.rates, valid_from=now,
            valid_until=self.proof_end, offpeak_until=self.offpeak_end)

    def idle(self):
        self.observation.update(child_status='dead', workers_dead=True, claims_closed=True,
            fees_reconciled=True, original_lock_available=True)

    def prepare(self, now, epoch, tariff, previous_child):
        self.record('prepare', {'epoch': epoch, 'tariff': tariff['reference']})
        if self.fail_prepare:
            partial = self.root / ('partial-prepare-' + str(epoch) + '.json')
            if not partial.exists(): write(partial, {'epoch': epoch, 'tariff': tariff['reference']})
            raise OSError('preparation result not collected')
        return dict(launch=write(self.root / ('launch-' + str(epoch) + '.json'),
            dict(epoch=epoch, tariff=tariff['reference'])), new_child=True)

    def spawn(self, now, intent):
        self.record('spawn', intent)
        if self.spawn_crash:
            raise OSError('lost process registration after durable intent')
        return dict(status='started', child=intent['prepared_child'], evidence={'pid': 123})

    def reconcile_intent(self, now, intent):
        self.record('reconcile', {'id': intent['intent_id']})
        return dict(status=self.reconcile_status, child=intent['prepared_child'],
            evidence={'fixture_reconciliation': True})

    def preparation_contract(self):
        if not self.contract_enabled: return None
        raw = SOURCE.read_bytes()
        return dict(schema='buildbench-old-route-metadata-preparation-contract-v1',
            adapter_module=dict(path=str(SOURCE), bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest()),
            authorization=None, successor_plan=None, metadata_and_readonly_GET_only=True,
            claims=False, funding=False, model_POST=False, controller_spawn=False,
            retire_before_spawn_only=True)


def race_tick(root, idle=False):
    module = load()
    hooks = Hooks(Path(root) / 'hooks')
    if idle:
        hooks.idle()
    controller = module.MaintenanceController(Path(root) / 'state', identity={'fixed': 200},
        initial_child={'old': True}, initial_tariff=initial_tariff(Path(root)))
    controller.tick('2026-11-08T00:20:00+00:00', hooks)


def race_retire(root):
    module = load(); hooks = Hooks(Path(root) / 'hooks'); hooks.idle()
    hooks.proof_end = hooks.offpeak_end = '2026-11-08T06:00:00+00:00'
    controller = module.MaintenanceController(Path(root) / 'state', identity={'fixed': 200},
        initial_child={'old': True}, initial_tariff=initial_tariff(Path(root)))
    controller.tick('2026-11-08T03:50:00+00:00', hooks)


def initial_tariff(root):
    path = Path(root) / 'original-proof.json'
    if path.exists():
        raw = path.read_bytes()
        reference = dict(path=str(path), bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
    else:
        reference = write(path, {'old_dispatch_price': ['0.02', '1', '4']})
    return dict(reference=reference, rates=dict(cache_hit='0.02', input='1', output='4'),
        valid_from='2026-11-07T23:00:00+00:00', valid_until='2026-11-08T00:30:00+00:00',
        offpeak_until='2026-11-08T03:00:00+00:00')


@unittest.skipUnless(os.name == 'posix', 'original Linux flock required')
class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.environ.get('BUILDBENCH_MAINTENANCE_TEST_ROOT'))
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'hooks').mkdir()
        self.hooks = Hooks(self.root / 'hooks')
        self.tariff = initial_tariff(self.root)
        self.old_raw = Path(self.tariff['reference']['path']).read_bytes()
        self.module = load()
        self.controller = self.module.MaintenanceController(self.root / 'state', identity={'fixed': 200},
            initial_child={'old': True}, initial_tariff=self.tariff)

    def test_alive_child_is_observed_and_early_refresh_does_not_spawn(self):
        self.assertEqual(self.controller.tick('2026-11-07T23:50:00+00:00', self.hooks)['status'], 'observing')
        self.assertEqual(self.hooks.calls('refresh'), [])
        result = self.controller.tick('2026-11-08T00:20:00+00:00', self.hooks)
        self.assertEqual(result['status'], 'observing')
        self.assertEqual(len(self.hooks.calls('refresh')), 1)
        self.assertEqual(self.hooks.calls('spawn'), [])
        self.assertEqual(Path(self.tariff['reference']['path']).read_bytes(), self.old_raw)

    def test_expired_proof_refreshes_before_one_new_epoch_and_never_replays(self):
        self.hooks.idle()
        result = self.controller.tick('2026-11-08T00:31:00+00:00', self.hooks)
        self.assertEqual(result['status'], 'started')
        self.assertEqual(result['epoch'], 1)
        self.controller.tick('2026-11-08T00:32:00+00:00', self.hooks)
        self.assertEqual(len(self.hooks.calls('refresh')), 1)
        self.assertEqual(len(self.hooks.calls('prepare')), 1)
        self.assertEqual(len(self.hooks.calls('spawn')), 1)

    def test_failed_refresh_uses_bounded_backoff_then_recovers(self):
        self.hooks.idle(); self.hooks.fail_refresh = True
        one = self.controller.tick('2026-11-08T00:31:00+00:00', self.hooks)
        self.assertEqual(one['status'], 'refresh_backoff')
        self.controller.tick('2026-11-08T00:31:01+00:00', self.hooks)
        self.assertEqual(len(self.hooks.calls('refresh')), 1)
        self.hooks.fail_refresh = False
        self.assertEqual(self.controller.tick('2026-11-08T00:31:31+00:00', self.hooks)['status'], 'started')

    def test_true_peak_waits_until_hook_offpeak_boundary(self):
        self.hooks.idle(); self.hooks.observation['next_offpeak_at'] = '2026-11-08T01:00:00+00:00'
        result = self.controller.tick('2026-11-08T00:31:00+00:00', self.hooks)
        self.assertEqual(result['status'], 'waiting_offpeak')
        self.assertEqual(self.hooks.calls('spawn'), [])
        self.assertEqual(result['next_check_at'], '2026-11-08T01:00:00+00:00')

    def test_dead_child_with_unclosed_claims_cannot_spawn(self):
        self.hooks.idle(); self.hooks.observation['claims_closed'] = False
        result = self.controller.tick('2026-11-08T00:31:00+00:00', self.hooks)
        self.assertEqual(result['status'], 'waiting_reconciliation')
        self.assertEqual(self.hooks.calls('prepare'), [])

    def test_unknown_child_or_unknown_intent_never_spawns(self):
        self.hooks.idle(); self.hooks.observation['child_status'] = 'unknown'
        self.assertEqual(self.controller.tick('2026-11-08T00:31:00+00:00', self.hooks)['status'], 'waiting_reconciliation')
        self.hooks.observation.update(child_status='dead', unresolved_intents=True)
        self.assertEqual(self.controller.tick('2026-11-08T00:32:00+00:00', self.hooks)['status'], 'waiting_reconciliation')
        self.assertEqual(self.hooks.calls('spawn'), [])

    def test_reserved_or_sending_and_original_lock_block_successor(self):
        self.hooks.idle()
        for key, value in [('reserved_or_sending', True), ('original_lock_available', False), ('workers_dead', False)]:
            old = self.hooks.observation[key]; self.hooks.observation[key] = value
            self.assertEqual(self.controller.tick('2026-11-08T00:31:00+00:00', self.hooks)['status'], 'waiting_reconciliation')
            self.hooks.observation[key] = old
        self.assertEqual(self.hooks.calls('spawn'), [])

    def test_spawn_intent_crash_is_unknown_and_restart_only_reconciles(self):
        self.hooks.idle(); self.hooks.spawn_crash = True
        result = self.controller.tick('2026-11-08T00:31:00+00:00', self.hooks)
        self.assertEqual(result['status'], 'launch_unknown')
        again = self.module.MaintenanceController(self.root / 'state', identity={'fixed': 200},
            initial_child={'old': True}, initial_tariff=self.tariff)
        self.assertEqual(again.tick('2026-11-08T00:32:00+00:00', self.hooks)['status'], 'launch_unknown')
        self.assertEqual(len(self.hooks.calls('spawn')), 1)
        self.hooks.reconcile_status = 'not_started'
        self.assertEqual(again.tick('2026-11-08T00:33:00+00:00', self.hooks)['status'], 'launch_not_started')
        self.assertEqual(len(self.hooks.calls('spawn')), 1)

    def test_spawn_reconciliation_adopts_existing_child_without_second_spawn(self):
        self.hooks.idle(); self.hooks.spawn_crash = True
        self.controller.tick('2026-11-08T00:31:00+00:00', self.hooks)
        self.hooks.reconcile_status = 'started'
        result = self.controller.tick('2026-11-08T00:32:00+00:00', self.hooks)
        self.assertEqual(result['status'], 'observing')
        self.assertEqual(len(self.hooks.calls('spawn')), 1)

    def test_changed_price_waits_without_prepare_and_retains_old_price(self):
        self.hooks.idle(); self.hooks.rates['input'] = '2'
        result = self.controller.tick('2026-11-08T00:31:00+00:00', self.hooks)
        self.assertEqual(result['status'], 'waiting_unsupported_tariff')
        self.assertEqual(result['active_tariff'], self.tariff)
        self.assertEqual(self.hooks.calls('prepare'), [])
        self.assertEqual(Path(self.tariff['reference']['path']).read_bytes(), self.old_raw)

    def test_original_budget_hook_denial_cannot_be_overridden(self):
        self.hooks.idle(); self.hooks.observation['admission_ready'] = False
        result = self.controller.tick('2026-11-08T00:31:00+00:00', self.hooks)
        self.assertEqual(result['status'], 'waiting_admission')
        self.assertEqual(self.hooks.calls('spawn'), [])

    def test_tampered_prior_price_receipt_is_rejected(self):
        self.controller.tick('2026-11-08T00:01:00+00:00', self.hooks)
        Path(self.tariff['reference']['path']).write_text('changed')
        with self.assertRaisesRegex(ValueError, 'reference changed'):
            self.controller.tick('2026-11-08T00:02:00+00:00', self.hooks)

    def test_adoption_identity_cannot_silently_change(self):
        self.controller.tick('2026-11-08T00:01:00+00:00', self.hooks)
        changed = self.module.MaintenanceController(self.root / 'state', identity={'fixed': 201},
            initial_child={'old': True}, initial_tariff=self.tariff)
        with self.assertRaisesRegex(ValueError, 'identity'):
            changed.tick('2026-11-08T00:02:00+00:00', self.hooks)

    def test_four_maintenance_processes_refresh_and_spawn_at_most_once(self):
        # A process that did not acquire the exclusive owner cannot refresh.
        processes = [multiprocessing.get_context('fork').Process(target=race_tick, args=(str(self.root),)) for _ in range(4)]
        for process in processes: process.start()
        for process in processes: process.join(15); self.assertEqual(process.exitcode, 0)
        self.assertEqual(len(self.hooks.calls('refresh')), 1)
        self.assertEqual(self.hooks.calls('spawn'), [])
        events = list((self.root / 'state' / 'events').glob('*.json'))
        self.assertGreaterEqual(len(events), 1)

    def test_four_idle_maintenance_processes_launch_only_one_controller(self):
        processes = [multiprocessing.get_context('fork').Process(target=race_tick,
            args=(str(self.root), True)) for _ in range(4)]
        for process in processes: process.start()
        for process in processes: process.join(15); self.assertEqual(process.exitcode, 0)
        self.assertEqual(len(self.hooks.calls('refresh')), 1)
        self.assertEqual(len(self.hooks.calls('spawn')), 1)

    def test_owner_holds_entire_lifecycle_against_another_process(self):
        with self.controller.owner():
            process = multiprocessing.get_context('fork').Process(target=race_tick, args=(str(self.root),))
            process.start(); process.join(15)
            self.assertEqual(process.exitcode, 0)
            self.assertEqual(self.hooks.calls('refresh'), [])
        self.controller.tick('2026-11-08T00:20:00+00:00', self.hooks)
        self.assertEqual(len(self.hooks.calls('refresh')), 1)

    def test_refresh_backoff_never_exceeds_fifteen_minutes(self):
        self.hooks.fail_refresh = True
        stamp = datetime(2026, 11, 8, 0, 31, tzinfo=timezone.utc)
        delays = []
        for _ in range(7):
            result = self.controller.tick(stamp, self.hooks)
            next_stamp = datetime.fromisoformat(result['next_refresh_at'])
            delays.append(int((next_stamp - stamp).total_seconds()))
            stamp = next_stamp
        self.assertEqual(delays, [30, 60, 120, 240, 480, 900, 900])
        self.assertEqual(self.hooks.calls('spawn'), [])

    def test_preparation_cannot_silently_switch_price_proof_in_same_epoch(self):
        self.hooks.contract_enabled = False
        self.hooks.idle(); self.hooks.fail_prepare = True
        self.assertEqual(self.controller.tick('2026-11-08T00:31:00+00:00', self.hooks)['status'], 'prepare_blocked')
        self.hooks.fail_prepare = False
        self.hooks.proof_end = self.hooks.offpeak_end = '2026-11-08T06:00:00+00:00'
        result = self.controller.tick('2026-11-08T03:50:00+00:00', self.hooks)
        self.assertEqual(result['status'], 'waiting_preparation_identity')
        self.assertEqual(self.hooks.calls('spawn'), [])

    def test_latest_durable_state_cannot_change_behind_current_hash(self):
        self.controller.tick('2026-11-08T00:01:00+00:00', self.hooks)
        pointer = json.loads((self.root / 'state/current.json').read_bytes())
        event = Path(pointer['event']['path'])
        value = json.loads(event.read_bytes()); value['epoch'] = 90
        event.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError, 'reference changed'):
            self.controller.tick('2026-11-08T00:02:00+00:00', self.hooks)

    def test_post_get_clock_accepts_real_proof_completion_time(self):
        self.hooks.idle()
        original_refresh = self.hooks.refresh
        def refresh(now, refresh_id):
            proof = original_refresh(now, refresh_id)
            proof['valid_from'] = '2026-11-08T00:31:01+00:00'
            return proof
        self.hooks.refresh = refresh
        self.hooks.clock = lambda: '2026-11-08T00:31:02+00:00'
        result = self.controller.tick('2026-11-08T00:31:00+00:00', self.hooks)
        self.assertEqual(result['status'], 'started')
        self.assertEqual(result['last_tick_at'], '2026-11-08T00:31:02+00:00')

    def test_active_child_is_not_complete_even_when_no_unclaimed_work_remains(self):
        self.hooks.observation['remaining_work'] = False
        result = self.controller.tick('2026-11-08T00:20:00+00:00', self.hooks)
        self.assertEqual(result['status'], 'observing')
        self.assertEqual(len(self.hooks.calls('refresh')), 1)
        self.assertEqual(self.hooks.calls('spawn'), [])

    def test_default_refresh_precedes_full_case_horizon_cutoff(self):
        result = self.controller.tick('2026-11-08T00:09:00+00:00', self.hooks)
        self.assertEqual(result['status'], 'observing')
        self.assertEqual(len(self.hooks.calls('refresh')), 1)

    def test_retry_after_longer_than_local_cap_is_not_shortened(self):
        class RetryLater(OSError):
            retry_after_seconds = 1200
        def refresh(now, refresh_id):
            raise RetryLater('fixture provider wait')
        self.hooks.refresh = refresh
        result = self.controller.tick('2026-11-08T00:31:00+00:00', self.hooks)
        self.assertEqual(result['next_refresh_at'], '2026-11-08T00:51:00+00:00')

    def test_preparation_retry_respects_provider_hint(self):
        self.hooks.idle()
        class RetryLater(OSError):
            retry_after_seconds = 1200
        def prepare(now, epoch, tariff, previous_child):
            self.hooks.record('prepare', {'blocked': True})
            raise RetryLater('fixture account wait')
        self.hooks.prepare = prepare
        result = self.controller.tick('2026-11-08T00:31:00+00:00', self.hooks)
        self.assertEqual(result['next_check_at'], '2026-11-08T00:51:00+00:00')
        self.controller.tick('2026-11-08T00:32:00+00:00', self.hooks)
        self.assertEqual(len(self.hooks.calls('prepare')), 1)

    def test_failed_get_backoff_starts_at_real_completion_clock(self):
        self.hooks.fail_refresh = True
        self.hooks.clock = lambda: '2026-11-08T00:32:00+00:00'
        result = self.controller.tick('2026-11-08T00:31:00+00:00', self.hooks)
        self.assertEqual(result['next_refresh_at'], '2026-11-08T00:32:30+00:00')

    def test_failed_preparation_backoff_starts_at_real_completion_clock(self):
        self.hooks.idle(); self.hooks.fail_prepare = True
        clocks = iter(['2026-11-08T00:31:00+00:00', '2026-11-08T00:31:01+00:00', '2026-11-08T00:32:00+00:00'])
        self.hooks.clock = lambda: next(clocks)
        result = self.controller.tick('2026-11-08T00:31:00+00:00', self.hooks)
        self.assertEqual(result['next_prepare_at'], '2026-11-08T00:32:30+00:00')

    def test_pure_cash_wait_retires_expired_prepare_to_new_epoch_without_replay(self):
        self.hooks.idle(); self.hooks.fail_prepare = True
        self.controller.tick('2026-11-08T00:31:00+00:00', self.hooks)
        partial = self.hooks.root / 'partial-prepare-1.json'; original = partial.read_bytes()
        self.hooks.fail_prepare = False
        self.hooks.proof_end = self.hooks.offpeak_end = '2026-11-08T06:00:00+00:00'
        result = self.controller.tick('2026-11-08T03:50:00+00:00', self.hooks)
        self.assertEqual(result['status'], 'started')
        self.assertEqual(result['epoch'], 2)
        self.assertEqual(len(result['retired_preparations']), 1)
        self.assertEqual(result['retired_preparations'][0]['preparation']['epoch'], 1)
        self.assertEqual(partial.read_bytes(), original)
        self.assertEqual(len(self.hooks.calls('spawn')), 1)

    def test_existing_launch_intent_is_never_retired_when_price_expires(self):
        self.hooks.idle(); self.hooks.spawn_crash = True
        self.controller.tick('2026-11-08T00:31:00+00:00', self.hooks)
        self.hooks.proof_end = self.hooks.offpeak_end = '2026-11-08T06:00:00+00:00'
        result = self.controller.tick('2026-11-08T03:50:00+00:00', self.hooks)
        self.assertEqual(result['status'], 'launch_unknown')
        self.assertEqual(result.get('retired_preparations', []), [])
        self.assertEqual(len(self.hooks.calls('spawn')), 1)
        self.assertEqual(len(self.hooks.calls('refresh')), 1)

    def test_four_owners_retire_once_and_spawn_one_new_epoch(self):
        self.hooks.idle(); self.hooks.fail_prepare = True
        self.controller.tick('2026-11-08T00:31:00+00:00', self.hooks)
        processes = [multiprocessing.get_context('fork').Process(target=race_retire, args=(str(self.root),)) for _ in range(4)]
        for process in processes: process.start()
        for process in processes: process.join(15); self.assertEqual(process.exitcode, 0)
        self.hooks.proof_end = self.hooks.offpeak_end = '2026-11-08T06:00:00+00:00'
        state = self.controller.tick('2026-11-08T03:51:00+00:00', self.hooks)
        self.assertEqual(len(state.get('retired_preparations', [])), 1)
        self.assertEqual(len(self.hooks.calls('spawn')), 1)

    def delayed_observation_controller(self):
        tariff = dict(self.tariff, valid_until='2026-11-08T04:00:00+00:00',
            offpeak_until='2026-11-08T05:00:00+00:00')
        return self.module.MaintenanceController(self.root / 'delayed-state', identity={'fixed': 200},
            initial_child={'old': True}, initial_tariff=tariff)

    def test_completed_observation_current_valley_time_does_not_become_permanent_future(self):
        controller = self.delayed_observation_controller(); self.hooks.idle()
        self.hooks.observation['next_offpeak_at'] = '2026-11-08T01:56:23+00:00'
        self.hooks.clock = lambda: '2026-11-08T01:56:24+00:00'
        result = controller.tick('2026-11-08T01:56:11+00:00', self.hooks)
        self.assertEqual(result['status'], 'started')
        self.assertEqual(result['last_tick_at'], '2026-11-08T01:56:24+00:00')
        self.assertEqual(self.hooks.calls('refresh'), [])
        self.assertEqual(len(self.hooks.calls('spawn')), 1)
        self.hooks.clock = lambda: '2026-11-08T01:57:01+00:00'
        controller.tick('2026-11-08T01:57:00+00:00', self.hooks)
        self.assertEqual(len(self.hooks.calls('spawn')), 1)

    def test_observation_completion_still_waits_for_real_future_peak_boundary(self):
        controller = self.delayed_observation_controller(); self.hooks.idle()
        self.hooks.observation.update(next_offpeak_at='2026-11-08T02:00:00+00:00', admission_ready=False)
        self.hooks.clock = lambda: '2026-11-08T01:56:24+00:00'
        result = controller.tick('2026-11-08T01:56:11+00:00', self.hooks)
        self.assertEqual(result['status'], 'waiting_offpeak')
        self.assertEqual(result['next_check_at'], '2026-11-08T02:00:00+00:00')
        self.assertEqual(self.hooks.calls('prepare'), [])
        self.assertEqual(self.hooks.calls('spawn'), [])

    def test_observation_crossing_price_expiry_refreshes_before_preparing(self):
        controller = self.delayed_observation_controller(); self.hooks.idle()
        self.hooks.proof_end = self.hooks.offpeak_end = '2026-11-08T06:00:00+00:00'
        self.hooks.clock = lambda: '2026-11-08T04:00:01+00:00'
        result = controller.tick('2026-11-08T03:00:00+00:00', self.hooks)
        self.assertEqual(result['status'], 'started')
        self.assertEqual(len(self.hooks.calls('refresh')), 1)
        self.assertEqual(self.hooks.calls('prepare')[0]['tariff'], result['active_tariff']['reference'])

    def test_observation_crossing_full_case_window_does_not_shorten_required_horizon(self):
        controller = self.delayed_observation_controller(); self.hooks.idle()
        self.hooks.clock = lambda: '2026-11-08T04:39:00+00:00'
        self.hooks.proof_end = '2026-11-08T06:00:00+00:00'
        self.hooks.offpeak_end = '2026-11-08T05:00:00+00:00'
        result = controller.tick('2026-11-08T03:00:00+00:00', self.hooks)
        self.assertEqual(result['status'], 'waiting_tariff_horizon')
        self.assertEqual(self.hooks.calls('prepare'), [])
        self.assertEqual(self.hooks.calls('spawn'), [])


if __name__ == '__main__': unittest.main()
