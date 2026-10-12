from __future__ import annotations

import importlib.util
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'agent'))
from src.budget import Ledger
from src.common import BudgetError


class SharedLoopBudgetTests(unittest.TestCase):
    def setUp(self):
        path = ROOT / 'tools' / 'loop_budget.py'
        self.assertTrue(path.exists(), 'shared durable smoke budget adapter is missing')
        spec = importlib.util.spec_from_file_location('loop_budget_test_subject', path)
        self.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.m)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.identity = dict(loop_id='offline-loop', history_sha256='a' * 64,
            history_totals={'http': 90, 'builds': 10, 'cost_cny': '1.692838'},
            provider_identity='b' * 64, pricing_basis='frozen conservative ceiling')
        self.outer = self.m.SharedLoopBudget(self.root / 'shared.json', create=True, **self.identity)

    def adapter(self, generation='g1', max_calls=6):
        local = Ledger(self.root / (generation + '.json'), max_cny=3,
            max_attempts=max_calls, provider_limits={'deepseek': max_calls})
        return self.m.SmokeLedgerAdapter(self.outer, local, generation)

    def reserve(self, adapter, input_bytes=100, output=20):
        return adapter.reserve('deepseek', 'smoke', input_bytes, output, 2, 8,
            'frozen conservative ceiling')

    def sent(self, adapter, ident):
        adapter.mark_sent(ident, body_sha256='c' * 64, input_bytes=100)

    def test_generations_and_restarts_share_totals_without_spending_history(self):
        one = self.adapter()
        ident = self.reserve(one); self.sent(one, ident)
        one.settle(ident, {'input_tokens': 10, 'output_tokens': 5})
        reopened = self.m.SharedLoopBudget(self.root / 'shared.json', **self.identity)
        two = self.m.SmokeLedgerAdapter(reopened,
            Ledger(self.root / 'g2.json', 3, 6, {'deepseek': 6}), 'g2')
        ident = self.reserve(two); self.sent(two, ident)
        two.settle(ident, {'prompt_tokens': 20, 'completion_tokens': 10})
        summary = two.summary()
        self.assertEqual(summary['attempts'], 2)
        self.assertEqual(summary['actual_http'], 2)
        self.assertEqual(summary['providers']['deepseek']['smoke'], 1)
        self.assertEqual(summary['providers']['deepseek']['attempts'], 2)
        self.assertAlmostEqual(summary['cost_cny'], .000180)
        self.assertEqual(summary['history_totals']['http'], 90)
        self.assertEqual(summary['history_plus_loop']['http'], 92)

    def test_unsent_cancel_is_not_http_and_remains_auditable(self):
        adapter = self.adapter(); ident = self.reserve(adapter)
        self.assertEqual(adapter.summary()['actual_http'], 0)
        adapter.cancel_unsent(ident)
        self.assertEqual(adapter.summary()['attempts'], 0)
        self.assertEqual(adapter.local.summary()['attempts'], 0)
        self.assertEqual(self.outer.summary()['records'][0]['accounting'], 'cancelled')

    def test_connection_error_and_timeout_preserve_unknown_usage_reservation(self):
        adapter = self.adapter()
        for error in ('model_connection_error', 'timeout'):
            ident = self.reserve(adapter); self.sent(adapter, ident)
            adapter.settle(ident, error=error)
        summary = adapter.summary()
        self.assertEqual(summary['actual_http'], 2)
        self.assertEqual(summary['unknown_attempts'], 2)
        self.assertAlmostEqual(summary['unknown_reserved_cny'], .002768)
        self.assertEqual([r['error'] for r in summary['records']], ['model_connection_error', 'timeout'])

    def test_sent_request_cannot_be_cancelled_or_settled_twice(self):
        adapter = self.adapter(); ident = self.reserve(adapter); self.sent(adapter, ident)
        with self.assertRaises(BudgetError): adapter.cancel_unsent(ident)
        adapter.settle(ident, {'input_tokens': 1, 'output_tokens': 1})
        with self.assertRaises(BudgetError): adapter.settle(ident, {'input_tokens': 1, 'output_tokens': 1})
        self.assertEqual(adapter.summary()['actual_http'], 1)

    def test_single_attempt_cannot_exceed_six_but_next_generation_can_continue(self):
        one = self.adapter()
        for _ in range(6):
            ident = self.reserve(one); self.sent(one, ident)
            one.settle(ident, {'input_tokens': 1, 'output_tokens': 1})
        with self.assertRaises(BudgetError): self.reserve(one)
        two = self.adapter('g2')
        self.assertTrue(two.preview('deepseek', 'smoke', 100, 20, 2, 8,
            'frozen conservative ceiling')['fits'])
        self.assertEqual(two.summary()['providers']['deepseek']['smoke'], 0)

    def test_total_sixty_blocks_new_generation_even_with_fresh_local_ledger(self):
        for index in range(10):
            adapter = self.adapter('g' + str(index))
            for _ in range(6):
                ident = self.reserve(adapter); self.sent(adapter, ident)
                adapter.settle(ident, {'input_tokens': 1, 'output_tokens': 1})
        fresh = self.adapter('next')
        self.assertEqual(fresh.summary()['attempts'], 60)
        self.assertEqual(fresh.summary()['history_plus_loop']['http'], 150)
        self.assertFalse(fresh.preview('deepseek', 'smoke', 100, 20, 2, 8,
            'frozen conservative ceiling')['fits'])
        with self.assertRaises(BudgetError): self.reserve(fresh)

    def test_planner_combined_finish_preview_checks_shared_cost_without_reserving(self):
        outer = self.m.SharedLoopBudget(self.root / 'tight.json', create=True,
            max_cny='.002', **self.identity)
        adapter = self.m.SmokeLedgerAdapter(outer,
            Ledger(self.root / 'tight-local.json', 3, 6, {'deepseek': 6}), 'tight')
        # One actual request reserves .001384. Two serialized normal+finish
        # requests need .002768: bytes 100+100+512, outputs 20+20.
        self.assertTrue(adapter.preview('deepseek', 'smoke', 100, 20, 2, 8,
            'frozen conservative ceiling')['fits'])
        self.assertFalse(adapter.preview('deepseek', 'smoke', 712, 40, 2, 8,
            'frozen conservative ceiling')['fits'])
        self.assertEqual(adapter.summary()['attempts'], 0)
        self.assertEqual(adapter.local.summary()['attempts'], 0)

    def test_reopen_cannot_reset_caps_history_profile_or_price(self):
        for changed in ({'history_sha256': 'd' * 64}, {'provider_identity': 'e' * 64},
                {'history_totals': {'http': 84, 'builds': 10, 'cost_cny': '1.586818'}},
                {'pricing_basis': 'other'}, {'loop_id': 'other'}):
            with self.subTest(changed=changed), self.assertRaises(BudgetError):
                self.m.SharedLoopBudget(self.root / 'shared.json', **dict(self.identity, **changed))
        with self.assertRaises(BudgetError):
            self.m.SharedLoopBudget(self.root / 'shared.json', max_http=59, **self.identity)
        with self.assertRaises(BudgetError):
            self.m.SharedLoopBudget(self.root / 'shared.json', create=True, **self.identity)
        adapter = self.adapter()
        with self.assertRaises(BudgetError):
            adapter.reserve('deepseek', 'smoke', 100, 20, 1, 8, 'frozen conservative ceiling')
        self.assertEqual(adapter.summary()['attempts'], 0)

    def test_missing_or_locked_or_corrupt_state_fails_closed(self):
        with self.assertRaises(BudgetError):
            self.m.SharedLoopBudget(self.root / 'absent.json', **self.identity)
        lock = self.root / 'shared.json.lock'; lock.write_text('abandoned')
        with self.assertRaises(BudgetError): self.outer.summary()
        self.assertEqual(lock.read_text(), 'abandoned')
        lock.unlink()
        (self.root / 'shared.json').write_text('{"kind":1,"kind":2}')
        with self.assertRaises(BudgetError): self.outer.summary()

    def test_unsettled_request_stops_other_generation_and_restart(self):
        one = self.adapter(); ident = self.reserve(one); self.sent(one, ident)
        with self.assertRaises(BudgetError): self.adapter('g2')
        reopened = self.m.SmokeLedgerAdapter(self.outer, one.local, 'g1')
        with self.assertRaises(BudgetError): self.reserve(reopened)
        reopened.settle(ident, error='timeout')
        self.assertTrue(self.adapter('g2').preview('deepseek', 'smoke', 100, 20, 2, 8,
            'frozen conservative ceiling')['fits'])

    def test_generation_cannot_change_ledger_path_or_attach_unrelated_local_records(self):
        one = self.adapter()
        with self.assertRaises(BudgetError):
            self.m.SmokeLedgerAdapter(self.outer,
                Ledger(self.root / 'other.json', 3, 6, {'deepseek': 6}), 'g1')
        other = Ledger(self.root / 'unrelated.json', 3, 6, {'deepseek': 6})
        other.reserve('deepseek', 'smoke', 100, 20, 2, 8, 'frozen conservative ceiling')
        with self.assertRaises(BudgetError): self.m.SmokeLedgerAdapter(self.outer, other, 'g2')
        self.assertEqual(self.outer.summary()['attempts'], 0)

    def test_actual_request_hash_and_length_are_bound_before_open(self):
        adapter = self.adapter(); ident = self.reserve(adapter)
        with self.assertRaises(BudgetError):
            adapter.mark_sent(ident, body_sha256='c' * 64, input_bytes=101)
        with self.assertRaises(ValueError):
            adapter.mark_sent(ident, body_sha256='not a hash', input_bytes=100)
        self.sent(adapter, ident)
        record = adapter.summary()['records'][0]
        self.assertEqual(record['body_sha256'], 'c' * 64)
        self.assertEqual(record['local_id'], ident)
        self.assertEqual(record['generation'], 'g1')

    def test_local_tampering_is_not_hidden_by_outer_summary(self):
        adapter = self.adapter(); ident = self.reserve(adapter); self.sent(adapter, ident)
        adapter.settle(ident, {'input_tokens': 10, 'output_tokens': 5})
        data = json.loads((self.root / 'g1.json').read_text())
        data['records'] = []
        (self.root / 'g1.json').write_text(json.dumps(data))
        with self.assertRaises(BudgetError): adapter.summary()
        with self.assertRaises(BudgetError): self.adapter('g2')

    def test_crash_between_two_durable_writes_cannot_refund_or_allow_new_sends(self):
        adapter = self.adapter()
        write = self.outer.store.write

        def fail_after_local_reservation(state):
            if state['records'] and state['records'][-1]['local_id'] is not None:
                raise BudgetError('offline_simulated_write_failure')
            write(state)

        with patch.object(self.outer.store, 'write', side_effect=fail_after_local_reservation):
            with self.assertRaises(BudgetError): self.reserve(adapter)
        durable = json.loads((self.root / 'shared.json').read_text())
        self.assertEqual(len(durable['records']), 1)
        self.assertFalse(durable['records'][0]['sent'])
        self.assertEqual(durable['records'][0]['charged_cny'], '0.001384')
        self.assertEqual(adapter.local.summary()['attempts'], 1)
        with self.assertRaises(BudgetError):
            self.m.SharedLoopBudget(self.root / 'shared.json', **self.identity)
        with self.assertRaises(BudgetError): self.adapter('other')

    def test_usage_charge_over_reservation_stops_next_request_without_losing_charge(self):
        outer = self.m.SharedLoopBudget(self.root / 'over.json', create=True,
            max_cny='.002', **self.identity)
        adapter = self.m.SmokeLedgerAdapter(outer,
            Ledger(self.root / 'over-local.json', 3, 6, {'deepseek': 6}), 'g1')
        ident = self.reserve(adapter); self.sent(adapter, ident)
        adapter.settle(ident, {'input_tokens': 1000, 'output_tokens': 1000})
        self.assertAlmostEqual(adapter.summary()['cost_cny'], .010)
        self.assertTrue(adapter.summary()['budget_exhausted'])
        with self.assertRaises(BudgetError): self.reserve(adapter)

    def test_actual_provider_controller_wire_after_old_generation_still_reads_edits_finishes(self):
        from src.budget import CaseBudget
        from src.case_loader import Workspace
        from src.controller import run
        from src.providers import Provider
        from src.runtime_config import PROFILES
        from src.tests.test_runtime import RuntimeTests
        from src.tool_registry import specs
        old = self.adapter('old')
        for _ in range(6):
            ident = self.reserve(old); self.sent(old, ident)
            old.settle(ident, {'input_tokens': 1, 'output_tokens': 1})
        fixture = RuntimeTests(methodName='runTest'); fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        adapter = self.adapter('new')
        actions = iter([{'action': 'read_file', 'path': 'input/main.c'},
            RuntimeTests.edit([{'content': 'int value = 1;'}]),
            {'action': 'finish', 'message': 'Edited source; target unverified.'}])
        bodies = []

        class OfflineOpener:
            def open(self, request, timeout):
                body = request.data
                adapter.mark_sent(body_sha256=hashlib.sha256(body).hexdigest(), input_bytes=len(body))
                bodies.append(body)
                action = next(actions)
                return io.BytesIO(json.dumps({'status': 'completed',
                    'usage': {'input_tokens': 30, 'output_tokens': 20}, 'output': [{
                        'type': 'function_call', 'call_id': 'native_' + str(len(bodies)),
                        'name': action['action'], 'arguments': json.dumps({k: v for k, v in action.items()
                            if k != 'action'})}]}).encode())

        base, model, protocol, mode, _, parameters = PROFILES['deepseek']
        provider = Provider(base, 'offline-key', model, provider_id='deepseek', protocol=protocol,
            mode=mode, parameters=parameters, tool_specs=specs())
        provider.opener = OfflineOpener()
        report = run(Workspace.load(fixture.root, development=False), provider, adapter, CaseBudget(max_calls=6),
            fixture.output, stage='smoke', input_price=2, output_price=8,
            pricing_basis='frozen conservative ceiling', max_attempts=6)
        self.assertEqual(fixture.file.read_bytes(), b'int value = 2;\n')
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(adapter.summary()['actual_http'], 9)
        self.assertEqual(adapter.local.summary()['attempts'], 3)
        self.assertEqual([item['global_record_id'] for item in report['requests']],
            [item['local_id'] for item in adapter.summary()['records'] if item['generation'] == 'new'])
        self.assertEqual([item['body_sha256'] for item in adapter.summary()['records'] if item['generation'] == 'new'],
            [hashlib.sha256(body).hexdigest() for body in bodies])
        history = json.loads((fixture.output / 'history.json').read_text())
        self.assertEqual([item['name'] for item in history if item.get('type') == 'function_call'],
            ['read_file', 'apply_edits', 'finish'])


if __name__ == '__main__':
    unittest.main()
