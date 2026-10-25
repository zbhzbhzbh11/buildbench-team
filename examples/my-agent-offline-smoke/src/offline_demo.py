"""Explicit public hello demo rule; not an LLM or a general repair strategy."""
from .common import AgentError
from .llm_client import ModelResponse

BROKEN = '# BUILD-BENCH-DEMO-BROKEN\necho "intentional Build-Bench demo failure" >&2\nexit 1\n'
FIXED = '# BUILD-BENCH-DEMO-REPAIRED\necho "Build-Bench Example Agent repaired the package"\n'
PATH = "input/buildbench-hello.spec"


class OfflineDemoProvider:
    def complete(self, request):
        data = request.data
        if data.get("case", {}).get("case_id") != "hello" or data.get("allowed_prefix") != "input":
            raise AgentError("Offline demo supports only the public hello protocol case")
        evidence = data["evidence"]
        if not any("intentional Build-Bench demo failure" in str(e) for e in evidence if e.get("kind") in {"log", "log_summary"}):
            raise AgentError("Expected public demo failure evidence was not found")
        source = next((e for e in evidence if e.get("kind") == "source" and e.get("path") == PATH), None)
        if source is None:
            answer = {"action": "inspect", "summary": "Read public demo spec", "evidence_ids": [evidence[0]["id"]],
                      "hypotheses": [], "requests": [{"tool": "read_file", "args": {"path": PATH, "start": 1, "count": 120}}],
                      "edits": [], "checks": ["policy"]}
        else:
            if source["text"].count(BROKEN) != 1:
                raise AgentError("Expected unique public demo block was not found")
            answer = {"action": "edit_plan", "summary": "Apply official public hello demo replacement; no model used",
                      "evidence_ids": [source["id"]], "hypotheses": [], "requests": [], "checks": ["policy"],
                      "edits": [{"path": PATH, "before_sha256": source["file_sha256"], "old_text": BROKEN, "new_text": FIXED}]}
        return ModelResponse(answer, "offline-demo-rule-not-a-model", None, None, None)
