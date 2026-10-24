"""Command-line orchestration for one build-case evaluation."""

from __future__ import annotations

import argparse
import codecs
import json
import os
import stat
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from build_case.artifacts import ArtifactOutcome, collect_artifacts
from build_case.backends import BackendAdapter, get_backend, make_obs_rpm_adapter
from build_case.backends import make_obs_build_adapter
from build_case.deb_artifacts import (
    check_deb_artifact_tool,
    collect_deb_artifacts,
)
from build_case.diagnostics import (
    DiagnosticsState,
    append_event,
    write_diagnostics,
)
from build_case.manifest import Manifest, ManifestError, load_manifest
from build_case.patching import PatchError, apply_patch
from build_case.result import BuildResult, write_result
from build_case.preflight import (
    DependencyPreflight,
    DependencyPreflightError,
    inspect_dependencies,
)
from build_case.runner import (
    RunOutcome,
    check_infrastructure,
    run_build,
    wipe_build_root,
)
from build_case.statuses import Status, classify_status
from build_case.workspace import Workspace, WorkspaceCleanupError, isolated_workspace


_SCHEMA_VERSION = "1.0"
_DIAGNOSTIC_LIMIT = 300
_LOG_SAMPLE_CHARS = 64 * 1024
_LOG_READ_CHUNK = 64 * 1024


class _InvocationError(ValueError):
    """An invocation that cannot safely begin an evaluation."""


@dataclass(frozen=True)
class _Invocation:
    case_root: Path
    output_dir: Path
    patch_file: Path | None


