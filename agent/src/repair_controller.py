from __future__ import annotations

import json
import platform
import re
from pathlib import Path

from . import __version__
from .common import AgentError, Budget, BudgetError, atomic_write, digest, json_bytes, write_json
from .edit_tools import Transaction
from .evidence import EvidenceStore, Inspector
from .llm_client import ModelRequest
from .log_analyzer import analyze, window
from .policy_guard import inventory
from .prompts import PROMPT_VERSION, SCHEMA, SYSTEM, validate
from .context_builder import compose
from .repair_state import known_failed, tree_digest

MAX_INSPECT_ROUNDS = 7


def normalize_read_windows(data: dict, log: RunLog) -> None:
    """Clamp numeric read windows to the existing tool limits, without adding capabilities."""
    if data.get("action") != "inspect" or not isinstance(data.get("requests"), list):
        return
    for request in data["requests"]:
        if not isinstance(request, dict) or request.get("tool") not in {"read_file", "read_log_window"}:
            continue
        args = request.get("args")
        if not isinstance(args, dict):
            continue
        limit = 160 if request["tool"] == "read_file" else 100
        for field, lower, upper in (("start", 1, 10000000), ("count", 1, limit)):
            value = args.get(field)
            if type(value) is int and not lower <= value <= upper:
                args[field] = max(lower, min(value, upper))
                log.event(event="read_window_clamped", tool=request["tool"],
                          field=field, requested=value, applied=args[field])


