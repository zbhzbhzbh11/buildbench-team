import os
import shlex
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

from tools.dataset.preflight import inspect_package
from tools.validation.local_result import checked_artifacts, file_sha256, initial_result


ARCH_TO_PLATFORM = {
    "amd64": "linux/amd64",
    "x86_64": "linux/amd64",
    "arm64": "linux/arm64",
    "aarch64": "linux/arm64",
    "riscv64": "linux/riscv64",
}


def _cfg(config: Dict[str, Any], key: str, default: Any = None) -> Any:
    docker_cfg = config.get("docker", {}) or {}
    validator_cfg = config.get("validator", {}) or {}
    return docker_cfg.get(key, validator_cfg.get(key, default))


def _target_arch(config: Dict[str, Any]) -> str:
    target = (config.get("target", {}) or {}).get("architecture")
    if not target:
        target = (config.get("obs", {}) or {}).get("architecture", "riscv64")
    return str(target).lower()


def _default_platform(config: Dict[str, Any]) -> Optional[str]:
    return ARCH_TO_PLATFORM.get(_target_arch(config))


def _find_spec(package_dir: Path, package_name: str) -> Path:
    normalized = package_name.removeprefix("failed_")
    preferred = package_dir / f"{normalized}.spec"
    if preferred.is_file():
        return preferred

    specs = sorted(package_dir.glob("*.spec"))
    if not specs:
        raise FileNotFoundError(f"No .spec file found in {package_dir}")
    return specs[0]


def _repo_setup_script(repo_mirror: Optional[str], platform: Optional[str]) -> str:
    if not repo_mirror:
        return ""

    mirror = shlex.quote(repo_mirror.rstrip("/"))
    if platform == "linux/arm64":
        return f"""
rm -f /etc/zypp/repos.d/*.repo
zypper --non-interactive ar -f {mirror}/ports/aarch64/tumbleweed/repo/oss/ repo-oss
zypper --non-interactive ar -f {mirror}/ports/aarch64/update/tumbleweed/ repo-update
"""

    if platform == "linux/riscv64":
        return f"""
rm -f /etc/zypp/repos.d/*.repo
zypper --non-interactive ar -f {mirror}/ports/riscv/tumbleweed/repo/oss/ repo-oss
zypper --non-interactive ar -f {mirror}/ports/riscv/update/tumbleweed/ repo-update
"""

    return f"""
rm -f /etc/zypp/repos.d/*.repo
zypper --non-interactive ar -f {mirror}/tumbleweed/repo/oss/ repo-oss
zypper --non-interactive ar -f {mirror}/tumbleweed/repo/non-oss/ repo-non-oss
zypper --non-interactive ar -f {mirror}/update/tumbleweed/ repo-update
"""


