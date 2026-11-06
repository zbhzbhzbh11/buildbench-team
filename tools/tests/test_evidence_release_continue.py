import copy
import importlib.util
import unittest

from tools import evidence_release_trial as release


class ReleaseContinuationTests(unittest.TestCase):
    def continuation(self):
        name = 'tools.evidence_release_continue'
        self.assertIsNotNone(importlib.util.find_spec(name), 'scoped continuation entrypoint is missing')
        return importlib.import_module(name)

    def test_only_the_fixed_tail_can_dispatch(self):
        continuation = self.continuation()
        rows = [{'case_id': case} for case in release.CASES]
        self.assertEqual(continuation.remaining_cases(rows), rows[1:])
        with self.assertRaises(release.prior.StageUncertain):
            continuation.remaining_cases(rows[::-1])

    def test_settled_opening_entries_are_preserved_and_counted_once(self):
        continuation = self.continuation()
        previous_arm, next_arm = release.CASES[:2]
        opening = {'schema': 'fixed', 'arms': {previous_arm: {'status': 'ended'}},
                   'intents': {'old': {'arm': previous_arm, 'status': 'settled', 'actual_cny': '0.15'}},
                   'halt_reason': None}
        live = copy.deepcopy(opening)
        live['arms'][next_arm] = {'status': 'ended'}
        live['intents']['new'] = {'arm': next_arm, 'status': 'settled', 'actual_cny': '0.10'}
        continuation.verify_prefix(opening, live)
        live['intents']['old']['actual_cny'] = '0'
        with self.assertRaisesRegex(release.prior.StageUncertain, 'opening_ledger_prefix_changed'):
            continuation.verify_prefix(opening, live)

    def test_arm_must_be_next_and_distinct_from_the_original_case(self):
        continuation = self.continuation()
        first, second, third = release.CASES[:3]
        self.assertEqual(continuation.expected_next_arm({first: {}}), second)
        self.assertEqual(continuation.expected_next_arm({first: {}, second: {}}), third)
        with self.assertRaisesRegex(release.prior.StageUncertain, 'arm_sequence_changed'):
            continuation.expected_next_arm({first: {}, third: {}})


if __name__ == '__main__':
    unittest.main()
