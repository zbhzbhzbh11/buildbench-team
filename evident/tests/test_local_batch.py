import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.validation.batch import run_local_batch, run_repair_batch, _repair_work_dir
from tools.validation.osc_build import run_osc_build_result


class LocalBatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = self.root / "data"
        self.data.mkdir()
        for name in ("failed_match", "failed_mismatch", "failed_missing"):
            package = self.data / name
            package.mkdir()
            (package / f"{name.removeprefix('failed_')}.spec").write_text(
                "Name: demo\nVersion: 1\n", encoding="utf-8")
            (package / "obs_log_original.txt").write_text("original failure", encoding="utf-8")
        (self.data / "failed_missing" / "missing.spec").unlink()
        self.config = {"target": {"architecture": "riscv64"},
                       "docker": {"profile": "strict-docker", "install_buildrequires": True,
                                  "rpmbuild_nodeps": False}}

    def test_batch_counts_baseline_matches_separately_from_input_coverage(self):
        def fake_build(source, name, config, output):
            output.mkdir(parents=True)
            log = output / "build.log"
            log.write_text("local failure", encoding="utf-8")
            return {"status": "failed", "log_path": str(log), "reason": "rpmbuild failed"}
        def fake_compare(obs, result):
            return {"status": "match" if "match" == obs.parent.name.removeprefix("failed_") else "mismatch"}
        with patch("tools.validation.batch.check_local_environment", return_value={"status": "ready"}), \
             patch("tools.validation.batch.run_docker_build_result", side_effect=fake_build) as build, \
             patch("tools.validation.batch.compare_baseline", side_effect=fake_compare):
            report = run_local_batch(self.data, self.root / "out", None, "strict-docker", self.config)

        self.assertEqual(report["summary"]["selected"], 3)
        self.assertEqual(report["summary"]["input_ready"], 2)
        self.assertEqual(report["summary"]["baseline_reproduced"], 1)
        self.assertEqual(report["summary"]["local_verified"], 0)
        self.assertEqual(build.call_count, 2)
        self.assertEqual(report["packages"]["failed_missing"]["status"], "missing_spec")

    def test_environment_failure_stops_all_baseline_builds(self):
        with patch("tools.validation.batch.check_local_environment",
                   return_value={"status": "environment_error", "reason": "QEMU tar failed"}), \
             patch("tools.validation.batch.run_docker_build_result") as build:
            report = run_local_batch(self.data, self.root / "out", None, "strict-docker", self.config)

        build.assert_not_called()
        self.assertEqual(report["summary"]["environment_error"], 2)
        self.assertEqual(report["summary"]["baseline_reproduced"], 0)

    def test_successful_obs_snapshot_is_skipped_before_build(self):
        import json
        package = self.data / "failed_match"
        (package / "obs_meta_original.json").write_text(
            json.dumps({"@attributes": {"code": "succeeded"}}), encoding="utf-8")
        with patch("tools.validation.batch.check_local_environment", return_value={"status": "ready"}), \
             patch("tools.validation.batch.run_docker_build_result") as build:
            report = run_local_batch(self.data, self.root / "out", ["failed_match"],
                                     "strict-docker", self.config)
        build.assert_not_called()
        self.assertEqual(report["packages"]["failed_match"]["status"], "not_failed")
        self.assertEqual(report["summary"]["repair_attempted"], 0)

    def test_windows_repair_workspace_avoids_long_output_path(self):
        deep_output = self.root / ("long-baseline-name-" * 5) / "repairs"
        with patch("tools.validation.batch._WINDOWS", True):
            work = _repair_work_dir(deep_output)
        longest_case_file = (work / "failed_python-stomper" / ("a" * 32) / "source"
                             / "obs_log_None_standard_riscv64.txt")
        self.assertLess(len(str(longest_case_file)), 240)
        self.assertFalse(work.is_relative_to(deep_output))

    def test_repair_batch_calls_model_only_for_comparable_baselines(self):
        import asyncio
        report = {"profile": "strict-docker", "dataset_root": str(self.data),
                  "packages": {"failed_match": {"eligible_for_repair": True,
                                                 "build": {"image_id": "sha256:fixed"}},
                               "failed_mismatch": {"eligible_for_repair": False}},
                  "eligible_packages": ["failed_match"],
                  "summary": {"repair_attempted": 0, "local_verified": 0}}
        calls = []
        class FakeClient:
            def __init__(self):
                self.latest_build_result = None
            async def connect(self):
                return True
            async def list_tools(self):
                return []
            def model_tools(self, tools):
                return tools
            async def process_one_package(self, name, tools, baseline_verified=False):
                calls.append(name)
                self.assertion = baseline_verified
                self.latest_build_result = {"status": "succeeded", "artifacts_checked": True,
                                            "validation_profile": "strict-docker", "image_id": "sha256:fixed",
                                            "artifacts": [{"sha256": "x"}]}
            async def cleanup(self):
                pass
        asyncio.run(run_repair_batch(report, self.root / "out", config={"docker": {}}, client_factory=FakeClient))

        self.assertEqual(calls, ["failed_match"])
        self.assertEqual(report["summary"]["repair_attempted"], 1)
        self.assertEqual(report["summary"]["local_verified"], 1)

    def test_repair_batch_applies_report_profile_to_client(self):
        import asyncio
        import os
        report = {"profile": "strict-docker", "dataset_root": str(self.data),
                  "packages": {"failed_match": {"eligible_for_repair": True}},
                  "eligible_packages": ["failed_match"],
                  "summary": {"repair_attempted": 0, "local_verified": 0}}
        seen = {}
        class FakeClient:
            def __init__(self):
                seen["profile"] = os.getenv("EVIDENT_LOCAL_PROFILE")
                seen["backend"] = os.getenv("EVIDENT_VALIDATOR_BACKEND")
                self.latest_build_result = None
            async def connect(self): return True
            async def list_tools(self): return []
            def model_tools(self, tools): return tools
            async def process_one_package(self, name, tools, baseline_verified=False):
                self.latest_build_result = {"status": "failed", "validation_profile": "strict-docker"}
            async def cleanup(self): pass
        with patch.dict(os.environ, {"EVIDENT_LOCAL_PROFILE": "smoke",
                                     "EVIDENT_VALIDATOR_BACKEND": "docker"}):
            asyncio.run(run_repair_batch(report, self.root / "out", config={"docker": {}}, client_factory=FakeClient))
            self.assertEqual(os.getenv("EVIDENT_LOCAL_PROFILE"), "smoke")
        self.assertEqual(seen, {"profile": "strict-docker", "backend": "docker"})

    def test_model_auth_failure_is_recorded_without_candidate_build(self):
        import asyncio
        report = {"profile": "strict-docker", "dataset_root": str(self.data),
                  "packages": {"failed_match": {"eligible_for_repair": True}},
                  "eligible_packages": ["failed_match"],
                  "summary": {"repair_attempted": 0, "local_verified": 0}}
        class FakeClient:
            def __init__(self):
                self.latest_build_result = None
                self.latest_model_error = None
            async def connect(self): return True
            async def list_tools(self): return []
            def model_tools(self, tools): return tools
            async def process_one_package(self, name, tools, baseline_verified=False):
                self.latest_model_error = "AuthenticationError (HTTP 401)"
            async def cleanup(self): pass
        asyncio.run(run_repair_batch(report, self.root / "out", config={"docker": {}},
                                     client_factory=FakeClient))
        repair = report["packages"]["failed_match"]["repair"]
        self.assertEqual(repair["status"], "environment_error")
        self.assertIn("HTTP 401", repair["reason"])
        self.assertFalse(report["packages"]["failed_match"]["local_verified"])

    def test_budget_stop_does_not_hide_successful_final_validation(self):
        import asyncio
        report = {'profile': 'strict-docker', 'dataset_root': str(self.data),
                  'packages': {'failed_match': {'eligible_for_repair': True, 'build': {'image_id': 'fixed'}}},
                  'eligible_packages': ['failed_match'], 'summary': {'repair_attempted': 0, 'local_verified': 0}}
        class FakeClient:
            async def connect(self): return True
            async def list_tools(self): return []
            def model_tools(self, tools): return tools
            async def process_one_package(self, *args, **kwargs):
                self.latest_model_error = 'ModelCallBudgetExceeded'
                self.latest_build_result = {'status': 'succeeded', 'build_executed': True,
                    'artifacts_checked': True, 'validation_profile': 'strict-docker', 'image_id': 'fixed'}
            async def cleanup(self): pass
        asyncio.run(run_repair_batch(report, self.root / 'out-budget', config={'docker': {}}, client_factory=FakeClient))
        self.assertTrue(report['packages']['failed_match']['local_verified'])
        self.assertEqual(report['packages']['failed_match']['stop_reason'], 'ModelCallBudgetExceeded')

    def test_repair_batch_passes_validator_settings_to_client_and_server(self):
        import asyncio
        import json
        import os
        from config_utils import load_config
        report = {"profile": "strict-docker", "dataset_root": str(self.data),
                  "packages": {"failed_match": {"eligible_for_repair": True}},
                  "eligible_packages": ["failed_match"],
                  "summary": {"repair_attempted": 0, "local_verified": 0}}
        custom = {"target": {"architecture": "riscv64"},
                  "functional_review": {"registry_path": "trusted-registry.json"},
                  "docker": {"image": "custom-riscv-image:fixed", "timeout_seconds": 99,
                             "repo_mirror": "https://example.invalid", "rpmbuild_defines": ["foo bar"]}}
        seen = {}
        class FakeClient:
            def __init__(self):
                seen["config"] = load_config()
                seen["path"] = os.getenv("EVIDENT_LOCAL_CONFIG_PATH")
                self.latest_build_result = None
            async def connect(self): return True
            async def list_tools(self): return []
            def model_tools(self, tools): return tools
            async def process_one_package(self, name, tools, baseline_verified=False):
                self.latest_build_result = {"status": "failed"}
            async def cleanup(self): pass
        asyncio.run(run_repair_batch(report, self.root / "out", config=custom, client_factory=FakeClient))
        self.assertEqual(seen["config"]["docker"]["image"], "custom-riscv-image:fixed")
        self.assertEqual(seen["config"].get("functional_review",{}).get("registry_path"), "trusted-registry.json")
        self.assertEqual(seen["config"]["docker"]["timeout_seconds"], 99)
        self.assertEqual(seen["config"]["docker"]["rpmbuild_defines"], ["foo bar"])
        self.assertTrue(Path(seen["path"]).is_file())
        self.assertIsNone(os.getenv("EVIDENT_LOCAL_CONFIG_PATH"))

    def test_repair_under_different_image_is_not_counted_verified(self):
        import asyncio
        report = {"profile": "strict-docker", "dataset_root": str(self.data),
                  "packages": {"failed_match": {"eligible_for_repair": True,
                                                 "build": {"image_id": "sha256:baseline"}}},
                  "eligible_packages": ["failed_match"],
                  "summary": {"repair_attempted": 0, "local_verified": 0}}
        class FakeClient:
            def __init__(self): self.latest_build_result = None
            async def connect(self): return True
            async def list_tools(self): return []
            def model_tools(self, tools): return tools
            async def process_one_package(self, name, tools, baseline_verified=False):
                self.latest_build_result = {"status": "succeeded", "artifacts_checked": True,
                                            "validation_profile": "strict-docker", "image_id": "sha256:other"}
            async def cleanup(self): pass
        asyncio.run(run_repair_batch(report, self.root / "out", config={"docker": {}}, client_factory=FakeClient))
        self.assertEqual(report["summary"]["local_verified"], 0)

    def test_repair_batch_requires_baseline_validation_config(self):
        import asyncio
        report = {"profile": "strict-docker", "eligible_packages": ["failed_match"]}
        with self.assertRaisesRegex(ValueError, "config"):
            asyncio.run(run_repair_batch(report, self.root / "out"))

    def test_osc_requires_explicit_project_before_invocation(self):
        package = self.data / "failed_match"
        result = run_osc_build_result(package, package.name, {"osc": {"api_url": "https://api.opensuse.org", "project": "your_obs_project"}},
                                      self.root / "osc")
        self.assertEqual(result["status"], "environment_error")
        self.assertIn("project", result["reason"].lower())

    def test_osc_unavailable_is_environment_error(self):
        package = self.data / "failed_match"
        config = {"osc": {"api_url": "https://api.opensuse.org", "project": "example:project",
                          "repository": "standard", "architecture": "riscv64"}}
        with patch("tools.validation.osc_build.shutil.which", return_value=None):
            result = run_osc_build_result(package, package.name, config, self.root / "osc")
        self.assertEqual(result["status"], "environment_error")
        self.assertIn("osc", result["reason"].lower())

    def test_osc_timeout_preserves_partial_log(self):
        package = self.data / "failed_match"
        config = {"osc": {"api_url": "https://api.opensuse.org", "project": "example:project",
                          "repository": "standard", "architecture": "riscv64", "timeout_seconds": 1}}
        import subprocess
        with patch("tools.validation.osc_build.shutil.which", return_value="/usr/bin/osc"), \
             patch("tools.validation.osc_build.subprocess.run",
                   side_effect=subprocess.TimeoutExpired("osc", 1, output=b"partial build log")):
            result = run_osc_build_result(package, package.name, config, self.root / "osc")
        self.assertEqual(result["status"], "timeout")
        self.assertIn("partial build log", Path(result["log_path"]).read_text(encoding="utf-8"))

    def test_osc_dependency_download_failure_is_environment_error(self):
        package = self.data / "failed_match"
        config = {"osc": {"api_url": "https://api.opensuse.org", "project": "example:project",
                          "repository": "standard", "architecture": "riscv64"}}
        import subprocess
        with patch("tools.validation.osc_build.shutil.which", return_value="/usr/bin/osc"), \
             patch("tools.validation.osc_build.subprocess.run",
                   return_value=subprocess.CompletedProcess("osc", 1, "failed to download dependency")):
            result = run_osc_build_result(package, package.name, config, self.root / "osc")
        self.assertEqual(result["status"], "environment_error")
        self.assertEqual(result["validation_profile"], "osc-local")

    def test_osc_success_requires_checked_binary_and_source_rpms(self):
        package = self.data / "failed_match"
        config = {"osc": {"api_url": "https://api.opensuse.org", "project": "example:project",
                          "repository": "standard", "architecture": "riscv64"}}
        import subprocess
        def fake_run(command, **kwargs):
            if command[0] == "osc":
                kept = Path(command[command.index("--keep-pkgs") + 1])
                kept.mkdir(parents=True)
                (kept / "demo-1.riscv64.rpm").write_bytes(b"binary")
                (kept / "demo-1.src.rpm").write_bytes(b"source")
                return subprocess.CompletedProcess(command, 0, "build done")
            tag = "1" if "src.rpm" in command[-1] else "0"
            arch = "noarch" if tag == "1" else "riscv64"
            return subprocess.CompletedProcess(command, 0, f"demo\t{arch}\t{tag}\n")
        with patch("tools.validation.osc_build.shutil.which", return_value="/usr/bin/osc"), \
             patch("tools.validation.osc_build.subprocess.run", side_effect=fake_run):
            result = run_osc_build_result(package, package.name, config, self.root / "osc")
        self.assertEqual(result["status"], "succeeded")
        self.assertTrue(result["artifacts_checked"])
        self.assertEqual(len(result["artifacts"]), 2)
        self.assertIn("--local-package", result["command"])
        self.assertIn("--vm-type=qemu", result["command"])
        self.assertIsNone(result["platform"])
        self.assertEqual(result["target_architecture"], "riscv64")


if __name__ == "__main__":
    unittest.main()
