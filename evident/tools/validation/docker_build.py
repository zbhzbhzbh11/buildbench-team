import os
import json
import re
import uuid
import base64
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


def _environment_setup_script(target_python: Optional[str], expected_version: str = '3.13', check_magic: bool = True) -> str:
    script = ''
    if target_python:
        target = shlex.quote(target_python)
        expected = shlex.quote(expected_version)
        script += f'''
if ! test -x {target}; then
  echo "Target Python unavailable: "{target}
  exit 88
fi
if ! actual_python="$({target} -c 'import sys; print("%d.%d" % sys.version_info[:2])')"; then
  echo "Target Python unavailable: interpreter probe failed"
  exit 88
fi
if test "$actual_python" != {expected}; then
  echo "Target Python mismatch: expected "{expected}", got $actual_python"
  exit 88
fi
echo "EvidenT target Python: "{target}" ($actual_python)"
mkdir -p /tmp/evident-toolchain
ln -sf {target} /tmp/evident-toolchain/python3
ln -sf {target} /tmp/evident-toolchain/python
# FindPython and FindPython3 are independent CMake modules; bind both.
if actual_cmake="$(command -v cmake)"; then
  cat > /tmp/evident-toolchain/cmake <<EOF
#!/bin/bash
case "\\$1" in
  --build|--install|--version|--help*|-E|-P|--find-package) exec "$actual_cmake" "\\$@" ;;
  *) exec "$actual_cmake" -DPYTHON_EXECUTABLE={target} -DPython_EXECUTABLE={target} -DPython3_EXECUTABLE={target} "\\$@" ;;
esac
EOF
  chmod +x /tmp/evident-toolchain/cmake
fi
export PATH=/tmp/evident-toolchain:/usr/bin:/bin:$PATH
'''
    if check_magic:
        script += '''
if ! file --version || ! file -b -L /bin/sh; then
  echo "Magic environment check failed: file/libmagic/database must be compatible."
  exit 88
fi
'''
    return script


def _container_script(
    spec_name: str,
    repo_mirror: Optional[str],
    platform: Optional[str],
    gpg_check: bool,
    refresh_repositories: bool,
    install_buildrequires: bool,
    rpmbuild_nodeps: bool,
    rpmbuild_defines: Optional[list[str]],
    target_python: Optional[str] = None,
    target_python_version: str = '3.13',
    original_spec: str | None = None,
    operation: str = 'build',
    functional_checks: list | None = None,
) -> str:
    nodeps_flag = "--nodeps" if rpmbuild_nodeps else ""
    define_flags = ""
    rpmbuild_defines = list(rpmbuild_defines or [])
    if target_python:
        rpmbuild_defines.extend([f'__python3 {target_python}', f'__python {target_python}',
                                 '__cmake /tmp/evident-toolchain/cmake'])
    if rpmbuild_defines:
        define_flags = " \\\n  ".join(
            f"--define {shlex.quote(str(item))}" for item in rpmbuild_defines
        )
        define_flags = f" \\\n  {define_flags}"

    quoted_spec = shlex.quote(spec_name)
    dependency_setup = ""
    encoded_original = base64.b64encode((original_spec or "").encode("utf-8")).decode("ascii")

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
  tar gzip bzip2 xz unzip patch diffutils findutils which file libmagic1 file-magic \\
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

if ! rpmspec -q --buildrequires{define_flags} /tmp/evident-normalized.spec > /tmp/buildrequires.txt; then
  echo "Build dependency parsing failed."
  exit 87
fi

printf '%s' '{encoded_original}' | base64 -d > /tmp/evident-original.spec
if test -s /tmp/evident-original.spec; then
  rpmspec -q --buildrequires{define_flags} /tmp/evident-original.spec > /tmp/original-requires.txt || rm -f /tmp/original-requires.txt
fi
while IFS= read -r req; do
  test -n "$req" || continue
  if ! zypper --non-interactive {zypper_gpg_flag} {zypper_refresh_flag} install --dry-run -- "$req"; then
    echo "Build dependency unavailable: $req"
    provider_rc=0
    zypper --xmlout --non-interactive {zypper_gpg_flag} --no-refresh what-provides -- "$req" > /tmp/provider.xml || provider_rc=$?
    # zypper uses 104 for a successful search with no matching capability.
    if test "$provider_rc" = 0 || test "$provider_rc" = 104; then
      test "$provider_rc" != 104 || provider_rc=104
      python3 - "$req" '{str(bool(refresh_repositories)).lower()}' <<'PYDEP'
