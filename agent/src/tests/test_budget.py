from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path

from src.budget import BudgetError, CaseBudget, Ledger


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "ledger.json"

    def reserve(self, ledger, provider="luna", stage="smoke", **kwargs):
        return ledger.reserve(provider, stage, kwargs.get("input_bytes", 100), kwargs.get("max_output", 100),
                              kwargs.get("input_price", 1), kwargs.get("output_price", 2), "test CNY / million tokens")

    def test_restart_and_stage_switch_keep_unknown_attempt_and_cost(self):
        first = Ledger(self.path)
        attempt = self.reserve(first)
        first.settle(attempt, error="model_connection_error")
        second = Ledger(self.path)
        self.reserve(second, stage="case1")
        summary = second.summary()
        self.assertEqual(summary["attempts"], 2)
        self.assertEqual(summary["providers"]["luna"]["smoke"], 1)
        self.assertEqual(summary["providers"]["luna"]["case1"], 1)
        self.assertAlmostEqual(summary["cost_cny"], 0.001624)
        self.assertEqual(summary["known_cny"], 0)
        self.assertEqual(summary["unknown_attempts"], 2)

    def test_known_usage_replaces_reservation_once_including_cached_subsets(self):
        ledger = Ledger(self.path)
        attempt = self.reserve(ledger)
        ledger.settle(attempt, {"prompt_tokens": 10, "completion_tokens": 5,
                                "cached_tokens": 9, "reasoning_tokens": 3})
        summary = ledger.summary()
        self.assertAlmostEqual(summary["cost_cny"], 0.00002)
        self.assertEqual(summary["unknown_reserved_cny"], 0)
        self.assertEqual(summary["unknown_attempts"], 0)
        with self.assertRaises(BudgetError):
            ledger.settle(attempt, {"prompt_tokens": 10, "completion_tokens": 5})

    def test_partial_or_invalid_usage_is_conservative_unknown_not_zero(self):
        for usage in [None, {}, {"prompt_tokens": 1}, {"prompt_tokens": True, "completion_tokens": 2},
                      {"prompt_tokens": 2, "completion_tokens": -1}]:
            path = self.path.parent / ("ledger-" + str(len(list(self.path.parent.iterdir()))) + ".json")
            ledger = Ledger(path)
            attempt = self.reserve(ledger)
            ledger.settle(attempt, usage)
            self.assertAlmostEqual(ledger.summary()["cost_cny"], 0.000812)

    def test_smoke_case_and_hello_limits_count_failed_and_auxiliary_calls(self):
        ledger = Ledger(self.path)
        for stage, limit in [("smoke", 6), ("case1", 24), ("case2", 24)]:
            for _ in range(limit):
                self.reserve(ledger, provider='luna-case2' if stage=='case2' else 'luna', stage=stage)
            with self.assertRaises(BudgetError):
                self.reserve(ledger, provider='luna-case2' if stage=='case2' else 'luna', stage=stage)
        with self.assertRaises(BudgetError):
            self.reserve(ledger, stage="hello")
        self.assertEqual(ledger.summary()["attempts"], 54)

    def test_hello_consumes_provider_total_and_global_limit(self):
        ledger = Ledger(self.path, max_attempts=2)
        self.reserve(ledger, stage="hello")
        self.reserve(ledger, provider="ds", stage="hello")
        with self.assertRaises(BudgetError):
            self.reserve(Ledger(self.path), provider="lc", stage="hello")
        self.assertEqual(Ledger(self.path).summary()["attempts"], 2)

    def test_global_cny_and_provider_lower_limit_fail_before_recording(self):
        ledger = Ledger(self.path, max_cny=0.000812, provider_limits={"luna": 1})
        self.reserve(ledger)
        with self.assertRaises(BudgetError):
            self.reserve(ledger, provider="ds")
        with self.assertRaises(BudgetError):
            self.reserve(ledger)
        self.assertEqual(ledger.summary()["attempts"], 1)

    def test_cannot_raise_persisted_or_global_hard_caps(self):
        with self.assertRaises(ValueError):
            Ledger(self.path, max_cny=11)
        with self.assertRaises(ValueError):
            Ledger(self.path, max_attempts=91)
        with self.assertRaises(ValueError):
            Ledger(self.path, provider_limits={"luna": 31})
        Ledger(self.path, max_attempts=1)
        self.reserve(Ledger(self.path))
        with self.assertRaises(BudgetError):
            self.reserve(Ledger(self.path))

    def test_bad_stage_price_or_output_cannot_reserve(self):
        ledger = Ledger(self.path)
        for kwargs in [{"stage": "summary"}, {"input_bytes": True}, {"max_output": 16001},
                       {"input_price": float("nan")}, {"output_price": -1}]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.reserve(ledger, **kwargs)
        self.assertEqual(ledger.summary()["attempts"], 0)

    def test_concurrent_reservations_never_exceed_limit(self):
        ledger = Ledger(self.path, max_attempts=5)
        successes = []
        failures = []
        def reserve():
            try:
                successes.append(self.reserve(Ledger(self.path), stage="hello"))
            except BudgetError:
                failures.append(True)
        threads = [threading.Thread(target=reserve) for _ in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertLessEqual(len(successes), 5)
        self.assertEqual(len(successes) + len(failures), 20)
        self.assertEqual(ledger.summary()["attempts"], len(successes))
        self.assertEqual(len(set(successes)), len(successes))
        self.assertEqual(json.loads(self.path.read_text())["schema_version"], "1")

    def test_existing_lock_corrupt_file_and_link_fail_closed(self):
        ledger = Ledger(self.path)
        lock = self.path.with_name(self.path.name + ".lock")
        lock.write_text("stale process")
        with self.assertRaises(BudgetError):
            self.reserve(ledger)
        lock.unlink()
        self.path.write_text('{"broken":true}')
        with self.assertRaises(BudgetError):
            self.reserve(ledger)

    def test_error_persistence_drops_untrusted_exception_body(self):
        ledger = Ledger(self.path)
        attempt = self.reserve(ledger)
        ledger.settle(attempt, error=RuntimeError("Authorization Bearer secret-value"))
        self.assertNotIn("secret-value", self.path.read_text())

    def test_actual_over_reservation_is_charged_and_blocks_next_request(self):
        ledger = Ledger(self.path, max_cny=0.001)
        attempt = self.reserve(ledger)
        ledger.settle(attempt, {"prompt_tokens": 2000, "completion_tokens": 1000})
        self.assertEqual(ledger.summary()["cost_cny"], 0.004)
        with self.assertRaises(BudgetError):
            self.reserve(ledger)

    def test_provider_price_identity_cannot_silently_change(self):
        ledger = Ledger(self.path)
        self.reserve(ledger)
        with self.assertRaises(BudgetError):
            self.reserve(Ledger(self.path), input_price=2)

    def test_reaching_money_cap_blocks_even_zero_price_next_request(self):
        ledger = Ledger(self.path, max_cny=0.000812)
        self.reserve(ledger)
        with self.assertRaises(BudgetError):
            self.reserve(ledger, provider="free-provider", input_price=0, output_price=0)


class CaseBudgetTests(unittest.TestCase):
    def test_previews_and_cancel_unsent_do_not_consume_calls_or_refund_sent_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            wall,mono=[1000.0],[0.0]
            budget=CaseBudget(token_limit=1300,state_path=Path(directory)/'case.json',
                              clock=lambda:mono[0],wall_clock=lambda:wall[0])
            ledger=Ledger(Path(directory)/'ledger.json')
            for _ in range(3):
                self.assertFalse(budget.preview(1000,512)['fits'])
                self.assertTrue(ledger.preview('ds','case1',100,512,2,10,'fixed')['fits'])
            self.assertEqual(budget.calls,0)
            self.assertEqual(ledger.summary()['attempts'],0)
            local=budget.reserve(100,100)
            global_id=ledger.reserve('ds','case1',100,100,2,10,'fixed')
            budget.cancel_unsent(local)
            ledger.cancel_unsent(global_id)
            self.assertEqual(budget.calls,0)
            self.assertEqual(ledger.summary()['attempts'],0)
            sent=budget.reserve(100,100)
            budget.settle(sent,error='timeout')
            with self.assertRaises(BudgetError):
                budget.cancel_unsent(sent)
            wall[0]=1001.0
            restarted=CaseBudget(state_path=Path(directory)/'case.json',clock=lambda:mono[0],wall_clock=lambda:wall[0])
            self.assertEqual(restarted.summary()['unknown_reserved_tokens'],712)
            self.assertFalse(restarted.preview(100,100)['fits'])

    def test_known_tokens_replace_unknown_and_retry_reserves_separately(self):
        now = [0.0]
        budget = CaseBudget(token_limit=1300, clock=lambda: now[0])
        first = budget.reserve(100, 100)
        budget.settle(first, {"prompt_tokens": 100, "completion_tokens": 100})
        second = budget.reserve(100, 100)
        budget.settle(second, error="timeout")
        self.assertEqual(budget.summary()["charged_tokens"], 912)
        self.assertEqual(budget.summary()["attempts"], 2)
        with self.assertRaises(BudgetError):
            budget.reserve(100, 100)

    def test_case_time_includes_tools_and_blocks_after_deadline(self):
        now = [0.0]
        budget = CaseBudget(seconds=600, clock=lambda: now[0])
        now[0] = 599
        self.assertEqual(budget.remaining(), 1)
        now[0] = 600
        with self.assertRaises(BudgetError):
            budget.check()
        with self.assertRaises(BudgetError):
            budget.reserve(1, 1)

    def test_case_unknown_usage_remains_reserved_and_cannot_double_settle(self):
        budget = CaseBudget()
        attempt = budget.reserve(1, 1)
        budget.settle(attempt)
        self.assertEqual(budget.summary()["charged_tokens"], 514)
        with self.assertRaises(BudgetError):
            budget.settle(attempt, {"prompt_tokens": 1, "completion_tokens": 1})

    def test_restart_keeps_case_tokens_attempts_and_wall_deadline(self):
        with tempfile.TemporaryDirectory() as directory:
            now = [1000.0]
            mono = [0.0]
            path = Path(directory) / "case.json"
            budget = CaseBudget(seconds=600, state_path=path, clock=lambda: mono[0], wall_clock=lambda: now[0])
            budget.reserve(100, 100)
            now[0] = 1400
            restarted = CaseBudget(state_path=path, clock=lambda: mono[0], wall_clock=lambda: now[0])
            self.assertEqual(restarted.remaining(), 200)
            self.assertEqual(restarted.summary()["charged_tokens"], 712)
            self.assertEqual(restarted.summary()["attempts"], 1)
            now[0] = 1600
            with self.assertRaises(BudgetError):
                CaseBudget(state_path=path, clock=lambda: mono[0], wall_clock=lambda: now[0]).reserve(1, 1)

    def test_persistent_running_case_ignores_wall_adjustments_and_expires_at_monotonic_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            wall, mono = [1000.0], [10.0]
            path = Path(directory) / "case.json"
            budget = CaseBudget(state_path=path, clock=lambda: mono[0], wall_clock=lambda: wall[0])
            attempt = budget.reserve(100, 100)
            mono[0], wall[0] = 110, 900
            self.assertEqual(budget.remaining(), 500)
            budget.check()
            budget.settle(attempt, {"prompt_tokens": 10, "completion_tokens": 5})
            mono[0], wall[0] = 210, 10000
            budget.check()
            self.assertEqual(budget.summary()["remaining_seconds"], 400)
            self.assertEqual(budget.summary()["deadline"], 1600)
            self.assertEqual(budget.summary()["charged_tokens"], 15)
            mono[0], wall[0] = 610, 42
            self.assertEqual(budget.remaining(), 0)
            with self.assertRaisesRegex(BudgetError, "time_budget_exhausted"):
                budget.check()

    def test_restart_wall_rollback_is_rejected_without_resetting_state(self):
        with tempfile.TemporaryDirectory() as directory:
            wall, mono = [1000.0], [10.0]
            path = Path(directory) / "case.json"
            budget = CaseBudget(state_path=path, clock=lambda: mono[0], wall_clock=lambda: wall[0])
            attempt = budget.reserve(1, 1)
            mono[0] = 110
            budget.settle(attempt)
            original = path.read_bytes()
            self.assertEqual(json.loads(original)["last_seen"], 1100)
            wall[0], mono[0] = 1099, 1000
            with self.assertRaisesRegex(BudgetError, "case_clock_moved_backwards"):
                CaseBudget(state_path=path, clock=lambda: mono[0], wall_clock=lambda: wall[0])
            self.assertEqual(path.read_bytes(), original)

    def test_restart_anchors_remaining_time_to_original_persistent_deadline(self):
        with tempfile.TemporaryDirectory() as directory:
            wall, mono = [1000.0], [10.0]
            path = Path(directory) / "case.json"
            budget = CaseBudget(state_path=path, clock=lambda: mono[0], wall_clock=lambda: wall[0])
            budget.reserve(100, 100)
            wall[0], mono[0] = 1300, 500
            restarted = CaseBudget(state_path=path, clock=lambda: mono[0], wall_clock=lambda: wall[0])
            self.assertEqual(restarted.remaining(), 300)
            mono[0], wall[0] = 650, 9000
            self.assertEqual(restarted.remaining(), 150)
            self.assertEqual(restarted.summary()["charged_tokens"], 712)
            self.assertEqual(restarted.summary()["attempts"], 1)
            self.assertEqual(restarted.summary()["deadline"], 1600)

    def test_summary_cannot_mutate_in_memory_charges(self):
        budget = CaseBudget()
        budget.reserve(1, 1)
        summary = budget.summary()
        summary["records"][0]["charged_tokens"] = 0
        self.assertEqual(budget.summary()["charged_tokens"], 514)


if __name__ == "__main__":
    unittest.main()
