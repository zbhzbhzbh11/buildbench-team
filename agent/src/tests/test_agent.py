from __future__ import annotations

import contextlib
import io
import json
import os
import stat
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from src.case_loader import Workspace, prepare
from src.common import AgentError, Budget, BudgetError, atomic_write, digest, json_bytes, strict_json
from src.dev_driver import main as dev_main
from src.edit_tools import Transaction
from src.evidence import EvidenceStore, Inspector
from src.llm_client import ModelConfig, ModelFormatError, ModelRequest, ModelResponse, OnlineProvider, json_failure_kind
from src.log_analyzer import analyze, lines
from src.main import main as protocol_main
from src.policy_guard import checked_file, editable, inventory, relative_path
from src.prompts import ProtocolError, response_templates, validate, validate_action
from src.repair_controller import MAX_INSPECT_ROUNDS, RunLog, collect, run


def answer(action="diagnosis", edits=None, refs=None, requests=None):
    return {"action": action, "summary": "Synthetic test response", "evidence_ids": refs or ["E1"],
            "hypotheses": [{"claim": "Synthetic hypothesis", "evidence_ids": refs or ["E1"], "unknowns": ["Target build not run"]}],
            "requests": requests or [], "edits": edits or [], "checks": ["policy"]}


class TempCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "calc.py").write_text("def total(a, b):\n    return a - b\n", encoding="utf-8")
        (self.source / "test_calc.py").write_text("assert True\n", encoding="utf-8")
        (self.source / "other.c").write_text("int x = 1;\n", encoding="utf-8")
        self.log = self.root / "failure.log"
        self.log.write_text("dh_auto_test\ncalc.py:2: assertion failed!\nmake: *** Error 1\ndpkg-buildpackage: error: subprocess failed\n", encoding="utf-8")
        self.ws = prepare(self.source, self.log, self.root / "workspace")
        self.evidence = EvidenceStore()
        self.inspector = Inspector(self.ws, self.evidence)
        self.inspector.call("read_file", {"path": "calc.py", "start": 1, "count": 10})

    def edit(self, path="calc.py", old="return a - b", new="return a + b"):
        return {"path": path, "before_sha256": digest((self.ws.repo / path).read_bytes()), "old_text": old, "new_text": new}

    def transaction(self, edits=None):
        return Transaction(self.ws, self.evidence, edits or [self.edit()], self.ws.output_run())

    def test_prepare_preserves_source(self):
        self.assertEqual(inventory(self.source), self.ws.baseline)
        self.assertEqual(inventory(self.ws.repo), self.ws.baseline)

    def test_prepare_refuses_existing_destination(self):
        with self.assertRaises(AgentError):
            prepare(self.source, self.log, self.ws.root)

    def test_prepare_refuses_nested_destination(self):
        with self.assertRaises(AgentError):
            prepare(self.source, self.log, self.source / "nested")

    def test_modified_workspace_requires_new_copy(self):
        (self.ws.repo / "calc.py").write_text("modified")
        with self.assertRaises(AgentError):
            Workspace.load(self.ws.root)

    def test_candidate_preview_does_not_mutate(self):
        tx = self.transaction()
        tx.check()
        self.assertIn("+    return a + b", tx.diff)
        self.assertEqual(inventory(self.ws.repo), self.ws.baseline)

    def test_apply_and_rollback_preserve_bytes_modes(self):
        tx = self.transaction()
        tx.apply()
        self.assertIn("return a + b", (self.ws.repo / "calc.py").read_text())
        tx.rollback()
        self.assertEqual(inventory(self.ws.repo), self.ws.baseline)

    def test_transaction_restores_first_file_after_second_write_failure(self):
        self.inspector.call("read_file", {"path": "other.c", "start": 1, "count": 10})
        tx = self.transaction([self.edit(), self.edit("other.c", "x = 1", "x = 2")])
        def fail_second(path, data, mode=0o600):
            if path == self.ws.repo / "other.c":
                raise OSError("synthetic failure")
            atomic_write(path, data, mode)
        with patch("src.edit_tools.atomic_write", side_effect=fail_second):
            with self.assertRaises(OSError):
                tx.apply()
        self.assertEqual(inventory(self.ws.repo), self.ws.baseline)

    def test_stale_digest_rejected(self):
        edit = self.edit()
        edit["before_sha256"] = "0" * 64
        with self.assertRaises(AgentError):
            self.transaction([edit])

    def test_unread_source_rejected(self):
        with self.assertRaises(AgentError):
            self.transaction([self.edit("other.c", "x = 1", "x = 2")])

    def test_non_unique_replacement_rejected(self):
        with self.assertRaises(AgentError):
            self.transaction([self.edit(old="a", new="c")])

    def test_python_syntax_error_rejected(self):
        tx = self.transaction([self.edit(new="return (")])
        with self.assertRaises(AgentError):
            tx.check()
        self.assertEqual(inventory(self.ws.repo), self.ws.baseline)

    def test_test_file_is_read_only(self):
        with self.assertRaises(AgentError):
            self.transaction([self.edit("test_calc.py", "True", "False")])

    def test_build_bypass_is_rejected(self):
        with self.assertRaises(AgentError):
            self.transaction([self.edit(new="return a + b # || true")])

    def test_symlink_and_hardlink_rejected(self):
        for name, create in [("linked.py", os.symlink), ("hard.py", os.link)]:
            create(self.source / "calc.py", self.ws.repo / name)
            with self.assertRaises(AgentError):
                checked_file(self.ws.repo, name)

    def test_search_and_line_windows(self):
        found = self.inspector.call("search_text", {"query": "return", "pattern": "*.py"})
        self.assertEqual(found["matches"][0]["line"], 2)
        with self.assertRaises(AgentError):
            self.inspector.call("read_file", {"path": "calc.py", "start": True, "count": 10})

    def test_source_window_too_large(self):
        (self.ws.repo / "long.c").write_text("x" * 20000)
        with self.assertRaises(AgentError):
            self.inspector.call("read_file", {"path": "long.c", "start": 1, "count": 10})

    def test_failure_ranking(self):
        result = analyze(self.log)
        self.assertEqual(result["candidates"][0]["line"], 2)
        self.assertEqual(result["candidates"][0]["stage"], "test")

    def test_compiler_traceback_flag_is_not_a_failure(self):
        self.log.write_text(
            "gcc -DCYTHON_CLINE_IN_TRACEBACK=0 -Werror=format-security -c signals.c\n"
            "help2man: can't get `--help' info from cysignals-CSI\n"
            "make: *** [debian/rules:43: override_dh_prep-indep] Error 255\n"
        )
        candidates = analyze(self.log)["candidates"]
        self.assertEqual(candidates[0]["line"], 2)
        self.assertFalse(any(item["line"] == 1 for item in candidates))

    def test_rpm_failure_outranks_earlier_setup_errors(self):
        self.log.write_text("ERROR: not all operations were successful.\n"
                            "Executing(%build): /usr/bin/bash -e /var/tmp/rpm-tmp.any\n"
                            "+ command-that-fails\n"
                            "error: Bad exit status from /var/tmp/rpm-tmp.any (%build)\n")
        candidate = analyze(self.log)["candidates"][0]
        self.assertEqual(candidate["line"], 4)
        self.assertEqual(candidate["stage"], "build")

    def test_rpm_check_stage_is_test(self):
        self.log.write_text("Executing(%check): /usr/bin/bash\nassertion failed\n")
        self.assertEqual(analyze(self.log)["candidates"][0]["stage"], "test")

    def test_packaging_source_is_collected_without_line_hint(self):
        spec = self.ws.repo / "random-package.spec"
        spec.write_text("Name: random-package\n%build\nmake\n")
        self.ws.baseline = inventory(self.ws.repo)
        self.ws.log.write_text("error: Bad exit status from /var/tmp/rpm-tmp.any (%build)\n")
        before = inventory(self.ws.repo)
        summary, evidence, _ = collect(self.ws)
        self.assertEqual(summary["candidates"][0]["stage"], "build")
        self.assertIn("random-package.spec", evidence.files)
        self.assertEqual(inventory(self.ws.repo), before)

    def test_packaging_context_is_bounded(self):
        for number in range(8):
            (self.ws.repo / f"package-{number}.spec").write_text("Name: synthetic\n%build\nmake\n")
        self.ws.baseline = inventory(self.ws.repo)
        _, evidence, _ = collect(self.ws)
        self.assertEqual(sum(p.endswith(".spec") for p in evidence.files), 4)

    def test_configure_probe_does_not_outrank_fatal_configuration(self):
        self.log.write_text("checking for feature\nprobe.c:1: error: intentional check\nconfigure: error: required library missing\n")
        self.assertEqual(analyze(self.log)["candidates"][0]["line"], 3)

    def test_huge_line_and_invalid_utf8_are_bounded(self):
        self.log.write_bytes(b"x" * 3000000 + b"\n" + b"bad\xff\n" + b"assertion failed\n")
        parsed = list(lines(self.log))
        self.assertEqual([n for n, _ in parsed], [1, 2, 3])
        self.assertLess(len(parsed[0][1]), 4200)
        self.assertEqual(analyze(self.log)["candidates"][0]["line"], 3)

    def test_evidence_cli_offline(self):
        with contextlib.redirect_stdout(io.StringIO()):
            code = dev_main(["--phase", "evidence", "--workspace", str(self.ws.root)])
        self.assertEqual(code, 0)
        self.assertEqual(inventory(self.ws.repo), self.ws.baseline)

    def test_missing_model_is_reported_with_evidence(self):
        with patch.dict(os.environ, {}, clear=True), contextlib.redirect_stdout(io.StringIO()):
            code = dev_main(["--phase", "diagnose", "--workspace", str(self.ws.root)])
        self.assertEqual(code, 2)
        reports = list((self.ws.root / "output").glob("run-*/diagnosis.json"))
        data = json.loads(reports[0].read_text())
        self.assertEqual(data["outcome"], "blocked")
        self.assertTrue(data["evidence"])
        self.assertEqual(data["modified_paths"], [])

    def test_protocol_entrypoint_never_enables_development_network(self):
        (self.ws.repo / "input").mkdir()
        (self.ws.repo / "input" / "example.c").write_text("int x = 1;\n")
        with patch.dict(os.environ, {"BB_WORKSPACE": str(self.ws.root), "BB_DEV_ALLOW_NETWORK": "1"}, clear=True), \
                patch("src.main.OnlineProvider") as transport, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(protocol_main(), 0)
        transport.assert_not_called()
        report = json.loads((self.ws.root / "output" / "agent-result.json").read_text())
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["modified_paths"], [])

    def test_protocol_uses_repair_phase_with_explicit_provider(self):
        (self.ws.repo / "input").mkdir()
        (self.ws.repo / "input" / "example.c").write_text("int x = 1;\n")
        synthetic = {"outcome": "candidate_unverified",
                     "stop_reason": "Synthetic repair completed",
                     "modified_paths": ["input/example.c"]}
        with patch.dict(os.environ, {"BB_WORKSPACE": str(self.ws.root)}, clear=True), \
                patch("src.main.ModelConfig.from_runtime_env", return_value=object()), \
                patch("src.main.OnlineProvider", return_value=object()), \
                patch("src.main.run", return_value=synthetic) as invoke, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(protocol_main(), 0)
        self.assertEqual(invoke.call_args.args[1], "repair")
        report = json.loads((self.ws.root / "output" / "agent-result.json").read_text())
        self.assertEqual(report["modified_paths"], ["input/example.c"])

    def test_protocol_excludes_large_dependency_tree(self):
        (self.ws.repo / "input").mkdir()
        (self.ws.repo / "input" / "example.c").write_text("int x;\n")
        (self.ws.repo / "dependencies").mkdir()
        with (self.ws.repo / "dependencies" / "large.rpm").open("wb") as stream:
            stream.truncate(70 * 1024 * 1024)
        protocol_ws = Workspace.load(self.ws.root, development=False)
        self.assertEqual(list(protocol_ws.baseline), ["input/example.c"])
        inspector = Inspector(protocol_ws, EvidenceStore())
        with self.assertRaises(AgentError):
            inspector.call("read_file", {"path": "dependencies/large.rpm", "start": 1, "count": 1})

    def controller(self, phase, responder):
        budget = Budget()
        class Fake:
            def complete(self, request):
                budget.reserve(1, 1)
                return ModelResponse(responder(request.data), "synthetic", "local", 1, 1)
        logger = RunLog(self.ws.output_run())
        return run(self.ws, phase, Fake(), budget, logger)

    def test_controller_diagnosis(self):
        report = self.controller("diagnose", lambda data: answer())
        self.assertEqual(report["outcome"], "diagnosed")
        self.assertEqual(report["modified_paths"], [])

    def test_controller_receives_prior_repair_feedback(self):
        state = {"iteration": 1, "negative_evidence": [
            {"edit_summary": "calc.py", "classification": "no_progress"}]}
        self.ws.metadata["local_repair_state"] = state
        def respond(data):
            self.assertEqual(data["repair_state"], state)
            self.assertNotIn("local_repair_state", data["case"])
            return answer()
        self.assertEqual(self.controller("diagnose", respond)["outcome"], "diagnosed")

    def test_controller_blocks_hallucinated_evidence(self):
        report = self.controller("diagnose", lambda data: answer(refs=["E999"]))
        self.assertEqual(report["outcome"], "blocked")

    def test_controller_repair_applies_but_never_claims_target_success(self):
        def respond(data):
            e = next(e for e in data["evidence"] if e.get("path") == "calc.py")
            return answer("edit_plan", [self.edit()], [e["id"]])
        report = self.controller("repair", respond)
        self.assertEqual(report["outcome"], "candidate_unverified")
        self.assertEqual(report["target_validation"], "not_run")
        self.assertEqual(report["modified_paths"], ["calc.py"])
        self.assertEqual(inventory(self.source), self.ws.baseline)

    def test_controller_preview(self):
        report = self.controller("edit", lambda data: answer("edit_plan", [self.edit()]))
        self.assertEqual(report["outcome"], "preview_ready")
        self.assertEqual(inventory(self.ws.repo), self.ws.baseline)

    def test_controller_diagnose_rejects_edit(self):
        report = self.controller("diagnose", lambda data: answer("edit_plan", [self.edit()]))
        self.assertEqual(report["outcome"], "blocked")
        self.assertEqual(inventory(self.ws.repo), self.ws.baseline)

    def test_controller_policy_rejection_then_revision(self):
        proposals = iter([self.edit(new="return ("), self.edit()])
        report = self.controller("repair", lambda data: answer("edit_plan", [next(proposals)]))
        self.assertEqual(report["outcome"], "candidate_unverified")
        self.assertEqual(report["model_attempts"], 2)

    def test_action_templates_and_tool_parameter_contract(self):
        templates = response_templates("repair", False, ["E1"])["examples"]
        self.assertEqual(set(templates), {"inspect", "diagnosis", "edit_plan"})
        validate(templates["inspect"])
        validate_action(templates["inspect"], "repair")
        validate(templates["diagnosis"])
        validate_action(templates["diagnosis"], "repair")
        templates["edit_plan"]["edits"] = [self.edit()]
        validate(templates["edit_plan"])
        validate_action(templates["edit_plan"], "repair")
        self.assertNotIn("edit_plan", response_templates("diagnose", False, ["E1"])["examples"])
        self.assertNotIn("inspect", response_templates("repair", True, ["E1"])["examples"])
        bad = answer("diagnosis")
        bad["stop_class"] = "missing_evidence"
        bad["gaps"] = [{"kind": "missing_evidence", "reason": "Need log",
            "tool": "read_log_window", "args": {"start": 1, "count": 101}, "evidence_ids": ["E1"]}]
        validate(bad)
        with self.assertRaises(ProtocolError) as error:
            validate_action(bad, "repair")
        self.assertEqual(error.exception.location, "response.gaps[0].args.count")
        self.assertEqual(error.exception.expected, "integer 1..100")

    def test_controller_corrects_schema_error_before_edit(self):
        calls = 0
        def respond(data):
            nonlocal calls
            calls += 1
            if calls == 1:
                bad = answer("diagnosis")
                bad["stop_class"] = "missing_evidence"
                bad["gaps"] = [{"kind": "missing_evidence", "reason": "Need log",
                    "tool": "read_log_window", "args": {"start": 1, "count": 101}, "evidence_ids": ["E1"]}]
                return bad
            self.assertEqual(data["format_feedback"]["path"], "response.gaps[0].args.count")
            return answer("edit_plan", [self.edit()])
        report = self.controller("repair", respond)
        self.assertEqual(report["outcome"], "candidate_unverified")
        self.assertEqual(report["model_attempts"], 2)

    def test_controller_corrects_invalid_json_without_writing_bad_candidate(self):
        calls = 0
        def respond(data):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise ModelFormatError("syntax")
            self.assertEqual(data["format_feedback"]["category"], "json_syntax")
            return answer("edit_plan", [self.edit()])
        report = self.controller("repair", respond)
        self.assertEqual(report["outcome"], "candidate_unverified")
        self.assertEqual(report["model_attempts"], 2)

    def test_controller_corrects_multiple_objects_with_one_action_template(self):
        calls = 0
        def respond(data):
            nonlocal calls
            calls += 1
            if calls == 1:
                self.assertEqual(set(data["response_template"]["examples"]),
                                 {"inspect", "diagnosis", "edit_plan"})
                raise ModelFormatError("multiple_json_objects")
            correction = data["format_feedback"]
            self.assertEqual(correction["category"], "json_multiple_objects")
            self.assertIn("exactly one", correction["expected"])
            self.assertEqual(data["response_template"]["examples"], {})
            self.assertEqual(set(data["response_template"]["allowed_actions"]),
                             {"inspect", "diagnosis", "edit_plan"})
            return answer("edit_plan", [self.edit()])
        report = self.controller("repair", respond)
        self.assertEqual(report["outcome"], "candidate_unverified")
        self.assertEqual(report["model_attempts"], 2)

    def test_single_action_template_survives_second_format_error(self):
        calls = 0
        def respond(data):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise ModelFormatError("multiple_json_objects")
            self.assertEqual(data["response_template"]["examples"], {})
            if calls == 2:
                raise ModelFormatError("syntax")
            self.assertEqual(data["format_feedback"]["category"], "json_syntax")
            return answer("edit_plan", [self.edit()])
        report = self.controller("repair", respond)
        self.assertEqual(report["outcome"], "candidate_unverified")
        self.assertEqual(report["model_attempts"], 3)

    def test_controller_stops_after_two_format_corrections(self):
        def respond(data):
            raise ModelFormatError("syntax")
        report = self.controller("repair", respond)
        self.assertEqual(report["outcome"], "blocked")
        self.assertEqual(report["model_attempts"], 3)
        self.assertEqual(inventory(self.ws.repo), self.ws.baseline)

    def test_controller_forces_terminal_action_after_bounded_inspection(self):
        calls = 0
        def respond(data):
            nonlocal calls
            calls += 1
            if calls <= MAX_INSPECT_ROUNDS:
                value = answer("inspect", requests=[{"tool": "list_files", "args": {"pattern": "*.py"}}])
                value["summary"] = f"Inspection round {calls}"
                return value
            self.assertIn("Do not request more tools", data["instruction"])
            source = next(item for item in data["evidence"] if item.get("path") == "calc.py")
            return answer("edit_plan", [self.edit()], [source["id"]])
        report = self.controller("repair", respond)
        self.assertEqual(report["outcome"], "candidate_unverified")
        self.assertEqual(report["model_attempts"], MAX_INSPECT_ROUNDS + 1)

    def test_credentials_redacted_before_logging(self):
        output = self.ws.output_run()
        logger = RunLog(output, "synthetic-secret-value")
        logger.event(event="check", detail="contains synthetic-secret-value")
        logger.save("sample.json", {"value": "synthetic-secret-value"})
        self.assertNotIn("synthetic-secret-value", (output / "events.jsonl").read_text())
        self.assertNotIn("synthetic-secret-value", (output / "sample.json").read_text())


