"""Consume explicit development build records without launching any commands."""
from __future__ import annotations

import hashlib
import re
from copy import deepcopy
from pathlib import Path

from .common import AgentError
from .environment_profile import normalize_arch
from .policy_guard import no_links

_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_STATUSES = {"succeeded", "failed", "timeout", "environment_error", "cancelled", "unverified"}


def _sha256(value: object) -> str:
    if not isinstance(value, str) or not _DIGEST.fullmatch(value):
        raise AgentError("Feedback requires valid SHA-256 values")
    return value


def _file_record(path_value: object, expected: object, size: object = None) -> tuple[Path, bytes]:
    if not isinstance(path_value, str) or not Path(path_value).is_absolute():
        raise AgentError("Development feedback file paths must be absolute")
    path = no_links(Path(path_value))
    if not path.is_file() or path.stat().st_nlink != 1:
        raise AgentError("Feedback file is missing or is not an ordinary file")
    if size is not None and (type(size) is not int or size <= 0 or size != path.stat().st_size):
        raise AgentError("Feedback artifact size does not match")
    expected = _sha256(expected)
    digest, header = hashlib.sha256(), b""
    try:
        with path.open("rb") as stream:
            while part := stream.read(1024 * 1024):
                if not header:
                    header = part[:8]
                digest.update(part)
    except OSError as exc:
        raise AgentError("Feedback file could not be read") from exc
    if digest.hexdigest() != expected:
        raise AgentError("Feedback file digest does not match")
    return path, header


def consume_feedback(feedback: dict, candidate_sha256: str, environment_sha256: str,
                     target_arch: str, *, development: bool = False) -> dict:
    if development is not True:
        raise AgentError("Build feedback is unavailable in formal mode")
    if not isinstance(feedback, dict):
        raise AgentError("Build feedback must be an object")
    for key, current in (("candidate_sha256", candidate_sha256), ("environment_sha256", environment_sha256)):
        if _sha256(feedback.get(key)) != _sha256(current):
            raise AgentError("Build feedback belongs to a stale candidate or different environment")
    architecture = normalize_arch(target_arch)
    if architecture == "unknown" or normalize_arch(feedback.get("target_arch")) != architecture:
        raise AgentError("Build feedback target architecture does not match")
    status = feedback.get("status")
    if not isinstance(status, str) or status not in _STATUSES:
        raise AgentError("Unknown build feedback status")
    exit_code = feedback.get("exit_code")
    if exit_code is not None and type(exit_code) is not int:
        raise AgentError("Build exit code must be an integer or null")
    if status == "succeeded" and exit_code != 0:
        raise AgentError("Successful feedback requires zero build exit code")
    if status == "failed" and exit_code in (None, 0):
        raise AgentError("Failed feedback requires a nonzero build exit code")
    for field in ("exit_reason", "log_summary"):
        if not isinstance(feedback.get(field), str) or not feedback[field].strip() or len(feedback[field]) > 8000:
            raise AgentError("Feedback requires bounded reason and log summary")
    artifacts = feedback.get("artifacts")
    if not isinstance(artifacts, list) or len(artifacts) > 100:
        raise AgentError("Feedback artifacts must be a bounded list")
    if status == "succeeded":
        _file_record(feedback.get("log_path"), feedback.get("log_sha256"))
    elif feedback.get("log_sha256") is not None:
        _file_record(feedback.get("log_path"), feedback["log_sha256"])
    checked, seen = [], set()
    for artifact in artifacts:
        if not isinstance(artifact, dict) or not isinstance(artifact.get("kind"), str) or artifact["kind"] not in {"deb", "rpm"}:
            raise AgentError("Artifact record requires a supported package kind")
        if type(artifact.get("size")) is not int or artifact["size"] <= 0:
            raise AgentError("Artifact record requires a positive size")
        if normalize_arch(artifact.get("target_arch")) != architecture:
            raise AgentError("Artifact architecture does not match target")
        path, header = _file_record(artifact.get("path"), artifact.get("sha256"), artifact.get("size"))
        kind = artifact["kind"]
        if path.suffix != "." + kind or (kind == "deb" and header != b"!<arch>\n") or (kind == "rpm" and not header.startswith(b"\xed\xab\xee\xdb")):
            raise AgentError("Artifact does not have the recorded package format")
        if str(path) in seen:
            raise AgentError("Feedback contains a duplicate artifact")
        seen.add(str(path))
        checked.append({**deepcopy(artifact), "target_arch": architecture})
    return {"schema_version": "build-feedback.1", "status": status, "candidate_sha256": candidate_sha256,
            "environment_sha256": environment_sha256, "target_arch": architecture,
            "exit_code": exit_code, "exit_reason": feedback["exit_reason"], "log_summary": feedback["log_summary"],
            "log_path": feedback.get("log_path"), "log_sha256": feedback.get("log_sha256"), "artifacts": checked,
            "verification_status": "verified" if status == "succeeded" and checked else "unverified"}
