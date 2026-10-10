"""Preflight and reproduce original RISC-V RPM failures as a local batch."""

from __future__ import annotations

import json
import hashlib
import os
import tempfile
from pathlib import Path

from tools.dataset.preflight import inspect_package, snapshot_package
from tools.validation.baseline import check_local_environment, compare_baseline, check_original_failure
from tools.validation.docker_build import run_docker_build_result
from tools.validation.osc_build import run_osc_build_result

_WINDOWS = os.name == "nt"


def _repair_work_dir(output_dir: Path) -> Path:
    """Keep Windows candidate copies below MAX_PATH despite deep report paths."""
    output_dir = Path(output_dir).resolve()
    if not _WINDOWS:
        return output_dir / "repairs" / "work"
    run_id = hashlib.sha256(str(output_dir).encode("utf-8")).hexdigest()[:12]
    work_root = Path(__file__).resolve().parents[4] / '.evident-work' / run_id
    if len(str(work_root)) > 120:
        work_root = Path(tempfile.gettempdir()) / "evident-work" / run_id
    return work_root


def is_model_api_error(error: str | None) -> bool:
    return bool(error and error not in {'ModelCallBudgetExceeded', 'ToolCallBudgetExceeded'})


def _profile_config(config: dict, profile: str) -> dict:
    updated = dict(config)
    updated["docker"] = dict(config.get("docker", {}) or {})
    updated["docker"]["profile"] = profile
    if profile == "strict-docker":
        updated["docker"].update(install_buildrequires=True, rpmbuild_nodeps=False,
                                 refresh=True)
    return updated


