from __future__ import annotations

import json
import platform
import re
from pathlib import Path

from . import __version__
from .common import AgentError, Budget, BudgetError, atomic_write, digest, json_bytes, write_json
from .edit_tools import Transaction
from .evidence import EvidenceStore, Inspector
from .llm_client import ModelOutputError, ModelRequest
from .log_analyzer import analyze, window
from .policy_guard import inventory
from .prompts import PROMPT_VERSION, SCHEMA, SYSTEM, validate


MAX_INSPECT_ROUNDS = 8
MAX_STAGNANT_ROUNDS = 2
TERMINAL_CALL_RESERVE = 2


def request_key(request: dict) -> str:
    """Return a stable key even when JSON object keys arrive in a different order."""
    normalized = json.dumps(request, ensure_ascii=False, sort_keys=True,
                            separators=(",", ":"), allow_nan=False).encode("utf-8")
    return digest(normalized)


def terminal_reason(budget: Budget, inspect_rounds: int, stagnant_rounds: int) -> str | None:
    if stagnant_rounds >= MAX_STAGNANT_ROUNDS:
        return "no_new_evidence"
    if inspect_rounds >= MAX_INSPECT_ROUNDS:
        return "inspect_round_limit"
    if budget.max_calls - budget.calls <= TERMINAL_CALL_RESERVE:
        return "model_call_reserve"
    return None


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
    evidence = EvidenceStore()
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
    return summary, evidence, inspector


def result(workspace, output, log, budget, evidence, outcome, reason, history, checks=None,
           report_mode=None, controller=None):
    actual = inventory(workspace.repo, workspace.prefix)
    modified = sorted(p for p in set(actual) | set(workspace.baseline) if actual.get(p) != workspace.baseline.get(p))
    report = {"schema_version": "dev-diagnosis.1", "agent_version": __version__,
              "mode": report_mode or ("development" if workspace.development else "protocol"),
              "outcome": outcome, "stop_reason": reason, "prompt_version": PROMPT_VERSION,
              "prompt_sha256": digest(SYSTEM.encode()), "execution_arch": platform.machine(),
              "case_metadata": workspace.metadata, "evidence": evidence.items, "history": history,
              "modified_paths": modified, "verification": checks or [],
              "target_validation": "not_run", "model_attempts": budget.calls,
              "tool_calls": budget.tools, "reserved_token_upper_bound": budget.charged_tokens,
              "controller": controller or {}}
    log.save("diagnosis.json", report)
    log.save("agent-result.json", {"schema_version": "0.1", "status": "completed",
                                    "message": reason + "; target validation not run", "modified_paths": modified})
    return report


