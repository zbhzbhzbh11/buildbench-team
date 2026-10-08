"""Optional local osc build backend. No OBS source upload is performed."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from tools.dataset.preflight import inspect_package, snapshot_package
from tools.validation.local_result import checked_artifacts, file_sha256, initial_result


_DEPENDENCY_ERRORS = (
    "unresolvable", "failed to download", "could not resolve", "buildinfo",
    "buildconfig", "authentication required", "unauthorized", "repository not found",
)


def _osc_settings(config: dict) -> tuple[dict, str | None]:
    raw = dict(config.get("osc", {}) or {})
    settings = {key: raw.get(key) for key in ("api_url", "project", "repository", "architecture")}
    for key, value in settings.items():
        if not value or "your_" in str(value).lower():
            return settings, f"osc-local requires an explicit {key}"
    if settings["architecture"] != "riscv64":
        return settings, "osc-local requires riscv64 architecture"
    return settings, None


def _collect_rpms(kept_dir: Path, output_dir: Path, target_arch: str) -> tuple[list[dict], str | None]:
    manifest_lines = []
    for source in sorted(kept_dir.rglob("*.rpm")):
        if source.is_symlink() or not source.resolve().is_relative_to(kept_dir.resolve()):
            return [], "Unsafe osc RPM artifact path"
        try:
            queried = subprocess.run(
                ["rpm", "-qp", "--qf", "%{NAME}\t%{ARCH}\t%{SOURCEPACKAGE}\n", str(source)],
                capture_output=True, text=True, timeout=30,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            return [], f"RPM metadata query unavailable: {exc}"
        fields = (queried.stdout or "").strip().split("\t")
        if queried.returncode != 0 or len(fields) != 3:
            return [], f"Cannot inspect osc artifact: {source.name}"
        name, arch, source_tag = fields
        group = "SRPMS" if source_tag == "1" else f"RPMS/{arch}"
        relative = Path(group) / source.name
        destination = output_dir / "artifacts" / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        manifest_lines.append(f"{relative.as_posix()}\t{name}\t{arch}\t{source_tag}")
    (output_dir / "artifacts.tsv").write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")
    return checked_artifacts(output_dir, target_arch)


def run_osc_build_result(package_dir: Path, package_name: str, config: dict,
                         output_dir: Path) -> dict:
    """Build a copy of one package with osc and retain checked RPM/SRPM files."""
    package_dir = Path(package_dir).resolve()
    output_dir = Path(output_dir).resolve()
    result = initial_result(output_dir, source_sha256=None, platform=None,
                            image_id=None, profile="osc-local")
    settings, issue = _osc_settings(config)
    result["osc"] = settings
    result["target_architecture"] = settings.get("architecture")
    result["vm_type"] = "qemu"
    result["execution_architecture_observed"] = None
    if issue:
        result["reason"] = issue
        return result
    if output_dir == package_dir or output_dir.is_relative_to(package_dir):
        result["reason"] = "Build output must be outside package source"
        return result
    if output_dir.exists():
        result["reason"] = "Build output directory already exists"
        return result
    input_info = inspect_package(package_dir)
    result["source_sha256"] = input_info["input_sha256"]
    if input_info["status"] != "ready":
        result["reason"] = f"Package input is {input_info['status']}: {input_info['reason']}"
        return result
    if shutil.which("osc") is None:
        result["reason"] = "osc executable is unavailable"
        return result
    output_dir.mkdir(parents=True)
    source_copy = snapshot_package(package_dir, output_dir / "input")
    spec = source_copy / input_info["spec_path"]
    kept = output_dir / "kept-pkgs"
    build_root = output_dir / "buildroot"
    command = [
        "osc", "-A", settings["api_url"], "build", "--vm-type=qemu", "--local-package",
        "--alternative-project", settings["project"], "--root", str(build_root),
        "--keep-pkgs", str(kept), settings["repository"], settings["architecture"],
        spec.name,
    ]
    result["command"] = command
    timeout_seconds = int((config.get("osc", {}) or {}).get("timeout_seconds", 3600))
    log_path = output_dir / "build.log"
    try:
        completed = subprocess.run(command, cwd=source_copy, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, timeout=timeout_seconds)
    except subprocess.TimeoutExpired as exc:
        partial = exc.stdout or exc.output or b""
        if isinstance(partial, bytes):
            partial = partial.decode("utf-8", errors="replace")
        log_path.write_text(partial, encoding="utf-8")
        result.update(status="timeout", log_sha256=file_sha256(log_path),
                      reason=f"osc build exceeded {timeout_seconds} seconds")
        return result
    except (FileNotFoundError, OSError) as exc:
        result["reason"] = f"osc invocation failed: {exc}"
        return result
    log = completed.stdout or ""
    log_path.write_text(log, encoding="utf-8", errors="replace")
    result.update(exit_code=completed.returncode, log_sha256=file_sha256(log_path))
    if completed.returncode != 0:
        environment = any(marker in log.lower() for marker in _DEPENDENCY_ERRORS)
        result.update(status="environment_error" if environment else "failed",
                      reason="osc dependency or repository failure" if environment else "osc build failed")
        return result
    artifacts, issue = _collect_rpms(kept, output_dir, settings["architecture"])
    result["artifacts"] = artifacts
    result["artifacts_checked"] = issue is None
    result["status"] = "succeeded" if issue is None else "failed"
    result["reason"] = "RPM/SRPM artifacts checked" if issue is None else issue
    return result