def run_local_batch(root: Path, output_dir: Path, package_names: list[str] | None,
                    profile: str, config: dict) -> dict:
    """Write an auditable input/baseline report; never count an unrun repair."""
    if profile not in {"smoke", "strict-docker", "osc-local"}:
        raise ValueError(f"Unknown validation profile: {profile}")
    root = Path(root).resolve(strict=True)
    output_dir = Path(output_dir).resolve()
    if output_dir == root or output_dir.is_relative_to(root):
        raise ValueError("Batch output must be outside the dataset")
    if output_dir.exists():
        raise FileExistsError(f"Batch output already exists: {output_dir}")
    if package_names is None:
        package_names = [p.name for p in sorted(root.iterdir()) if p.is_dir()]
    if len(set(package_names)) != len(package_names):
        raise ValueError("Duplicate package name")
    for name in package_names:
        if name in {"", ".", ".."} or Path(name).name != name or not (root / name).is_dir():
            raise ValueError(f"Invalid or missing package name: {name}")

    output_dir.mkdir(parents=True)
    config = _profile_config(config, profile)
    environment = (check_local_environment(config) if profile != "osc-local"
                   else {"status": "not_probed", "reason": "osc-local checks its configuration per package"})
    packages = {}
    for name in package_names:
        source = root / name
        input_info = inspect_package(source)
        entry = {"status": input_info["status"], "input": input_info,
                 "baseline": None, "build": None, "eligible_for_repair": False}
        packages[name] = entry
        if input_info["status"] != "ready":
            continue
        obs_logs = sorted(source.glob("obs_log_*.txt"))
        if len(obs_logs) != 1:
            entry.update(status="missing_original_log", reason="Exactly one original OBS log is required")
            continue
        original_status = check_original_failure(obs_logs[0])
        entry["original_failure"] = original_status
        if original_status["status"] != "ready":
            entry.update(status=original_status["status"], reason=original_status["reason"])
            continue
        if environment["status"] == "environment_error":
            entry.update(status="environment_error", reason=environment["reason"])
            continue
        package_run = output_dir / name
        snapshot = snapshot_package(source, package_run)
        if profile == "osc-local":
            built = run_osc_build_result(snapshot, name, config, package_run / "baseline")
        else:
            built = run_docker_build_result(snapshot, name, config, package_run / "baseline")
        entry["build"] = built
        baseline = compare_baseline(obs_logs[0], built)
        entry["baseline"] = baseline
        entry["status"] = baseline["status"]
        entry["eligible_for_repair"] = baseline["status"] == "match" and profile != "smoke"

    summary = {
        "selected": len(packages),
        "input_ready": sum(x["input"]["status"] == "ready" for x in packages.values()),
        "baseline_reproduced": sum(x["eligible_for_repair"] for x in packages.values()),
        "local_verified": 0,
        "environment_error": sum(x["status"] == "environment_error" for x in packages.values()),
        "baseline_mismatch": sum(x["status"] == "mismatch" for x in packages.values()),
        "repair_attempted": 0,
    }
    report = {"profile": profile, "dataset_root": str(root), "output_dir": str(output_dir),
              "environment": environment, "summary": summary, "packages": packages,
              "eligible_packages": [name for name, entry in packages.items()
                                    if entry["eligible_for_repair"]]}
    (output_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


async def run_repair_batch(report: dict, output_dir: Path, config: dict | None = None,
                           client_factory=None) -> dict:
    """Repair only comparable baselines, using the structured local result."""
    if report["profile"] not in {"strict-docker", "osc-local"}:
        raise ValueError("Only strict-docker or osc-local baselines can enter repair")
    eligible = report.get("eligible_packages", [])
    if not eligible:
        return report
    if config is None:
        raise ValueError("Repair batch requires the baseline validation config")
    if client_factory is None:
        from client import AutoRepairClient
        client_factory = AutoRepairClient
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    overrides = {"EVIDENT_LOCAL_PROFILE": report["profile"],
                 "EVIDENT_VALIDATOR_BACKEND": "osc-local" if report["profile"] == "osc-local" else "docker"}
    if config is not None:
        effective = _profile_config(config, report["profile"])
        effective["validator"] = {"backend": overrides["EVIDENT_VALIDATOR_BACKEND"]}
        local_config = {section: effective.get(section, {}) or {}
                        for section in ("target", "docker", "osc", "validator", "functional_review")}
        config_path = output_dir / "repair-validation-config.json"
        config_path.write_text(json.dumps(local_config, ensure_ascii=False, indent=2), encoding="utf-8")
        overrides["EVIDENT_LOCAL_CONFIG_PATH"] = str(config_path)
    if report["profile"] == "osc-local" and config is not None:
        osc = config.get("osc", {}) or {}
        for key, env_name in (("api_url", "EVIDENT_OSC_API_URL"),
                              ("project", "EVIDENT_OSC_PROJECT"),
                              ("repository", "EVIDENT_OSC_REPOSITORY"),
                              ("architecture", "EVIDENT_OSC_ARCHITECTURE")):
            if osc.get(key):
                overrides[env_name] = str(osc[key])
    previous = {name: os.environ.get(name) for name in overrides}
    os.environ.update(overrides)
    client = None
    try:
        client = client_factory()
        client.base_dir = report["dataset_root"]
        client.temp_work_dir = str(_repair_work_dir(output_dir))
        client.result_dir = str(output_dir / "repairs" / "results")
        client.log_dir = str(output_dir / "repairs" / "logs")
        report["repair_work_dir"] = client.temp_work_dir
        for directory in (client.temp_work_dir, client.result_dir, client.log_dir):
            Path(directory).mkdir(parents=True, exist_ok=True)
        if not await client.connect():
            raise RuntimeError("Cannot connect to the MCP repair server")
        tools = client.model_tools(await client.list_tools())
        for name in eligible:
            entry = report["packages"][name]
            if not entry.get("eligible_for_repair"):
                continue
            report["summary"]["repair_attempted"] += 1
            client.latest_build_result = None
            client.latest_model_error = None
            try:
                await client.process_one_package(name, tools, baseline_verified=True)
                result = client.latest_build_result
                model_error = getattr(client, "latest_model_error", None)
                entry['last_actual_build'] = getattr(client, 'last_actual_build', None) or (
                    result if result and result.get('build_executed') is not False else None)
                entry['last_tool_feedback'] = getattr(client, 'last_tool_feedback', None)
                entry['model_error'] = model_error
                if is_model_api_error(model_error):
                    entry["repair"] = {"status": "environment_error",
                                       "reason": f"Model API failed: {model_error}",
                                       "primary_cause": "model_api", "build_executed": False}
                elif entry['last_tool_feedback'] and entry['last_tool_feedback'].get('status') in {'environment_error', 'timeout'}:
                    entry['repair'] = entry['last_tool_feedback']
                elif result is None:
                    entry["repair"] = {"status": "not_validated",
                                       "reason": "No candidate build result"}
                else:
                    entry["repair"] = result
                if model_error in {'ModelCallBudgetExceeded', 'ToolCallBudgetExceeded'}:
                    entry['stop_reason'] = model_error
                verified = bool(result and result.get("status") == "succeeded"
                                and result.get('build_executed') is not False
                                and not is_model_api_error(model_error)
                                and entry['repair'].get('status') == 'succeeded'
                                and result.get("artifacts_checked") is True
                                and result.get("validation_profile") == report["profile"])
                baseline_build = entry.get("build") or {}
                if report["profile"] == "strict-docker":
                    verified = verified and bool(baseline_build.get("image_id")) and (
                        result.get("image_id") == baseline_build.get("image_id"))
                else:
                    verified = verified and bool(baseline_build.get("osc")) and (
                        result.get("osc") == baseline_build.get("osc")) and result.get("vm_type") == "qemu"
                entry['candidate_build_verified'] = verified
                functional=(result or {}).get('functional_review') or {'status':'pending','effective_repair':False,'reason':'Legacy or absent functional evidence'}
                entry['functional_review']=functional
                entry['effective_repair']=verified and functional.get('effective_repair') is True
                entry["local_verified"] = verified
                if verified:
                    report["summary"]["local_verified"] += 1
            except Exception as exc:
                entry["repair"] = {"status": "environment_error", "reason": str(exc)}
                entry["local_verified"] = False
            (output_dir / "report.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    finally:
        try:
            if client is not None:
                await client.cleanup()
        finally:
            for name, value in previous.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
    report['summary'].update(candidate_build_verified=sum(p.get('local_verified') is True for p in report['packages'].values()),
        functional_pending=sum(p.get('local_verified') is True and p.get('functional_review',{}).get('status','pending')=='pending' for p in report['packages'].values()),
        regressions_found=sum(p.get('local_verified') is True and p.get('functional_review',{}).get('status')=='regression_found' for p in report['packages'].values()),
        effective_repairs=sum(p.get('effective_repair') is True for p in report['packages'].values()))
    (output_dir/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    return report