import json,sys,xml.etree.ElementTree as ET
from pathlib import Path
try:
    tree=ET.parse('/tmp/provider.xml')
    missing=not bool(tree.findall('.//solvable')) and not bool(tree.findall('.//message[@type="error"]'))
    original=Path('/tmp/original-requires.txt').read_text().splitlines()
    print('EVIDENT_DEPENDENCY='+json.dumps(dict(requirement=sys.argv[1],repository_healthy=sys.argv[2]=='true',provider_missing=missing,original_requirements=original)))
except Exception:
    pass
PYDEP
    fi
    exit 88
  fi
  if ! zypper --non-interactive {zypper_gpg_flag} {zypper_refresh_flag} install -- "$req"; then
    echo "Build dependency installation failed: $req"
    exit 88
  fi
done < /tmp/buildrequires.txt
"""

    from tools.validation.build_facts import facts_script
    captured_facts = facts_script(rpmbuild_defines)
    from tools.validation.functional_review import container_checks_script
    quality_script = 'set +e\n'+container_checks_script(functional_checks or [])+'\nset -e'
    operation_flag = '-bp' if operation == 'prepare' else '-ba'
    after_prepare = "tar -cf /output/prepared.tar -C /tmp/rpmbuild BUILD\nexit 0" if operation == 'prepare' else ''
    query_operation = ''
    if operation.startswith('query:'):
        from tools.validation.build_facts import query_script
        _,kind,query=operation.split(':',2)
        query_operation=query_script(kind,query,target_python or '/usr/bin/python3.13')+'\nexit 0'
    return f"""
set -eo pipefail
echo EVIDENT_STAGE=dependencies
export LANG=C.UTF-8
cd /workspace
sed 's/\\r$//' {quoted_spec} > /tmp/evident-normalized.spec

{dependency_setup}

{_environment_setup_script(target_python, target_python_version, install_buildrequires)}
{captured_facts}
{query_operation}

if test -f /workspace/_constraints; then
  echo "Note: Docker validator does not enforce OBS _constraints."
fi

rm -rf /tmp/rpmbuild
mkdir -p /tmp/rpmbuild/BUILD /tmp/rpmbuild/BUILDROOT /tmp/rpmbuild/RPMS \\
  /tmp/rpmbuild/SOURCES /tmp/rpmbuild/SPECS /tmp/rpmbuild/SRPMS

find /workspace -maxdepth 1 -type f ! -name '*.spec' ! -name 'obs_log_*' ! -name 'log_failed.txt' ! -name '*.log' -exec cp -a {{}} /tmp/rpmbuild/SOURCES/ \\;
cp -a /tmp/evident-normalized.spec /tmp/rpmbuild/SPECS/{quoted_spec}

rpmbuild {operation_flag} \\
  {nodeps_flag} \\
  --define '_topdir /tmp/rpmbuild' \\
  --define '_sourcedir /tmp/rpmbuild/SOURCES' \\
  --define '_specdir /tmp/rpmbuild/SPECS' \\
  --define '_builddir /tmp/rpmbuild/BUILD' \\
  --define '_rpmdir /tmp/rpmbuild/RPMS' \\
  --define '_srcrpmdir /tmp/rpmbuild/SRPMS'{define_flags} \\
  /tmp/rpmbuild/SPECS/{quoted_spec}

{after_prepare}
mkdir -p /output/artifacts
: > /output/artifacts.tsv
find /tmp/rpmbuild/RPMS /tmp/rpmbuild/SRPMS -type f -name '*.rpm' -print0 |
while IFS= read -r -d '' built_rpm; do
  relative="${{built_rpm#/tmp/rpmbuild/}}"
  install -D "$built_rpm" "/output/artifacts/$relative"
  metadata="$(rpm -qp --qf '%{{NAME}}\t%{{ARCH}}\t%{{SOURCEPACKAGE}}\n' "$built_rpm")"
  printf '%s\t%s\n' "$relative" "$metadata" >> /output/artifacts.tsv
