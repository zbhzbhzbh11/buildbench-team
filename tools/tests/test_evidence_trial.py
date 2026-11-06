"""Offline one-shot runner recovery and comparison boundary."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tools.evidence_trial import StageUncertain, check_local_routes, ordered_arms, stage_once, verdict


class TrialTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[3])
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)

    def test_arm_rotation_is_fixed_and_restarts_after_three_cases(self):
        self.assertEqual([ordered_arms(i) for i in range(5)],
                         ["HAD", "ADH", "DHA", "HAD", "ADH"])

    def test_interrupted_intent_never_calls_agent_or_build_twice(self):
        for name in ("agent", "build"):
            launch = Mock(side_effect=RuntimeError("lost response"))
            with self.assertRaisesRegex(RuntimeError, "lost response"):
                stage_once(self.root, name, {"arm": "D"}, launch)
            with self.assertRaises(StageUncertain):
                stage_once(self.root, name, {"arm": "D"}, launch)
            launch.assert_called_once_with()

    def test_completed_stage_only_observed_and_evidence_changes_stop(self):
        log = self.root / "console.log"
        log.write_bytes(b"frozen")
        import hashlib
        record = {"outcome": "failed", "evidence": [
            {"path": str(log), "sha256": hashlib.sha256(log.read_bytes()).hexdigest()}]}
        launch = Mock(return_value=record)
        self.assertEqual(stage_once(self.root, "build", {"arm": "D"}, launch), record)
        self.assertEqual(stage_once(self.root, "build", {"arm": "D"}, launch), record)
        launch.assert_called_once_with()
        with self.assertRaises(StageUncertain):
            stage_once(self.root, "build", {"arm": "A"}, launch)
        log.write_bytes(b"untrusted replacement")
        with self.assertRaises(StageUncertain):
            stage_once(self.root, "build", {"arm": "D"}, launch)

    def test_historical_route_without_fresh_candidate_adapter_fails_closed(self):
        config = {"validator": {}, "cases": [{"case_id": "fixture", "validation": {}}]}
        proof = b'{"case_id":"fixture","route_verified":true,"fresh_candidate_eligible":false}'
        with patch("tools.evidence_trial.verify_ref", return_value=self.root/"validator.py"), \
             patch("tools.evidence_trial.validator_env", return_value={}), \
             patch("tools.evidence_trial.subprocess.run", return_value=Mock(returncode=0, stdout=proof)):
            with self.assertRaises(StageUncertain):
                check_local_routes(config, self.root/"trial")
    def test_either_successful_control_and_failed_D_stops(self):
        self.assertEqual(verdict({"H": "success", "A": "failed", "D": "failed"}), "regression")
        self.assertEqual(verdict({"H": "failed", "A": "success", "D": "no_fix"}), "regression")
        self.assertEqual(verdict({"H": "blocked", "A": "success", "D": "blocked"}), "blocked")
        self.assertEqual(verdict({"H": "failed", "A": "failed", "D": "success"}), "complete")
        self.assertEqual(verdict({"H": "success", "D": "failed"}), "regression")