class RunLog:
    def __init__(self, output: Path, secret: str = ""):
        self.output, self.secret = output, secret

    def clean(self, value):
        # Clean before persistence; never serialize transport headers/config objects.
        if isinstance(value, str):
            return value.replace(self.secret, "[REDACTED]") if self.secret else value
        if isinstance(value, dict):
            return {self.clean(k): self.clean(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.clean(v) for v in value]
        return value

    def event(self, **fields):
        with (self.output / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(self.clean(fields), ensure_ascii=False) + "\n")

    def save(self, name: str, data):
        write_json(self.output / name, self.clean(data))


def collect(workspace):
    evidence = EvidenceStore(workspace.repair_state["round_index"] if workspace.repair_state else None)
    summary = analyze(workspace.log)
    evidence.add({"kind": "log_summary", **summary})
    for candidate in summary["candidates"]:
        evidence.add(window(workspace.log, max(1, candidate["line"] - 15), 31))
    inspector = Inspector(workspace, evidence)
    inspector.call("list_files", {"pattern": "*"})
    # Automatic location hints are generic filename:line references, not package answers.
    for candidate in summary["candidates"]:
        match = re.search(r"([\w./+-]+\.(?:c|h|cpp|cc|py|lua|rs|java)):(\d+)", candidate["text"])
        if match:
            suffix, line = match.group(1), int(match.group(2))
            candidates = [p for p in inspector.paths if p == suffix or p.endswith("/" + suffix) or
                          Path(p).name == Path(suffix).name]
            if len(candidates) == 1:
                try:
                    inspector.call("read_file", {"path": candidates[0], "start": max(1, line - 30), "count": 61})
                except (AgentError, OSError):
                    pass
    # Include bounded packaging context even when the failure has no source:line hint.
    # This is generic build-system discovery, never a Case-specific repair table.
    build_names = {"Makefile", "makefile", "CMakeLists.txt", "meson.build", "configure.ac"}
    packaging = [p for p in inspector.paths if
                 Path(p).suffix == ".spec" or p.endswith(("debian/rules", "debian/control"))
                 or Path(p).name in build_names]
    for path in packaging[:4]:
        if path in evidence.files:
            continue
        try:
            inspector.call("read_file", {"path": path, "start": 1, "count": 120})
        except (AgentError, OSError):
            pass
    return summary, evidence, inspector


def result(workspace, output, log, budget, evidence, outcome, reason, history, checks=None):
    actual = inventory(workspace.repo, workspace.prefix)
    modified = sorted(p for p in set(actual) | set(workspace.baseline) if actual.get(p) != workspace.baseline.get(p))
    report = {"schema_version": "dev-diagnosis.1", "agent_version": __version__,
              "mode": "development" if workspace.development else "protocol",
              "outcome": outcome, "stop_reason": reason, "prompt_version": PROMPT_VERSION,
              "prompt_sha256": digest(SYSTEM.encode()), "execution_arch": platform.machine(),
              "case_metadata": workspace.metadata, "evidence": evidence.items, "history": history,
              "modified_paths": modified, "verification": checks or [],
              "target_validation": "not_run", "model_attempts": budget.calls,
              "tool_calls": budget.tools, "reserved_token_upper_bound": budget.charged_tokens}
    log.save("diagnosis.json", report)
    log.save("agent-result.json", {"schema_version": "0.1", "status": "completed",
                                    "message": reason + "; target validation not run", "modified_paths": modified})
    return report


def run(workspace, phase: str, provider, budget: Budget, log: RunLog):
    summary, evidence, inspector = collect(workspace)
    log.save("evidence.json", {"summary": summary, "evidence": evidence.items})
    history, seen, feedback = [], set(), []
    if phase == "evidence":
        return result(workspace, log.output, log, budget, evidence, "evidence_only", "No model requested", history)
    edits_rejected, format_errors, inspect_rounds, convergence_errors = 0, 0, 0, 0
    try:
        while True:
            budget.check()
            slots, context = compose(workspace, evidence)
            must_finish = inspect_rounds >= MAX_INSPECT_ROUNDS
            if phase == "diagnose":
                instruction = ("Evidence gathering is complete. Do not request more tools; "
                               "return action diagnosis now." if must_finish else
                               "Gather evidence, then return a supported diagnosis without edits")
            else:
                instruction = ("Evidence gathering is complete. Do not request more tools; "
                               "return action edit_plan now if the evidence supports a minimal repair, "
                               "otherwise return action diagnosis." if must_finish else
                               "Gather evidence then propose a minimal edit_plan")
            repair_state = workspace.metadata.get("local_repair_state", {}) if workspace.development else {}
            case_metadata = {key: value for key, value in workspace.metadata.items()
                             if key != "local_repair_state"}
            request = {"phase": phase, "case": case_metadata, "repair_state": repair_state, **slots,
                       "allowed_prefix": workspace.prefix,
                       "evidence": context, "schema": SCHEMA, "feedback": feedback[-3:],
                       "instruction": instruction}
            response = provider.complete(ModelRequest(SYSTEM, request))
            data = response.data
            try:
                normalize_read_windows(data, log)
                validate(data)
                supplied = {e["id"] for e in context}
                refs = data["evidence_ids"] + [ref for h in data["hypotheses"] for ref in h["evidence_ids"]]
                if not all(ref in supplied for ref in refs) or not evidence.current(refs):
                    raise AgentError("Response references unknown/stale/unsent evidence")
                action = data["action"]
                if action == "inspect" and (not data["requests"] or data["edits"]):
                    raise AgentError("inspect needs requests and no edits")
                if action != "inspect" and data["requests"]:
                    raise AgentError("Terminal response cannot include tool requests")
                if action == "diagnosis" and data["edits"]:
                    raise AgentError("diagnosis cannot contain edits")
                if action == "edit_plan" and (phase == "diagnose" or not data["edits"]):
                    raise AgentError("Edits are not allowed or edit_plan is empty")
            except AgentError as exc:
                format_errors += 1
                feedback.append({"error": str(exc)})
                if format_errors > 1:
                    raise
                continue
            history.append({"model": response.model, "request_id": response.request_id,
                            "input_tokens": response.input_tokens, "output_tokens": response.output_tokens,
                            "response": data})
            log.save("history.json", history)
            fingerprint = digest(json_bytes(data))
            if fingerprint in seen:
                raise AgentError("Repeated response without new evidence")
            seen.add(fingerprint)
            if action == "inspect":
                if must_finish:
                    convergence_errors += 1
                    feedback.append({"error": "Inspection limit reached; return a terminal action now"})
                    if convergence_errors >= 2:
                        raise AgentError("Model did not converge after bounded evidence gathering")
                    continue
                for req in data["requests"]:
                    budget.tool()
                    try:
                        item = inspector.call(req["tool"], req["args"])
                        log.event(event="read_tool", tool=req["tool"], evidence_id=item["id"])
                    except (AgentError, OSError) as exc:
                        feedback.append({"tool": req["tool"], "error": str(exc) if isinstance(exc, AgentError) else "File unavailable"})
                inspect_rounds += 1
                continue
            if action == "diagnosis":
                return result(workspace, log.output, log, budget, evidence, "diagnosed", "Model diagnosis completed", history)
            try:
                transaction = Transaction(workspace, evidence, data["edits"], log.output)
                checks = transaction.check()
                if workspace.repair_state:
                    prospective = {p: dict(v) for p, v in workspace.baseline.items()}
                    for path, content in transaction.after.items():
                        prospective[path]["sha256"] = digest(content)
                    if known_failed(workspace.repair_state, tree_digest(prospective)):
                        raise AgentError("Identical candidate already failed in this environment; propose a different repair")
            except AgentError as exc:
                edits_rejected += 1
                feedback.append({"edit_rejected": str(exc)})
                if edits_rejected >= 3:
                    raise
                continue
            # Persist the exact candidate. Never silently redact an applied source edit.
            if log.secret and log.secret in transaction.diff:
                raise AgentError("Candidate contains a credential")
            atomic_write(log.output / "candidate.diff", transaction.diff.encode("utf-8"))
            log.save("edit-plan.json", data)
            if phase == "edit":
                return result(workspace, log.output, log, budget, evidence, "preview_ready", "Edit preview only", history, checks)
            transaction.apply()
            try:
                checks = transaction.check()
                actual = inventory(workspace.repo, workspace.prefix)
                changed = {p for p in set(actual) | set(workspace.baseline) if actual.get(p) != workspace.baseline.get(p)}
                if changed != set(transaction.after):
                    raise AgentError("Unexpected final worktree changes")
                for path, content in transaction.after.items():
                    if actual[path]["sha256"] != digest(content):
                        raise AgentError("Applied source differs from candidate")
                for e in evidence.items:
                    if e.get("path") in changed:
                        e["stale"] = True
                return result(workspace, log.output, log, budget, evidence, "candidate_unverified",
                              "Candidate applied; only L0 static checks passed", history, checks)
            except BaseException:
                transaction.rollback()
                raise
    except AgentError as exc:
        return result(workspace, log.output, log, budget, evidence, "blocked", str(exc), history)
