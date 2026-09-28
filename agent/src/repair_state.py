"""Bound, versioned evidence state shared with the development host."""
from __future__ import annotations

import re

from .common import AgentError, digest, json_bytes
from .policy_guard import relative_path

SLOTS = ("build_feedback", "repair_history", "cached_findings", "knowledge_context")
KEYS = {"schema_version", "run_id", "case_id", "round_index", "origin_tree_sha256",
        "current_tree_sha256", "environment_sha256", *SLOTS}


def tree_digest(files: dict) -> str:
    return digest(json_bytes({path: files[path] for path in sorted(files)}))


def _validate_v1(state: dict) -> dict:
    if type(state) is not dict or set(state) != KEYS or state.get("schema_version") != "repair-state.1":
        raise AgentError("Invalid repair-state schema")
    if len(json_bytes(state)) > 1024 * 1024:
        raise AgentError("Repair state exceeds 1 MiB")
    for key in ("run_id", "case_id"):
        if type(state[key]) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", state[key]):
            raise AgentError("Invalid state identity")
    if type(state["round_index"]) is not int or not 1 <= state["round_index"] <= 20:
        raise AgentError("Invalid repair round")
    for key in ("origin_tree_sha256", "current_tree_sha256", "environment_sha256"):
        if type(state[key]) is not str or not re.fullmatch(r"[0-9a-f]{64}", state[key]):
            raise AgentError("Invalid state digest")
    feedback = state["build_feedback"]
    if type(feedback) is not dict or feedback.get("status") not in {"failed", "timeout"}:
        raise AgentError("No actionable current build feedback")
    if (feedback.get("candidate_sha256") != state["current_tree_sha256"] or
            feedback.get("environment_sha256") != state["environment_sha256"]):
        raise AgentError("Feedback does not match current source/environment")
    if not feedback.get("log_complete") or type(feedback.get("log_sha256")) is not str:
        raise AgentError("Current build feedback needs a complete new log")
    feedback_keys = {"task_id", "candidate_sha256", "environment_sha256", "status", "exit_code", "terminal",
                     "log_complete", "artifacts", "artifacts_checked", "target_arch", "backend_id", "validation_kind",
                     "round_index", "log_path", "log_sha256", "stage", "primary_error", "summary", "windows"}
    if set(feedback) != feedback_keys or feedback["terminal"] is not True:
        raise AgentError("Invalid current feedback fields")
    for key in ("log_sha256", "candidate_sha256", "environment_sha256"):
        if not re.fullmatch(r"[0-9a-f]{64}", feedback[key]):
            raise AgentError("Invalid feedback digest")
    if (type(feedback["round_index"]) is not int or feedback["round_index"] != state["round_index"] - 1
            or type(feedback["primary_error"]) is not str or len(feedback["primary_error"]) > 800
            or type(feedback["stage"]) is not str or feedback["validation_kind"] not in {"real", "synthetic"}):
        raise AgentError("Invalid current feedback values")
    for slot in SLOTS[1:]:
        if type(state[slot]) is not list or len(state[slot]) > 200 or any(type(item) is not dict for item in state[slot]):
            raise AgentError("Invalid context list")
    for record in state["repair_history"]:
        required = {"round_index", "candidate_sha256", "environment_sha256", "changes", "validation",
                    "observation", "retained", "diff_sha256"}
        if set(record) != required or type(record["changes"]) is not list:
            raise AgentError("Invalid repair history")
        if type(record["round_index"]) is not int or not 1 <= record["round_index"] < state["round_index"]:
            raise AgentError("History round is not in the past")
        if type(record["validation"]) is not dict or type(record["retained"]) is not bool:
            raise AgentError("Invalid history validation")
        for key in ("candidate_sha256", "environment_sha256", "diff_sha256"):
            if type(record[key]) is not str or not re.fullmatch(r"[0-9a-f]{64}", record[key]):
                raise AgentError("Invalid history digest")
        v = record["validation"]
        if (set(v) != {"status", "validation_kind", "task_id", "stage", "primary_error"} or
                v["status"] not in {"failed", "timeout", "infrastructure_error", "succeeded"} or
                v["validation_kind"] not in {"real", "synthetic"} or not 1 <= len(record["changes"]) <= 3):
            raise AgentError("Invalid history outcome")
        if type(record["observation"]) is not str or len(record["observation"]) > 2000:
            raise AgentError("Invalid history observation")
        for change in record["changes"]:
            if type(change) is not dict or set(change) != {"path", "before_sha256", "after_sha256", "old_text", "new_text"}:
                raise AgentError("Invalid history change")
            if any(type(change[k]) is not str for k in change):
                raise AgentError("Invalid history value")
            relative_path(change["path"])
            if (len(change["old_text"]) > 16000 or len(change["new_text"]) > 16000 or
                    not change["old_text"] or any(not re.fullmatch(r"[0-9a-f]{64}", change[k])
                    for k in ("before_sha256", "after_sha256"))):
                raise AgentError("Invalid history edit bounds")
    for finding in state["cached_findings"]:
        allowed = {"id", "dependencies", "tree_sha256", "kind", "text", "valid"}
        if (set(finding) - allowed or not (allowed - {"valid"}).issubset(finding) or
                type(finding["dependencies"]) is not dict or type(finding["text"]) is not str or
                len(finding["text"].encode()) > 16000):
            raise AgentError("Invalid cached finding")
        for path, sha in finding["dependencies"].items():
            relative_path(path)
            if type(sha) is not str or not re.fullmatch(r"[0-9a-f]{64}", sha):
                raise AgentError("Invalid finding dependency")
    return state


