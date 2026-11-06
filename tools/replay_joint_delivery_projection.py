"""Read-only joint-delivery replay with six terminal requests and 19 ordinary controls."""

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path, PurePosixPath
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from src import direct_controller as controller
from src.budget import _reservation
from src.common import json_bytes, strict_json
from src.evidence_context import EvidenceContext
from src.hypothesis_ledger import HypothesisLedger
from src.inquiry_state import InquiryState
from src.source_tools import SourceTools


SAMPLES = (
    ("xsimd-D", "launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889", "D", False),
    ("Core-D", "launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280", "D", False),
    ("Digest-D", "launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f", "D", False),
    ("EEGdev-D", "launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17", "D", True),
    ("node-re2-D", "launchpad-jammy-amd64-arm64-node-re2-836a739b9d33", "D", True),
    ("Core-A", "launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280", "A", False),
)
GENERATED_NOTICE = {
    "current_request_reserved_tokens", "reservation_accuracy", "current_context_headroom",
    "continuation_not_guaranteed", "may_be_last_request", "guidance", "money", "effective_max_output",
}
NORMAL_GUIDANCE = (
    "Inspect actual changed source; finish with an honest unverified summary. "
    "No diagnostic or review form is required."
)


class ArchiveGap(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise ArchiveGap(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return strict_json(path.read_text(encoding="utf-8"))


def wire(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def offline(event, args):
    if event.startswith("socket.") or event in {
        "urllib.Request", "os.system", "subprocess.Popen", "os.exec", "os.posix_spawn", "os.startfile",
        "os.startfile/2",
    }:
        raise RuntimeError("archive replay forbids external execution and network access")


class ArchiveSerializer:
    """Use the immutable hosted Chat schema captured by the first ordinary request."""

    def __init__(self, template):
        self.template = template

    def prepare(self, prompt, history, max_output, *, allowed_tools=None):
        body = dict(self.template)
        body["messages"] = [{"role": "system", "content": prompt}, *history]
        body["max_completion_tokens"] = max_output
        if allowed_tools is not None:
            body["tools"] = [t for t in body["tools"] if t["function"]["name"] in allowed_tools]
        return wire(body)


class ArchiveBudget:
    def __init__(self, tokens, calls, seconds):
        self.tokens = tokens
        self.calls = calls
        self.seconds = seconds

    def remaining(self):
        return self.seconds

    def preview(self, size, output):
        reserved = sum(_reservation(size, output))
        code = None
        if self.calls <= 0:
            code = "case_http_limit_exhausted"
        elif self.tokens <= 0:
            code = "token_budget_exhausted"
        elif reserved > self.tokens:
            code = "next_request_reservation_insufficient"
        return {"reserved_tokens": reserved, "remaining_tokens": self.tokens, "code": code}


class ArchiveSources:
    """Allow the production visibility check to read only matching archived versions."""

    _observe = SourceTools._observe

    def __init__(self, arm_dir, rows):
        self._observed = {}
        self._cache = {}
        self._files = {}
        arm_root = arm_dir.resolve(strict=True)
        for row in rows:
            name, version = row["path"], row["sha256"]
            path = PurePosixPath(name)
            require(path.parts and path.parts[0] == "input" and ".." not in path.parts and "\\" not in name,
                    "unexpected_source_path")
            raw = None
            for folder in ("workspace", "original-repo", "policy-replay/replay"):
                file = arm_dir / folder / Path(*path.parts)
                try:
                    resolved = file.resolve(strict=True)
                except FileNotFoundError:
                    continue
                require(resolved.is_relative_to(arm_root), "archived_source_path_escapes_arm")
                if resolved.is_file() and sha(data := resolved.read_bytes()) == version:
                    raw = data
                    break
            require(raw is not None, "observed_source_version_unavailable")
            source = raw.decode("utf-8")
            require(name not in self._files, "multiple_current_source_versions")
            self._files[name] = raw, source, version
            self._cache[name] = version, source
            for offset, text in row["pieces"]:
                require(source[offset:offset + len(text)] == text, "source_fragment_mismatch")
                self._observe(name, version, offset, offset + len(text))

    def _text(self, path):
        if path not in self._files:
            raise FileNotFoundError(path)
        return self._files[path]


def hosted_preview(size, output):
    # The archived Agent used PlatformUsageLedger.preview. The actual proxy is never called.
    return {"code": None, "reserved_cny": None, "remaining_cny": None}


def observed_characters(observed):
    return sum(end - start for entry in observed.values() for start, end in entry["ranges"])


def has_projection(body):
    for message in body["messages"]:
        content = message.get("content")
        if not isinstance(content, str) or "versioned_projection" not in content:
            continue
        try:
            value = strict_json(content)
        except ValueError:
            continue
        if isinstance(value, dict) and value.get("evidence_mode") == "versioned_projection":
            return True
    return False


def bind_wire(root, ledger, case, arm, preflight, response):
    bindings = []
    for intent, row in ledger["intents"].items():
        if row["arm"] != f"{case}:{arm}" or row["reserved_case_tokens"] != preflight["reserved_tokens"]:
            continue
        audit = root / "model-proxy/audit" / intent
        if sha((audit / "agent-request.json").read_bytes()) != preflight["body_sha256"]:
            continue
        upstream = (audit / "upstream-request.json").read_bytes()
        reply = (audit / "upstream-response.raw").read_bytes()
        require(row["status"] == "settled" and sha(upstream) == row["upstream_request_sha256"]
                and sha(reply) == row["response_wire_sha256"]
                and strict_json(reply.decode())["id"] == response["usage"]["request_id"],
                "proxy_binding_mismatch")
        bindings.append(intent)
    require(len(bindings) == 1, "proxy_binding_missing_or_ambiguous")
    return bindings[0]


def request_status(body):
    notice = strict_json(body["messages"][-1]["content"])["budget"]
    return {k: v for k, v in notice.items() if k not in GENERATED_NOTICE}


def restore_capture(root, case, arm):
    arm_dir = root / "cases" / case / arm
    state_dir = arm_dir / "workspace/output/runtime-state"
    report = read(state_dir / "run-report.json")
    manifest = read(state_dir / "run-manifest.json")
    checkpoint = read(state_dir / "checkpoint.json")
    history = read(state_dir / "history.json")
    state = checkpoint["state"]
    context_state = state["context"]
    events = [strict_json(line) for line in (state_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    preflights = [e for e in events if e["event"] == "request_preflight"]
    final = preflights[-1]
    attempt = final["attempt"]
    recorded = report["requests"]
    budget = read(state_dir / "case-budget.json")
    require(report["termination"]["kind"] == "model_finished" and report["termination"]["code"] == "finish"
            and not report["recovery"]["resumed"] and checkpoint["direct_delivery"]
            and not checkpoint["repair_guards_enabled"], "unsupported_recovery_or_terminal_path")
    require(report["global_budget"]["accounting"] == "platform_managed", "unsupported_cost_preview")
    require(sha(json_bytes(state)) == checkpoint["state_sha256"]
            and sha(json_bytes(history)) == checkpoint["history_sha256"], "checkpoint_integrity_failed")
    require(attempt == len(recorded) == len(preflights) == len(budget["records"]) == checkpoint["case_attempts"]
            and all(r["settled"] for r in budget["records"]), "incomplete_attempt_sequence")
    require([e["attempt"] for e in preflights] == list(range(1, attempt + 1)), "preflight_sequence_gap")
    require(all(r["sent"] and p["body_sha256"] == r["body_sha256"]
                and sha(wire(p["request_body"])) == p["body_sha256"] for p, r in zip(preflights, recorded)),
            "recorded_preflight_wire_mismatch")
    finish = [e for e in events if e["event"] == "tool" and e["attempt"] == attempt]
    responses = [e for e in events if e["event"] == "model_response" and e["attempt"] == attempt]
    require(len(finish) == len(responses) == 1 and finish[0]["tool"] == "finish"
            and finish[0]["receipt"].get("finished") is True, "terminal_finish_not_isolated")
    groups = context_state["groups"]
    require(history[1:] == [item for group in groups for item in group["items"]]
            and groups[-1]["receipts"] == [finish[0]["receipt"]], "cannot_remove_terminal_group")
    # Successful finish has no source/log/inquiry effect. It appends this native group only.
    prefix = history[:-len(groups[-1]["items"])]
    archived = final["request_body"]
    archived_projected = arm == "A"
    require(context_state["rebuilds"] == int(archived_projected)
            and report["context"]["rebuilds"] == int(archived_projected), "earlier_projection_state_unavailable")
    require(has_projection(archived) == archived_projected
            and not any(has_projection(p["request_body"]) for p in preflights[:-1]),
            "prior_projection_history_not_supported")
    if not archived_projected:
        require(archived["messages"][1:-1] == prefix, "native_pre_request_prefix_mismatch")
        require(checkpoint.get("decision_evidence_selection") is True
                and checkpoint.get("decision_selection_version") == "decision-evidence.2"
                and all(e["decision_selection"]["projection_trials"] == [] for e in preflights),
                "D_decision_configuration_or_audit_gap")
    require(checkpoint["candidate_sha256"] == report["candidate"]["candidate_sha256"]
            == context_state["candidate"]["candidate_sha256"], "pre_request_candidate_mismatch")
    context_state["groups"] = groups[:-1]
    context_state["rebuilds"] = 0
    context = EvidenceContext.restore(context_state)
    # Restore marks a resumable checkpoint active. These fresh trajectories had no earlier rebuild.
    context.active = False
    inquiry = InquiryState.restore(state["inquiry"])
    hypotheses = HypothesisLedger(inquiry)
    hypotheses.restore(state["hypotheses"])
    initial_lines = {int(line.split(":", 1)[0])
                     for window in context.initial["log_windows"] for line in window["text"].splitlines()
                     if not line.endswith(" [line truncated]")}
    covered = initial_lines | context.visible_log_lines(prefix)
    if not archived_projected:
        require(all(r["line"] in covered for r in inquiry.evidence.values()
                    if r["kind"] == "log" and r["visible"]), "missing_visible_log_line")
    status = request_status(archived)
    if final["finish_capacity"]["close"]:
        require(not status["time_planning"]["converge"]
                and status["repair_memory"]["reads_without_new_evidence"] < 3,
                "pre_close_normal_guidance_not_recoverable")
        status.update(phase="finish" if context.candidate["modified_paths"] else "evidence",
                      phase_guidance=NORMAL_GUIDANCE)
    require(status["remaining_tokens"] == budget["token_limit"]
            - sum(r["charged_tokens"] for r in budget["records"][:-1])
            and status["remaining_calls"] == budget["max_calls"] - attempt + 1, "case_budget_snapshot_mismatch")
    tools = ArchiveSources(arm_dir, context_state["sources"])
    prompt = archived["messages"][0]["content"]
    template = preflights[0]["request_body"]
    require(template["messages"][0]["content"] == prompt and len(template["tools"]) > 1,
            "ordinary_prompt_or_tool_schema_unavailable")
    ledger = read(root / "model-proxy/trial-ledger.json")
    return {
        "archived": final, "prefix": prefix, "context": context, "inquiry": inquiry, "hypotheses": hypotheses,
        "covered": covered, "status": status, "tools": tools, "provider": ArchiveSerializer(template),
        "prompt": prompt, "max_output": manifest["runtime_limits"]["max_output"],
        "context_bytes": manifest["runtime_limits"]["context_bytes"],
        "budget": ArchiveBudget(status["remaining_tokens"], status["remaining_calls"], status["remaining_seconds"]),
        "intent_id": bind_wire(root, ledger, case, arm, final, responses[0]), "projected": archived_projected,
        "preflights": preflights, "responses": {e["attempt"]: e for e in events if e["event"] == "model_response"},
        "case_budget": budget, "proxy_ledger": ledger,
    }


def original(capture):
    c = capture
    final = c["archived"]
    provider, prompt, history, status, output, budget = (c[k] for k in
        ("provider", "prompt", "prefix", "status", "max_output", "budget"))
    normal_size = lower_bound = None
    if c["projected"]:
        # The archived hypothesis packet was already synchronized after the projection.
        # The original native prefix alone proves the size trigger, without its status.
        lower_bound = len(provider.prepare(prompt, history, output))
        gate = lower_bound > c["context_bytes"]
        require(gate, "legacy_size_trigger_not_proven")
    else:
        normal = controller._prepare_with_budget_guidance(provider, prompt, history, status, output, budget,
                                                           cost_preview=hosted_preview)
        normal_size = len(normal)
        gate = normal_size > c["context_bytes"] or bool(budget.preview(normal_size, output)["code"])
        require(not gate, "original_context_entry_disagrees")
    stats = {}
    if gate:
        # Optional Core A control: archived status is the already synchronized post-projection packet.
        context = deepcopy(c["context"])
        history, _, stats = context.project(c["context_bytes"], 2, patch_history=c["hypotheses"].patch_history())
        require(history == final["request_body"]["messages"][1:-1], "legacy_projected_history_mismatch")
        normal = controller._prepare_with_budget_guidance(provider, prompt, history, status, output, budget,
                                                           cost_preview=hosted_preview)
    result, cap, capacity = controller.delivery_capacity(
        provider, prompt, history, status, output, budget, lambda *_: None, hosted_preview, normal, output)
    require(sha(result) == final["body_sha256"] and len(result) == final["body_bytes"]
            and cap == final["max_output"] and capacity == final["finish_capacity"], "original_wire_replay_mismatch")
    return {"body_sha256": sha(result), "wire_bytes": len(result), "normal_wire_before_projection_bytes": normal_size,
            "normal_wire_before_projection_lower_bound_bytes": lower_bound,
            "projected_history_bytes": stats.get("body_history_bytes"), "context_gate": gate,
            "max_output": cap, "capacity": capacity, "decision": "finish_only" if capacity["close"] else "ordinary"}


def counterfactual(capture, baseline, *, decision):
    if not baseline["capacity"]["close"]:
        return {"decision": "ordinary", "reason": "ordinary_and_finish_fit", "attempts": 0,
                "body_sha256": baseline["body_sha256"], "wire_bytes": baseline["wire_bytes"]}
    c = capture

    def stage(limit, recent):
        return controller.stage_delivery_projection(
            c["context"], c["tools"], c["inquiry"], c["hypotheses"], c["covered"], c["status"], limit, recent,
            decision_evidence_selection=decision)

    context_before = json_bytes(c["context"].export())
    inquiry_before = c["inquiry"].export()
    observed_before = deepcopy(c["tools"]._observed)
    selected, trials, reason = controller.try_joint_delivery_projection(
        c["provider"], c["prompt"], c["status"], c["max_output"], c["budget"], hosted_preview,
        context_bytes=c["context_bytes"], allowed_tools=None, stage_projection=stage)
    require(json_bytes(c["context"].export()) == context_before and c["inquiry"].export() == inquiry_before
            and c["tools"]._observed == observed_before, "counterfactual_trial_changed_live_state")
    trials = [summarize_trial(row) for row in trials]
    if selected is None:
        return {"decision": "finish_only", "reason": reason, "attempts": len(trials),
                "body_sha256": baseline["body_sha256"], "wire_bytes": baseline["wire_bytes"], "trials": trials}
    body = selected["body"]
    stage = selected["stage"]
    stats = stage["context_stats"]
    selection = stats.get("decision_selection", {})
    anchors = {item["line"] for item in c["context"].initial["failure_summary"]["candidates"]}
    original_observed = c["tools"]._observed
    for path, granted in stage["observed"].items():
        prior = original_observed.get(path, {})
        require(granted["sha256"] == prior.get("sha256")
                and all(any(left <= start <= end <= right for left, right in prior["ranges"])
                        for start, end in granted["ranges"]), "counterfactual_source_authority_widened")
    return {"decision": "projected_ordinary", "reason": reason, "attempts": len(trials), "trials": trials,
            "body_sha256": sha(body), "wire_bytes": len(body), "max_output": selected["max_output"],
            "history_bytes": stats["body_history_bytes"], "capacity": selected["capacity"],
            "source_ranges": stats["source_ranges"], "omitted_source_ranges": stats["omitted_source_ranges"],
            "omitted_log_lines": stats["omitted_log_lines"], "focus_count": len(selection.get("focus_hypotheses", [])),
            "focus_fallback": selection.get("fallback_reason"), "visible_log_lines": len(stage["covered"]),
            "visible_initial_error_lines": sorted(anchors & stage["covered"]),
            "observed_source_paths": len(stage["observed"]),
            "observed_source_characters": observed_characters(stage["observed"])}


def summarize_trial(row):
    # Emit audit sizes and branch decisions without raw source, prompt, or model messages.
    result = {key: value for key, value in row.items() if key != "decision_selection"}
    if "decision_selection" in row:
        decision = row["decision_selection"]
        result["focus_fallback"] = decision.get("fallback_reason")
        result["focus_count"] = len(decision.get("focus_hypotheses", []))
        result["index_bytes"] = decision.get("index_bytes")
    return result


def replay_ordinary_controls(root, case, arm, capture):
    """Replay every ordinary request of a no-projection control without staging evidence."""
    c = capture
    provider, prompt, output = (c[k] for k in ("provider", "prompt", "max_output"))
    limit = c["case_budget"]["token_limit"]
    calls = c["case_budget"]["max_calls"]
    used = 0
    replayed = []
    for preflight, record in zip(c["preflights"], c["case_budget"]["records"]):
        attempt = preflight["attempt"]
        body = preflight["request_body"]
        history = body["messages"][1:-1]
        status = request_status(body)
        budget = ArchiveBudget(limit - used, calls - attempt + 1, status["remaining_seconds"])
        require(c["prefix"][:len(history)] == history and body["messages"][0]["content"] == prompt
                and body["tools"] == provider.template["tools"], "ordinary_control_native_prefix_or_tools_mismatch")
        require(status["remaining_tokens"] == budget.tokens and status["remaining_calls"] == budget.calls,
                "ordinary_control_budget_snapshot_mismatch")
        normal = controller._prepare_with_budget_guidance(provider, prompt, history, status, output, budget,
                                                           cost_preview=hosted_preview)
        require(len(normal) <= c["context_bytes"] and not budget.preview(len(normal), output)["code"],
                "ordinary_control_context_gate_open")
        result, cap, capacity = controller.delivery_capacity(
            provider, prompt, history, status, output, budget, lambda *_: None, hosted_preview, normal, output)
        require(not capacity["close"] and capacity["finish_request_fits"] and sha(result) == preflight["body_sha256"]
                and len(result) == preflight["body_bytes"] and cap == preflight["max_output"]
                and capacity == preflight["finish_capacity"], "ordinary_control_wire_or_capacity_mismatch")
        intent = bind_wire(root, c["proxy_ledger"], case, arm, preflight, c["responses"][attempt])
        replayed.append({
            "attempt": attempt, "proxy_intent": intent, "body_sha256": sha(result), "wire_bytes": len(result),
            "normal_reserved_tokens": capacity["normal_reserved_tokens"],
            "finish_reserved_tokens": capacity["finish_reserved_tokens"], "remaining_tokens": budget.tokens,
            "P0": "ordinary", "P1": "ordinary", "P2": "ordinary", "projection_attempts": 0,
        })
        used += record["charged_tokens"]
    return replayed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-root", required=True, type=Path)
    parser.add_argument("--continuation-root", required=True, type=Path)
    parser.add_argument("--p0-only", action="store_true")
    args = parser.parse_args()
    sys.addaudithook(offline)
    results = []
    for label, case, arm, continuation in SAMPLES:
        row = {"sample": label, "case_id": case, "arm": arm}
        try:
            root = args.continuation_root if continuation else args.base_root
            capture = restore_capture(root, case, arm)
            p0 = original(capture)
            row.update(attempt=capture["archived"]["attempt"], proxy_intent=capture["intent_id"], P0=p0)
            row["pre_request"] = {
                "context_threshold_bytes": capture["context_bytes"], "remaining_tokens": capture["budget"].tokens,
                "remaining_calls": capture["budget"].calls, "remaining_seconds": capture["budget"].seconds,
                "hypotheses": len(capture["hypotheses"].items), "visible_log_lines": len(capture["covered"]),
                "observed_source_paths": len(capture["tools"]._observed),
                "observed_source_characters": observed_characters(capture["tools"]._observed),
            }
            if arm == "A":
                row["counterfactual_gap"] = "post-projection inquiry visibility and no active focus; P0 control only"
            elif not args.p0_only:
                row["P1"] = counterfactual(capture, p0, decision=False)
                row["P2"] = counterfactual(capture, p0, decision=True)
                if not p0["capacity"]["close"]:
                    row["all_ordinary_controls"] = replay_ordinary_controls(root, case, arm, capture)
        except (ArchiveGap, KeyError, IndexError, FileNotFoundError, UnicodeDecodeError) as exc:
            row["archive_gap"] = str(exc) if isinstance(exc, ArchiveGap) else type(exc).__name__
        results.append(row)
    print(json.dumps({"schema": "joint-delivery-archive-replay.1", "model_calls": 0, "builds": 0,
                      "rows": results}, indent=2, ensure_ascii=False, allow_nan=False))
    return int(any("archive_gap" in r for r in results))


if __name__ == "__main__":
    sys.exit(main())
