import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.validation.ten_case_run import (
    PINNED_IMAGE_ID,
    audit_selection,
    load_selection,
    preflight_selection,
    run_selection,
    validate_output_dir,
    _verify_repair,
    _model_outage,
    _build_diagnostic,
    _run_case_process,
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fixture(root: Path, count: int = 10) -> tuple[Path, dict]:
    dataset = root / "dataset"
    dataset.mkdir()
    cases = []
    for number in range(count):
        name = f"failed_case-{number}"
        package = dataset / name
        package.mkdir()
        spec = package / f"case-{number}.spec"
        spec.write_text("Name: case\nVersion: 1\nRelease: 1\nSource0: source.tar.gz\n", encoding="utf-8")
        (package / "source.tar.gz").write_bytes(b"source")
        log = package / "obs_log_case.txt"
        log.write_text("Bad exit status 1 (%build)\n", encoding="utf-8")
        metadata = package / "obs_meta_case.json"
        metadata.write_text(json.dumps({"@attributes": {"code": "failed"}}), encoding="utf-8")
        from tools.dataset.preflight import inspect_package

        info = inspect_package(package)
        cases.append({
            "directory": name,
            "input_sha256": info["input_sha256"],
            "spec_sha256": _sha(spec),
            "obs_log_sha256": _sha(log),
            "original_failure_stage": "%build",
        })
    manifest = root / "manifest.json"
    manifest.write_text(json.dumps({
        "schema_version": "evident-riscv-ten-case-selection.1",
        "dataset_root": str(dataset),
        "case_count": count,
        "cases": cases,
    }), encoding="utf-8")
    return manifest, json.loads(manifest.read_text(encoding="utf-8"))


def _python313_manifest(manifest: Path) -> None:
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data.pop("case_count")
    data["schema_version"] = "evident-riscv-python313-selection.1"
    data["primary_count"] = 12
    data["reserve_count"] = 2
    for index, case in enumerate(data["cases"]):
        case["role"] = "primary" if index < 12 else "reserve"
    manifest.write_text(json.dumps(data), encoding="utf-8")


class TenCaseRunTests(unittest.TestCase):
    def test_fourteen_case_selection_loads_and_runs_every_primary_and_reserve(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest, _ = _fixture(root, count=14)
            _python313_manifest(manifest)
            selection = load_selection(manifest)
            run_dir = root / "run"
            run_dir.mkdir()
            config_path = root / "config.json"
            config_path.write_text("{}", encoding="utf-8")
            commands = []

            def fake_run(command, **kwargs):
                commands.append(command)
                return subprocess.CompletedProcess(command, 0)

            with patch("tools.validation.ten_case_run._run_case_process", side_effect=fake_run):
                result = run_selection(selection, run_dir, config_path, case_timeout_s=1)
            summary = audit_selection(selection, run_dir)
            self.assertEqual(len(commands), 14)
            self.assertEqual(len(result["cases"]), 14)
            self.assertEqual(summary["selected"], 14)
            self.assertEqual(summary["counts"]["not_attempted"], 14)
            self.assertEqual(commands[-1][commands[-1].index("--package") + 1], "failed_case-13")

    def test_selection_rejects_declared_count_that_excludes_reserves(self):
        with tempfile.TemporaryDirectory() as temp:
            manifest, _ = _fixture(Path(temp), count=14)
            _python313_manifest(manifest)
            data = json.loads(manifest.read_text(encoding="utf-8"))
            data["reserve_count"] = 1
            manifest.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "count"):
                load_selection(manifest)

    def test_case_process_preserves_non_utf8_stdout_and_stderr(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            stdout_path = root / "stdout.txt"
            stderr_path = root / "stderr.txt"
            script = "import sys; sys.stdout.buffer.write(b'out\\xff'); sys.stderr.buffer.write(b'err\\xfe'); sys.exit(1)"

            result = _run_case_process(
                [sys.executable, "-c", script], cwd=root, env=os.environ.copy(),
                timeout=10, stdout_path=stdout_path, stderr_path=stderr_path,
            )

            self.assertEqual(result.returncode, 1)
            self.assertEqual(stdout_path.read_bytes(), b"out\xff")
            self.assertEqual(stderr_path.read_bytes(), b"err\xfe")

    def test_case_process_timeout_preserves_partial_output(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            stdout_path = root / "stdout.txt"
            stderr_path = root / "stderr.txt"
            script = "import sys, time; sys.stdout.buffer.write(b'partial\\xff'); sys.stdout.flush(); time.sleep(30)"

            with self.assertRaises(TimeoutError):
                _run_case_process(
                    [sys.executable, "-c", script], cwd=root, env=os.environ.copy(),
                    timeout=1, stdout_path=stdout_path, stderr_path=stderr_path,
                )

            self.assertEqual(stdout_path.read_bytes(), b"partial\xff")

    def test_model_outage_classifier_requires_an_api_or_network_error(self):
        self.assertTrue(_model_outage("APIConnectionError"))
        self.assertTrue(_model_outage("API error code: 401"))
        self.assertFalse(_model_outage("issue 401 in the package version"))

    def test_build_diagnostic_reports_dependency_install_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            log = Path(temp) / "build.log"
            log.write_text("noise\nBuild dependency installation failed: python313-devel\n", encoding="utf-8")
            self.assertEqual(_build_diagnostic({"build": {"log_path": str(log)}}),
                             "Build dependency installation failed: python313-devel")

    def test_load_selection_rejects_duplicate_and_unsafe_names(self):
        with tempfile.TemporaryDirectory() as temp:
            manifest, data = _fixture(Path(temp))
            data["cases"][1]["directory"] = data["cases"][0]["directory"]
            manifest.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate"):
                load_selection(manifest)

            data["cases"][1]["directory"] = "..\\escape"
            manifest.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_selection(manifest)

    def test_preflight_detects_changed_input_and_never_echoes_secret(self):
        with tempfile.TemporaryDirectory() as temp:
            manifest, _ = _fixture(Path(temp))
            selection = load_selection(manifest)
            package = Path(selection["dataset_root"]) / selection["cases"][0]["directory"]
            (package / "source.tar.gz").write_bytes(b"changed")
            secret = "should-never-appear"
            with patch.dict(os.environ, {"OPENAI_API_KEY": secret, "LLM_MODEL": "gpt-5.6-luna"}), patch(
                "tools.validation.ten_case_run.check_local_environment",
                return_value={"status": "ready", "image_id": PINNED_IMAGE_ID},
            ):
                result = preflight_selection(selection, Path(temp), {"docker": {"image": PINNED_IMAGE_ID}})
            serialized = json.dumps(result)
            self.assertNotIn(secret, serialized)
            self.assertEqual(result["status"], "input_error")
            self.assertIn("input_sha256", result["cases"][0]["reason"])

    def test_preflight_rejects_wrong_image_and_reports_missing_model_config(self):
        with tempfile.TemporaryDirectory() as temp:
            manifest, _ = _fixture(Path(temp))
            selection = load_selection(manifest)
            with patch.dict(os.environ, {"OPENAI_API_KEY": "x", "LLM_MODEL": "gpt-5.6-luna"}):
                wrong = preflight_selection(selection, Path(temp), {"docker": {"image": "wrong"}})
            self.assertEqual(wrong["status"], "environment_error")
            with patch.dict(os.environ, {}, clear=True):
                missing = preflight_selection(selection, Path(temp), {"docker": {"image": "pinned"}})
            self.assertEqual(missing["status"], "environment_error")
            self.assertNotIn("OPENAI_API_KEY", json.dumps(missing))

    def test_output_directory_must_be_new_and_outside_dataset(self):
        with tempfile.TemporaryDirectory() as temp:
            manifest, data = _fixture(Path(temp))
            dataset = Path(data["dataset_root"])
            with self.assertRaises(ValueError):
                validate_output_dir(dataset / "output", dataset)
            existing = Path(temp) / "existing"
            existing.mkdir()
            with self.assertRaises(FileExistsError):
                validate_output_dir(existing, dataset)

    def test_run_continues_after_case_failure_and_timeout(self):
        with tempfile.TemporaryDirectory() as temp:
            manifest, _ = _fixture(Path(temp))
            selection = load_selection(manifest)
            run_dir = Path(temp) / "run"
            run_dir.mkdir()
            config_path = Path(temp) / "config.json"
            config_path.write_text("{}", encoding="utf-8")
            calls = []

            def fake_run(command, **kwargs):
                name = command[command.index("--package") + 1]
                calls.append(name)
                if len(calls) == 1:
                    raise OSError("simulated child failure")
                if len(calls) == 2:
                    raise TimeoutError("simulated timeout")
                class Result:
                    returncode = 0
                    stdout = "done"
                    stderr = ""
                return Result()

            with patch("tools.validation.ten_case_run._run_case_process", side_effect=fake_run):
                result = run_selection(selection, run_dir, config_path, case_timeout_s=1)
            self.assertEqual(len(calls), 10)
            self.assertEqual(result["cases"][calls[0]]["status"], "environment_error")
            self.assertEqual(result["cases"][calls[1]]["status"], "timeout")
            self.assertTrue((run_dir / "run.json").is_file())

    def test_model_outage_switches_remaining_cases_to_baseline_only(self):
        with tempfile.TemporaryDirectory() as temp:
            manifest, _ = _fixture(Path(temp))
            selection = load_selection(manifest)
            run_dir = Path(temp) / "run"
            run_dir.mkdir()
            config_path = Path(temp) / "config.json"
            config_path.write_text("{}", encoding="utf-8")
            commands = []

            def fake_run(command, **kwargs):
                commands.append(command)
                name = command[command.index("--package") + 1]
                if len(commands) == 1:
                    case_dir = Path(command[command.index("--output-dir") + 1])
                    case_dir.mkdir(parents=True)
                    (case_dir / "report.json").write_text(json.dumps({
                        "packages": {name: {"repair": {"status": "environment_error", "reason": "HTTP 401"}}},
                        "summary": {"repair_attempted": 1},
                    }), encoding="utf-8")
                class Result:
                    returncode = 0
                    stdout = "done"
                    stderr = ""
                return Result()

            with patch("tools.validation.ten_case_run._run_case_process", side_effect=fake_run):
                result = run_selection(selection, run_dir, config_path, case_timeout_s=1)
            self.assertIn("--repair", commands[0])
            self.assertNotIn("--repair", commands[1])
            self.assertEqual(len(commands), 10)
            self.assertTrue(result["cases"][selection["cases"][0]["directory"]]["model_environment_error"])

    def test_transient_connection_error_does_not_skip_other_model_cases(self):
        with tempfile.TemporaryDirectory() as temp:
            manifest,_=_fixture(Path(temp),count=2)
            selection=load_selection(manifest)
            run_dir=Path(temp)/'run';run_dir.mkdir()
            config_path=Path(temp)/'config.json';config_path.write_text('{}',encoding='utf-8')
            commands=[]
            def fake_run(command,**kwargs):
                commands.append(command)
                name=command[command.index('--package')+1]
                case_dir=Path(command[command.index('--output-dir')+1]);case_dir.mkdir(parents=True)
                (case_dir/'report.json').write_text(json.dumps({'packages':{name:{'repair':{'status':'environment_error','reason':'APIConnectionError'}}},'summary':{'repair_attempted':1}}),encoding='utf-8')
                return subprocess.CompletedProcess(command,0)
            with patch('tools.validation.ten_case_run._run_case_process',side_effect=fake_run):
                result=run_selection(selection,run_dir,config_path)
            self.assertTrue(all('--repair' in c for c in commands))
            self.assertTrue(all(v['model_environment_error'] for v in result['cases'].values()))

    def test_baseline_only_api_skip_reports_api_cause_instead_of_build_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            manifest,_=_fixture(Path(temp),count=1);selection=load_selection(manifest)
            run_dir=Path(temp)/'run';case=selection['cases'][0];name=case['directory']
            case_dir=run_dir/'cases'/name;case_dir.mkdir(parents=True)
            entry={'input':{'status':'ready'},'baseline':{'status':'match'},'build':{'reason':'rpmbuild failed'}}
            (case_dir/'report.json').write_text(json.dumps({'packages':{name:entry}}),encoding='utf-8')
            reason='Earlier API authentication failure; run baseline only'
            (run_dir/'run.json').write_text(json.dumps({'cases':{name:{'status':'completed','model_environment_error':True,'reason':reason}}}),encoding='utf-8')
            result=audit_selection(selection,run_dir)
            self.assertEqual(result['cases'][name]['reason'],reason)

    def test_audit_rejects_missing_source_rpm_and_counts_all_cases(self):
        with tempfile.TemporaryDirectory() as temp:
            manifest, _ = _fixture(Path(temp))
            selection = load_selection(manifest)
            run_dir = Path(temp) / "run"
            run_dir.mkdir()
            for case in selection["cases"]:
                (run_dir / "cases" / case["directory"]).mkdir(parents=True)
            result = audit_selection(selection, run_dir)
            self.assertEqual(result["selected"], 10)
            self.assertEqual(sum(result["counts"].values()), 10)
            self.assertEqual(result["counts"]["not_attempted"], 10)
            self.assertTrue((run_dir / "summary.json").is_file())

    def test_repair_audit_requires_binary_and_source_rpm_and_matching_hashes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            binary = root / "package.rpm"
            build_log = root / "build.log"
            binary.write_bytes(b"binary")
            build_log.write_text("built", encoding="utf-8")
            package_report = {
                "build": {"image_id": PINNED_IMAGE_ID},
                "repair": {
                "status": "succeeded", "validation_profile": "strict-docker",
                "image_id": PINNED_IMAGE_ID, "log_path": str(build_log),
                "log_sha256": _sha(build_log), "artifacts_checked": True,
                "artifacts": [{"path": str(binary), "sha256": _sha(binary),
                               "source_package": False, "arch": "riscv64"}],
                },
            }
            ok, reason = _verify_repair(package_report, PINNED_IMAGE_ID)
            self.assertFalse(ok)
            self.assertIn("source RPM", reason)

            source = root / "source.rpm"
            source.write_bytes(b"source")
            package_report["repair"]["artifacts"].append({"path": str(source), "sha256": _sha(source),
                                                           "source_package": True, "arch": "src"})
            self.assertTrue(_verify_repair(package_report, PINNED_IMAGE_ID)[0])
            source.write_bytes(b"changed")
            self.assertFalse(_verify_repair(package_report, PINNED_IMAGE_ID)[0])


if __name__ == "__main__":
    unittest.main()
