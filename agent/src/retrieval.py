"""Small, local, condition-filtered keyword retrieval. Data never executes tools."""
from __future__ import annotations

import hashlib
import json
import re
from copy import deepcopy
from pathlib import Path

from .common import AgentError, strict_json
from .environment_profile import normalize_arch, profile
from .knowledge_query import canonical_text,phrase_matches

_CONDITIONS = {"source_arch", "target_arch", "direction", "ecosystem", "build_system", "toolchain_version", "stage"}
_TOKEN = re.compile(r"(?:--?)[A-Za-z_][A-Za-z0-9_.+-]*(?:=[A-Za-z0-9_.+:-]+)?|[A-Za-z_][A-Za-z0-9_.+]*(?:::[A-Za-z0-9_]+)*|[\u4e00-\u9fff]+")
_STOP = {"the", "a", "an", "and", "or", "to", "of", "in", "on", "for", "is", "with", "error", "failed", "failure"}


def _tokens(text: str) -> set[str]:
    # Preserve symbols and flags atomically; prose alone is case-insensitive.
    return {token if token.startswith("-") or "_" in token or "::" in token else token.lower()
            for token in _TOKEN.findall(text) if token.lower() not in _STOP}


def _version(text: object) -> tuple[int, ...] | None:
    if not isinstance(text, str) or not re.fullmatch(r"\d+(?:\.\d+)*", text):
        return None
    values = tuple(int(value) for value in text.split("."))
    return values + (0,) * max(0, 6 - len(values))


def _versions_match(conditions: dict, actual: object) -> bool:
    if not conditions:
        return True
    if not isinstance(actual, dict):
        return False
    for tool, requirement in conditions.items():
        value = actual.get(tool)
        if isinstance(requirement, list):
            if value not in requirement:
                return False
        elif isinstance(requirement, dict):
            current = _version(value)
            if current is None or not requirement or set(requirement) - {"min", "max_exclusive"}:
                return False
            for key, bound in requirement.items():
                parsed = _version(bound)
                if parsed is None or (key == "min" and current < parsed) or (key == "max_exclusive" and current >= parsed):
                    return False
        else:
            return False
    return True


def _applicable(entry: dict, environment: dict, stage: str | None) -> bool:
    return _applicability(entry,environment,stage)['status']=='matched'


def _applicability(entry,environment,stage):
    conditions = entry["conditions"]
    missing=[]
    for key in _CONDITIONS - {"toolchain_version"}:
        actual = (stage or 'unknown') if key == "stage" else environment.get(key, "unknown")
        allowed = conditions.get(key, ["*"])
        if key in {"source_arch", "target_arch"}:
            allowed = [normalize_arch(item) if item != "*" else item for item in allowed]
        if "*" not in allowed and actual not in allowed:
            if key=='direction' and 'unknown' in actual:
                current=actual.split('->')
                compatible=[pattern for pattern in allowed if len(pattern.split('->'))==2 and all(
                    known=='unknown' or known==normalize_arch(required) for known,required in zip(current,pattern.split('->')))]
                if not compatible:return {'status':'mismatch','missing_conditions':[]}
                missing.append(key)
            elif actual in (None,'unknown'):missing.append(key)
            else:return {'status':'mismatch','missing_conditions':[]}
    versions=conditions.get('toolchain_version',{})
    actual=environment.get('toolchain_version')
    for tool,requirement in versions.items():
        value=actual.get(tool) if isinstance(actual,dict) else None
        if value is None or value=='unknown' or isinstance(requirement,dict) and _version(value) is None:
            missing.append('toolchain_version:'+tool)
        elif not _versions_match({tool:requirement},{tool:value}):return {'status':'mismatch','missing_conditions':[]}
    return {'status':'needs_verification' if missing else 'matched','missing_conditions':sorted(missing)}


