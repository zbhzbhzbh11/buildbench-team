import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from src.main import main
from src.offline_demo import BROKEN, FIXED
from src.llm_client import ModelConfig
from src.common import AgentError


class OfflineTests(unittest.TestCase):
    def execute(self, case_id="hello", block=BROKEN, failure="intentional Build-Bench demo failure"):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "input").mkdir()
            repo = root / "work" / "repo" / "input"
            repo.mkdir(parents=True)
            (root / "input" / "task.json").write_text(json.dumps({"case_id": case_id}))
            log = root / "input" / "initial-build.log"
            log.write_text(failure + "\nerror: Bad exit status from /tmp/rpm (%build)\n")
            original = "Name: synthetic\n%build\n" + block + "\n%install\necho retained\n"
            spec = repo / "buildbench-hello.spec"
            spec.write_text(original)
            env = {"BB_WORKSPACE": str(root), "BB_RUNTIME_ALLOW_NETWORK": "1", "BB_DEV_ALLOW_NETWORK": "1"}
            with patch.dict(os.environ, env, clear=True), patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("Network forbidden")), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(), 0)
            result = json.loads((root / "output" / "agent-result.json").read_text())
            report = json.loads(next((root / "output").glob("run-*/diagnosis.json")).read_text())
            self.assertEqual(report["model_attempts"], 0)
            self.assertEqual(log.read_text(), failure + "\nerror: Bad exit status from /tmp/rpm (%build)\n")
            return original, spec.read_text(), result, report

    def test_offline_repair_uses_transaction_and_no_network(self):
        original, actual, result, report = self.execute()
        self.assertEqual(actual, original.replace(BROKEN, FIXED))
        self.assertEqual(result["modified_paths"], ["input/buildbench-hello.spec"])
        self.assertEqual(report["outcome"], "candidate_unverified")

    def test_other_case_is_unchanged(self):
        original, actual, result, report = self.execute(case_id="other")
        self.assertEqual(original, actual)
        self.assertEqual(report["outcome"], "blocked")

    def test_ambiguous_or_missing_marker_is_unchanged(self):
        for block in (BROKEN * 2, "make\n"):
            with self.subTest(block=block):
                original, actual, result, report = self.execute(block=block)
                self.assertEqual(original, actual)
                self.assertEqual(result["modified_paths"], [])

    def test_missing_failure_evidence_is_unchanged(self):
        original, actual, result, report = self.execute(failure="different error")
        self.assertEqual(original, actual)
        self.assertEqual(report["outcome"], "blocked")

    def test_both_model_configuration_entrypoints_disabled(self):
        for factory in (ModelConfig.from_env, ModelConfig.from_runtime_env):
            with self.assertRaisesRegex(AgentError, "disabled"):
                factory()
