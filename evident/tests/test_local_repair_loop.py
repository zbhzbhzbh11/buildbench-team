import asyncio
import json
import hashlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import server
from client import AutoRepairClient, is_verified_build_success, safe_model_error, ModelCallBudgetExceeded


class LocalRepairLoopTests(unittest.TestCase):
    def test_model_error_summary_never_repeats_credential(self):
        class AuthenticationError(Exception):
            status_code = 401
        error = AuthenticationError("Incorrect API key provided: sk-secret-value")
        summary = safe_model_error(error)
        self.assertIn("401", summary)
        self.assertNotIn("sk-secret-value", summary)

    def _edit(self, file_path, new_content):
        original = Path(file_path).read_bytes()
        result = json.loads(server.apply_text_edits_tool(file_path, hashlib.sha256(original).hexdigest(),
                            [{'old_text': original.decode('utf-8'), 'new_text': new_content}]))
        return result['reason'] if result['success'] else 'Error: ' + result['reason']

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        package = self.root / "data" / "failed_demo"
        package.mkdir(parents=True)
        (package / "demo.spec").write_text("Name: demo\nVersion: 1\n", encoding="utf-8")
        (package / "obs_log_original.txt").write_text("original failure", encoding="utf-8")
        for state in server.server_state.values():
            state.clear()
        init = json.loads(server.init_package_environment_tool(
            str(package.parent), "failed_demo", str(self.root / "work"), str(self.root / "results")))
        self.assertTrue(init["success"], init)
        self.source = Path(init["package_path"])
        self.spec = self.source / "demo.spec"

    def _fake_build(self, status="failed"):
        def build(source, package_name, output_dir):
            output_dir.mkdir(parents=True)
            log = output_dir / "build.log"
            log.write_text("new build failure", encoding="utf-8")
            return {"status": status, "reason": "test build", "log_path": str(log),
                    "source_sha256": "candidate-hash", "artifacts_checked": status == "succeeded"}
        return build

    def test_no_edit_skips_build(self):
        with patch.object(server, "check_main_result", side_effect=self._fake_build(), create=True) as build:
            result = json.loads(server.check_build_result(str(self.source), "failed_demo"))

        self.assertEqual(result["status"], "failed")
        self.assertIn("no candidate", result["reason"].lower())
        build.assert_not_called()

    def test_candidate_dependency_failure_can_retry_within_three_builds(self):
        def dependency_failure(source,name,output):
            result=self._fake_build()(source,name,output)
            result.update(failure_class='candidate_dependency_missing',recoverable=True)
            return result
        with patch.object(server,'check_main_result',side_effect=dependency_failure) as build:
            for version in [2,3,4]:
                self._edit(str(self.spec),f'Name: demo\nVersion: {version}\n')
                result=json.loads(server.check_build_result(str(self.source),'failed_demo'))
                self.assertEqual(result['status'],'failed')
                self.assertTrue(result['recoverable'])
            self._edit(str(self.spec),'Name: demo\nVersion: 5\n')
            last=json.loads(server.check_build_result(str(self.source),'failed_demo'))
            self.assertFalse(last['build_executed'])
            self.assertEqual(build.call_count,3)

    def test_cached_build_reclassifies_intent_without_new_build(self):
        self._edit(str(self.spec),'Name: demo\nVersion: 2\n')
        with patch.object(server,'check_main_result',side_effect=self._fake_build('succeeded')) as build:
            first=json.loads(server.check_build_result(str(self.source),'failed_demo'))
            self.assertTrue(first['functional_review']['needs_intent'])
            intent=json.loads(server.record_repair_intent_tool(str(self.source),'failed_demo',[dict(file='demo.spec',reason='fixture change',affected_functions=[],suggested_checks=[])]))
            self.assertTrue(intent['success'])
            second=json.loads(server.check_build_result(str(self.source),'failed_demo'))
            self.assertFalse(second['functional_review']['needs_intent'])
            self.assertEqual(second['functional_review']['status'],'pending')
            self.assertFalse(second['effective_repair'])
            self.assertEqual(build.call_count,1)

    def test_intent_rejects_string_lists_and_preserves_previous_record(self):
        good=dict(file='demo.spec',reason='version compatibility',affected_functions=[],suggested_checks=[])
        accepted=json.loads(server.record_repair_intent_tool(str(self.source),'failed_demo',[good]))
        self.assertTrue(accepted['success'])
        previous=dict(server.server_state['repair_intents']['failed_demo'])
        for field in ['affected_functions','suggested_checks']:
            result=json.loads(server.record_repair_intent_tool(str(self.source),'failed_demo',[{**good,field:'not a list'}]))
            self.assertFalse(result['success'])
            self.assertIn(field,result['reason'])
            self.assertEqual(previous,server.server_state['repair_intents']['failed_demo'])

    def test_environment_query_error_gives_supported_kinds_without_spending_probe(self):
        result=json.loads(server.inspect_build_environment_tool(str(self.source),'failed_demo','dependency','demo'))
        self.assertEqual(result['status'],'failed')
        self.assertIn('dependencies',result['allowed_kinds'])
        self.assertIn('literal',result['next_action'])
        self.assertEqual(server.server_state['probe_counts'].get('failed_demo',0),0)

    def test_prepared_read_without_view_explains_required_first_step(self):
        result=json.loads(server.inspect_build_environment_tool(str(self.source),'failed_demo','prepared_file','demo/api.py'))
        self.assertEqual(result['status'],'failed')
        self.assertIn('prepare_candidate_tool',result['next_action'])
        self.assertEqual(server.server_state['probe_counts'].get('failed_demo',0),0)

    def test_intent_normalizes_extracted_member_paths(self):
        import io,tarfile
        archive=self.source/'demo.tar.gz'
        with tarfile.open(archive,'w:gz') as out:
            info=tarfile.TarInfo('demo/api.py');data=b'def f():\n return 1\n';info.size=len(data);out.addfile(info,io.BytesIO(data))
        original=Path(server.server_state['original_inputs']['failed_demo'])
        shutil_copy=__import__('shutil').copy2
        shutil_copy(archive,original/archive.name)
        with tarfile.open(archive,'w:gz') as out:
            info=tarfile.TarInfo('demo/api.py');data=b'def f():\n return 2\n';info.size=len(data);out.addfile(info,io.BytesIO(data))
        result=json.loads(server.record_repair_intent_tool(str(self.source),'failed_demo',[dict(file=str(self.source/'extracted/demo/api.py'),reason='change',affected_functions=['f'],suggested_checks=[])]))
        self.assertTrue(result['success'])
        self.assertTrue(result['candidate_review']['intent_complete'])

    def test_uncompressed_source_is_not_built(self):
        (self.source / "extracted").mkdir()
        with patch.object(server, "check_main_result", side_effect=self._fake_build(), create=True) as build:
            result = json.loads(server.check_build_result(str(self.source), "failed_demo"))
        self.assertEqual(result["status"], "failed")
        self.assertIn("recompress", result["reason"].lower())
        build.assert_not_called()

    def test_dependency_tool_reads_spec_in_run_source_directory(self):
        parsed = server.dependency_constrain_tool(str(self.source))
        self.assertEqual(parsed["metadata"]["Name"], "demo")

    def test_next_package_deactivates_previous_workspace(self):
        second = self.root / "data" / "failed_second"
        second.mkdir()
        (second / "second.spec").write_text("Name: second\nVersion: 1\n", encoding="utf-8")
        initialized = json.loads(server.init_package_environment_tool(
            str(second.parent), "failed_second", str(self.root / "work"), str(self.root / "results")))
        self.assertTrue(initialized["success"])
        before = self.spec.read_text(encoding="utf-8")
        self.assertIn("Error", self._edit(str(self.spec), "Name: demo\nVersion: 9\n"))
        self.assertIn("Error", server.get_file_content_tool(str(self.spec)))
        self.assertEqual(self.spec.read_text(encoding="utf-8"), before)

    def test_package_listing_includes_release_dataset_names_without_failed_prefix(self):
        plain = self.root / "data" / "ansible-cmdb"
        plain.mkdir()
        (plain / "ansible-cmdb.spec").write_text("Name: ansible-cmdb\nVersion: 1\n", encoding="utf-8")
        listed = json.loads(server.get_packages_to_process(str(plain.parent)))
        self.assertIn("ansible-cmdb", listed["packages"])

    def test_unchanged_candidate_is_not_rebuilt_and_latest_log_is_selected(self):
        self._edit(str(self.spec), "Name: demo\nVersion: 2\n")
        with patch.object(server, "check_main_result", side_effect=self._fake_build(), create=True) as build:
            first = json.loads(server.check_build_result(str(self.source), "failed_demo"))
            second = json.loads(server.check_build_result(str(self.source), "failed_demo"))

        self.assertEqual(first["status"], "failed")
        self.assertEqual(second["status"], "failed")
        self.assertTrue(second["reused"])
        build.assert_called_once()
        evidence=server.log_anomaly_detection_tool(str(self.source))
        self.assertEqual(Path(evidence['log_path']), Path(first['log_path']))
        self.assertEqual(evidence['log_sha256'],hashlib.sha256(Path(first['log_path']).read_bytes()).hexdigest())

    def test_environment_error_is_terminal(self):
        self._edit(str(self.spec), "Name: demo\nVersion: 2\n")
        with patch.object(server, "check_main_result", side_effect=self._fake_build("environment_error"), create=True) as build:
            first = json.loads(server.check_build_result(str(self.source), "failed_demo"))
            self._edit(str(self.spec), "Name: demo\nVersion: 3\n")
            second = json.loads(server.check_build_result(str(self.source), "failed_demo"))

        self.assertEqual(first["status"], "environment_error")
        self.assertEqual(second["status"], "environment_error")
        build.assert_called_once()

    def test_build_budget_is_three_distinct_candidates(self):
        with patch.object(server, "check_main_result", side_effect=self._fake_build(), create=True) as build:
            for version in (2, 3, 4, 5):
                self._edit(str(self.spec), f"Name: demo\nVersion: {version}\n")
                result = json.loads(server.check_build_result(str(self.source), "failed_demo"))

        self.assertEqual(build.call_count, 3)
        self.assertIn("budget", result["reason"].lower())

    def test_prior_candidate_is_not_rebuilt_after_another_edit(self):
        with patch.object(server, "check_main_result", side_effect=self._fake_build(), create=True) as build:
            self._edit(str(self.spec), "Name: demo\nVersion: 2\n")
            first = json.loads(server.check_build_result(str(self.source), "failed_demo"))
            self._edit(str(self.spec), "Name: demo\nVersion: 3\n")
            server.check_build_result(str(self.source), "failed_demo")
            self._edit(str(self.spec), "Name: demo\nVersion: 2\n")
            third = json.loads(server.check_build_result(str(self.source), "failed_demo"))
        self.assertEqual(build.call_count, 2)
        self.assertTrue(third["reused"])
        self.assertEqual(third["candidate_sha256"], first["candidate_sha256"])

    def test_client_tools_use_openai_parameters_schema(self):
        client = AutoRepairClient.__new__(AutoRepairClient)
        async def list_tools():
            return SimpleNamespace(tools=[SimpleNamespace(name="edit", description="edit file", inputSchema={"type": "object"})])
        client.session = SimpleNamespace(list_tools=list_tools)

        tools = asyncio.run(client.list_tools())

        self.assertEqual(tools[0]["function"]["parameters"], {"type": "object"})
        self.assertNotIn("input_schema", tools[0]["function"])

    def _client_with_fallback_result(self, payload):
        client = AutoRepairClient.__new__(AutoRepairClient)
        choice = SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content="done", tool_calls=[]))
        client.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
            create=lambda **kwargs: SimpleNamespace(choices=[choice]))))
        async def call_tool(name, args):
            if name == "parse_build_result_tool":
                body = {"success": True}
            else:
                body = payload
            return SimpleNamespace(content=[SimpleNamespace(text=json.dumps(body))])
        client.session = SimpleNamespace(call_tool=call_tool)
        client.model = "test-model"
        client.validator_backend = "docker"
        client.max_tool_rounds = 3
        client.latest_build_result = None
        client._log = lambda *args: None
        return client

    def test_client_accepts_only_checked_structured_success(self):
        client = self._client_with_fallback_result({"status": "succeeded", "artifacts_checked": True})

        _, build_ok = asyncio.run(client._llm_tools_loop("failed_demo", str(self.source), [], []))

        self.assertTrue(build_ok)
        self.assertEqual(client.latest_build_result["status"], "succeeded")

    def test_client_ignores_success_word_in_failed_result(self):
        client = self._client_with_fallback_result({"status": "failed", "reason": "success was mentioned in log"})

        _, build_ok = asyncio.run(client._llm_tools_loop("failed_demo", str(self.source), [], []))

        self.assertFalse(build_ok)

    def test_build_tool_wait_covers_configured_build_deadline(self):
        client = self._client_with_fallback_result({"status": "succeeded", "artifacts_checked": True})
        client.config = {"docker": {"timeout_seconds": 3600}}
        tool = SimpleNamespace(id="build-1", function=SimpleNamespace(
            name="check_build_result", arguments=json.dumps({"input_dir": str(self.source), "package_name": "failed_demo"})))
        tool.model_dump = lambda: {"id": tool.id, "type": "function"}
        choice = SimpleNamespace(finish_reason="tool_calls", message=SimpleNamespace(content="", tool_calls=[tool]))
        client.client.chat.completions.create = lambda **kwargs: SimpleNamespace(choices=[choice])
        waits = []
        async def record_wait(awaitable, timeout):
            waits.append(timeout)
            return await awaitable
        with patch("client.asyncio.wait_for", side_effect=record_wait):
            _, built = asyncio.run(client._llm_tools_loop("failed_demo", str(self.source), [], []))
        self.assertTrue(built)
        self.assertEqual(len(waits), 1)
        self.assertGreater(waits[0], 3600)

    def test_model_call_budget_stops_before_extra_request(self):
        client = self._client_with_fallback_result({"status": "failed"})
        client.max_model_calls = 1
        client.model_call_count = 0
        client.max_completion_tokens = 16000
        sent = []
        client.client.chat.completions.create = lambda **kwargs: sent.append(kwargs)
        client._request_completion([], [])
        with self.assertRaises(ModelCallBudgetExceeded):
            client._request_completion([], [])
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["max_completion_tokens"], 16000)

    def test_fallback_build_timeout_remains_distinct_from_compile_failure(self):
        client = self._client_with_fallback_result({"status": "failed"})
        async def timed_out(awaitable, timeout):
            awaitable.close()
            raise asyncio.TimeoutError
        with patch("client.asyncio.wait_for", side_effect=timed_out):
            _, built = asyncio.run(client._llm_tools_loop("failed_demo", str(self.source), [], []))
        self.assertFalse(built)
        self.assertEqual(client.latest_build_result["status"], "timeout")

    def test_tool_call_budget_stops_before_extra_mcp_call(self):
        client = self._client_with_fallback_result({"status": "failed"})
        tool = SimpleNamespace(id="tool-1", function=SimpleNamespace(name="get_structure_of_files", arguments="{}"))
        tool.model_dump = lambda: {"id": tool.id, "type": "function"}
        choice = SimpleNamespace(finish_reason="tool_calls", message=SimpleNamespace(content="", tool_calls=[tool]))
        client.client.chat.completions.create = lambda **kwargs: SimpleNamespace(choices=[choice])
        client.max_tool_calls = 0
        client.tool_call_count = 0
        message, built = asyncio.run(client._llm_tools_loop("failed_demo", str(self.source), [], []))
        self.assertFalse(built)
        self.assertIn("budget", message.lower())
        self.assertEqual(client.latest_model_error, "ToolCallBudgetExceeded")

    def test_second_attempt_receives_latest_local_log(self):
        client = self._client_with_fallback_result({"status": "failed"})
        log_path = self.root / "latest.log"
        log_path.write_text("fresh local compile error", encoding="utf-8")
        result_file = self.root / "result.txt"
        async def call_tool(name, args):
            if name == "init_package_environment_tool":
                body = {"success": True, "package_path": str(self.source), "result_file": str(result_file)}
            elif name == "update_prompt_with_history_tool":
                body = {"messages": [{"role": "system", "content": args["formatted_prompt"]}]}
            else:
                body = {"success": True}
            return SimpleNamespace(content=[SimpleNamespace(text=json.dumps(body))])
        client.session = SimpleNamespace(call_tool=call_tool)
        client.base_dir = str(self.source.parent)
        client.temp_work_dir = str(self.root / "work")
        client.result_dir = str(self.root / "results")
        client.max_build_attempts = 3
        seen_messages = []
        async def repair(package_name, package_path, messages, tools):
            seen_messages.append(messages)
            if len(seen_messages) == 1:
                client.latest_build_result = {"status": "failed", "log_path": str(log_path)}
                return "failed", False
            client.latest_build_result = {"status": "succeeded", "artifacts_checked": True}
            return "succeeded", True
        client._llm_tools_loop = repair

        asyncio.run(client.process_one_package("failed_demo", [], baseline_verified=True))

        self.assertEqual(len(seen_messages), 2)
        self.assertIn("fresh local compile error", seen_messages[1][-1]["content"])
        self.assertIn("Build succeeded", result_file.read_text(encoding="utf-8"))

    def test_environment_error_stops_outer_loop(self):
        client = self._client_with_fallback_result({"status": "environment_error"})
        result_file = self.root / "environment.txt"
        async def call_tool(name, args):
            body = ({"success": True, "package_path": str(self.source), "result_file": str(result_file)}
                    if name == "init_package_environment_tool" else
                    {"messages": [{"role": "system", "content": "repair"}]})
            return SimpleNamespace(content=[SimpleNamespace(text=json.dumps(body))])
        client.session = SimpleNamespace(call_tool=call_tool)
        client.base_dir = str(self.source.parent)
        client.temp_work_dir = str(self.root / "work")
        client.result_dir = str(self.root / "results")
        client.max_build_attempts = 3
        calls = []
        async def repair(*args):
            calls.append(1)
            client.latest_build_result = {"status": "environment_error", "reason": "QEMU failure"}
            return "environment error", False
        client._llm_tools_loop = repair

        asyncio.run(client.process_one_package("failed_demo", [], baseline_verified=True))

        self.assertEqual(len(calls), 1)

    def test_direct_repair_checks_environment_before_model(self):
        client = self._client_with_fallback_result({"status": "failed"})
        client.base_dir = str(self.root / "data")
        client.temp_work_dir = str(self.root / "work")
        client.config = {"validator": {"backend": "docker"}, "docker": {"profile": "strict-docker"}}
        client.validator_backend = "docker"
        async def call_tool(name, args):
            raise AssertionError("MCP must not be reached before environment gate")
        client.session = SimpleNamespace(call_tool=call_tool)
        with patch("client.check_local_environment", return_value={"status": "environment_error", "reason": "QEMU failed"}):
            asyncio.run(client.process_one_package("failed_demo", []))

    def test_obs_status_is_not_verified_without_candidate_revision(self):
        self._edit(str(self.spec), "Name: demo\nVersion: 2\n")
        with patch.object(server, "get_validator_backend", return_value="obs"), \
             patch.object(server, "check_main", return_value="Build succeeded! The build has been successfully completed.") as check:
            result = json.loads(server.check_build_result(str(self.source), "failed_demo"))
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["validation_profile"], "obs")
        self.assertFalse(is_verified_build_success(result))
        check.assert_called_once()

    def test_obs_upload_uses_registered_package_name(self):
        with patch.object(server, "get_validator_backend", return_value="obs"), \
             patch.object(server, "main_upload", return_value="Success: uploaded") as upload:
            response = server.upload_file_to_obs_tool(str(self.source))
        self.assertIn("successful", response.lower())
        upload.assert_called_once_with("failed_demo", str(self.source))

    def test_obs_direct_client_does_not_require_local_baseline(self):
        client = self._client_with_fallback_result({"status": "failed"})
        client.validator_backend = "obs"
        client.base_dir = str(self.root / "data")
        client.temp_work_dir = str(self.root / "work")
        client.result_dir = str(self.root / "results")
        async def init_only(name, args):
            self.assertEqual(name, "init_package_environment_tool")
            return SimpleNamespace(content=[SimpleNamespace(text=json.dumps({"success": False, "message": "stop"}))])
        client.session = SimpleNamespace(call_tool=init_only)
        with patch.object(client, "_reproduce_original_failure") as baseline:
            asyncio.run(client.process_one_package("failed_demo", []))
        baseline.assert_not_called()

    def test_obs_success_requires_explicit_status_confirmation(self):
        self.assertFalse(is_verified_build_success({
            "status": "succeeded", "validation_profile": "obs", "artifacts_checked": False,
        }))
        self.assertFalse(is_verified_build_success({
            "status": "succeeded", "validation_profile": "obs", "obs_status_checked": False,
        }))

    def test_obs_failed_upload_never_checks_old_remote_status(self):
        client = self._client_with_fallback_result({"status": "succeeded", "obs_status_checked": True})
        client.validator_backend = "obs"
        calls = []
        async def call_tool(name, args):
            calls.append(name)
            if name == "upload_file_to_obs_tool":
                return SimpleNamespace(content=[SimpleNamespace(text="Upload failed: forbidden")])
            raise AssertionError(f"Unexpected tool after failed upload: {name}")
        client.session = SimpleNamespace(call_tool=call_tool)

        message, build_ok = asyncio.run(client._llm_tools_loop("failed_demo", str(self.source), [], []))

        self.assertFalse(build_ok)
        self.assertIn("upload failed", message.lower())
        self.assertEqual(calls, ["upload_file_to_obs_tool"])


if __name__ == "__main__":
    unittest.main()