def _container_script(
    spec_name: str,
    repo_mirror: Optional[str],
    platform: Optional[str],
    gpg_check: bool,
    refresh_repositories: bool,
    install_buildrequires: bool,
    rpmbuild_nodeps: bool,
    rpmbuild_defines: Optional[list[str]],
) -> str:
    quoted_spec = shlex.quote(spec_name)
    dependency_setup = ""

    if install_buildrequires:
        repo_setup = _repo_setup_script(repo_mirror, platform)
        gpg_setup = ""
        zypper_gpg_flag = "--gpg-auto-import-keys"
        if not gpg_check:
            gpg_setup = """
zypper --non-interactive modifyrepo --no-gpgcheck --all || true
zypper --non-interactive modifyrepo --disable repo-openh264 || true
sed -i '/^gpgkey=/d' /etc/zypp/repos.d/*.repo || true
"""
            zypper_gpg_flag = "--no-gpg-checks"
        refresh_cmd = ""
        zypper_refresh_flag = ""
        if refresh_repositories:
            refresh_cmd = f"""if ! zypper --non-interactive {zypper_gpg_flag} refresh; then
  echo "Repository metadata refresh failed."
  exit 88
fi"""
        else:
            zypper_refresh_flag = "--no-refresh"

        dependency_setup = f"""
{repo_setup}
{gpg_setup}

{refresh_cmd}
if ! zypper --non-interactive {zypper_gpg_flag} {zypper_refresh_flag} install \\
  bash coreutils rpm-build \\
  tar gzip bzip2 xz unzip patch diffutils findutils which file \\
  make gcc gcc-c++ pkg-config; then
  echo "Build dependency bootstrap failed."
  exit 88
fi

# Many openSUSE package specs use distribution macros before BuildRequires
# can be queried. Install common macro packages best-effort so one missing
# optional package does not prevent the useful macro packages from loading.
for macro_pkg in \\
  python-rpm-macros \\
  python-rpm-generators \\
  systemd-rpm-macros; do
  zypper --non-interactive {zypper_gpg_flag} {zypper_refresh_flag} install -- "$macro_pkg" || true
done

if ! rpmspec -q --buildrequires /tmp/evident-normalized.spec > /tmp/buildrequires.txt; then
  echo "Build dependency parsing failed."
  exit 87
fi

while IFS= read -r req; do
  test -n "$req" || continue
  if ! zypper --non-interactive {zypper_gpg_flag} {zypper_refresh_flag} install -- "$req"; then
    echo "Build dependency installation failed: $req"
    exit 88
  fi
done < /tmp/buildrequires.txt
"""

    nodeps_flag = "--nodeps" if rpmbuild_nodeps else ""
    define_flags = ""
    if rpmbuild_defines:
        define_flags = " \\\n  ".join(
            f"--define {shlex.quote(str(item))}" for item in rpmbuild_defines
        )
        define_flags = f" \\\n  {define_flags}"

    return f"""
set -eo pipefail
export LANG=C.UTF-8
cd /workspace
sed 's/\\r$//' {quoted_spec} > /tmp/evident-normalized.spec

{dependency_setup}

if test -f /workspace/_constraints; then
  echo "Note: Docker validator does not enforce OBS _constraints."
fi

rm -rf /tmp/rpmbuild
mkdir -p /tmp/rpmbuild/BUILD /tmp/rpmbuild/BUILDROOT /tmp/rpmbuild/RPMS \\
  /tmp/rpmbuild/SOURCES /tmp/rpmbuild/SPECS /tmp/rpmbuild/SRPMS

find /workspace -maxdepth 1 -type f ! -name '*.spec' ! -name 'obs_log_*' ! -name 'log_failed.txt' ! -name '*.log' -exec cp -a {{}} /tmp/rpmbuild/SOURCES/ \\;
cp -a /tmp/evident-normalized.spec /tmp/rpmbuild/SPECS/{quoted_spec}

rpmbuild -ba \\
  {nodeps_flag} \\
  --define '_topdir /tmp/rpmbuild' \\
  --define '_sourcedir /tmp/rpmbuild/SOURCES' \\
  --define '_specdir /tmp/rpmbuild/SPECS' \\
  --define '_builddir /tmp/rpmbuild/BUILD' \\
  --define '_rpmdir /tmp/rpmbuild/RPMS' \\
  --define '_srcrpmdir /tmp/rpmbuild/SRPMS'{define_flags} \\
  /tmp/rpmbuild/SPECS/{quoted_spec}

mkdir -p /output/artifacts
: > /output/artifacts.tsv
find /tmp/rpmbuild/RPMS /tmp/rpmbuild/SRPMS -type f -name '*.rpm' -print0 |
while IFS= read -r -d '' built_rpm; do
  relative="${{built_rpm#/tmp/rpmbuild/}}"
  install -D "$built_rpm" "/output/artifacts/$relative"
  metadata="$(rpm -qp --qf '%{{NAME}}\t%{{ARCH}}\t%{{SOURCEPACKAGE}}\n' "$built_rpm")"
  printf '%s\t%s\n' "$relative" "$metadata" >> /output/artifacts.tsv
done
"""


