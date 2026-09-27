"""Build-result data only; cannot execute builds."""
from __future__ import annotations

from pathlib import Path
import re

from .common import AgentError, digest
from .log_analyzer import analyze, window
from .policy_guard import relative_path

STATUSES = {"succeeded", "failed", "timeout", "infrastructure_error", "pending", "unavailable"}


def normalize(result: dict, request: dict, log: Path) -> dict:
    required = {"task_id", "candidate_sha256", "environment_sha256", "status",
                "exit_code", "terminal", "log_complete", "artifacts", "artifacts_checked",
                "target_arch", "backend_id", "validation_kind"}
    if type(result) is not dict or set(result) != required:
        raise AgentError("Invalid build-result fields")
    for key in ("task_id", "candidate_sha256", "environment_sha256", "target_arch", "backend_id"):
        if result[key] != request[key]:
            raise AgentError("Build result binding mismatch: " + key)
    if result["validation_kind"] not in {"real", "synthetic"}:
        raise AgentError("Invalid validation kind")
    if result["status"] not in STATUSES or type(result["terminal"]) is not bool:
        raise AgentError("Invalid build status")
    if result["exit_code"] is not None and type(result["exit_code"]) is not int:
        raise AgentError("Invalid build exit code")
    for key in ("log_complete", "artifacts_checked"):
        if type(result[key]) is not bool:
            raise AgentError("Invalid build flag")
    if type(result["artifacts"]) is not list or len(result["artifacts"]) > 1000:
        raise AgentError("Invalid artifacts")
    for artifact in result["artifacts"]:
        if type(artifact) is not dict or set(artifact) != {"path", "sha256", "architecture"}:
            raise AgentError("Invalid artifact record")
        if any(type(value) is not str or len(value) > 512 for value in artifact.values()):
            raise AgentError("Invalid artifact value")
        if artifact["architecture"] not in {request["target_arch"], "all"}:
            raise AgentError("Artifact architecture mismatch")
        relative_path(artifact["path"])
        if not re.fullmatch(r"[0-9a-f]{64}", artifact["sha256"]):
            raise AgentError("Invalid artifact digest")
    if result["status"] in {"succeeded", "failed"} and not result["terminal"]:
        raise AgentError("Nonterminal success/failure")
    if result["status"] == "succeeded" and (result["exit_code"] != 0 or
            not result["artifacts_checked"] or not result["artifacts"] or not result["log_complete"]):
        raise AgentError("Success lacks build/artifact evidence")
    if result["status"] == "failed" and result["exit_code"] in {None, 0}:
        raise AgentError("Failure lacks nonzero build exit")
    if not log.is_file() or log.is_symlink():
        raise AgentError("Build log unavailable")
    summary = analyze(log)
    candidate = next(iter(summary["candidates"]), {})
    return {**result, "round_index": request["round_index"], "log_path": str(log.resolve()),
            "log_sha256": digest(log.read_bytes()), "stage": candidate.get("stage", "unknown"),
            "primary_error": candidate.get("text", ""), "summary": summary,
            "windows": [window(log, max(1, c["line"] - 15), 31) for c in summary["candidates"]]}


def verified(feedback: dict) -> bool:
    return feedback["status"] == "succeeded" and feedback["validation_kind"] == "real"
