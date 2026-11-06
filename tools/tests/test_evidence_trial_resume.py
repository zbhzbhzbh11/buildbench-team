"""The continuation preserves the original ledger prefix and never reruns EEG H."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from tools.evidence_trial import StageUncertain, read, write
from tools.evidence_trial_resume import seed_ledger, recheck_eeg


class TrialResumeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[3])
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_seed_preserves_exact_prior_arms_and_intents(self):
        path = self.root / "new-ledger.json"
        prior = {"arms": {"eeg:H": {"status": "ended"}}, "intents": {"r1": {"status": "settled"}}}
        seed_ledger(path, prior)
        self.assertEqual(read(path), prior)
        current = {**prior, "arms": {**prior["arms"], "eeg:A": {"status": "ended"}}}
        write(path, current)
        seed_ledger(path, prior)
        self.assertEqual(read(path), current)
        current = read(path)
        current["intents"]["r1"]["status"] = "unknown"
        write(path, current)
        with self.assertRaisesRegex(StageUncertain, "prior_model_ledger_changed"):
            seed_ledger(path, prior)

    def test_model_stage_evidence_refuses_parent_only_or_missing_continuation_ledger(self):
        path = self.root / "model-proxy/trial-ledger.json"
        parent = {"arms": {}, "intents": {}}
        seed_ledger(path, parent, ("eeg:A", "eeg:D"))
        folder = self.root / "cases/eeg/A"
        write(folder / "agent-intent.json", {"arm": "A"})
        with self.assertRaises(StageUncertain):
            seed_ledger(path, parent, ("eeg:A", "eeg:D"))
        path.unlink()
        with self.assertRaises(StageUncertain):
            seed_ledger(path, parent, ("eeg:A", "eeg:D"))
        self.assertFalse(path.exists())
    def test_eeg_recheck_uses_only_bound_candidate_and_terminal_receipt(self):
        parent = {"old_attempt": "a" * 32, "old_receipt_sha256": "b" * 64,
                  "workspace": str(self.root / "old-workspace"),
                  "export": {"source_tree_sha256": "c" * 64}}
        row = {"case_id": "eeg", "validation": {"policy": "fixed"}}
        folder = self.root / "continuation" / "H"
        validate = Mock(return_value={"outcome": "success", "evidence": []})
        result = recheck_eeg({}, row, folder, parent, validate)
        self.assertEqual(result, recheck_eeg({}, row, folder, parent, validate))
        self.assertEqual(validate.call_count, 1)
        self.assertEqual(validate.call_args.args[3], parent["export"])
        self.assertEqual(validate.call_args.kwargs["workspace"], Path(parent["workspace"]))
        self.assertEqual(validate.call_args.kwargs["revalidation"], {
            "infrastructure_restored": True,
            "previous_attempts": [{"attempt_id": "a" * 32, "receipt_sha256": "b" * 64}]})
        with self.assertRaises(StageUncertain):
            recheck_eeg({}, row, folder, {**parent, "old_attempt": "d" * 32}, validate)
