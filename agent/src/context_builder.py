from __future__ import annotations

from .common import AgentError, digest, json_bytes
from .repair_state import SLOTS, refresh_findings, tree_digest, validate
from .analysis_memory import refresh as refresh_analysis


def compose(workspace, evidence) -> tuple[dict, list[dict]]:
    state = workspace.repair_state
    if state is None:
        return {slot: {} if slot == "build_feedback" else [] for slot in SLOTS}, evidence.context()
    validate(state)
    if tree_digest(workspace.baseline) != state["current_tree_sha256"]:
        raise AgentError("Repair context source binding mismatch")
    if state["build_feedback"]["log_sha256"] != digest(workspace.log.read_bytes()):
        raise AgentError("Repair context log binding mismatch")
    feedback_fields = ("round_index", "status", "task_id", "candidate_sha256", "environment_sha256",
                       "stage", "primary_error", "log_sha256", "log_complete", "validation_kind")
    slots = {slot: state[slot] for slot in SLOTS}
    slots["build_feedback"] = {key: state["build_feedback"].get(key) for key in feedback_fields}
    # Full edits remain on disk. Explicit excerpts preserve concrete A -> B information
    # without making a large historical replacement consume all current-code context.
    slots["repair_history"] = [{**record, "changes": [{
        "path": change["path"], "before_sha256": change["before_sha256"],
        "after_sha256": change["after_sha256"], "old_text": change["old_text"][:500],
        "new_text": change["new_text"][:500],
        "excerpt_only": len(change["old_text"]) > 500 or len(change["new_text"]) > 500
    } for change in record["changes"]]} for record in state["repair_history"]]
    slots["cached_findings"] = refresh_findings(state["cached_findings"], workspace.baseline, state["current_tree_sha256"])
    if state.get('schema_version') == 'repair-state.2':
        memories = refresh_analysis(state['analysis_memory'], workspace.baseline, state['current_tree_sha256'],
                                    state['build_feedback']['log_sha256'], state['environment_sha256'])
        # The latest checkable analysis is retained; older full records remain on disk.
        slots['analysis_memory'] = memories[-2:]
        slots['continuation_tasks'] = state['next_steps']
        slots['decision_cycle'] = state['decision_cycle']
        slots['candidate_round'] = state['candidate_round']
        slots['latest_build_id'] = state['latest_build_id']
        while len(json_bytes(slots)) > 12000 and len(slots['analysis_memory']) > 1:
            slots['analysis_memory'] = slots['analysis_memory'][1:]
    for optional in ("knowledge_context", "cached_findings"):
        while len(json_bytes(slots)) > 12000 and slots[optional]:
            slots[optional] = slots[optional][:-1]
    if len(json_bytes(slots)) > 16000:
        raise AgentError("Essential repair history exceeds context budget")
    return slots, evidence.context(max_bytes=28000 - len(json_bytes(slots)))
