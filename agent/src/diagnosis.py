"""Auditable hypotheses, with citations checked against observed source versions."""
from __future__ import annotations

import re
from copy import deepcopy

from .common import AgentError
from .diagnosis_contract import FAILURE_STAGES

_STAGES = frozenset(FAILURE_STAGES)
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


class Diagnosis:
    def __init__(self, log_summary: dict, environment: dict):
        if not isinstance(log_summary, dict) or not isinstance(environment, dict):
            raise AgentError("Diagnosis requires log summary and environment objects")
        self.log_summary = deepcopy(log_summary)
        self.environment = deepcopy(environment)
        self.records: list[dict] = []

    def record(self, data: dict, source_versions: dict) -> dict:
        record=self.validate(data,source_versions)
        self.records.append(deepcopy(record))
        return record

    def validate(self, data: dict, source_versions: dict) -> dict:
        """Validate a possible record without appending or claiming progress."""
        if not isinstance(data, dict) or not isinstance(source_versions, dict):
            raise AgentError("Diagnosis and current source versions must be objects")
        required = {"stage", "log_lines", "hypothesis", "supporting_evidence", "opposing_evidence",
                    "missing_information", "next_step"}
        if not required.issubset(data) or set(data) - required - {"source_evidence", "confidence", "hypothesis_status", "next_action", "gaps", "candidate_plan"}:
            raise AgentError("Diagnosis fields do not match the record schema")
        if not isinstance(data["stage"], str) or data["stage"] not in _STAGES:
            raise AgentError("Unknown diagnosis stage")
        if any(k in data for k in ('hypothesis_status','next_action','gaps','candidate_plan')):
            from .repair_workflow import validate_workflow
            validate_workflow(data)
        for field in ("hypothesis", "next_step"):
            if not isinstance(data[field], str) or not data[field].strip() or len(data[field]) > 4000:
                raise AgentError("Diagnosis requires bounded hypothesis and next step text")
        total = self.log_summary.get("total_lines", 0)
        if type(total) is not int or total < 0:
            raise AgentError("Invalid initial log line count")

        def line(number: object) -> None:
            if type(number) is not int or not 1 <= number <= total:
                raise AgentError("Diagnosis log reference is outside the initial log")

        locations = data["log_lines"]
        if not isinstance(locations, list) or len(locations) > 100:
            raise AgentError("Diagnosis log_lines must be a bounded integer list")
        for number in locations:
            line(number)
        refs = {}

        def evidence(item: object, source_only: bool = False) -> None:
            if isinstance(item, str) and not source_only:
                if not item.strip() or len(item) > 4000:
                    raise AgentError("Evidence text must be nonempty and bounded")
                for number in re.findall(r"\blog(?:\s+line)?\s*[:#]?\s*(\d+)\b", item, re.I):
                    line(int(number))
                return
            if not isinstance(item, dict):
                raise AgentError("Evidence must be text or a citation object")
            if "path" in item:
                path, sha256 = item.get("path"), item.get("sha256")
                if not isinstance(path, str) or not isinstance(sha256, str) or not _DIGEST.fullmatch(sha256):
                    raise AgentError("Source evidence requires path and SHA-256")
                if source_versions.get(path) != sha256:
                    raise AgentError("Source evidence is stale or was not observed")
                refs[path] = sha256
            elif "line" in item and not source_only:
                line(item["line"])
            else:
                raise AgentError("Evidence object must cite source or log")
            if len(str(item)) > 5000:
                raise AgentError("Evidence citation exceeds text limit")

        for field in ("supporting_evidence", "opposing_evidence"):
            if not isinstance(data[field], list) or len(data[field]) > 50:
                raise AgentError("Diagnosis evidence must be bounded lists")
            for item in data[field]:
                evidence(item)
        source_evidence = data.get("source_evidence", [])
        if not isinstance(source_evidence, list) or len(source_evidence) > 50:
            raise AgentError("Source evidence must be a bounded list")
        for item in source_evidence:
            evidence(item, source_only=True)
        missing = data["missing_information"]
        if not isinstance(missing, list) or len(missing) > 50 or any(
                not isinstance(item, str) or not item.strip() or len(item) > 2000 for item in missing):
            raise AgentError("Missing information must be a bounded text list")
        record = {**deepcopy(data), "id": "D" + str(len(self.records) + 1), "source_versions": refs,
                  "environment": deepcopy(self.environment), "status": "hypothesis", "root_cause_confirmed": False}
        # Confidence is a reported model opinion, never a verification mechanism.
        record.pop("confidence", None)
        return record
