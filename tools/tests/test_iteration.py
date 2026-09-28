from __future__ import annotations

import copy
import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from tools.iteration_controller import IterationController, LedgerBudget, LoopConfig
from tools.build_backend import DockerDebianBackend, copy_tree
from src.build_feedback import normalize
from src.common import AgentError, BudgetError, digest, json_bytes, write_json
from src.evidence import EvidenceStore
from src.context_builder import compose
from src.case_loader import prepare
from src.repair_controller import RunLog, run
from src.common import Budget
from src.knowledge_context import select
from src.llm_client import ModelResponse
from src.policy_guard import inventory
from src.repair_state import known_failed, refresh_findings, tree_digest, validate

INITIAL = "calc.py:2: error: missing first\n"
LATEST = "calc.py:2: error: missing second\n"


class LoopConfigTests(unittest.TestCase):
    def test_default_budget_is_two_million_with_other_limits_unchanged(self):
        with patch.dict("os.environ", {}, clear=True):
            config = LoopConfig.from_env()
        self.assertEqual(config.token_limit, 2000000)
        self.assertEqual(config.max_calls, 30)
        self.assertEqual(config.max_rounds, 3)
        self.assertEqual(config.total_seconds, 4800)

    def test_explicit_lower_budget_is_preserved(self):
        with patch.dict("os.environ", {"BB_DEV_LOOP_MODEL_TOKEN_BUDGET": "1000000"}, clear=True):
            self.assertEqual(LoopConfig.from_env().token_limit, 1000000)

    def test_budget_above_two_million_is_rejected(self):
        with self.assertRaises(AgentError):
            LoopConfig(token_limit=2000001).validate()
        with patch.dict("os.environ", {"BB_DEV_LOOP_MODEL_TOKEN_BUDGET": "2000001"}, clear=True):
            with self.assertRaises(AgentError):
                LoopConfig.from_env()


class FakeBackend:
    """Always marked synthetic; never establishes real build success."""
    backend_id = "unit-test"
    validation_kind = "synthetic"

    def __init__(self, outcomes=None):
        self.outcomes = outcomes or ["failed", "succeeded"]
        self.submissions = []
        self.saved = None
        self.query_result = None

    def preflight(self):
        return {"backend_id": self.backend_id, "target_arch": "amd64", "image_id": "synthetic"}

    def submit(self, request, source, directory, timeout):
        self.submissions.append(request)
        status = self.outcomes[min(request["round_index"], len(self.outcomes) - 1)]
        text = INITIAL if request["round_index"] == 0 else LATEST
        (directory / "build.log").write_text(text)
        result = DockerDebianBackend.base_result(request, status, 0 if status == "succeeded" else 1, status != "pending")
        result["validation_kind"] = "synthetic"
        if status == "succeeded":
            result.update(artifacts=[{"path": "package.deb", "sha256": "0" * 64, "architecture": "amd64"}], artifacts_checked=True)
        if status == "timeout":
            result["log_complete"] = False
        self.saved = (request, directory, result)
        write_json(directory / "build-result.json", result)
        return result

    def query(self, request, directory):
        return self.query_result or json.loads((directory / "build-result.json").read_text())


class FakeProvider:
    def __init__(self, budget, captures, responses=None):
        self.budget, self.captures, self.responses = budget, captures, responses

    def complete(self, request):
        self.budget.reserve(len(json_bytes(request.data)), 32)
        self.captures.append(copy.deepcopy(request.data))
        if self.responses:
            return ModelResponse(self.responses(request.data), "synthetic", None, 1, 1)
        source = next(e for e in request.data["evidence"] if e.get("path") == "calc.py")
        text = source["text"]
        old = next(line.strip() for line in text.splitlines() if "return " in line)
        new = "return a + b" if "a - b" in old else old + " + 1"
        data = {"action": "edit_plan", "summary": "Synthetic candidate", "evidence_ids": [source["id"]],
                "hypotheses": [], "requests": [], "checks": ["policy"], "edits": [{"path": "calc.py",
                "before_sha256": source["file_sha256"], "old_text": old, "new_text": new}]}
        return ModelResponse(data, "synthetic", None, 1, 1)


class LoopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "calc.py").write_text("def total(a, b):\n    return a - b\n")
        self.log = self.root / "failure.log"
        self.log.write_text(INITIAL)
        self.captures = []
        self.backend = FakeBackend()

    def engine(self, config=None, backend=None, responses=None):
        return IterationController(self.root / "run", backend or self.backend,
            lambda budget, logger: FakeProvider(budget, self.captures, responses), config)

    def execute(self, engine=None):
        return (engine or self.engine()).execute(self.source, self.log, {"case_id": "synthetic-case"})

    def test_first_round_success_stops_and_is_not_real(self):
        report = self.execute()
        self.assertEqual(report["outcome"], "synthetic_success")
        self.assertEqual(report["round_count"], 1)
        self.assertEqual(len(self.backend.submissions), 2)  # baseline + one candidate
        self.assertEqual(len(self.captures), 1)
        self.assertFalse(report["official_score"])

    def test_failure_then_success_carries_exact_changes_and_latest_log(self):
        self.backend.outcomes = ["failed", "failed", "succeeded"]
        report = self.execute()
        self.assertEqual(report["round_count"], 2)
        second = self.captures[1]
        self.assertEqual(second["build_feedback"]["primary_error"], LATEST.strip())
        history = second["repair_history"][0]
        self.assertEqual(history["changes"][0]["old_text"], "return a - b")
        self.assertEqual(history["changes"][0]["new_text"], "return a + b")
        current = next(e for e in second["evidence"] if e.get("path") == "calc.py")
        self.assertIn("return a + b", current["text"])
        self.assertTrue(current["id"].startswith("R2E"))
        self.assertNotEqual(self.captures[0]["evidence"][0]["id"], second["evidence"][0]["id"])

    def test_all_fail_stop_exactly_at_limit(self):
        self.backend.outcomes = ["failed"]
        report = self.execute()
        self.assertEqual(report["outcome"], "limit_reached")
        self.assertEqual(report["round_count"], 3)
        self.assertEqual(len(self.backend.submissions), 4)
        self.assertEqual(len(report["repair_history"]), 3)

    def test_budget_cannot_reset_next_round(self):
        self.backend.outcomes = ["failed"]
        report = self.execute(self.engine(LoopConfig(max_calls=1)))
        self.assertEqual(report["usage"]["calls"], 1)
        self.assertEqual(len(self.captures), 1)
        self.assertIn("budget", report["reason"])

    def test_two_million_is_shared_across_rounds_not_reset(self):
        engine = self.engine()
        engine.initialize(self.source, self.log, {"case_id": "synthetic-case"})
        with patch.dict("os.environ", {"BB_DEV_MODEL_TOKEN_BUDGET": "2000000"}, clear=True):
            LedgerBudget(engine, 1).reserve(1900000, 0)
            with self.assertRaisesRegex(BudgetError, "global_model_budget_exhausted"):
                LedgerBudget(engine, 2).reserve(100000, 0)
        self.assertEqual(engine.state["usage"]["tokens"], 1900512)
        self.assertEqual(engine.state["usage"]["calls"], 1)

    def test_timeout_not_negative_edit_evidence(self):
        self.backend.outcomes = ["failed", "timeout"]
        report = self.execute()
        self.assertEqual(report["outcome"], "timeout")
        self.assertEqual(report["repair_history"][0]["validation"]["status"], "timeout")
        self.assertEqual(len(self.captures), 1)

    def test_environment_error_does_not_loop(self):
        self.backend.outcomes = ["failed", "infrastructure_error"]
        self.assertEqual(self.execute()["outcome"], "infrastructure_error")
        self.assertEqual(len(self.captures), 1)

    def test_pending_job_resume_queries_without_resubmission(self):
        self.backend.outcomes = ["failed", "pending"]
        report = self.execute()
        self.assertEqual(report["outcome"], "validation_pending")
        request, directory, result = self.backend.saved
        resumed = {**result, "status": "succeeded", "terminal": True, "exit_code": 0,
                   "log_complete": True, "artifacts_checked": True,
                   "artifacts": [{"path": "package.deb", "sha256": "0" * 64, "architecture": "amd64"}]}
        self.backend.query_result = resumed
        report = self.engine().execute(resume=True)
        self.assertEqual(report["outcome"], "synthetic_success")
        self.assertEqual(len(self.backend.submissions), 2)

    def test_unknown_pending_job_stays_pending(self):
        self.backend.outcomes = ["failed", "pending"]
        self.execute()
        self.assertEqual(self.engine().execute(resume=True)["outcome"], "validation_pending")
        self.assertEqual(len(self.backend.submissions), 2)

    def test_resume_at_committed_iteration_boundary(self):
        self.backend.outcomes = ["failed", "failed", "succeeded"]
        engine = self.engine()
        accept = engine.accept_build
        def interrupted(result):
            report = accept(result)
            if engine.state["round_index"] == 1:
                raise KeyboardInterrupt("synthetic crash at committed boundary")
            return report
        with patch.object(engine, "accept_build", side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):
                self.execute(engine)
        report = self.engine().execute(resume=True)
        self.assertEqual(report["outcome"], "synthetic_success")
        self.assertEqual(report["round_count"], 2)
        self.assertEqual(len(self.backend.submissions), 3)
        self.assertEqual(len(self.captures), 2)
        self.assertEqual(len(self.captures[1]["repair_history"]), 1)

    def test_result_source_mismatch_never_succeeds(self):
        class Spoof(FakeBackend):
            def submit(self, *args):
                result = super().submit(*args)
                if args[0]["round_index"]:
                    result["candidate_sha256"] = "f" * 64
                return result
        report = self.execute(self.engine(backend=Spoof()))
        self.assertNotIn(report["outcome"], {"verified_success", "synthetic_success"})
        self.assertIn("binding mismatch", report["reason"])

    def test_synthetic_backend_cannot_claim_real_success(self):
        class Spoof(FakeBackend):
            def submit(self, *args):
                result = super().submit(*args)
                result["validation_kind"] = "real"
                return result
        self.assertEqual(self.execute(self.engine(backend=Spoof()))["outcome"], "validation_pending")

    def test_baseline_already_passes_not_repair_success(self):
        self.backend.outcomes = ["succeeded"]
        self.assertEqual(self.execute()["outcome"], "baseline_already_passes")
        self.assertEqual(self.captures, [])

    def test_baseline_mismatch_stops_before_model(self):
        self.log.write_text("error: unrelated baseline\n")
        self.assertEqual(self.execute()["outcome"], "baseline_mismatch")
        self.assertEqual(self.captures, [])

    def test_original_source_and_failure_log_unchanged(self):
        before = inventory(self.source)
        self.execute()
        self.assertEqual(inventory(self.source), before)
        self.assertEqual(self.log.read_text(), INITIAL)

    def test_no_candidate_stops_without_build(self):
        def diagnosis(data):
            return {"action": "diagnosis", "summary": "Unknown", "evidence_ids": [data["evidence"][0]["id"]],
                    "hypotheses": [], "requests": [], "edits": [], "checks": []}
        self.assertEqual(self.execute(self.engine(responses=diagnosis))["outcome"], "no_candidate")
        self.assertEqual(len(self.backend.submissions), 1)

    def test_final_snapshot_is_exact_candidate(self):
        report = self.execute()
        exported = self.root / "run" / "final" / "source"
        self.assertEqual(tree_digest(inventory(exported)), report["source_sha256"])
        self.assertFalse(any(p.suffix == ".deb" for p in exported.rglob("*")))

    def test_cumulative_scope_limit(self):
        self.assertEqual(self.execute(self.engine(LoopConfig(max_lines=1)))["outcome"], "agent_error")
        self.assertEqual(len(self.backend.submissions), 1)

    def test_expired_global_deadline_stops_on_resume(self):
        self.backend.outcomes = ["failed", "pending"]
        self.execute()
        state_file = self.root / "run" / "state.json"
        state = json.loads(state_file.read_text())
        state["deadline"] = 0
        write_json(state_file, state)
        self.assertEqual(self.engine().execute(resume=True)["outcome"], "budget_exhausted")

    def failed_context(self):
        self.backend.outcomes = ["failed"]
        engine = self.engine()
        self.execute(engine)
        return engine, engine.context(4)

    def test_same_candidate_rejected_then_different_candidate_allowed(self):
        engine, context = self.failed_context()
        for h in context["repair_history"]:
            h["validation"]["validation_kind"] = "real"
        workspace = prepare(engine.selected(), Path(context["build_feedback"]["log_path"]), self.root / "extra-workspace")
        workspace.repair_state = context
        captures = []
        def respond(data):
            e = next(e for e in data["evidence"] if e.get("path") == "calc.py")
            old = next(line.strip() for line in e["text"].splitlines() if "return " in line)
            return {"action": "edit_plan", "summary": "New proposal", "evidence_ids": [e["id"]],
                    "hypotheses": [], "requests": [], "checks": [], "edits": [{"path": "calc.py",
                    "before_sha256": e["file_sha256"], "old_text": old,
                    "new_text": "return a + b + 1" if len(captures) == 1 else "return a + b + 2"}]}
        logger = RunLog(workspace.output_run())
        report = run(workspace, "repair", FakeProvider(Budget(), captures, respond), Budget(), logger)
        self.assertEqual(report["outcome"], "candidate_unverified")
        self.assertIn("already failed", captures[1]["feedback"][-1]["edit_rejected"])
        self.assertIn("return a + b + 2", (workspace.repo / "calc.py").read_text())

    def test_unknown_feedback_field_rejected(self):
        engine, context = self.failed_context()
        context["build_feedback"]["pretend_success"] = True
        with self.assertRaises(AgentError):
            validate(context)

    def test_wrong_log_binding_rejected(self):
        engine, context = self.failed_context()
        workspace = prepare(engine.selected(), self.log, self.root / "extra-workspace")
        workspace.repair_state = context
        with self.assertRaises(AgentError):
            compose(workspace, EvidenceStore(4))

    def test_wrong_current_source_binding_rejected(self):
        engine, context = self.failed_context()
        workspace = prepare(self.source, Path(context["build_feedback"]["log_path"]), self.root / "extra-workspace")
        workspace.repair_state = context
        with self.assertRaises(AgentError):
            compose(workspace, EvidenceStore(4))

    def test_large_edits_are_explicit_excerpts_not_lost_history(self):
        engine, context = self.failed_context()
        context["repair_history"][0]["changes"][0]["new_text"] = "x" * 10000
        workspace = prepare(engine.selected(), Path(context["build_feedback"]["log_path"]), self.root / "extra-workspace")
        workspace.repair_state = context
        slots, _ = compose(workspace, EvidenceStore(4))
        change = slots["repair_history"][0]["changes"][0]
        self.assertTrue(change["excerpt_only"])
        self.assertEqual(len(change["new_text"]), 500)
        self.assertEqual(len(context["repair_history"][0]["changes"][0]["new_text"]), 10000)

    def test_candidate_tampering_during_build_never_succeeds(self):
        class Tamper(FakeBackend):
            def submit(self, request, source, *args):
                result = super().submit(request, source, *args)
                if request["round_index"]:
                    (source / "calc.py").write_text("tampered")
                return result
        report = self.execute(self.engine(backend=Tamper()))
        self.assertEqual(report["outcome"], "validation_pending")
        self.assertIn("changed during validation", report["reason"])

    def test_run_path_cannot_be_inside_source(self):
        engine = IterationController(self.source / "run", self.backend)
        with self.assertRaises(AgentError):
            self.execute(engine)
        self.assertFalse((self.source / "run").exists())

    def test_corrupt_resume_does_not_overwrite_state(self):
        self.backend.outcomes = ["failed", "pending"]
        self.execute()
        path = self.root / "run" / "state.json"
        data = json.loads(path.read_text())
        data["usage"]["calls"] = -1
        write_json(path, data)
        before = path.read_bytes()
        with self.assertRaises(AgentError):
            self.engine().execute(resume=True)
        self.assertEqual(path.read_bytes(), before)

    def test_case_target_mismatch_prevents_run(self):
        engine = self.engine()
        with self.assertRaises(AgentError):
            engine.execute(self.source, self.log, {"platform": {"target_arch": "aarch64"}})
        self.assertEqual(self.captures, [])

    def test_configured_credential_in_input_refused(self):
        with patch.dict("os.environ", {"BB_DEV_MODEL_API_KEY": "synthetic-secret-value"}):
            (self.source / "calc.py").write_text("synthetic-secret-value")
            with self.assertRaises(AgentError):
                self.execute()
        self.assertFalse((self.root / "run").exists())


