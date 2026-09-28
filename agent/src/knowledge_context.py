"""Source-attributed offline knowledge; not Case-specific answers."""
from __future__ import annotations

from pathlib import Path

from .common import AgentError, strict_json


def select(feedback: dict, metadata: dict, path: Path | None = None) -> list[dict]:
    path = path or Path(__file__).parent / "knowledge" / "general.json"
    if not path.is_file():
        return []
    if path.stat().st_size > 128000:
        raise AgentError("Knowledge catalog too large")
    entries = strict_json(path.read_text(encoding="utf-8"))
    if type(entries) is not list:
        raise AgentError("Invalid knowledge catalog")
    query = '\n'.join([str(feedback.get('primary_error', '')), str(feedback.get('stage', ''))] +
                      [str(w.get('text', ''))[:6000] for w in feedback.get('windows', [])[:3]]).lower()
    found = []
    for item in entries:
        if type(item) is not dict or set(item) != {"id", "source", "summary", "keywords", "architectures", "updated"}:
            raise AgentError("Invalid knowledge entry")
        if (any(type(item[k]) is not str for k in ("id", "source", "summary", "updated")) or
                type(item["keywords"]) is not list or type(item["architectures"]) is not list or
                any(type(s) is not str for s in item["keywords"] + item["architectures"])):
            raise AgentError("Invalid knowledge types")
        if not item["source"].startswith("https://") or len(item["summary"]) > 2000:
            raise AgentError("Invalid knowledge provenance")
        if (not item["architectures"] or feedback.get("target_arch") in item["architectures"]) and any(k.lower() in query for k in item["keywords"]):
            found.append(item)
    return found[:3]