def validate(state: dict) -> dict:
    if type(state) is not dict:
        raise AgentError('Invalid repair-state schema')
    if state.get('schema_version') == 'repair-state.1':
        return _validate_v1(state)
    extra = {'decision_cycle', 'candidate_round', 'latest_build_id', 'analysis_memory', 'next_steps', 'prior_evidence'}
    if state.get('schema_version') != 'repair-state.2' or set(state) != KEYS | extra:
        raise AgentError('Invalid repair-state schema')
    if (type(state['build_feedback']) is not dict or type(state['decision_cycle']) is not int or state['round_index'] != state['decision_cycle'] or
            type(state['candidate_round']) is not int or not 0 <= state['candidate_round'] <= 20 or
            state['build_feedback'].get('round_index') != state['candidate_round'] or
            state['latest_build_id'] != state['build_feedback'].get('task_id')):
        raise AgentError('Decision/build identity mismatch')
    if len(json_bytes(state)) > 1024 * 1024:
        raise AgentError('Repair state exceeds 1 MiB')
    # Reuse the strict old binding validator, but bind its ordinal to actual builds.
    legacy = {k: state[k] for k in KEYS}
    legacy['schema_version'] = 'repair-state.1'
    legacy['round_index'] = state['candidate_round'] + 1
    _validate_v1(legacy)
    if not 1 <= state['decision_cycle'] <= 20:
        raise AgentError('Invalid decision cycle')
    from .analysis_memory import validate_memory
    from .diagnostic_contract import validate_target
    for name, maximum in [('analysis_memory', 20), ('next_steps', 3), ('prior_evidence', 200)]:
        if type(state[name]) is not list or len(state[name]) > maximum:
            raise AgentError('Invalid extended context list')
    for record in state['analysis_memory']:
        validate_memory(record)
        if record['decision_cycle'] >= state['decision_cycle']:
            raise AgentError('Analysis memory is not historical')
    for task in state['next_steps']:
        if type(task) is not dict or set(task) != {'tool', 'args', 'reason', 'kind', 'correction', 'fingerprint'}:
            raise AgentError('Invalid continuation task')
        if type(task['reason']) is not str or len(task['reason']) > 300 or task['kind'] not in {'missing_evidence', 'context_gap', 'contract_misunderstanding'}:
            raise AgentError('Invalid continuation reason')
        # File membership is verified against the actual workspace before execution.
        indexed = {task['args'].get('path'): {}} if type(task['args']) is dict else {}
        validate_target(task['tool'], task['args'], indexed)
        expected = digest(json_bytes({'tool': task['tool'], 'args': task['args'], 'kind': task['kind']}))
        if task['fingerprint'] != expected:
            raise AgentError('Continuation identity mismatch')
    if any(type(item) is not dict or len(json_bytes(item)) > 64000 for item in state['prior_evidence']):
        raise AgentError('Invalid prior evidence')
    return state


def known_failed(state: dict, candidate_sha256: str) -> bool:
    return any(h["candidate_sha256"] == candidate_sha256 and
               h["environment_sha256"] == state["environment_sha256"] and
               h["validation"].get("status") == "failed" and
               h["validation"].get("validation_kind") == "real"
               for h in state["repair_history"])


def refresh_findings(items: list[dict], files: dict, tree_sha256: str) -> list[dict]:
    result = []
    for item in items:
        deps = item.get("dependencies", {})
        valid = (type(deps) is dict and bool(deps) and
                 all(path in files and files[path]["sha256"] == value for path, value in deps.items()))
        if not deps:
            valid = item.get("tree_sha256") == tree_sha256
        if valid:
            result.append({**item, "valid": True})
    return result