class Retriever:
    def __init__(self, enabled: bool = True, entries_path: Path | str | None = None):
        self.enabled = enabled
        self.entries_path = Path(entries_path) if entries_path is not None else Path(__file__).parent / "knowledge" / "entries.json"
        self._digest: str | None = None
        self._version = "disabled" if not enabled else "unknown"
        self._entries: list[dict] = []
        self._index: dict[str, set[str]] = {}
        self._cache: dict[str, dict] = {}

    def _load(self) -> None:
        try:
            if self.entries_path.stat().st_size > 2 * 1024 * 1024:
                raise AgentError("Knowledge resource exceeds size limit")
            raw = self.entries_path.read_bytes()
        except OSError as exc:
            raise AgentError("Knowledge resource is unavailable") from exc
        digest = hashlib.sha256(raw).hexdigest()
        if digest == self._digest:
            return
        try:
            document = strict_json(raw.decode("utf-8"))
        except UnicodeError as exc:
            raise AgentError("Knowledge resource must be UTF-8") from exc
        if not isinstance(document, dict) or not isinstance(document.get("knowledge_version"), str) or not 1 <= len(document["knowledge_version"]) <= 128:
            raise AgentError("Knowledge resource requires a version")
        entries = document.get("entries")
        if not isinstance(entries, list) or len(entries) > 1000:
            raise AgentError("Knowledge entries must be a bounded list")
        index, seen = {}, set()
        for item in entries:
            required = {"id", "source", "license", "provenance", "version", "conditions", "symptoms", "diagnostic", "risk"}
            if not isinstance(item, dict) or not required.issubset(item):
                raise AgentError("Knowledge entry lacks provenance or guidance")
            for field in required - {"conditions", "symptoms"}:
                if not isinstance(item[field], str) or not item[field].strip():
                    raise AgentError("Knowledge entry metadata must be nonempty text")
            for field, cap in {"id": 128, "source": 500, "license": 128, "version": 128}.items():
                if len(item[field]) > cap:
                    raise AgentError("Knowledge entry metadata exceeds text limit")
            if item["id"] in seen:
                raise AgentError("Knowledge IDs must be unique")
            seen.add(item["id"])
            if not isinstance(item["symptoms"], list) or any(not isinstance(value, str) for value in item["symptoms"]):
                raise AgentError("Knowledge symptoms must be text lists")
            conditions = item["conditions"]
            if not isinstance(conditions, dict) or set(conditions) - _CONDITIONS:
                raise AgentError("Unknown knowledge applicability condition")
            for key, allowed in conditions.items():
                if key == "toolchain_version":
                    if not isinstance(allowed, dict) or len(allowed) > 16 or len(json.dumps(allowed)) > 2000:
                        raise AgentError("Toolchain applicability must be an object")
                elif not isinstance(allowed, list) or not 1 <= len(allowed) <= 32 or any(
                        not isinstance(value, str) or len(value) > 100 for value in allowed):
                    raise AgentError("Applicability requires nonempty text lists")
            if item.get('match_policy') not in (None,'symptom_phrase'):
                raise AgentError('Unknown knowledge matching policy')
            index[item["id"]] = _tokens(" ".join(item["symptoms"]) + " " + item["diagnostic"])
        self._entries, self._index, self._version, self._digest = entries, index, document["knowledge_version"], digest
        self._cache.clear()

    def search(self, query: str, environment: dict, stage: str | None = None, limit: int = 3) -> dict:
        if not isinstance(query, str) or len(query) > 16000 or type(limit) is not int or limit < 0:
            raise AgentError("Invalid retrieval query or result limit")
        if not isinstance(environment, dict) or (stage is not None and not isinstance(stage, str)):
            raise AgentError("Retrieval requires environment and optional stage")
        result = {"knowledge_version": self._version, "knowledge_sha256": self._digest, "query": query,
                  "items": [], 'deferred':[], "enabled": bool(self.enabled), "cache_hit": False}
        if not self.enabled:
            return result
        self._load()
        result["knowledge_sha256"] = self._digest
        normalized = profile(environment)
        normalized_query=canonical_text(query)
        effective_stage=stage
        result.update(query_normalized=normalized_query,effective_stage=effective_stage,
                      stage_basis='provided' if stage is not None else 'unknown')
        direction = environment.get("direction")
        if direction is not None:
            parts = direction.split("->") if isinstance(direction, str) else []
            supplied = "->".join(normalize_arch(part) for part in parts) if len(parts) == 2 else None
            if supplied != normalized["direction"]:
                # Contradictory conditions cannot justify an applicable hint.
                result["knowledge_version"] = self._version
                return result
        key = json.dumps([self._version, self._digest, query, normalized, effective_stage, min(limit, 5)], sort_keys=True)
        if key in self._cache:
            result = deepcopy(self._cache[key])
            result["cache_hit"] = True
            return result
        result["knowledge_version"] = self._version
        words = _tokens(normalized_query)
        ranked = []
        for item in self._entries:
            if item.get('enabled') is False or item.get('review_status','approved')!='approved':
                continue
            applicability=_applicability(item,normalized,effective_stage)
            if applicability['status']=='mismatch':
                continue
            phrases=[s for s in item['symptoms'] if phrase_matches(s,query)]
            if item.get('match_policy')=='symptom_phrase' and not phrases:
                continue
            overlap = words & self._index[item["id"]]
            if overlap:
                score = sum(4 if token.startswith("-") or "_" in token or "::" in token else 1 for token in overlap)+6*len(phrases)
                if applicability['status']=='needs_verification':
                    result['deferred'].append({'id':item['id'],'title':item.get('title',item['id']),**applicability})
                else:ranked.append((score, item["id"], item))
        for score, _, item in sorted(ranked, key=lambda row: (-row[0], row[1]))[:min(limit, 5)]:
            selected = {field: deepcopy(item[field]) for field in
                        ("id", "source", "license", "provenance", "version", "conditions", "symptoms", "diagnostic", "risk")}
            if isinstance(item.get("title"), str):
                selected["title"] = item["title"][:200]
            selected['references']=[ref[:500] for ref in item.get('references',[])[:5] if isinstance(ref,str)]
            for field, cap in {"source": 500, "provenance": 600, "diagnostic": 1600, "risk": 600}.items():
                selected[field] = selected[field][:cap]
            selected["symptoms"] = [value[:300] for value in selected["symptoms"][:8]]
            selected["score"] = score
            selected['matched_symptoms']=[s[:300] for s in item['symptoms'] if phrase_matches(s,query)][:4]
            selected['applicability']={'status':'matched','effective_stage':effective_stage,'basis':'provided metadata and diagnostic hints; not execution proof'}
            result["items"].append(selected)
        # Run-local only; bounded even when the model keeps changing query text.
        if len(self._cache) >= 128:
            self._cache.pop(next(iter(self._cache)))
        result['deferred']=result['deferred'][:min(limit,5)]
        self._cache[key] = deepcopy(result)
        return result