done
{quality_script}
{captured_facts}
"""


def _run_to_log(cmd: list[str], log_path: Path, timeout: int) -> subprocess.CompletedProcess:
    """Capture Docker output as bytes so host locale decoding cannot lose it."""
    with log_path.open("wb") as stream:
        return subprocess.run(cmd, stdout=stream, stderr=subprocess.STDOUT, timeout=timeout)


def _docker_mount_path(path: Path) -> str:
    """Windows extended prefixes are filesystem syntax, not Docker volume syntax."""
    value = str(path)
    if value.startswith('\\\\?\\UNC\\'):
        return '\\\\' + value[8:]
    return value[4:] if value.startswith('\\\\?\\') else value


def _cleanup_owned_container(name: str, run_id: str) -> dict:
    """Remove only the exact container whose random run label we created."""
    try:
        inspected = subprocess.run(['docker', 'container', 'inspect', name],
            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=20)
        if inspected.returncode != 0:
            return {'status': 'not_found' if 'no such' in str(inspected.stderr).lower() else 'inspect_failed'}
        rows = json.loads(inspected.stdout)
        if not isinstance(rows, list) or len(rows) != 1:
            return {'status': 'ownership_mismatch'}
        item = rows[0]
        container_id = item.get('Id', '')
        if (item.get('Name') != '/' + name or
            item.get('Config', {}).get('Labels', {}).get('evident.run_id') != run_id or
            not re.fullmatch('[a-f0-9]{64}', container_id)):
            return {'status': 'ownership_mismatch'}
        removed = subprocess.run(['docker', 'rm', '-f', container_id],
            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30)
        return {'status': 'removed' if removed.returncode == 0 else 'remove_failed', 'container_id': container_id}
    except Exception as exc:
        # Cleanup must never erase the original timeout or its raw log.
        return {'status': 'cleanup_failed', 'reason': type(exc).__name__}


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
    result['target_python'] = _cfg(config, 'target_python', None)
    result['target_python_version'] = _cfg(config, 'target_python_version', '3.13')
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
        _cfg(config, 'target_python', None),
        str(_cfg(config, 'target_python_version', '3.13')),
        _cfg(config, 'original_spec_text', None),
        str(_cfg(config, 'operation', 'build')),
        _cfg(config, 'functional_checks', []) or [],
    )
    run_id = uuid.uuid4().hex
    container_name = 'evident-build-' + run_id
    result['container_name'] = container_name
    cmd = [
        "docker", "run", "--rm", "--pull", "never", "--platform", platform,
        '--name', container_name, '--label', 'evident.run_id=' + run_id,
        "-v", f"{_docker_mount_path(package_path)}:/workspace:ro", "-v", f"{_docker_mount_path(output_dir)}:/output:rw",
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
        result['container_cleanup'] = _cleanup_owned_container(container_name, run_id)
        return result

    log = log_path.read_text(encoding="utf-8", errors="replace")
    result.update(exit_code=proc.returncode, log_sha256=file_sha256(log_path))
    if not log.strip():
        result.update(status="environment_error",
                      reason=f"Docker exited with code {proc.returncode} and produced no output; build stage unknown")
        return result
    facts_path=output_dir/'environment-facts.json'
    if facts_path.is_file():
        from tools.validation.build_facts import collect_build_facts
        try:
            facts=collect_build_facts({**json.loads(facts_path.read_text(encoding='utf-8')),'candidate_sha256':result['source_sha256'],'image_id':result['image_id']})
            result['environment_facts']=facts
            result['environment_fingerprint']=facts['fingerprint']
        except (ValueError,OSError): pass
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
        if 'EVIDENT_DEPENDENCY=' in log:
            from tools.validation.failure_evidence import classify_dependency_failure
            result.update(classify_dependency_failure(log))
        from tools.validation.failure_evidence import summarize_failure
        result['failure_evidence'] = summarize_failure(log_path, result['source_sha256'], proc.returncode)
        return result
    operation=str(_cfg(config,'operation','build'))
    if operation != 'build':
        result.update(status='succeeded',reason='Diagnostic operation completed',artifacts_checked=False,operation=operation)
        return result
    artifacts, issue = checked_artifacts(output_dir, _target_arch(config))
    result["artifacts"] = artifacts
    result["artifacts_checked"] = issue is None
    result["status"] = "succeeded" if issue is None else "failed"
    result["reason"] = "RPM/SRPM artifacts checked" if issue is None else issue
    check_path=output_dir/'functional-checks.json'
    if check_path.is_file():
        try:
            result['functional_checks']={**json.loads(check_path.read_text(encoding='utf-8')),'candidate_sha256':result['source_sha256'],'environment_fingerprint':result.get('environment_fingerprint')}
        except (OSError,ValueError):result['functional_checks']={}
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