class DataTests(unittest.TestCase):
    def test_scoped_evidence_and_stale_refs(self):
        one, two = EvidenceStore(1), EvidenceStore(2)
        first = one.add({"kind": "source", "path": "a"})
        second = two.add({"kind": "source", "path": "a"})
        self.assertFalse(two.current([first["id"]]))
        self.assertTrue(two.current([second["id"]]))

    def test_refresh_only_unchanged_dependencies(self):
        files = {"a": {"sha256": "new"}}
        items = [{"dependencies": {"a": "old"}}, {"dependencies": {"a": "new"}}, {"tree_sha256": "old"}]
        self.assertEqual(len(refresh_findings(items, files, "current")), 1)

    def test_failed_candidate_binding_and_timeout_exception(self):
        state = {"environment_sha256": "env", "repair_history": [{"candidate_sha256": "candidate",
            "environment_sha256": "env", "validation": {"status": "failed", "validation_kind": "real"}}]}
        self.assertTrue(known_failed(state, "candidate"))
        self.assertFalse(known_failed(state, "other"))
        state["repair_history"][0]["validation"]["status"] = "timeout"
        self.assertFalse(known_failed(state, "candidate"))

    def test_bad_state_and_config_rejected(self):
        with self.assertRaises(AgentError):
            validate({"schema_version": "wrong"})
        with self.assertRaises(AgentError):
            LoopConfig(max_rounds=0).validate()

    def test_empty_knowledge_catalog(self):
        self.assertEqual(select({"primary_error": "not-a-known-error"}, {}), [])

    def test_snapshot_refuses_overlap_and_existing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "a").write_text("data")
            with self.assertRaises(AgentError):
                copy_tree(root, root / "nested")

    def test_link_knowledge_has_real_source(self):
        hints = select({"primary_error": "undefined reference to symbol"}, {})
        self.assertTrue(hints)
        self.assertTrue(hints[0]["source"].startswith("https://gcc.gnu.org/"))


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.profile = self.root / "profile.json"
        self.data = {"schema_version": "docker-debian.1", "backend_id": "test-pinned", "image": "sha256:" + "0" * 64,
                     "target_arch": "amd64", "distribution": "ubuntu:focal", "platform": "linux/amd64", "expected_packages": ["example"]}
        write_json(self.profile, self.data)

    def test_floating_image_rejected(self):
        self.data["image"] = "ubuntu:focal"
        write_json(self.profile, self.data)
        with self.assertRaises(AgentError):
            DockerDebianBackend(self.profile)

    def test_profile_architecture_mismatch(self):
        self.data["platform"] = "linux/arm64"
        write_json(self.profile, self.data)
        with self.assertRaises(AgentError):
            DockerDebianBackend(self.profile)

    def test_profile_package_injection_rejected(self):
        self.data["expected_packages"] = ["example; touch /tmp/x"]
        write_json(self.profile, self.data)
        with self.assertRaises(AgentError):
            DockerDebianBackend(self.profile)

    def test_preflight_checks_distribution(self):
        backend = DockerDebianBackend(self.profile)
        inspected = [{"Architecture": "amd64", "Id": "sha256:" + "0" * 64, "Config": {"Env": []}}]
        with patch("tools.build_backend.subprocess.run"), patch("tools.build_backend.subprocess.check_output",
                side_effect=[json.dumps(inspected).encode(), b"ID=ubuntu\nVERSION_CODENAME=jammy\n"]):
            with self.assertRaises(AgentError):
                backend.preflight()

    def test_preflight_rejects_nocheck_image(self):
        inspected = [{"Architecture": "amd64", "Id": "sha256:" + "0" * 64, "Config": {"Env": ["DEB_BUILD_OPTIONS=nocheck"]}}]
        with patch("tools.build_backend.subprocess.run"), patch("tools.build_backend.subprocess.check_output",
                return_value=json.dumps(inspected).encode()):
            with self.assertRaises(AgentError):
                DockerDebianBackend(self.profile).preflight()

    def test_success_without_artifacts_rejected(self):
        request = {"task_id": "test", "candidate_sha256": "0" * 64, "environment_sha256": "1" * 64,
                   "target_arch": "amd64", "backend_id": "test", "round_index": 1}
        result = DockerDebianBackend.base_result(request, "succeeded", 0, True)
        log = self.root / "build.log"
        log.write_text("success")
        with self.assertRaises(AgentError):
            normalize(result, request, log)

    def test_wrong_architecture_artifact_rejected(self):
        request = {"task_id": "test", "candidate_sha256": "0" * 64, "environment_sha256": "1" * 64,
                   "target_arch": "amd64", "backend_id": "test", "round_index": 1}
        result = DockerDebianBackend.base_result(request, "succeeded", 0, True)
        result.update(artifacts_checked=True, artifacts=[{"path": "x.deb", "sha256": "0" * 64, "architecture": "arm64"}])
        log = self.root / "build.log"
        log.write_text("success")
        with self.assertRaises(AgentError):
            normalize(result, request, log)


if __name__ == "__main__":
    unittest.main()