@dataclass
class _EvaluationState:
    patch_applied: bool = False
    build_attempted: bool = False


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line argument parser."""
    parser = argparse.ArgumentParser(prog="build-case")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--patch", type=Path)
    return parser


def _bounded_text(value: object, *, limit: int = _DIAGNOSTIC_LIMIT) -> str:
    printable = "".join(
        character if character.isprintable() else " "
        for character in str(value)
    )
    compact = " ".join(printable.split())
    if not compact:
        compact = "no diagnostic available"
    if len(compact) > limit:
        return compact[: limit - 3] + "..."
    return compact


def _unexpected_diagnostic(context: str, error: Exception) -> str:
    """Describe an unexpected error without disclosing its value or traceback."""
    error_type = _bounded_text(type(error).__name__, limit=80)
    return f"{context} failed ({error_type})"


def _lexical_absolute(path: Path) -> Path:
    try:
        return Path(os.path.abspath(os.fspath(path)))
    except (OSError, TypeError, ValueError):
        raise _InvocationError("a path could not be resolved safely") from None


def _physical_case_directory(path: Path) -> Path:
    lexical = _lexical_absolute(path)
    try:
        mode = lexical.lstat().st_mode
    except (OSError, ValueError):
        raise _InvocationError(
            "input must be an existing physical directory"
        ) from None
    if not stat.S_ISDIR(mode):
        raise _InvocationError(
            "input must be an existing physical directory"
        )
    try:
        return lexical.resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        raise _InvocationError("input could not be resolved safely") from None


def _resolved_output(path: Path) -> tuple[Path, bool]:
    lexical = _lexical_absolute(path)
    try:
        mode = lexical.lstat().st_mode
    except FileNotFoundError:
        exists = False
    except (OSError, ValueError):
        raise _InvocationError("output could not be inspected safely") from None
    else:
        exists = True
        if not stat.S_ISDIR(mode):
            raise _InvocationError(
                "output must be absent or an empty physical directory"
            )

    try:
        resolved = lexical.resolve(strict=exists)
    except (OSError, RuntimeError, ValueError):
        raise _InvocationError("output could not be resolved safely") from None

    if exists:
        try:
            with os.scandir(resolved) as entries:
                if next(entries, None) is not None:
                    raise _InvocationError("output directory must be empty")
        except _InvocationError:
            raise
        except OSError:
            raise _InvocationError(
                "output directory could not be inspected safely"
            ) from None
    return resolved, exists


def _resolve_patch(path: Path | None) -> Path | None:
    if path is None:
        return None
    lexical = _lexical_absolute(path)
    try:
        # Resolve once to reject loops and otherwise unsafe filesystem paths,
        # but pass the lexical path onward so apply_patch can reject symlinks.
        lexical.resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        raise _InvocationError("patch path could not be resolved safely") from None
    return lexical


def _resolve_invocation(
    input_path: Path, output_path: Path, patch_path: Path | None
) -> tuple[_Invocation, bool]:
    case_root = _physical_case_directory(input_path)
    output_dir, output_exists = _resolved_output(output_path)
    if output_dir == case_root or output_dir.is_relative_to(case_root):
        raise _InvocationError("output must not be inside the input directory")
    patch_file = _resolve_patch(patch_path)
    return (
        _Invocation(
            case_root=case_root,
            output_dir=output_dir,
            patch_file=patch_file,
        ),
        output_exists,
    )


def _prepare_output(output_dir: Path, *, already_exists: bool) -> None:
    try:
        if not already_exists:
            output_dir.mkdir(parents=True, exist_ok=False)
        mode = output_dir.lstat().st_mode
        if not stat.S_ISDIR(mode):
            raise OSError("output is not a physical directory")
        with os.scandir(output_dir) as entries:
            if next(entries, None) is not None:
                raise OSError("output directory is no longer empty")
        artifact_dir = output_dir / "artifacts"
        artifact_dir.mkdir()
        if not stat.S_ISDIR(artifact_dir.lstat().st_mode):
            raise OSError("artifact output is not a physical directory")
        with (output_dir / "build.log").open(
            "x", encoding="utf-8", newline="\n"
        ):
            pass
        with (output_dir / "build-events.jsonl").open(
            "x", encoding="utf-8", newline="\n"
        ):
            pass
    except (OSError, ValueError):
        raise _InvocationError("output could not be initialized safely") from None


def _append_log(log_path: Path, message: str) -> bool:
    flags = os.O_WRONLY | os.O_APPEND
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = -1
    try:
        descriptor = os.open(log_path, flags)
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError("build log is not a regular file")
        line = "[build-case] " + _bounded_text(message, limit=600) + "\n"
        os.write(descriptor, line.encode("utf-8"))
        return True
    except OSError:
        return False
    finally:
        if descriptor >= 0:
            try:
                os.close(descriptor)
            except OSError:
                pass


def _append_stage(log_path: Path, stage: str, state: str) -> bool:
    payload = json.dumps(
        {"event": "stage", "stage": stage, "state": state},
        separators=(",", ":"),
        sort_keys=True,
    )
    event_written = append_event(
        log_path, "stage", stage=stage, state=state
    )
    return _append_log(log_path, f"[event] {payload}") and event_written


def _is_unresolvable(log_text: str) -> bool:
    return (
        classify_status(
            patch_error=False,
            timed_out=False,
            infrastructure_error=False,
            build_exit_code=0,
            log_text=log_text,
            finished_marker=True,
            artifact_validation_passed=True,
        )
        is Status.UNRESOLVABLE
    )


def _read_log_for_status(log_path: Path, marker: str) -> tuple[str, bool]:
    """Read arbitrary compiler output without modifying the original log bytes."""
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(log_path, flags)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError("build log is not a regular file")
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        first = ""
        tail = ""
        overlap = ""
        marker_found = False
        dependency_failure = False

        while True:
            chunk = os.read(descriptor, _LOG_READ_CHUNK)
            if not chunk:
                text = decoder.decode(b"", final=True)
                final_chunk = True
            else:
                text = decoder.decode(chunk, final=False)
                final_chunk = False

            searchable = overlap + text
            marker_found = marker_found or marker in searchable
            dependency_failure = dependency_failure or _is_unresolvable(searchable)
            overlap = searchable[-512:]

            if len(first) < _LOG_SAMPLE_CHARS:
                first += text[: _LOG_SAMPLE_CHARS - len(first)]
            tail = (tail + text)[-_LOG_SAMPLE_CHARS:]
            if final_chunk:
                break

        sample = first
        if tail and tail != first:
            sample += "\n" + tail
        if dependency_failure:
            sample += "\nunresolvable\n"
        return sample, marker_found
    finally:
        os.close(descriptor)


def _empty_artifact_outcome(message: str) -> ArtifactOutcome:
    return ArtifactOutcome(records=(), validation_passed=False, message=message)


def _result_message(
    status: Status,
    diagnostics: list[str],
    artifact_outcome: ArtifactOutcome,
) -> str:
    if status is Status.SUCCEEDED:
        return "build completed successfully"
    if status is Status.INVALID_PATCH:
        detail = diagnostics[0] if diagnostics else "patch validation failed"
        return _bounded_text(f"invalid patch: {detail}")
    if status is Status.TIMEOUT:
        return "build timed out"
    if status is Status.INFRASTRUCTURE_ERROR:
        detail = diagnostics[0] if diagnostics else "evaluation could not run"
        return _bounded_text(f"infrastructure error: {detail}")
    if status is Status.UNRESOLVABLE:
        return "build dependencies are unresolvable"
    return _bounded_text(f"build failed; {artifact_outcome.message}", limit=600)


def _make_result(
    *,
    case_id: str,
    target_arch: str,
    status: Status,
    message: str,
    build_exit_code: int | None,
    duration_seconds: int,
    timed_out: bool,
    patch_applied: bool,
    artifact_outcome: ArtifactOutcome,
) -> BuildResult:
    return BuildResult(
        schema_version=_SCHEMA_VERSION,
        case_id=case_id,
        status=status,
        message=message,
        build_exit_code=build_exit_code,
        duration_seconds=max(0, int(duration_seconds)),
        timed_out=bool(timed_out),
        target_arch=target_arch,
        patch_applied=patch_applied,
        artifact_validation_passed=artifact_outcome.validation_passed,
        artifacts=artifact_outcome.records,
    )


def _prebuild_result(
    invocation: _Invocation,
    started: float,
    *,
    status: Status,
    diagnostic: str,
    case_id: str | None = None,
    target_arch: str = "unknown",
    patch_applied: bool = False,
) -> BuildResult:
    safe_diagnostic = _bounded_text(diagnostic)
    _append_log(invocation.output_dir / "build.log", safe_diagnostic)
    artifacts = _empty_artifact_outcome("artifacts were not collected")
    message = _result_message(status, [safe_diagnostic], artifacts)
    return _make_result(
        case_id=case_id or _bounded_text(invocation.case_root.name, limit=160),
        target_arch=target_arch,
        status=status,
        message=message,
        build_exit_code=None,
        duration_seconds=int(time.monotonic() - started),
        timed_out=False,
        patch_applied=patch_applied,
        artifact_outcome=artifacts,
    )


def _evaluate_workspace(
    invocation: _Invocation,
    manifest: Manifest,
    workspace: Workspace,
    state: _EvaluationState,
    started: float,
    backend: BackendAdapter,
    diagnostic_state: DiagnosticsState,
) -> BuildResult:
    log_path = invocation.output_dir / "build.log"
    diagnostics: list[str] = []

    if invocation.patch_file is not None:
        diagnostic_state.stage = "patch"
        _append_stage(log_path, "patch", "started")
        try:
            apply_patch(
                invocation.patch_file,
                workspace.root,
                manifest.patch_policy,
            )
        except PatchError as error:
            diagnostic = _bounded_text(error)
            _append_log(log_path, f"invalid patch: {diagnostic}")
            return _prebuild_result(
                invocation,
                started,
                status=Status.INVALID_PATCH,
                diagnostic=diagnostic,
                case_id=manifest.case_id,
                target_arch=manifest.build.architecture,
            )
        state.patch_applied = True
        _append_stage(log_path, "patch", "completed")

    state.build_attempted = True
    diagnostic_state.stage = "build_setup"
    _append_stage(log_path, "build", "started")
    outcome: RunOutcome = backend.run(
        manifest,
        invocation.case_root,
        workspace,
        log_path,
    )
    if outcome.infrastructure_error is not None:
        diagnostics.append(_bounded_text(outcome.infrastructure_error))

    build_started = outcome.exit_code is not None or outcome.timed_out
    diagnostic_state.launched = build_started
    artifact_outcome = _empty_artifact_outcome("artifacts were not collected")
    if build_started:
        try:
            artifact_outcome = backend.collect(
                manifest,
                workspace.build_root,
                invocation.output_dir,
            )
        except Exception as error:
            diagnostic = _unexpected_diagnostic("artifact collection", error)
            diagnostics.append(diagnostic)
            _append_log(log_path, diagnostic)
            artifact_outcome = _empty_artifact_outcome(
                "artifact collection failed"
            )

    marker = backend.finished_marker(manifest)
    try:
        log_text, finished_marker = _read_log_for_status(log_path, marker)
    except (OSError, UnicodeError) as error:
        diagnostic = _unexpected_diagnostic("build log read", error)
        diagnostics.append(diagnostic)
        _append_log(log_path, diagnostic)
        log_text = ""
        finished_marker = False
    except Exception as error:
        diagnostic = _unexpected_diagnostic("build log processing", error)
        diagnostics.append(diagnostic)
        _append_log(log_path, diagnostic)
        log_text = ""
        finished_marker = False

    diagnostic_state.inspect_log(log_text)
    status = classify_status(
        patch_error=False,
        timed_out=outcome.timed_out,
        infrastructure_error=bool(diagnostics),
        build_exit_code=outcome.exit_code,
        log_text=log_text,
        finished_marker=finished_marker,
        artifact_validation_passed=artifact_outcome.validation_passed,
    )
    diagnostic_state.finish(status, build_exit_code=outcome.exit_code)
    _append_stage(
        log_path,
        diagnostic_state.stage,
        "completed" if status is Status.SUCCEEDED else "failed",
    )
    message = _result_message(status, diagnostics, artifact_outcome)
    return _make_result(
        case_id=manifest.case_id,
        target_arch=manifest.build.architecture,
        status=status,
        message=message,
        build_exit_code=outcome.exit_code,
        duration_seconds=outcome.duration_seconds,
        timed_out=outcome.timed_out,
        patch_applied=state.patch_applied,
        artifact_outcome=artifact_outcome,
    )


def _write_result_safely(
    output_dir: Path,
    result: BuildResult,
    diagnostic_state: DiagnosticsState,
) -> bool:
    try:
        write_result(output_dir, result)
    except Exception:
        print("build-case: could not write build result safely", file=sys.stderr)
        return False
    try:
        write_diagnostics(output_dir, diagnostic_state, result.status)
    except Exception:
        print(
            "build-case: could not write build diagnostics safely",
            file=sys.stderr,
        )
    return True


def _run_evaluation(invocation: _Invocation) -> int:
    started = time.monotonic()
    log_path = invocation.output_dir / "build.log"
    fallback_case_id = _bounded_text(invocation.case_root.name, limit=160)
    diagnostic_state = DiagnosticsState(case_id=fallback_case_id)
    _append_stage(log_path, "manifest_validation", "started")

    try:
        manifest = load_manifest(invocation.case_root)
    except ManifestError as error:
        result = _prebuild_result(
            invocation,
            started,
            status=Status.INFRASTRUCTURE_ERROR,
            diagnostic=f"manifest validation failed: {_bounded_text(error)}",
            case_id=fallback_case_id,
        )
        diagnostic_state.finish(result.status, build_exit_code=None)
        _append_stage(log_path, "manifest_validation", "failed")
        _write_result_safely(invocation.output_dir, result, diagnostic_state)
        return 1
    except Exception as error:
        result = _prebuild_result(
            invocation,
            started,
            status=Status.INFRASTRUCTURE_ERROR,
            diagnostic=_unexpected_diagnostic("manifest loading", error),
            case_id=fallback_case_id,
        )
        diagnostic_state.finish(result.status, build_exit_code=None)
        _append_stage(log_path, "manifest_validation", "failed")
        _write_result_safely(invocation.output_dir, result, diagnostic_state)
        return 1

    diagnostic_state.apply_manifest(manifest)
    _append_stage(log_path, "manifest_validation", "completed")
    diagnostic_state.stage = "backend_preflight"
    _append_stage(log_path, "backend_preflight", "started")
    descriptor = get_backend(manifest.build.backend)
    if not descriptor.available:
        result = _prebuild_result(
            invocation,
            started,
            status=Status.INFRASTRUCTURE_ERROR,
            diagnostic=(
                descriptor.unavailable_reason or "build backend is unavailable"
            ),
            case_id=manifest.case_id,
            target_arch=manifest.build.architecture,
        )
        diagnostic_state.finish(result.status, build_exit_code=None)
        _append_stage(log_path, "backend_preflight", "failed")
        _write_result_safely(invocation.output_dir, result, diagnostic_state)
        return 1

    def build_preflight() -> str | None:
        from build_case.runner import effective_vm_type

        return check_infrastructure(vm_type=effective_vm_type(manifest))

    if manifest.build.backend == "obs-rpm":
        backend = make_obs_rpm_adapter(
            preflight=build_preflight,
            run=run_build,
            collect=collect_artifacts,
            cleanup=wipe_build_root,
        )
    elif manifest.build.backend == "koji-rpm":
        backend = make_obs_build_adapter(
            "koji-rpm",
            preflight=build_preflight,
            run=run_build,
            collect=collect_artifacts,
            cleanup=wipe_build_root,
        )
    else:
        def deb_preflight() -> str | None:
            problem = build_preflight()
            if problem is not None:
                return problem
            return check_deb_artifact_tool()

        backend = make_obs_build_adapter(
            "deb-obs-build",
            preflight=deb_preflight,
            run=run_build,
            collect=collect_deb_artifacts,
            cleanup=wipe_build_root,
        )

    try:
        infrastructure_problem = backend.preflight()
    except Exception as error:
        infrastructure_problem = _unexpected_diagnostic(
            "infrastructure preflight", error
        )
    if infrastructure_problem is not None:
        result = _prebuild_result(
            invocation,
            started,
            status=Status.INFRASTRUCTURE_ERROR,
            diagnostic=_bounded_text(infrastructure_problem),
            case_id=manifest.case_id,
            target_arch=manifest.build.architecture,
        )
        diagnostic_state.finish(result.status, build_exit_code=None)
        _append_stage(log_path, "backend_preflight", "failed")
        _write_result_safely(invocation.output_dir, result, diagnostic_state)
        return 1
    _append_stage(log_path, "backend_preflight", "completed")

    diagnostic_state.stage = "dependency_preflight"
    _append_stage(log_path, "dependency_preflight", "started")
    try:
        dependency_preflight = inspect_dependencies(
            manifest, invocation.case_root
        )
    except DependencyPreflightError as error:
        dependency_preflight = DependencyPreflight(
            lock_declared=manifest.build.dependency_lock is not None,
            lock_path=(
                manifest.build.dependency_lock.relative_to(
                    invocation.case_root
                ).as_posix()
                if manifest.build.dependency_lock is not None
                else None
            ),
            passed=False,
            expected_count=None,
            actual_count=0,
            missing_count=0,
            unexpected_count=0,
            checksum_mismatch_count=0,
            architecture_mismatch_count=0,
            problems=(_bounded_text(error),),
        )
    except Exception as error:
        dependency_preflight = DependencyPreflight(
            lock_declared=manifest.build.dependency_lock is not None,
            lock_path=None,
            passed=False,
            expected_count=None,
            actual_count=0,
            missing_count=0,
            unexpected_count=0,
            checksum_mismatch_count=0,
            architecture_mismatch_count=0,
            problems=(_unexpected_diagnostic("dependency preflight", error),),
        )
    diagnostic_state.dependency_preflight = dependency_preflight
    if not dependency_preflight.passed:
        problem = (
            dependency_preflight.problems[0]
            if dependency_preflight.problems
            else "frozen dependency snapshot did not pass preflight"
        )
        result = _prebuild_result(
            invocation,
            started,
            status=Status.UNRESOLVABLE,
            diagnostic=problem,
            case_id=manifest.case_id,
            target_arch=manifest.build.architecture,
        )
        _append_stage(log_path, "dependency_preflight", "failed")
        _write_result_safely(invocation.output_dir, result, diagnostic_state)
        return 1
    _append_stage(log_path, "dependency_preflight", "completed")

    state = _EvaluationState()
    result: BuildResult | None = None
    result_written = False
    try:
        diagnostic_state.stage = "workspace"
        _append_stage(log_path, "workspace", "started")
        with isolated_workspace(invocation.case_root) as workspace:
            _append_stage(log_path, "workspace", "completed")
            try:
                result = _evaluate_workspace(
                    invocation,
                    manifest,
                    workspace,
                    state,
                    started,
                    backend,
                    diagnostic_state,
                )
            except Exception as error:
                result = _prebuild_result(
                    invocation,
                    started,
                    status=Status.INFRASTRUCTURE_ERROR,
                    diagnostic=_unexpected_diagnostic("evaluation", error),
                    case_id=manifest.case_id,
                    target_arch=manifest.build.architecture,
                    patch_applied=state.patch_applied,
                )
                diagnostic_state.finish(result.status, build_exit_code=None)

            result_written = _write_result_safely(
                invocation.output_dir, result, diagnostic_state
            )
            if state.build_attempted:
                try:
                    wipe_problem = backend.cleanup(workspace)
                except Exception as error:
                    wipe_problem = _unexpected_diagnostic("build-root wipe", error)
                if wipe_problem is not None:
                    _append_log(
                        log_path,
                        f"build-root wipe warning: {_bounded_text(wipe_problem)}",
                    )
    except WorkspaceCleanupError:
        _append_log(
            log_path,
            "workspace cleanup warning: temporary workspace cleanup failed",
        )
    except Exception as error:
        if result is not None and result_written:
            _append_log(
                log_path,
                _unexpected_diagnostic("workspace cleanup", error),
            )
        else:
            result = _prebuild_result(
                invocation,
                started,
                status=Status.INFRASTRUCTURE_ERROR,
                diagnostic=_unexpected_diagnostic("workspace creation", error),
                case_id=manifest.case_id,
                target_arch=manifest.build.architecture,
                patch_applied=state.patch_applied,
            )
            diagnostic_state.stage = "workspace"
            diagnostic_state.finish(result.status, build_exit_code=None)
            result_written = _write_result_safely(
                invocation.output_dir, result, diagnostic_state
            )

    if result is None:
        result = _prebuild_result(
            invocation,
            started,
            status=Status.INFRASTRUCTURE_ERROR,
            diagnostic="workspace did not produce an evaluation result",
            case_id=manifest.case_id,
            target_arch=manifest.build.architecture,
            patch_applied=state.patch_applied,
        )
        diagnostic_state.finish(result.status, build_exit_code=None)
        result_written = _write_result_safely(
            invocation.output_dir, result, diagnostic_state
        )

    if not result_written:
        return 1
    return 0 if result.status is Status.SUCCEEDED else 1


def main(argv: Sequence[str] | None = None) -> int:
    """Evaluate one Case and return the documented process status code."""
    parser = build_parser()
    arguments = parser.parse_args(argv)
    try:
        invocation, output_exists = _resolve_invocation(
            arguments.input, arguments.output, arguments.patch
        )
        _prepare_output(
            invocation.output_dir, already_exists=output_exists
        )
    except _InvocationError as error:
        print(f"build-case: {_bounded_text(error)}", file=sys.stderr)
        return 2
    return _run_evaluation(invocation)