def run(workspace, phase: str, provider, budget: Budget, log: RunLog, report_mode=None):
    summary, evidence, inspector = collect(workspace)
    log.save("evidence.json", {"summary": summary, "evidence": evidence.items})
    history, seen, feedback = [], set(), []
    executed_requests = {request_key({"tool": "list_files", "args": {"pattern": "*"}})}
    control = {"inspect_rounds": 0, "stagnant_rounds": 0, "duplicate_requests_skipped": 0,
               "forced_terminal": False, "forced_terminal_reason": None}
    if phase == "evidence":
        return result(workspace, log.output, log, budget, evidence, "evidence_only", "No model requested", history,
                      report_mode=report_mode, controller=control)
    edits_rejected, consecutive_format_errors, forced_inspect_rejections = 0, 0, 0
    try:
        while True:
            budget.check()
            context = evidence.context()
            stop_inspecting = terminal_reason(budget, control["inspect_rounds"], control["stagnant_rounds"])
            if stop_inspecting:
                if not control["forced_terminal"]:
                    log.event(event="forced_terminal", reason=stop_inspecting,
                              inspect_rounds=control["inspect_rounds"], stagnant_rounds=control["stagnant_rounds"])
                control["forced_terminal"] = True
                control["forced_terminal_reason"] = stop_inspecting
            if control["forced_terminal"]:
                terminal_action = "diagnosis" if phase == "diagnose" else "edit_plan or diagnosis"
                instruction = ("Evidence gathering is closed. Do not use inspect or request tools. "
                               f"Return {terminal_action} now using the available evidence.")
            else:
                instruction = ("diagnose forbids edits" if phase == "diagnose" else
                               "Gather only new evidence, then propose a minimal edit_plan")
            request = {"phase": phase, "case": workspace.metadata, "allowed_prefix": workspace.prefix,
                       "evidence": context, "schema": SCHEMA, "feedback": feedback[-3:],
                       "instruction": instruction}
            try:
                response = provider.complete(ModelRequest(SYSTEM, request))
            except ModelOutputError as exc:
                consecutive_format_errors += 1
                feedback.append({"error": str(exc)})
                if consecutive_format_errors >= 3:
                    raise
                continue
            data = response.data
            try:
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
                consecutive_format_errors += 1
                feedback.append({"error": str(exc)})
                if consecutive_format_errors >= 3:
                    raise
                continue
            consecutive_format_errors = 0
            history.append({"model": response.model, "request_id": response.request_id,
                            "input_tokens": response.input_tokens, "output_tokens": response.output_tokens,
                            "response": data})
            log.save("history.json", history)
            fingerprint = digest(json_bytes(data))
            if fingerprint in seen and action != "inspect":
                raise AgentError("Repeated response without new evidence")
            seen.add(fingerprint)
            if action == "inspect":
                if control["forced_terminal"]:
                    forced_inspect_rejections += 1
                    feedback.append({"error": "Evidence gathering is closed; return a terminal response now"})
                    log.event(event="forced_inspect_rejected", attempt=forced_inspect_rejections)
                    if forced_inspect_rejections >= 2:
                        raise AgentError("evidence_loop_exhausted")
                    continue
                control["inspect_rounds"] += 1
                new_evidence, duplicates = 0, 0
                for req in data["requests"]:
                    key = request_key(req)
                    if key in executed_requests:
                        duplicates += 1
                        control["duplicate_requests_skipped"] += 1
                        log.event(event="duplicate_tool_skipped", tool=req["tool"])
                        continue
                    executed_requests.add(key)
                    budget.tool()
                    try:
                        item = inspector.call(req["tool"], req["args"])
                        new_evidence += 1
                        log.event(event="read_tool", tool=req["tool"], evidence_id=item["id"])
                    except (AgentError, OSError) as exc:
                        feedback.append({"tool": req["tool"], "error": str(exc) if isinstance(exc, AgentError) else "File unavailable"})
                if new_evidence:
                    control["stagnant_rounds"] = 0
                else:
                    control["stagnant_rounds"] += 1
                feedback.append({"inspection_round": control["inspect_rounds"], "new_evidence": new_evidence,
                                 "duplicates_skipped": duplicates,
                                 "message": "Repeated requests were not executed or charged"})
                log.event(event="inspection_round", round=control["inspect_rounds"], new_evidence=new_evidence,
                          duplicates_skipped=duplicates, stagnant_rounds=control["stagnant_rounds"])
                continue
            if action == "diagnosis":
                return result(workspace, log.output, log, budget, evidence, "diagnosed", "Model diagnosis completed", history,
                              report_mode=report_mode, controller=control)
            try:
                transaction = Transaction(workspace, evidence, data["edits"], log.output)
                checks = transaction.check()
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
                return result(workspace, log.output, log, budget, evidence, "preview_ready", "Edit preview only", history,
                              checks, report_mode=report_mode, controller=control)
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
                              "Candidate applied; only L0 static checks passed", history, checks,
                              report_mode=report_mode, controller=control)
            except BaseException:
                transaction.rollback()
                raise
    except AgentError as exc:
        return result(workspace, log.output, log, budget, evidence, "blocked", str(exc), history,
                      report_mode=report_mode, controller=control)