class GuardTests(unittest.TestCase):
    def test_invalid_paths(self):
        for value in ["../x", "/tmp/x", "a/../x", "C:/x", "a\\x", ".env", "x//y", "x\x00y"]:
            with self.subTest(path=value), self.assertRaises(AgentError):
                relative_path(value)

    def test_official_prefix_is_enforced(self):
        editable("input/src/file.c", "input")
        with self.assertRaises(AgentError):
            editable("src/file.c", "input")

    def test_json_rejects_duplicates_nan_and_extra_fields(self):
        for text in ['{"x":1,"x":2}', '{"x":NaN}']:
            with self.assertRaises(AgentError):
                strict_json(text)
        value = answer()
        value["execute"] = "anything"
        with self.assertRaises(AgentError):
            validate(value)

    def test_budget_calls_time_and_tokens(self):
        budget = Budget(max_calls=1)
        budget.reserve(1, 1)
        with self.assertRaises(BudgetError):
            budget.reserve(1, 1)
        with self.assertRaises(BudgetError):
            Budget(seconds=0).check()
        with self.assertRaises(BudgetError):
            Budget(token_limit=10).reserve(10, 10)

    def test_budget_reads_namespaced_environment(self):
        env = {"BB_DEV_RUN_TIMEOUT_S": "1200",
               "BB_DEV_MODEL_MAX_CALLS": "20",
               "BB_DEV_TOOL_MAX_CALLS": "120",
               "BB_DEV_MODEL_TOKEN_BUDGET": "1000000"}
        with patch.dict(os.environ, env, clear=True):
            budget = Budget.from_env("BB_DEV_")
        self.assertEqual(budget.seconds, 1200)
        self.assertEqual(budget.max_calls, 20)
        self.assertEqual(budget.max_tools, 120)
        self.assertEqual(budget.token_limit, 1000000)

        with patch.dict(os.environ, {"BB_DEV_MODEL_MAX_CALLS": "0"}, clear=True):
            with self.assertRaises(AgentError):
                Budget.from_env("BB_DEV_")

    def test_configuration_rejects_unsafe_url(self):
        for url in ["http://remote.example/v1", "https://name:password@example.org", "https://example.org?key=value"]:
            with self.subTest(url=url), self.assertRaises(AgentError):
                ModelConfig(url, "synthetic", "test-key").validate()

    def test_runtime_configuration_does_not_reuse_development_credentials(self):
        env = {"BB_RUNTIME_ALLOW_NETWORK": "1",
               "BB_DEV_MODEL_BASE_URL": "https://example.org/v1",
               "BB_DEV_MODEL_NAME": "synthetic",
               "BB_DEV_MODEL_API_KEY": "development-only"}
        with patch.dict(os.environ, env, clear=True), self.assertRaises(AgentError):
            ModelConfig.from_runtime_env()