def _run_to_log(cmd: list[str], log_path: Path, timeout: int) -> subprocess.CompletedProcess:
    """Capture Docker output as bytes so host locale decoding cannot lose it."""
    with log_path.open("wb") as stream:
        return subprocess.run(cmd, stdout=stream, stderr=subprocess.STDOUT, timeout=timeout)


def run_docker_build_result(
    package_dir: Path, package_name: str, config: Dict[str, Any], output_dir: Path
) -> dict:
    """Build one immutable RPM input snapshot and keep logs/artifacts outside it."""
    package_path = Path(package_dir).resolve()
    output_dir = Path(output_dir).resolve()
    profile = str(_cfg(config, "profile", "smoke"))
    platform = str(_cfg(config, "platform", None) or _default_platform(config))
    result = initial_result(output_dir, source_sha256=None, platform=platform,
                            image_id=None, profile=profile)
    if output_dir == package_path or output_dir.is_relative_to(package_path):
        result["reason"] = "Build output must be outside the package source"
        return result
    if output_dir.exists():
        result["reason"] = "Build output directory already exists"
        return result
    output_dir.mkdir(parents=True)
    input_info = inspect_package(package_path)
    result["source_sha256"] = input_info["input_sha256"]
    if input_info["status"] != "ready":
        result["reason"] = f"Package input is {input_info['status']}: {input_info['reason']}"
        return result
    if profile == "strict-docker" and (
        not bool(_cfg(config, "install_buildrequires", True))
        or bool(_cfg(config, "rpmbuild_nodeps", False))
    ):
        result["reason"] = "strict-docker requires BuildRequires and forbids --nodeps"
        return result
    if profile not in {"smoke", "strict-docker"}:
        result["reason"] = f"Unknown local Docker validation profile: {profile}"
        return result
    if profile == "strict-docker" and (platform != "linux/riscv64" or _target_arch(config) != "riscv64"):
        result["reason"] = "strict-docker requires linux/riscv64 and riscv64 RPM target"
        return result

    image = str(_cfg(config, "image", "evident-opensuse-riscv64:latest"))
    if profile == "strict-docker":
        from tools.validation.baseline import check_local_environment
        environment = check_local_environment(config)
        result["environment"] = environment
        if environment["status"] != "ready" or not environment.get("image_id"):
            result["reason"] = environment.get("reason", "RISC-V environment probe failed")
            return result
        result["image_id"] = environment["image_id"]
    else:
        try:
            inspected = subprocess.run(
                ["docker", "image", "inspect", "--format", "{{.Id}}", image],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                encoding="utf-8", errors="replace", timeout=30,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            result["reason"] = f"Docker image inspection unavailable: {exc}"
            return result
        if inspected.returncode != 0 or not (inspected.stdout or "").strip():
            result["reason"] = f"Pinned Docker image is not available: {image}"
            return result
        result["image_id"] = inspected.stdout.strip()
    spec = package_path / input_info["spec_path"]
    script = _container_script(
        spec.name,
        _cfg(config, "repo_mirror", None),
        platform,
        bool(_cfg(config, "gpg_check", False)),
        bool(_cfg(config, "refresh", True)),
        bool(_cfg(config, "install_buildrequires", True)),
        bool(_cfg(config, "rpmbuild_nodeps", False)),
        _cfg(config, "rpmbuild_defines", None) or [],
    )
    cmd = [
        "docker", "run", "--rm", "--pull", "never", "--platform", platform,
        "-v", f"{package_path}:/workspace:ro", "-v", f"{output_dir}:/output:rw",
        "-w", "/workspace", result["image_id"], "bash", "-lc", script,
    ]
    log_path = output_dir / "build.log"
    try:
        proc = _run_to_log(cmd, log_path, int(_cfg(config, "timeout_seconds", 3600)))
    except FileNotFoundError as exc:
        result["reason"] = f"Docker executable unavailable: {exc}"
        return result
    except subprocess.TimeoutExpired:
        result.update(status="timeout", log_sha256=file_sha256(log_path),
                      reason=f"Docker build exceeded {_cfg(config, 'timeout_seconds', 3600)} seconds")
        return result

    log = log_path.read_text(encoding="utf-8", errors="replace")
    result.update(exit_code=proc.returncode, log_sha256=file_sha256(log_path))
    if not log.strip():
        result.update(status="environment_error",
                      reason=f"Docker exited with code {proc.returncode} and produced no output; build stage unknown")
        return result
    if proc.returncode != 0:
        lower = log.lower()
        infrastructure = any(term in lower for term in (
            "exec format error", "cannot connect to the docker daemon", "no such image",
            "permission denied while trying to connect", "build dependency installation failed",
            "build dependency parsing failed", "build dependency bootstrap failed",
            "repository metadata refresh failed",
            "could not refresh the repositories because of errors",
        )) or ("/usr/bin/tar:" in lower and "function not implemented" in lower) or proc.returncode in {87, 88, 125, 126, 127}
        result.update(status="environment_error" if infrastructure else "failed",
                      reason="Build environment failed" if infrastructure else "rpmbuild failed")
        return result
    artifacts, issue = checked_artifacts(output_dir, _target_arch(config))
    result["artifacts"] = artifacts
    result["artifacts_checked"] = issue is None
    result["status"] = "succeeded" if issue is None else "failed"
    result["reason"] = "RPM/SRPM artifacts checked" if issue is None else issue
    return result


def run_docker_build(package_dir: str, package_name: str, config: Dict[str, Any]) -> str:
    package_path = Path(package_dir).resolve()
    if not package_path.is_dir():
        return f"Build failed! Package directory not found: {package_path}"

    try:
        spec_path = _find_spec(package_path, package_name)
    except FileNotFoundError as exc:
        return f"Build failed! {exc}"

    image = _cfg(config, "image", "registry.opensuse.org/opensuse/tumbleweed:latest")
    timeout_seconds = int(_cfg(config, "timeout_seconds", 3600))
    pull_policy = _cfg(config, "pull", "missing")
    platform = _cfg(config, "platform", None) or _default_platform(config)
    workdir = _cfg(config, "workdir", "/workspace")
    repo_mirror = _cfg(config, "repo_mirror", None)
    gpg_check = bool(_cfg(config, "gpg_check", False))
    refresh_repositories = bool(_cfg(config, "refresh", True))
    install_buildrequires = bool(_cfg(config, "install_buildrequires", True))
    rpmbuild_nodeps = bool(_cfg(config, "rpmbuild_nodeps", False))
    rpmbuild_defines = _cfg(config, "rpmbuild_defines", None) or []

    log_path = package_path / "log_failed.txt"
    script = _container_script(
        spec_path.name,
        repo_mirror,
        platform,
        gpg_check,
        refresh_repositories,
        install_buildrequires,
        rpmbuild_nodeps,
        rpmbuild_defines,
    )

    cmd = [
        "docker",
        "run",
        "--rm",
        "--pull",
        str(pull_policy),
        "--security-opt",
        "seccomp=unconfined",
        "-v",
        f"{package_path}:{workdir}:rw",
        "-w",
        workdir,
    ]
    if platform:
        cmd.extend(["--platform", str(platform)])
    cmd.extend([str(image), "bash", "-lc", script])

    try:
        proc = _run_to_log(cmd, log_path, timeout_seconds)
    except FileNotFoundError:
        return "Build failed! Docker executable was not found on this host."
    except subprocess.TimeoutExpired:
        return (
            f"Build timeout! Docker build exceeded {timeout_seconds} seconds. "
            f"The partial log has been updated to: {log_path}"
        )

    if proc.returncode == 0:
        return "Build succeeded! The Docker build has been successfully completed."

    output = log_path.read_text(encoding="utf-8", errors="replace")
    if "exec format error" in output.lower():
        return (
            "Build failed! Docker could not run the requested platform "
            f"({platform or 'host default'}). The failed log has been updated to: "
            f"{log_path}. Enable qemu/binfmt for cross-architecture containers "
            "or override docker.platform for a host-architecture smoke test."
        )

    return (
        "Build failed! The Docker build failed. "
        f"The failed log has been updated to: {log_path}"
    )
