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
from src.container_dev import main as container_dev_main
from src.dev_driver import development_budget_from_env, main as dev_main
from src.edit_tools import Transaction
from src.evidence import EvidenceStore, Inspector
from src.llm_client import ModelConfig, ModelOutputError, ModelRequest, ModelResponse, OnlineProvider
from src.log_analyzer import analyze, lines
from src.main import main as protocol_main
from src.policy_guard import checked_file, editable, inventory, relative_path
from src.prompts import validate
from src.repair_controller import RunLog, run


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

    def test_configure_probe_does_not_outrank_fatal_configuration(self):
        self.log.write_text("checking for feature\nprobe.c:1: error: intentional check\nconfigure: error: required library missing\n")
        self.assertEqual(analyze(self.log)["candidates"][0]["line"], 3)

    def test_compiler_traceback_flag_is_not_a_failure(self):
        self.log.write_text("gcc -DCYTHON_CLINE_IN_TRACEBACK=0 -c signals.c\nhelp2man: can't get `--help' info from ./tool\nmake: *** Error 255\n")
        result = analyze(self.log)
        self.assertEqual(result["candidates"][0]["line"], 2)
        self.assertNotIn(1, [candidate["line"] for candidate in result["candidates"]])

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
        with patch.dict(os.environ, {"BB_WORKSPACE": str(self.ws.root), "BB_DEV_ALLOW_NETWORK": "1"}), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(protocol_main(), 0)
        report = json.loads((self.ws.root / "output" / "agent-result.json").read_text())
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["modified_paths"], [])

    def test_networked_container_entrypoint_requires_explicit_opt_in(self):
        with patch.dict(os.environ, {}, clear=True), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(container_dev_main(["--workspace", str(self.ws.root)]), 2)

    def test_development_budget_defaults_and_overrides(self):
        with patch.dict(os.environ, {}, clear=True):
            budget = development_budget_from_env()
        self.assertEqual((budget.seconds, budget.max_calls, budget.max_tools, budget.token_limit),
                         (600, 10, 40, 80000))
        overrides = {
            "BB_DEV_RUN_TIMEOUT_S": "1200",
            "BB_DEV_MODEL_MAX_CALLS": "20",
            "BB_DEV_TOOL_MAX_CALLS": "80",
            "BB_DEV_MODEL_TOKEN_BUDGET": "160000",
        }
        with patch.dict(os.environ, overrides, clear=True):
            budget = development_budget_from_env()
        self.assertEqual((budget.seconds, budget.max_calls, budget.max_tools, budget.token_limit),
                         (1200, 20, 80, 160000))

    def test_development_budget_rejects_invalid_values(self):
        for name, value in [("BB_DEV_RUN_TIMEOUT_S", "fast"),
                            ("BB_DEV_MODEL_MAX_CALLS", "0"),
                            ("BB_DEV_TOOL_MAX_CALLS", "201"),
                            ("BB_DEV_MODEL_TOKEN_BUDGET", "9999")]:
            with self.subTest(name=name), patch.dict(os.environ, {name: value}, clear=True), self.assertRaises(AgentError):
                development_budget_from_env()

    def test_protocol_uses_repair_phase_with_explicit_provider(self):
        (self.ws.repo / "input").mkdir()
        (self.ws.repo / "input" / "example.c").write_text("int x = 1;\n")
        synthetic = {"stop_reason": "Synthetic repair completed", "modified_paths": ["input/example.c"]}
        with patch.dict(os.environ, {"BB_WORKSPACE": str(self.ws.root)}, clear=True), \
                patch("src.main.ModelConfig.from_env", return_value=object()), \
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

    def test_controller_recovers_from_nonconsecutive_format_errors(self):
        invalid = answer()
        invalid["confidence"] = 0.5
        responses = iter([
            invalid,
            answer("inspect", requests=[{"tool": "list_files", "args": {"pattern": "*.py"}}]),
            invalid,
            answer(),
        ])
        report = self.controller("diagnose", lambda data: next(responses))
        self.assertEqual(report["outcome"], "diagnosed")
        self.assertEqual(report["model_attempts"], 4)

    def test_controller_blocks_three_consecutive_format_errors(self):
        def invalid(_):
            response = answer()
            response["confidence"] = 0.5
            return response
        report = self.controller("diagnose", invalid)
        self.assertEqual(report["outcome"], "blocked")
        self.assertIn("'confidence'", report["stop_reason"])
        self.assertEqual(report["model_attempts"], 3)

    def test_controller_retries_invalid_model_json(self):
        budget = Budget()
        class Flaky:
            calls = 0
            def complete(self, request):
                budget.reserve(1, 1)
                self.calls += 1
                if self.calls == 1:
                    raise ModelOutputError("Model content is not valid JSON")
                return ModelResponse(answer(), "synthetic", "local", 1, 1)
        report = run(self.ws, "diagnose", Flaky(), budget, RunLog(self.ws.output_run()))
        self.assertEqual(report["outcome"], "diagnosed")
        self.assertEqual(report["model_attempts"], 2)

    def test_controller_skips_duplicate_tools_without_charging(self):
        repeated = {"tool": "list_files", "args": {"pattern": "*.py"}}
        responses = iter([
            answer("inspect", requests=[repeated]),
            answer("inspect", requests=[repeated]),
            answer(),
        ])
        report = self.controller("diagnose", lambda data: next(responses))
        self.assertEqual(report["outcome"], "diagnosed")
        self.assertEqual(report["tool_calls"], 1)
        self.assertEqual(report["controller"]["duplicate_requests_skipped"], 1)
        self.assertEqual(report["controller"]["stagnant_rounds"], 1)

    def test_controller_forces_terminal_response_after_two_stagnant_rounds(self):
        repeated = {"tool": "search_text", "args": {"query": "missing", "pattern": "*.py"}}
        calls = 0

        def respond(data):
            nonlocal calls
            calls += 1
            if "Evidence gathering is closed" in data["instruction"]:
                return answer()
            return answer("inspect", requests=[repeated])

        report = self.controller("diagnose", respond)
        self.assertEqual(report["outcome"], "diagnosed")
        self.assertEqual(calls, 4)
        self.assertEqual(report["tool_calls"], 1)
        self.assertTrue(report["controller"]["forced_terminal"])
        self.assertEqual(report["controller"]["forced_terminal_reason"], "no_new_evidence")

    def test_controller_blocks_model_that_ignores_forced_terminal(self):
        repeated = {"tool": "search_text", "args": {"query": "missing", "pattern": "*.py"}}
        report = self.controller("diagnose", lambda data: answer("inspect", requests=[repeated]))
        self.assertEqual(report["outcome"], "blocked")
        self.assertEqual(report["stop_reason"], "evidence_loop_exhausted")
        self.assertEqual(report["tool_calls"], 1)

    def test_controller_reserves_model_calls_for_terminal_response(self):
        budget = Budget(max_calls=3)
        calls = 0

        class Fake:
            def complete(self, request):
                nonlocal calls
                budget.reserve(1, 1)
                calls += 1
                if "Evidence gathering is closed" in request.data["instruction"]:
                    return ModelResponse(answer(), "synthetic", "local", 1, 1)
                inspect = answer("inspect", requests=[{"tool": "list_files", "args": {"pattern": "*.py"}}])
                return ModelResponse(inspect, "synthetic", "local", 1, 1)

        report = run(self.ws, "diagnose", Fake(), budget, RunLog(self.ws.output_run()))
        self.assertEqual(report["outcome"], "diagnosed")
        self.assertEqual(calls, 2)
        self.assertEqual(report["controller"]["forced_terminal_reason"], "model_call_reserve")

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

    def test_configuration_rejects_unsafe_url(self):
        for url in ["http://remote.example/v1", "https://name:password@example.org", "https://example.org?key=value"]:
            with self.subTest(url=url), self.assertRaises(AgentError):
                ModelConfig(url, "synthetic", "test-key").validate()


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
