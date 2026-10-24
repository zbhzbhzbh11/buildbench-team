"""Run OBS builds without invoking a shell and with bounded cleanup."""

from __future__ import annotations

import os
import shlex
import shutil
import signal
import stat
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from build_case.manifest import Manifest
from build_case.diagnostics import append_event
from build_case.workspace import Workspace


_DOCKER_INFO_TIMEOUT_SECONDS = 30
_DOCKER_IMAGE_INSPECT_TIMEOUT_SECONDS = 30
_TERMINATE_GRACE_SECONDS = 5
_WIPE_TIMEOUT_SECONDS = 120
_CLEANUP_HELPER_TIMEOUT_SECONDS = 120
_DIAGNOSTIC_LIMIT = 300
_HEARTBEAT_INTERVAL_SECONDS = 30
DEFAULT_CLEANUP_IMAGE = (
    "busybox@sha256:"
    "fd8d9aa63ba2f0982b5304e1ee8d3b90a210bc1ffb5314d980eb6962f1a9715d"
)
CLEANUP_IMAGE = os.environ.get("BUILD_CASE_CLEANUP_IMAGE", DEFAULT_CLEANUP_IMAGE)


@dataclass(frozen=True)
class RunOutcome:
    exit_code: int | None
    duration_seconds: int
    timed_out: bool
    infrastructure_error: str | None
    command: tuple[str, ...]


def _resolved(path: Path) -> Path:
    return Path(path).resolve(strict=False)


def _safe_text(value: object, *, limit: int = _DIAGNOSTIC_LIMIT) -> str:
    printable = "".join(
        character if character.isprintable() else " "
        for character in str(value)
    )
    compact = " ".join(printable.split())
    if len(compact) > limit:
        return compact[: limit - 3] + "..."
    return compact


def _duration_since(started: float) -> int:
    return max(0, int(time.monotonic() - started))


def _path_problem(path: Path, label: str) -> str | None:
    try:
        mode = path.stat().st_mode
    except FileNotFoundError:
        return f"{label} does not exist: {_safe_text(path)}"
    except OSError as error:
        return f"{label} could not be inspected: {_safe_text(error)}"
    if not stat.S_ISREG(mode):
        return f"{label} is not a regular file: {_safe_text(path)}"
    if not os.access(path, os.X_OK):
        return f"{label} is not executable: {_safe_text(path)}"
    return None


def build_command(
    manifest: Manifest,
    case_root: Path,
    workspace: Workspace,
    log_path: Path,
    executable: Path = Path("/usr/bin/build"),
) -> tuple[str, ...]:
    """Construct the exact shell-free OBS build command."""

    resolved_case_root = _resolved(case_root)
    resolved_spec = _resolved(manifest.build.recipe)
    try:
        spec_relative = resolved_spec.relative_to(resolved_case_root)
    except ValueError:
        raise ValueError(
            "manifest build spec cannot be mapped relative to the Case directory"
        ) from None

    resolved_workspace_root = _resolved(workspace.root)
    workspace_spec = _resolved(resolved_workspace_root / spec_relative)
    try:
        workspace_spec.relative_to(resolved_workspace_root)
    except ValueError:
        raise ValueError(
            "workspace build spec resolves outside the workspace"
        ) from None
    if not workspace_spec.is_file():
        raise FileNotFoundError(
            f"workspace build spec is missing: {_safe_text(workspace_spec)}"
        )

    dependency_dirs = ":".join(
        str(_resolved(directory))
        for directory in manifest.build.dependency_dirs
    )
    vm_type = effective_vm_type(manifest)
    command = [
        str(_resolved(executable)),
        f"--vm-type={vm_type}",
        "--clean",
        "--root",
        str(_resolved(workspace.build_root)),
        "--arch",
        manifest.build.architecture,
        "--dist",
        str(_resolved(manifest.build.buildconfig)),
        "--rpms",
        dependency_dirs,
        "--jobs",
        str(manifest.build.jobs),
        "--logfile",
        str(_resolved(log_path)),
    ]
    if manifest.build.build_flavor is not None:
        command.append(f"--buildflavor={manifest.build.build_flavor}")
    command.append(str(workspace_spec))
    return tuple(command)


def effective_vm_type(manifest: Manifest) -> str:
    """Use chroot only inside an explicitly marked disposable worker."""

    override = os.environ.get("BUILD_CASE_VM_TYPE", "").strip()
    if not override:
        return manifest.build.vm_type
    if (
        os.environ.get("BUILD_CASE_ISOLATED_WORKER") != "1"
        or override != "chroot"
    ):
        raise ValueError("build VM type override is not authorized")
    return override