class WireTests(unittest.TestCase):
    def setUp(self):
        self.queue = []
        self.seen = []
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                owner.seen.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))) )
                code, data, headers = owner.queue.pop(0)
                self.send_response(code)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(json_bytes(data))
            def log_message(self, *args):
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.events = []
        self.budget = Budget()
        self.provider = OnlineProvider(ModelConfig(f"http://127.0.0.1:{self.server.server_port}/v1", "synthetic", "test-key"),
                                       self.budget, lambda **fields: self.events.append(fields))

    def envelope(self, data=None, reason="stop"):
        return {"id": "test-request", "model": "synthetic", "choices": [{"finish_reason": reason,
                 "message": {"content": json.dumps(data or {"ok": True})}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 3}}

    def test_chat_wire_and_usage(self):
        self.queue.append((200, self.envelope(), {}))
        response = self.provider.complete(ModelRequest("Return JSON", {}))
        self.assertEqual(response.data, {"ok": True})
        self.assertEqual(response.input_tokens, 10)
        path, body = self.seen[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertFalse(body["stream"])
        self.assertNotIn("test-key", json.dumps(self.events))

    def test_strict_schema_wire_is_explicit_opt_in(self):
        self.provider.config = ModelConfig(self.provider.config.base_url, "synthetic", "test-key",
                                           structured_output=True)
        self.queue.append((200, self.envelope(), {}))
        self.provider.complete(ModelRequest("Return JSON", {}))
        _, body = self.seen[0]
        self.assertEqual(body["response_format"]["type"], "json_schema")
        self.assertTrue(body["response_format"]["json_schema"]["strict"])
        self.assertEqual(body["response_format"]["json_schema"]["schema"]["type"], "object")

    def protocol_case(self, new_text=None, http_error=False):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "input").mkdir()
            repo = root / "work" / "repo"
            (repo / "input").mkdir(parents=True)
            code = b"def add(a, b):\n    return a - b\n"
            (repo / "input" / "calc.py").write_bytes(code)
            (repo / "metadata.txt").write_text("protected platform metadata")
            (root / "input" / "initial-build.log").write_text("calc.py:2: assertion failed!\n")
            before_input = inventory(root / "input")
            if http_error:
                self.queue.append((401, {"error": "test-key"}, {}))
            else:
                edit = {"path": "input/calc.py", "before_sha256": digest(code),
                        "old_text": "return a - b", "new_text": new_text}
                self.queue.extend([(200, self.envelope(answer("edit_plan", [edit])), {})] * 3)
            env = {"BB_WORKSPACE": str(root), "BB_RUNTIME_ALLOW_NETWORK": "1",
                   "BB_RUNTIME_MODEL_BASE_URL": self.provider.config.base_url,
                   "BB_RUNTIME_MODEL_NAME": "synthetic", "BB_RUNTIME_MODEL_API_KEY": "test-key"}
            stdout = io.StringIO()
            with patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(stdout):
                self.assertEqual(protocol_main(), 0)
            result = json.loads((root / "output" / "agent-result.json").read_text())
            report = json.loads(next((root / "output").glob("run-*/diagnosis.json")).read_text())
            self.assertEqual(inventory(root / "input"), before_input)
            self.assertEqual((repo / "metadata.txt").read_text(), "protected platform metadata")
            self.assertEqual(report["mode"], "protocol")
            self.assertEqual(report["target_validation"], "not_run")
            for artifact in (root / "output").rglob("*"):
                if artifact.is_file():
                    self.assertNotIn("test-key", artifact.read_text())
            self.assertNotIn("test-key", stdout.getvalue())
            return result, report, (repo / "input" / "calc.py").read_bytes(), code

    def test_protocol_http_model_applies_repair_to_official_worktree(self):
        result, report, actual, original = self.protocol_case("return a + b")
        self.assertEqual(report["outcome"], "candidate_unverified")
        self.assertEqual(result["modified_paths"], ["input/calc.py"])
        self.assertNotEqual(actual, original)
        self.assertIn(b"return a + b", actual)
        request = json.loads(self.seen[0][1]["messages"][1]["content"])
        self.assertEqual(request["phase"], "repair")
        self.assertEqual(request["allowed_prefix"], "input")

    def test_protocol_rejects_invalid_candidate_without_mutation(self):
        result, report, actual, original = self.protocol_case("return (")
        self.assertEqual(report["outcome"], "blocked")
        self.assertEqual(result["modified_paths"], [])
        self.assertEqual(actual, original)

    def test_protocol_auth_failure_is_reported_without_secret_or_edits(self):
        result, report, actual, original = self.protocol_case(http_error=True)
        self.assertEqual(report["outcome"], "blocked")
        self.assertIn("401", result["message"])
        self.assertEqual(actual, original)
        self.assertEqual(len(self.seen), 1)

    def test_auth_failure_not_retried_or_echoed(self):
        self.queue.append((401, {"error": "server reflects test-key"}, {}))
        with self.assertRaises(AgentError) as caught:
            self.provider.complete(ModelRequest("Return JSON", {}))
        self.assertEqual(len(self.seen), 1)
        self.assertNotIn("test-key", str(caught.exception))

    def test_rate_limit_retry(self):
        self.queue.extend([(429, {}, {}), (200, self.envelope(), {})])
        with patch("src.llm_client.time.sleep"):
            response = self.provider.complete(ModelRequest("Return JSON", {}))
        self.assertTrue(response.data["ok"])
        self.assertEqual(self.budget.calls, 2)

    def test_connection_reset_is_network_error_not_filesystem_error(self):
        with patch.object(self.provider.opener, "open",
                          side_effect=ConnectionResetError(104, "connection reset")), \
             patch("src.llm_client.time.sleep"):
            with self.assertRaisesRegex(AgentError, "Model connection failed"):
                self.provider.complete(ModelRequest("Return JSON", {}))
        self.assertEqual(self.budget.calls, 2)
        self.assertEqual([event["event"] for event in self.events],
                         ["model_network_error", "model_network_error"])
        self.assertEqual(self.events[0]["error_type"], "ConnectionResetError")

    def test_invalid_json_content_reports_recoverable_error_without_persistence(self):
        malformed = self.envelope()
        malformed["choices"][0]["message"]["content"] = "{"
        self.queue.append((200, malformed, {}))
        with self.assertRaises(ModelFormatError) as error:
            self.provider.complete(ModelRequest("Return JSON", {}))
        self.assertEqual(error.exception.category, "syntax")
        self.assertEqual(self.budget.calls, 1)
        self.assertEqual([event["event"] for event in self.events],
                         ["model_invalid_json"])

    def test_json_failure_kind_distinguishes_complete_adjacent_objects(self):
        self.assertEqual(json_failure_kind(' {"action":"inspect"} {"action":"edit_plan"} '),
                         "multiple_json_objects")
        self.assertEqual(json_failure_kind('{}{}{}'), "multiple_json_objects")
        self.assertEqual(json_failure_kind('{}[]'), "syntax")
        self.assertEqual(json_failure_kind('{} trailing words'), "syntax")
        self.assertEqual(json_failure_kind('{'), "syntax")
        self.assertEqual(json_failure_kind('{"a":1,"a":2}'), "duplicate_key")

    def test_adjacent_json_objects_are_recoverable_without_auto_selection(self):
        malformed = self.envelope()
        malformed["choices"][0]["message"]["content"] = '{"action":"inspect"}{"action":"edit_plan"}'
        self.queue.append((200, malformed, {}))
        with self.assertRaises(ModelFormatError) as error:
            self.provider.complete(ModelRequest("Return JSON", {}))
        self.assertEqual(error.exception.category, "multiple_json_objects")
        self.assertEqual(error.exception.feedback()["category"], "json_multiple_objects")
        self.assertEqual(self.events[-1]["category"], "multiple_json_objects")

    def test_json_array_content_is_recoverable_format_error(self):
        malformed = self.envelope()
        malformed["choices"][0]["message"]["content"] = "[]"
        self.queue.append((200, malformed, {}))
        with self.assertRaises(ModelFormatError) as error:
            self.provider.complete(ModelRequest("Return JSON", {}))
        self.assertEqual(error.exception.feedback()["category"], "json_type")

    def test_redirect_is_never_followed(self):
        self.queue.append((302, {}, {"Location": "/other"}))
        with self.assertRaises(AgentError):
            self.provider.complete(ModelRequest("Return JSON", {}))
        self.assertEqual(len(self.seen), 1)

    def test_truncated_model_completion_rejected(self):
        self.queue.append((200, self.envelope(reason="length"), {}))
        with self.assertRaises(AgentError):
            self.provider.complete(ModelRequest("Return JSON", {}))

    def test_null_usage_is_not_zero(self):
        value = self.envelope()
        value["usage"] = None
        self.queue.append((200, value, {}))
        response = self.provider.complete(ModelRequest("Return JSON", {}))
        self.assertIsNone(response.input_tokens)

    def test_http_provider_to_controller_applies_synthetic_candidate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            code = b"def add(a, b):\n    return a - b\n"
            (source / "calc.py").write_bytes(code)
            failure = root / "failure.log"
            failure.write_text("calc.py:2: assertion failed!\n")
            workspace = prepare(source, failure, root / "workspace")
            edit = {"path": "calc.py", "before_sha256": digest(code),
                    "old_text": "return a - b", "new_text": "return a + b"}
            self.queue.append((200, self.envelope(answer("edit_plan", [edit])), {}))
            report = run(workspace, "repair", self.provider, self.budget, RunLog(workspace.output_run()))
            self.assertEqual(report["outcome"], "candidate_unverified")
            self.assertEqual(report["modified_paths"], ["calc.py"])
            self.assertEqual((source / "calc.py").read_bytes(), code)
            self.assertIn("return a + b", (workspace.repo / "calc.py").read_text())
            self.assertEqual(len(self.seen), 1)


if __name__ == "__main__":
    unittest.main()
