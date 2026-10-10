"""Orchestrate and independently audit a selected RISC-V RPM run."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tools.dataset.preflight import inspect_package
from tools.validation.baseline import _stage, check_local_environment, check_original_failure
from tools.validation.local_result import file_sha256

PINNED_IMAGE_ID = "sha256:d5ab38cbbae6bdd93f70f2767e36fb384a1150bda3269aa1e82f4da3e02bd228"
SELECTION_SCHEMA = "evident-riscv-ten-case-selection.1"
PYTHON313_SELECTION_SCHEMA = "evident-riscv-python313-selection.1"
RUN_SCHEMA = "evident-riscv-selection-run.1"
CASE_TIMEOUT_SECONDS = 18000
_TERMINAL_STATES = {
    "verified", "repair_failed", "baseline_mismatch", "input_error",
    "environment_error", "timeout", "not_attempted",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def _sha256(path: Path) -> str:
    return file_sha256(path)


def load_selection(manifest_path: Path) -> dict:
    manifest_path = Path(manifest_path).resolve(strict=True)
    selection = json.loads(manifest_path.read_text(encoding="utf-8"))
    schema = selection.get("schema_version")
    if schema not in {SELECTION_SCHEMA, PYTHON313_SELECTION_SCHEMA}:
        raise ValueError("Unsupported selection manifest schema")
    cases = selection.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("Manifest must contain at least one case")
    if schema == SELECTION_SCHEMA and selection.get("case_count") != len(cases):
        raise ValueError("Manifest case count differs from its cases")
    if schema == PYTHON313_SELECTION_SCHEMA:
        primary = sum(isinstance(case, dict) and case.get("role") == "primary" for case in cases)
        reserve = sum(isinstance(case, dict) and case.get("role") == "reserve" for case in cases)
        if (primary + reserve != len(cases) or selection.get("primary_count") != primary
                or selection.get("reserve_count") != reserve):
            raise ValueError("Manifest role counts differ from its cases")
    root = Path(selection.get("dataset_root", "")).resolve(strict=True)
    names = []
    for case in cases:
        name = case.get("directory") if isinstance(case, dict) else None
        if not isinstance(name, str) or not name or name in {".", ".."} or Path(name).name != name:
            raise ValueError(f"Unsafe package directory in manifest: {name!r}")
        names.append(name)
        package = (root / name).resolve(strict=True)
        if not package.is_relative_to(root) or not package.is_dir():
            raise ValueError(f"Package path escapes the dataset root: {name}")
    if len(names) != len(set(names)):
        raise ValueError("Manifest contains duplicate package names")
    selection["dataset_root"] = str(root)
    selection["manifest_path"] = str(manifest_path)
    selection["manifest_sha256"] = _sha256(manifest_path)
    return selection


def validate_output_dir(output_dir: Path, dataset_root: Path) -> Path:
    output_dir = Path(output_dir).resolve()
    dataset_root = Path(dataset_root).resolve(strict=True)
    if output_dir == dataset_root or output_dir.is_relative_to(dataset_root):
        raise ValueError("Run output must be outside the original dataset")
    if output_dir.exists():
        raise FileExistsError(f"Run output already exists: {output_dir}")
    return output_dir


def _effective_strict_config(config: dict) -> dict:
    effective = dict(config)
    docker = dict(config.get("docker", {}) or {})
    docker.update(profile="strict-docker", install_buildrequires=True,
                  rpmbuild_nodeps=False, refresh=True)
    effective["docker"] = docker
    return effective


def preflight_selection(selection: dict, repo_root: Path, config: dict) -> dict:
    """Verify every input, model setting, and the pinned RISC-V runtime."""
    del repo_root  # The package dataset and its provenance are fixed by the manifest.
    result: dict[str, Any] = {
        "status": "ready", "checked_at": _utc_now(), "dataset_root": selection["dataset_root"],
        "image_id_expected": PINNED_IMAGE_ID, "cases": [], "environment": None,
    }
    model = os.getenv("LLM_MODEL", "")
    api_key_present = bool(os.getenv("OPENAI_API_KEY") or os.getenv("API_KEY"))
    if not api_key_present or not model:
        result["status"] = "environment_error"
        result["model"] = {"configured": False, "reason": "Model API key or LLM_MODEL is missing"}
    else:
        result["model"] = {"configured": True, "model": model}

    config = _effective_strict_config(config)
    image = str((config.get("docker", {}) or {}).get("image", ""))
    if image != PINNED_IMAGE_ID:
        result["status"] = "environment_error"
        result["environment"] = {"status": "environment_error", "reason": "Configured image is not the pinned RISC-V image ID"}
    else:
        environment = check_local_environment(config)
        result["environment"] = environment
        if environment.get("status") != "ready" or environment.get("image_id") != PINNED_IMAGE_ID:
            result["status"] = "environment_error"

    root = Path(selection["dataset_root"])
    for case in selection["cases"]:
        name = case["directory"]
        package = root / name
        info = inspect_package(package)
        obs_logs = sorted(package.glob("obs_log_*.txt"))
        specs = sorted(package.glob("*.spec"))
        reasons = []
        if info.get("status") != "ready":
            reasons.append(f"input status is {info.get('status')}: {info.get('reason', '')}")
        if info.get("input_sha256") != case.get("input_sha256"):
            reasons.append("input_sha256 mismatch")
        if len(specs) != 1 or _sha256(specs[0]) != case.get("spec_sha256"):
            reasons.append("spec_sha256 mismatch")
        if len(obs_logs) != 1 or _sha256(obs_logs[0]) != case.get("obs_log_sha256"):
            reasons.append("obs_log_sha256 mismatch")
        original = check_original_failure(obs_logs[0]) if len(obs_logs) == 1 else {"status": "unknown", "reason": "Expected exactly one OBS log"}
        if original.get("status") != "ready":
            reasons.append(f"original failure evidence is {original.get('status')}: {original.get('reason', '')}")
        if len(obs_logs) == 1:
            actual_stage = _stage(obs_logs[0].read_text(encoding="utf-8", errors="replace"))
            if actual_stage != str(case.get("original_failure_stage", "")).lower():
                reasons.append(f"original failure stage mismatch: {actual_stage}")
        item = {
            "directory": name, "status": "ready" if not reasons else "input_error",
            "input_sha256": info.get("input_sha256"), "spec_sha256": _sha256(specs[0]) if len(specs) == 1 else None,
            "obs_log_sha256": _sha256(obs_logs[0]) if len(obs_logs) == 1 else None,
            "original_failure": original, "reason": "; ".join(reasons),
        }
        result["cases"].append(item)
        if reasons and result["status"] == "ready":
            result["status"] = "input_error"
    return result


def _kill_process_tree(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
    else:
        process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)


def _run_case_process(command: list[str], *, cwd: Path, env: dict, timeout: int,
                      stdout_path: Path, stderr_path: Path) -> subprocess.CompletedProcess:
    creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
        process = subprocess.Popen(command, cwd=cwd, env=env,
                                   stdout=stdout, stderr=stderr,
                                   creationflags=creationflags)
        try:
            returncode = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_process_tree(process)
            raise TimeoutError(f"Case exceeded {timeout} seconds")
    return subprocess.CompletedProcess(command, returncode)


def _model_auth_failure(text: str) -> bool:
    lowered = text.lower()
    auth_rejected = re.search(r"(?:http(?: status)?|status[_ ]code|error code)\D{0,8}(?:401|403)", lowered)
    return bool(auth_rejected) or 'authenticationerror' in lowered


def _model_outage(text: str) -> bool:
    lowered = text.lower()
    return _model_auth_failure(text) or any(token in lowered for token in (
        "apiconnectionerror", "connectionerror",
        "connection refused", "name resolution",
        "temporary failure in name resolution", "network is unreachable", "connecterror",
    ))


def run_selection(selection: dict, output_dir: Path, config_path: Path,
                  case_timeout_s: int = CASE_TIMEOUT_SECONDS) -> dict:
    output_dir = Path(output_dir).resolve(strict=True)
    run_path = output_dir / "run.json"
    run = {
        "schema_version": RUN_SCHEMA, "status": "running", "started_at": _utc_now(),
        "manifest_path": selection["manifest_path"], "manifest_sha256": selection["manifest_sha256"],
        "dataset_root": selection["dataset_root"], "cases": {},
    }
    _write_json(run_path, run)
    cli = Path(__file__).resolve().parents[2] / "scripts" / "run_local_batch.py"
    outage = False
    for case in selection["cases"]:
        name = case["directory"]
        case_dir = output_dir / "cases" / name
        log_dir = output_dir / "process-logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        entry = {"status": "running", "started_at": _utc_now(), "returncode": None}
        if outage:
            entry["model_environment_error"] = True
            entry["reason"] = "Earlier case encountered a global model API outage; run baseline only"
        run["cases"][name] = entry
        _write_json(run_path, run)
        command = [
            sys.executable, str(cli), "--root", selection["dataset_root"],
            "--output-dir", str(case_dir), "--profile", "strict-docker",
            "--package", name, "--limit", "0",
        ]
        if not outage:
            command.append("--repair")
        env = os.environ.copy()
        env["EVIDENT_LOCAL_CONFIG_PATH"] = str(Path(config_path).resolve(strict=True))
        env["EVIDENT_LOCAL_PROFILE"] = "strict-docker"
        env["EVIDENT_VALIDATOR_BACKEND"] = "docker"
        try:
            process_result = _run_case_process(
                command, cwd=cli.parents[1], env=env, timeout=case_timeout_s,
                stdout_path=log_dir / f"{name}.stdout.txt",
                stderr_path=log_dir / f"{name}.stderr.txt",
            )
            entry.update(returncode=process_result.returncode,
                         status="completed" if process_result.returncode == 0 else "process_error")
            report_path = case_dir / "report.json"
            if report_path.is_file():
                case_report = json.loads(report_path.read_text(encoding="utf-8"))
                package_report = case_report.get("packages", {}).get(name, {})
                entry["baseline_status"] = (package_report.get("baseline") or {}).get("status")
                entry["repair_status"] = (package_report.get("repair") or {}).get("status")
                entry["repair_attempted"] = bool(package_report.get("local_verified") is not None or case_report.get("summary", {}).get("repair_attempted"))
                repair_text = json.dumps(package_report.get("repair", {}), ensure_ascii=False)
                if _model_outage(repair_text):
                    # A per-case connection failure does not prove later cases cannot connect.
                    outage = outage or _model_auth_failure(repair_text)
                    entry["model_environment_error"] = True
            if process_result.returncode != 0:
                entry["reason"] = f"Local batch exited with code {process_result.returncode}"
        except TimeoutError as exc:
            entry.update(status="timeout", reason=str(exc))
        except Exception as exc:
            entry.update(status="environment_error", reason=f"Case process failed: {type(exc).__name__}: {exc}")
        entry["finished_at"] = _utc_now()
        run["cases"][name] = entry
        _write_json(run_path, run)
    run.update(status="completed", finished_at=_utc_now())
    _write_json(run_path, run)
    return run


def _verify_repair(entry: dict, expected_image: str) -> tuple[bool, str]:
    repair = entry.get("repair") or {}
    baseline_build = entry.get("build") or {}
    if repair.get("status") != "succeeded":
        return False, "repair did not report a successful validated build"
    if repair.get("validation_profile") != "strict-docker" or repair.get("image_id") != expected_image:
        return False, "repair did not use the pinned strict-docker image"
    if repair.get("image_id") != baseline_build.get("image_id"):
        return False, "repair image differs from baseline image"
    log = Path(repair.get("log_path", ""))
    if not log.is_file() or _sha256(log) != repair.get("log_sha256"):
        return False, "repair build log is missing or its SHA-256 differs"
    artifacts = repair.get("artifacts") or []
    source_ok = False
    binary_ok = False
    for artifact in artifacts:
        path = Path(artifact.get("path", ""))
        if not path.is_file() or _sha256(path) != artifact.get("sha256"):
            return False, "RPM artifact is missing or its SHA-256 differs"
        if artifact.get("source_package"):
            source_ok = True
        elif artifact.get("arch") in {"riscv64", "noarch"}:
            binary_ok = True
    if repair.get("artifacts_checked") is not True or not source_ok or not binary_ok:
        return False, "expected checked source RPM and riscv64/noarch binary RPM are missing"
    return True, "RPMs, build log, image and strict profile independently verified"


def _build_diagnostic(entry: dict) -> str | None:
    build = entry.get("build") or {}
    log_path = Path(build.get("log_path", ""))
    if not log_path.is_file():
        return None
    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    for line in reversed(lines):
        stripped = line.strip()
        if stripped.startswith(("Build dependency installation failed:",
                               "Build dependency parsing failed:",
                               "Build dependency bootstrap failed:",
                               "Repository metadata refresh failed",
                               "Docker build exceeded")):
            return stripped
    return None


def audit_selection(selection: dict, run_dir: Path) -> dict:
    run_dir = Path(run_dir).resolve(strict=True)
    output_cases = {}
    for case in selection["cases"]:
        name = case["directory"]
        case_dir = run_dir / "cases" / name
        report_path = case_dir / "report.json"
        run_path = run_dir / "run.json"
        run = json.loads(run_path.read_text(encoding="utf-8")) if run_path.is_file() else {"cases": {}}
        process = run.get("cases", {}).get(name, {})
        package_path = Path(selection["dataset_root"]) / name
        input_info = inspect_package(package_path)
        reasons = []
        if input_info.get("input_sha256") != case.get("input_sha256"):
            reasons.append("original package tree changed after the manifest was frozen")
        logs = sorted(package_path.glob("obs_log_*.txt"))
        if len(logs) != 1 or _sha256(logs[0]) != case.get("obs_log_sha256"):
            reasons.append("original OBS log changed after the manifest was frozen")
        if not report_path.is_file():
            status = process.get("status", "not_attempted")
            if status == "process_error":
                status = "environment_error"
            if status not in _TERMINAL_STATES:
                status = "not_attempted"
            reason = process.get("reason", "No per-case report was produced")
            output_cases[name] = {"status": status, "reason": reason, "report": str(report_path)}
            continue
        report = json.loads(report_path.read_text(encoding="utf-8"))
        entry = report.get("packages", {}).get(name, {})
        baseline = entry.get("baseline") or {}
        repair = entry.get("repair") or {}
        baseline_status = baseline.get("status")
        repair_log = case_dir / "repairs" / "logs" / f"{name}.log"
        model_connection_error = False
        if repair_log.is_file():
            tail = repair_log.read_text(encoding="utf-8", errors="replace")[-16000:].lower()
            model_connection_error = any(marker in tail for marker in (
                "apiconnectionerror", "model api failed: api", "http 401", "http 403",
            ))
        manifest_path = Path(selection["manifest_path"])
        if not manifest_path.is_file() or _sha256(manifest_path) != selection["manifest_sha256"]:
            reasons.append("selection manifest changed after the run started")
        if reasons:
            status = "input_error"
        elif process.get("status") == "timeout":
            status = "timeout"
        elif (process.get("status") == "environment_error" or process.get("model_environment_error")
              or entry.get("status") == "environment_error" or repair.get("status") == "environment_error"):
            status = "environment_error"
        elif entry.get("input", {}).get("status") != "ready":
            status = "input_error"
        elif baseline_status != "match":
            status = "baseline_mismatch"
        else:
            verified, audit_reason = _verify_repair(entry, PINNED_IMAGE_ID)
            status = "verified" if verified else "repair_failed"
            reasons.append(audit_reason)
        if not reasons and status == "baseline_mismatch":
            reasons.append(baseline.get("reason") or "Local baseline did not match original OBS failure")
        elif not reasons and status == "environment_error":
            reasons.append((process.get('reason') if process.get('model_environment_error') else None)
                           or _build_diagnostic(entry)
                           or (entry.get("build") or {}).get("reason")
                           or baseline.get("reason") or repair.get("reason")
                           or process.get("reason") or "Local validation environment failed")
        elif not reasons and status == "repair_failed":
            reasons.append(repair.get("reason") or "Repair did not produce a validated RPM build")
        if model_connection_error:
            reasons.append("Model API connection failed during repair; see per-case repair log")
        output_cases[name] = {
            "status": status, "reason": "; ".join(reasons) or process.get("reason", ""),
            "baseline_status": baseline_status,
            "repair_status": repair.get("status"),
            "functional_review": repair.get("functional_review") or {"status":"pending","effective_repair":False},
            "repair_attempted": bool(entry.get("repair") is not None),
            "report": str(report_path),
        }

    counts = {state: sum(item["status"] == state for item in output_cases.values())
              for state in sorted(_TERMINAL_STATES)}
    repair_attempted = sum(item.get("repair_attempted", False) for item in output_cases.values())
    summary = {
        "schema_version": RUN_SCHEMA, "selected": len(selection["cases"]), "counts": counts,
        "baseline_reproduced": sum(item.get("baseline_status") == "match" for item in output_cases.values()),
        "repair_attempted": repair_attempted,
        "local_verified": counts["verified"],
        "candidate_build_verified": counts["verified"],
        "functional_pending": sum(x['status']=='verified' and x['functional_review'].get('status')=='pending' for x in output_cases.values()),
        "regressions_found": sum(x['status']=='verified' and x['functional_review'].get('status')=='regression_found' for x in output_cases.values()),
        "effective_repairs": sum(x['status']=='verified' and x['functional_review'].get('effective_repair') is True for x in output_cases.values()),
        "repair_rate": (counts["verified"] / repair_attempted) if repair_attempted else None,
        "manifest_sha256": selection["manifest_sha256"], "cases": output_cases,
        "audited_at": _utc_now(),
    }
    _write_json(run_dir / "summary.json", summary)
    repair_rate_text = "N/A" if summary["repair_rate"] is None else f"{summary['repair_rate']:.1%}"
    lines = [
        "# RISC-V RPM 测试结果", "",
        f"- 选中案例：{summary['selected']}",
        f"- 基线匹配：{summary['baseline_reproduced']}",
        f"- 修复尝试：{repair_attempted}",
        f"- 本地验证成功：{counts['verified']}",
        f"- 修复率：{repair_rate_text}", "",
        "| 案例 | 状态 | 基线 | 修复 | 原因 |", "| --- | --- | --- | --- | --- |",
    ]
    for name, item in output_cases.items():
        lines.append(f"| `{name}` | {item['status']} | {item.get('baseline_status', '')} | {item.get('repair_status', '')} | {item.get('reason', '').replace('|', '/')} |")
    (run_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    run_path = run_dir / "run.json"
    if run_path.is_file():
        run = json.loads(run_path.read_text(encoding="utf-8"))
        failures = counts["environment_error"] + counts["input_error"] + counts["timeout"]
        run.update(status="completed" if failures == 0 else "completed_with_errors",
                   finished_at=run.get("finished_at") or _utc_now(),
                   summary_path=str(run_dir / "summary.json"),
                   local_verified=summary["local_verified"])
        _write_json(run_path, run)
    return summary