def check_infrastructure(
    executable: Path = Path("/usr/bin/build"),
    docker_executable: Path = Path("/usr/bin/docker"),
    cleanup_image: str = CLEANUP_IMAGE,
    vm_type: str = "docker:privileged",
) -> str | None:
    """Return a bounded diagnostic when required build services are unavailable."""

    build_path = _resolved(executable)
    docker_path = _resolved(docker_executable)
    problem = _path_problem(build_path, "build executable")
    if problem is not None:
        return _safe_text(problem)
    if vm_type == "chroot":
        if os.geteuid() != 0:
            return "chroot build backend requires an isolated root worker"
        return None
    problem = _path_problem(docker_path, "Docker CLI")
    if problem is not None:
        return _safe_text(problem)

    command = [
        str(docker_path),
        "info",
        "--format",
        "{{.ServerVersion}}",
    ]
    try:
        completed = subprocess.run(
            command,
            shell=False,
            capture_output=True,
            text=True,
            timeout=_DOCKER_INFO_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "Docker daemon preflight timed out"
    except (FileNotFoundError, PermissionError, OSError) as error:
        return _safe_text(
            "Docker daemon preflight could not be started: "
            f"{type(error).__name__}: {error}"
        )

    if completed.returncode == 0 and not completed.stdout.strip():
        return "Docker daemon preflight returned an empty server version"
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip()
        if not detail:
            detail = "no diagnostic output"
        return _safe_text(
            "Docker daemon preflight failed "
            f"(exit {completed.returncode}): {detail}"
        )

    image_command = [
        str(docker_path),
        "image",
        "inspect",
        cleanup_image,
    ]
    try:
        image_inspect = subprocess.run(
            image_command,
            shell=False,
            capture_output=True,
            text=True,
            timeout=_DOCKER_IMAGE_INSPECT_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "Docker cleanup image preflight timed out"
    except (FileNotFoundError, PermissionError, OSError) as error:
        return _safe_text(
            "Docker cleanup image preflight could not be started: "
            f"{type(error).__name__}: {error}"
        )

    if image_inspect.returncode == 0:
        return None
    detail = image_inspect.stderr.strip() or image_inspect.stdout.strip()
    if not detail:
        detail = "no diagnostic output"
    return _safe_text(
        "Docker cleanup image preflight failed "
        f"(exit {image_inspect.returncode}): {detail}"
    )


def _write_header(
    stream: object, manifest: Manifest, command: tuple[str, ...]
) -> None:
    stream.write("\n=== build-case run ===\n")
    stream.write(f"case_id: {_safe_text(manifest.case_id)}\n")
    stream.write(f"backend: {_safe_text(manifest.build.backend)}\n")
    stream.write(f"package_type: {_safe_text(manifest.package_type)}\n")
    stream.write(f"architecture: {_safe_text(manifest.build.architecture)}\n")
    stream.write(f"timeout_seconds: {manifest.build.timeout_seconds}\n")
    stream.write(
        f"command: {_safe_text(shlex.join(command), limit=8192)}\n"
    )
    stream.flush()


def _write_diagnostic(stream: object, diagnostic: str) -> None:
    stream.write(
        "[build-case] infrastructure error: "
        f"{_safe_text(diagnostic)}\n"
    )
    stream.flush()


def _build_process_environment(
    command: tuple[str, ...],
) -> dict[str, str] | None:
    """Prevent host-only temporary paths from leaking into a chroot."""

    if "--vm-type=chroot" not in command:
        return None
    environment = os.environ.copy()
    environment["TMPDIR"] = "/tmp"
    environment["TMP"] = "/tmp"
    environment["TEMP"] = "/tmp"
    return environment


def _best_effort_log(log_path: Path, diagnostic: str) -> None:
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as stream:
            _write_diagnostic(stream, diagnostic)
    except OSError:
        pass


def _terminate_process_group(process: subprocess.Popen[str]) -> str | None:
    process_group = process.pid
    errors: list[str] = []
    try:
        os.killpg(process_group, signal.SIGTERM)
    except ProcessLookupError:
        pass
    except OSError as error:
        errors.append(f"SIGTERM failed: {type(error).__name__}: {error}")

    try:
        process.wait(timeout=_TERMINATE_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process_group, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError as error:
            errors.append(f"SIGKILL failed: {type(error).__name__}: {error}")
        try:
            process.wait()
        except OSError as error:
            errors.append(f"process reap failed: {type(error).__name__}: {error}")
    else:
        # The group leader may exit while a child ignores SIGTERM.  Probe the
        # original group and kill any such descendants before returning.
        try:
            os.killpg(process_group, 0)
        except ProcessLookupError:
            pass
        except OSError as error:
            errors.append(
                "process-group probe failed: "
                f"{type(error).__name__}: {error}"
            )
        else:
            try:
                os.killpg(process_group, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except OSError as error:
                errors.append(f"SIGKILL failed: {type(error).__name__}: {error}")

    if process.returncode is None:
        try:
            process.wait()
        except OSError as error:
            errors.append(f"process reap failed: {type(error).__name__}: {error}")
    if errors:
        return _safe_text("; ".join(errors))
    return None


def run_build(
    manifest: Manifest,
    case_root: Path,
    workspace: Workspace,
    log_path: Path,
    executable: Path = Path("/usr/bin/build"),
) -> RunOutcome:
    """Run one OBS build, terminating its whole process group on timeout."""

    started = time.monotonic()
    command: tuple[str, ...] = ()
    try:
        resolved_log_path = _resolved(log_path)
        resolved_log_path.parent.mkdir(parents=True, exist_ok=True)
        command = build_command(
            manifest,
            case_root,
            workspace,
            resolved_log_path,
            executable,
        )
    except (ValueError, FileNotFoundError, PermissionError, OSError) as error:
        diagnostic = _safe_text(
            f"build setup failed: {type(error).__name__}: {error}"
        )
        try:
            _best_effort_log(_resolved(log_path), diagnostic)
        except OSError:
            pass
        return RunOutcome(
            exit_code=None,
            duration_seconds=_duration_since(started),
            timed_out=False,
            infrastructure_error=diagnostic,
            command=command,
        )

    try:
        with resolved_log_path.open("a", encoding="utf-8") as stream:
            _write_header(stream, manifest, command)
            try:
                process = subprocess.Popen(
                    list(command),
                    cwd=str(_resolved(workspace.root)),
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                    text=True,
                    start_new_session=True,
                    shell=False,
                    env=_build_process_environment(command),
                )
            except (FileNotFoundError, PermissionError, OSError) as error:
                diagnostic = _safe_text(
                    "build process could not be started: "
                    f"{type(error).__name__}: {error}"
                )
                _write_diagnostic(stream, diagnostic)
                return RunOutcome(
                    exit_code=None,
                    duration_seconds=_duration_since(started),
                    timed_out=False,
                    infrastructure_error=diagnostic,
                    command=command,
                )

            timed_out = False
            infrastructure_error: str | None = None
            try:
                if manifest.build.timeout_seconds <= _HEARTBEAT_INTERVAL_SECONDS:
                    process.wait(timeout=manifest.build.timeout_seconds)
                else:
                    deadline = (
                        time.monotonic() + manifest.build.timeout_seconds
                    )
                    while True:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise subprocess.TimeoutExpired(
                                list(command), manifest.build.timeout_seconds
                            )
                        try:
                            process.wait(
                                timeout=min(
                                    _HEARTBEAT_INTERVAL_SECONDS, remaining
                                )
                            )
                            break
                        except subprocess.TimeoutExpired:
                            if time.monotonic() >= deadline:
                                raise
                            append_event(
                                resolved_log_path,
                                "heartbeat",
                                stage="build",
                                elapsed_seconds=_duration_since(started),
                            )
            except subprocess.TimeoutExpired:
                timed_out = True
                infrastructure_error = _terminate_process_group(process)
                if infrastructure_error is not None:
                    _write_diagnostic(stream, infrastructure_error)

            return RunOutcome(
                exit_code=process.returncode,
                duration_seconds=_duration_since(started),
                timed_out=timed_out,
                infrastructure_error=infrastructure_error,
                command=command,
            )
    except (FileNotFoundError, PermissionError, OSError) as error:
        diagnostic = _safe_text(
            f"build logging failed: {type(error).__name__}: {error}"
        )
        _best_effort_log(resolved_log_path, diagnostic)
        return RunOutcome(
            exit_code=None,
            duration_seconds=_duration_since(started),
            timed_out=False,
            infrastructure_error=diagnostic,
            command=command,
        )


def wipe_build_root(
    workspace: Workspace,
    executable: Path = Path("/usr/bin/build"),
    docker_executable: Path = Path("/usr/bin/docker"),
    cleanup_image: str = CLEANUP_IMAGE,
) -> str | None:
    """Remove an OBS build root, including privileged container-owned files."""

    raw_build_root = Path(workspace.build_root)
    if not raw_build_root.is_absolute():
        return _safe_text(
            f"unsafe build root is not absolute: {raw_build_root}"
        )

    def inspect_root() -> tuple[Path | None, str | None]:
        try:
            mode = raw_build_root.lstat().st_mode
        except FileNotFoundError:
            return None, None
        except OSError as error:
            return None, _safe_text(
                "build root could not be inspected safely: "
                f"{type(error).__name__}: {error}"
            )
        if stat.S_ISLNK(mode):
            return None, _safe_text(
                f"unsafe build root is a symbolic link: {raw_build_root}"
            )
        if not stat.S_ISDIR(mode):
            return None, _safe_text(
                f"unsafe build root is not a directory: {raw_build_root}"
            )
        try:
            return raw_build_root.resolve(strict=True), None
        except (OSError, RuntimeError) as error:
            return None, _safe_text(
                "build root could not be resolved safely: "
                f"{type(error).__name__}: {error}"
            )

    def remove_if_empty(build_root: Path) -> tuple[bool, str | None]:
        try:
            next(build_root.iterdir())
        except StopIteration:
            try:
                build_root.rmdir()
            except FileNotFoundError:
                pass
            except OSError as error:
                return False, _safe_text(
                    "empty build root could not be removed: "
                    f"{type(error).__name__}: {error}"
                )
            return True, None
        except FileNotFoundError:
            return True, None
        except OSError as error:
            return False, _safe_text(
                "build root contents could not be inspected: "
                f"{type(error).__name__}: {error}"
            )
        return False, None

    build_root, problem = inspect_root()
    if problem is not None:
        return problem
    if build_root is None:
        return None

    isolated_chroot = (
        os.environ.get("BUILD_CASE_ISOLATED_WORKER") == "1"
        and os.environ.get("BUILD_CASE_VM_TYPE", "").strip() == "chroot"
    )
    wipe_vm_type = "chroot" if isolated_chroot else "docker:privileged"
    wipe_command = [
        str(_resolved(executable)),
        f"--vm-type={wipe_vm_type}",
        "--root",
        str(build_root),
        "--wipe",
    ]
    try:
        subprocess.run(
            wipe_command,
            shell=False,
            capture_output=True,
            text=True,
            timeout=_WIPE_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        pass
    except (FileNotFoundError, PermissionError, OSError):
        pass

    build_root, problem = inspect_root()
    if problem is not None:
        return problem
    if build_root is None:
        return None
    removed, problem = remove_if_empty(build_root)
    if problem is not None:
        return problem
    if removed:
        return None

    if isolated_chroot:
        if os.geteuid() != 0:
            return "isolated chroot cleanup requires a root worker"
        try:
            for child in build_root.iterdir():
                if child.is_symlink() or not child.is_dir():
                    child.unlink()
                else:
                    shutil.rmtree(child)
        except FileNotFoundError:
            pass
        except OSError as error:
            return _safe_text(
                "isolated chroot cleanup failed: "
                f"{type(error).__name__}: {error}"
            )
        build_root, problem = inspect_root()
        if problem is not None:
            return problem
        if build_root is None:
            return None
        removed, problem = remove_if_empty(build_root)
        if problem is not None:
            return problem
        if removed:
            return None
        return "isolated chroot cleanup left files behind"

    helper_command = [
        str(_resolved(docker_executable)),
        "run",
        "--rm",
        "--privileged",
        "--network",
        "none",
        "--volume",
        f"{build_root}:/build-root:rw",
        cleanup_image,
        "find",
        "/build-root",
        "-mindepth",
        "1",
        "-maxdepth",
        "1",
        "-exec",
        "rm",
        "-rf",
        "--",
        "{}",
        "+",
    ]
    try:
        helper = subprocess.run(
            helper_command,
            shell=False,
            capture_output=True,
            text=True,
            timeout=_CLEANUP_HELPER_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "build-root cleanup helper timed out"
    except (FileNotFoundError, PermissionError, OSError) as error:
        return _safe_text(
            "build-root cleanup helper could not be started: "
            f"{type(error).__name__}: {error}"
        )

    if helper.returncode != 0:
        detail = helper.stderr.strip() or helper.stdout.strip()
        if not detail:
            detail = "no diagnostic output"
        return _safe_text(
            "build-root cleanup helper failed "
            f"(exit {helper.returncode}): {detail}"
        )

    build_root, problem = inspect_root()
    if problem is not None:
        return problem
    if build_root is None:
        return None
    removed, problem = remove_if_empty(build_root)
    if problem is not None:
        return problem
    if removed:
        return None
    return "build-root cleanup helper left files behind"
