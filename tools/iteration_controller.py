"""Development-only evidence-preserving loop. Never imported by protocol main."""
from __future__ import annotations

import argparse
import difflib
import math
import os
import re
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

AGENT = Path(__file__).resolve().parent.parent / "agent"
if str(AGENT) not in sys.path:
    sys.path.insert(0, str(AGENT))

from src.build_feedback import normalize, verified
from src.case_loader import prepare
from src.common import AgentError, Budget, BudgetError, atomic_write, digest, json_bytes, strict_json, write_json
from src.knowledge_context import select
from src.llm_client import ModelConfig, OnlineProvider
from src.log_analyzer import analyze
from src.failure_signature import normalize as signature, compare as compare_failure
from src.policy_guard import inventory, no_links, read_text
from src.repair_controller import RunLog, run
from src.repair_state import known_failed, refresh_findings, tree_digest, validate
from src.analysis_memory import validate_memory
from src.evidence import CAUSAL
from tools.build_backend import DockerDebianBackend, copy_tree


@dataclass
class LoopConfig:
    max_rounds: int = 3
    total_seconds: int = 4800
    build_seconds: int = 600
    max_calls: int = 30
    token_limit: int = 2000000
    max_tools: int = 120
    max_files: int = 9
    max_lines: int = 450

    def validate(self):
        limits = {"max_rounds": (1, 20), "total_seconds": (30, 86400), "build_seconds": (1, 7200),
                  "max_calls": (1, 1000), "token_limit": (1000, 2000000), "max_tools": (1, 10000),
                  "max_files": (1, 60), "max_lines": (1, 3000)}
        for key, (low, high) in limits.items():
            if type(getattr(self, key)) is not int or not low <= getattr(self, key) <= high:
                raise AgentError("Invalid loop configuration: " + key)

    @classmethod
    def from_env(cls):
        suffixes = {"max_rounds": "MAX_REPAIR_ROUNDS", "total_seconds": "TOTAL_TIMEOUT_S",
                    "build_seconds": "BUILD_TIMEOUT_S", "max_calls": "MODEL_MAX_CALLS",
                    "token_limit": "MODEL_TOKEN_BUDGET", "max_tools": "TOOL_MAX_CALLS"}
        default = cls()
        try:
            config = cls(**{key: int(os.environ.get("BB_DEV_LOOP_" + suffix, getattr(default, key)))
                            for key, suffix in suffixes.items()})
        except ValueError:
            raise AgentError("Invalid loop budget environment") from None
        config.validate()
        return config


class LedgerBudget(Budget):
    """Charge and persist global AND round quotas before each external model call."""
    def __init__(self, engine, index):
        base = Budget.from_env("BB_DEV_")
        self.engine = engine
        self.index = str(index)
        counters = engine.state["round_usage"].setdefault(self.index, {"calls": 0, "tools": 0, "tokens": 0})
        engine.state['cycle_deadlines'].setdefault(self.index, min(engine.state['deadline'], time.time() + base.seconds))
        super().__init__(seconds=min(base.seconds, engine.remaining()), max_calls=base.max_calls,
                         max_tools=base.max_tools, token_limit=base.token_limit,
                         calls=counters["calls"], tools=counters["tools"], charged_tokens=counters["tokens"])

    def check(self):
        self.engine.check_budget()
        if time.time() + 10 >= self.engine.state['cycle_deadlines'][self.index]:
            raise BudgetError('cycle_time_budget_exhausted')
        super().check()

    def reserve(self, input_bytes, output_tokens):
        cost = input_bytes + output_tokens + 512
        usage, config = self.engine.state["usage"], self.engine.config
        if usage["calls"] >= config.max_calls or usage["tokens"] + cost > config.token_limit:
            raise BudgetError("global_model_budget_exhausted")
        super().reserve(input_bytes, output_tokens)
        usage["calls"] += 1
        usage["tokens"] += cost
        self._save()

    def tool(self):
        if self.engine.state["usage"]["tools"] >= self.engine.config.max_tools:
            raise BudgetError("global_tool_budget_exhausted")
        super().tool()
        self.engine.state["usage"]["tools"] += 1
        self._save()

    def _save(self):
        self.engine.state["round_usage"][self.index] = {
            "calls": self.calls, "tools": self.tools, "tokens": self.charged_tokens}
        self.engine.state['cycle_usage'][self.index] = dict(self.engine.state['round_usage'][self.index])
        self.engine.save()


def matching_failure(original, current):
    return compare_failure(original, current)['status'] == 'match'


def implementation_digest():
    roots = [AGENT / "src", AGENT.parent / "tools"]
    files = {str(p.relative_to(AGENT.parent)): digest(p.read_bytes())
             for root in roots for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    return digest(json_bytes(dict(sorted(files.items()))))


class IterationController:
    def __init__(self, directory: Path, backend, provider_factory=None, config=None):
        self.directory = no_links(directory)
        self.backend = backend
        self.config = config or LoopConfig.from_env()
        self.config.validate()
        self.custom_provider = provider_factory is not None
        self.provider_factory = provider_factory or (lambda budget, logger:
            OnlineProvider(ModelConfig.from_env(), budget, logger.event))
        self.state = None
        self.secret = os.environ.get("BB_DEV_MODEL_API_KEY", "").strip()

    def save(self):
        write_json(self.directory / "state.json", self.state)
        active = self.state.get("active")
        event = {"time": time.time(), "round_index": self.state["round_index"], "outcome": self.state["outcome"],
                 "task_id": active["request"]["task_id"] if active else None, "usage": self.state["usage"]}
        with (self.directory / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json_bytes(event).decode().replace("\n", " ") + "\n")

    def remaining(self):
        return self.state["deadline"] - time.time() - 10

    def check_budget(self):
        if self.remaining() <= 0:
            raise BudgetError("global_time_budget_exhausted")

    def child(self, relative):
        result = no_links(self.directory / relative)
        if not result.is_relative_to(self.directory) or result == self.directory:
            raise AgentError("State path escapes run directory")
        return result

    def selected(self):
        path = self.child(self.state["selected"])
        if tree_digest(inventory(path)) != self.state["current_tree_sha256"]:
            raise AgentError("Selected snapshot changed")
        return path

    def initialize(self, source, log, metadata):
        if not self.custom_provider:
            ModelConfig.from_env()  # Configuration preflight only; no network request.
        environment = self.backend.preflight()
        if type(metadata) is not dict or len(json_bytes(metadata)) > 16000:
            raise AgentError("Invalid Case metadata")
        if self.secret and (self.secret in json_bytes(metadata).decode() or self.secret.encode() in log.read_bytes()
                or any(self.secret.encode() in (source / p).read_bytes() for p in inventory(source))):
            raise AgentError("Input contains configured credential; nothing will be exported")
        if self.directory.exists():
            raise AgentError("Run directory exists; explicitly resume or use a new path")
        source = no_links(source)
        if self.directory.is_relative_to(source) or source.is_relative_to(self.directory):
            raise AgentError("Run directory must be separate from input source")
        platform = metadata.get("platform", {})
        if type(platform) is not dict:
            raise AgentError("Invalid Case platform")
        if platform:
            aliases = {"x86_64": "amd64", "aarch64": "arm64", "amd64": "amd64", "arm64": "arm64", "riscv64": "riscv64"}
            if aliases.get(platform.get("target_arch")) != environment["target_arch"]:
                raise AgentError("Case target architecture does not match backend")
            distribution = platform.get("distribution", "") + ":" + platform.get("series", "")
            if distribution != environment.get("distribution"):
                raise AgentError("Case target distribution does not match backend")
        self.directory.mkdir(parents=True)
        original = self.directory / "origin" / "source"
        origin_sha = copy_tree(source, original)
        log = no_links(log)
        if not log.is_file() or log.stat().st_size > 256 * 1024 * 1024:
            raise AgentError("Invalid initial failure log")
        atomic_write(self.directory / "origin" / "initial-build.log", log.read_bytes())
        case_id = metadata.get("case_id", "development-case")
        if type(case_id) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", case_id):
            raise AgentError("Invalid Case identity")
        self.state = {"schema_version": "loop-state.2", "run_id": uuid.uuid4().hex[:12],
                      "case_id": case_id, "metadata": {k: v for k, v in metadata.items() if k != "local_repair_state"},
                      "config": asdict(self.config), "implementation_sha256": implementation_digest(),
                      "environment": environment, "environment_sha256": digest(json_bytes(environment)),
                      "origin_tree_sha256": origin_sha, "current_tree_sha256": origin_sha,
                      "selected": "origin/source", "feedback": None, "history": [], "findings": [],
                      "round_index": 0, "active": None, "deadline": time.time() + self.config.total_seconds,
                      "usage": {"calls": 0, "tools": 0, "tokens": 0}, "round_usage": {}, "outcome": "running"}
        self.state.update(decision_cycle=0, candidate_round=0, latest_build_id=None, cycle_history=[],
                          analysis_memory=[], next_steps=[], prior_evidence=[], gap_attempts={},
                          progress_seen=[], no_progress_count=0, checkpoint='initialized',
                          cycle_deadlines={}, cycle_usage={})
        self.save()
        write_json(self.directory / "run-manifest.json", {"agent_version": "next-development", "case_id": case_id,
                   "origin_tree_sha256": origin_sha, "implementation_sha256": self.state["implementation_sha256"],
                   "environment": environment, "official_score": False})

    def resume(self):
        path = self.directory / "state.json"
        if path.stat().st_size > 2 * 1024 * 1024:
            raise AgentError("Loop state too large")
        loaded = strict_json(path.read_text(encoding="utf-8"))
        required = {"schema_version", "run_id", "case_id", "metadata", "config", "implementation_sha256", "environment",
                    "environment_sha256", "origin_tree_sha256", "current_tree_sha256", "selected", "feedback", "history",
                    "findings", "round_index", "active", "deadline", "usage", "round_usage", "outcome"}
        required |= {'decision_cycle', 'candidate_round', 'latest_build_id', 'cycle_history', 'analysis_memory',
                     'next_steps', 'prior_evidence', 'gap_attempts', 'progress_seen', 'no_progress_count',
                     'checkpoint', 'cycle_deadlines', 'cycle_usage'}
        if (type(loaded) is not dict or set(loaded) != required or loaded.get("schema_version") != "loop-state.2" or
                loaded.get("config") != asdict(self.config) or loaded.get("implementation_sha256") != implementation_digest()):
            raise AgentError("Resume state/config/implementation mismatch")
        if (type(loaded["deadline"]) not in {int, float} or not math.isfinite(loaded["deadline"]) or
                type(loaded["round_index"]) is not int or not 0 <= loaded["round_index"] <= self.config.max_rounds or
                type(loaded["usage"]) is not dict or set(loaded["usage"]) != {"calls", "tokens", "tools"} or
                any(type(v) is not int or v < 0 for v in loaded["usage"].values()) or
                type(loaded["history"]) is not list or len(loaded["history"]) > self.config.max_rounds):
            raise AgentError("Invalid resume accounting/state")
        if (loaded['decision_cycle'] != loaded['round_index'] or
                type(loaded['candidate_round']) is not int or not 0 <= loaded['candidate_round'] <= loaded['decision_cycle'] or
                loaded['cycle_usage'] != loaded['round_usage'] or
                type(loaded['cycle_history']) is not list or len(loaded['cycle_history']) > loaded['decision_cycle'] or
                type(loaded['cycle_deadlines']) is not dict or
                any(type(x) not in {int, float} or not math.isfinite(x) or
                    (loaded['deadline'] > time.time() and x > loaded['deadline']) for x in loaded['cycle_deadlines'].values())):
            raise AgentError('Invalid decision/build accounting')
        if (type(loaded['round_usage']) is not dict or
                any(type(v) is not dict or set(v) != {'calls', 'tools', 'tokens'} or
                    any(type(n) is not int or n < 0 for n in v.values()) for v in loaded['round_usage'].values()) or
                type(loaded['analysis_memory']) is not list or len(loaded['analysis_memory']) > 20 or
                type(loaded['progress_seen']) is not list or len(loaded['progress_seen']) > 16000 or
                any(type(x) is not str or not re.fullmatch('[0-9a-f]{64}', x) for x in loaded['progress_seen']) or
                type(loaded['no_progress_count']) is not int or not 0 <= loaded['no_progress_count'] <= 20 or
                type(loaded['gap_attempts']) is not dict or len(loaded['gap_attempts']) > 60 or
                any(not re.fullmatch('[0-9a-f]{64}', k) or type(v) is not int or not 1 <= v <= 20
                    for k, v in loaded['gap_attempts'].items())):
            raise AgentError('Invalid resume progress ledger')
        sums = {k: sum(v[k] for v in loaded['round_usage'].values()) for k in ['calls', 'tools', 'tokens']}
        if sums != loaded['usage']:
            raise AgentError('Global usage does not equal cycle ledger')
        for record in loaded['analysis_memory']:
            validate_memory(record)
        self.state = loaded
        if digest(json_bytes(self.backend.preflight())) != self.state["environment_sha256"]:
            raise AgentError("Resume build environment changed")
        self.selected()
        if tree_digest(inventory(self.child("origin/source"))) != self.state["origin_tree_sha256"]:
            raise AgentError("Original snapshot changed")
        if self.state["outcome"] not in {"validation_pending", "running"}:
            raise AgentError("Run is terminal; no automatic restart")
        if not self.state["active"] and (self.state["feedback"] is None or
                self.state['checkpoint'] not in {'build_accepted', 'analysis_committed'} or
                self.state['candidate_round'] != len(self.state['history'])):
            raise AgentError("Interrupted repair has no safely resumable iteration boundary")
        self.check_budget()

    def context(self, index):
        files = inventory(self.selected())
        return validate({"schema_version": "repair-state.2", "run_id": self.state["run_id"],
            "case_id": self.state["case_id"], "round_index": index,
            "origin_tree_sha256": self.state["origin_tree_sha256"],
            "current_tree_sha256": self.state["current_tree_sha256"],
            "environment_sha256": self.state["environment_sha256"], "build_feedback": self.state["feedback"],
            "repair_history": self.state["history"],
            "cached_findings": refresh_findings(self.state["findings"], files, self.state["current_tree_sha256"]),
            "knowledge_context": select(self.state["feedback"], self.state["metadata"]),
            'decision_cycle': index, 'candidate_round': self.state['candidate_round'],
            'latest_build_id': self.state['latest_build_id'], 'analysis_memory': self.state['analysis_memory'],
            'next_steps': self.state['next_steps'], 'prior_evidence': self.state['prior_evidence']})

    def start_build(self, candidate, index, changes, diff_sha):
        self.check_budget()
        build_dir = self.directory / "builds" / f"{index:03d}"
        build_dir.mkdir(parents=True, exist_ok=False)
        request = {"task_id": f"bb043-{self.state['run_id']}-{index:03d}", "round_index": index,
                   "candidate_sha256": tree_digest(inventory(candidate)),
                   "environment_sha256": self.state["environment_sha256"],
                   "target_arch": self.state["environment"]["target_arch"], "backend_id": self.backend.backend_id}
        self.state["active"] = {"request": request, "directory": str(build_dir.relative_to(self.directory)),
                                "snapshot": str(candidate.relative_to(self.directory)),
                                "changes": changes, "diff_sha256": diff_sha}
        self.state['candidate_round'] = index
        self.state['checkpoint'] = 'build_submitted'
        self.save()  # Intent survives interruption before/after submission.
        write_json(build_dir / "build-request.json", request)
        result = self.backend.submit(request, candidate, build_dir, min(self.config.build_seconds, self.remaining()))
        return self.accept_build(result)

    def accept_build(self, result):
        active = self.state["active"]
        directory = self.child(active["directory"])
        request = active["request"]
        candidate = self.child(active["snapshot"])
        if tree_digest(inventory(candidate)) != request["candidate_sha256"]:
            raise AgentError("Candidate changed during validation")
        if result.get("validation_kind") != self.backend.validation_kind:
            raise AgentError("Build validation kind mismatch")
        feedback = normalize(result, request, directory / "build.log")
        write_json(directory / "feedback.json", feedback)
        self.state["feedback"] = feedback
        if not feedback["terminal"] or feedback["status"] == "pending":
            return self.finish("validation_pending", "Build task terminal state is unknown")
        self.state['latest_build_id'] = feedback['task_id']
        self.state['active'] = None  # This bound result is terminal, even for early baseline exits.
        self.state['checkpoint'] = 'build_accepted'
        index = request["round_index"]
        if index == 0:
            if feedback["status"] == "succeeded":
                return self.finish("baseline_already_passes", "Original source already passes; not an Agent repair")
            if feedback["status"] != "failed" or not feedback["log_complete"]:
                return self.finish("baseline_mismatch", "Baseline build is not a comparable package failure")
            original = analyze(self.child("origin/initial-build.log"))
            comparison = compare_failure(original, feedback['summary'])
            write_json(directory / 'baseline-match.json', comparison)
            if comparison['status'] != 'match':
                return self.finish("baseline_mismatch", "Baseline failure signature does not match original evidence")
        else:
            record = {"round_index": index, "candidate_sha256": request["candidate_sha256"],
                      "environment_sha256": request["environment_sha256"], "changes": active["changes"],
                      "validation": {k: feedback[k] for k in ("status", "validation_kind", "task_id", "stage", "primary_error")},
                      "observation": "Observed build outcome; individual edit causality is not established",
                      "retained": True, "diff_sha256": active["diff_sha256"]}
            self.state["history"].append(record)
            self.state["selected"] = active["snapshot"]
            self.state["current_tree_sha256"] = request["candidate_sha256"]
            if self.state['analysis_memory']:
                self.state['analysis_memory'][-1]['validation'] = {k: feedback[k] for k in
                    ['status', 'task_id', 'primary_error', 'log_sha256', 'validation_kind']}
            self.state['prior_evidence'] = []  # Fresh code/log observations follow the new build.
        self.state["active"] = None
        self.state["outcome"] = "running"
        self.save()
        if verified(feedback):
            return self.finish("verified_success", "Clean local build and artifact checks passed")
        if feedback["status"] == "succeeded":
            return self.finish("synthetic_success", "Control-flow test only; not a real repaired package")
        if feedback["status"] != "failed" or not feedback["log_complete"]:
            return self.finish(feedback["status"], "No complete actionable package failure; not patch-negative evidence")
        return None

    def check_changes(self, candidate):
        origin = self.child("origin/source")
        before, after = inventory(origin), inventory(candidate)
        if set(before) != set(after):
            raise AgentError("File additions/deletions unsupported")
        changed = [p for p in before if before[p] != after[p]]
        parts, lines = [], 0
        for path in changed:
            old, new = read_text(origin, path)[1], read_text(candidate, path)[1]
            part = list(difflib.unified_diff(old.splitlines(True), new.splitlines(True), fromfile="a/" + path, tofile="b/" + path))
            lines += sum(s.startswith(("+", "-")) and not s.startswith(("+++", "---")) for s in part)
            parts.extend(part)
        if len(changed) > self.config.max_files or lines > self.config.max_lines:
            raise AgentError("Cumulative repair scope exceeded")
        return "".join(parts)

    def finish(self, outcome, reason):
        if self.secret:
            reason = reason.replace(self.secret, "[REDACTED]")
        self.state["outcome"] = outcome
        self.save()
        final = self.directory / "final"
        final.mkdir(exist_ok=True)
        selected = self.selected()
        if outcome == "verified_success" and self.state["feedback"]["candidate_sha256"] != self.state["current_tree_sha256"]:
            raise AgentError("Final source does not match successful validation")
        if outcome != "validation_pending":
            if not (final / "source").exists():
                copy_tree(selected, final / "source")
            elif tree_digest(inventory(final / "source")) != self.state["current_tree_sha256"]:
                raise AgentError("Final export differs from selected source; preserve and inspect")
            atomic_write(final / "cumulative.diff", self.check_changes(selected).encode())
        report = {"schema_version": "loop-result.2", "agent_version": "next-development", "outcome": outcome,
                  "reason": reason, "official_score": False, "round_count": self.state["round_index"],
                  "wall_elapsed_seconds": round(max(0, self.config.total_seconds - (self.state["deadline"] - time.time())), 3),
                  "usage": self.state["usage"], "source_sha256": self.state["current_tree_sha256"],
                  "build_feedback": self.state["feedback"], "repair_history": self.state["history"]}
        report.update(decision_cycles=self.state['decision_cycle'], candidate_rounds=self.state['candidate_round'],
                      cycle_history=self.state['cycle_history'], analysis_memory=self.state['analysis_memory'],
                      cycle_usage=self.state['cycle_usage'], checkpoint=self.state['checkpoint'])
        write_json(final / "loop-result.json", report)
        return report

    def execute(self, source=None, log=None, metadata=None, resume=False):
        try:
            if resume:
                self.resume()
                if self.state["active"]:
                    result = self.backend.query(self.state["active"]["request"], self.child(self.state["active"]["directory"]))
                    report = self.accept_build(result)
                else:
                    report = None
            else:
                self.initialize(source, log, metadata or {})
                report = self.start_build(self.selected(), 0, [], digest(b""))
            if report:
                return report
            while self.state["decision_cycle"] < self.config.max_rounds:
                self.check_budget()
                index = self.state["round_index"] + 1
                context = self.context(index)
                round_dir = self.directory / "rounds" / f"{index:03d}"
                round_dir.mkdir(parents=True)
                write_json(round_dir / "input-state.json", context)
                workspace = prepare(self.selected(), Path(context["build_feedback"]["log_path"]),
                                    round_dir / "workspace")
                workspace.metadata = self.state["metadata"]
                workspace.repair_state = context
                self.state["round_index"] = self.state['decision_cycle'] = index
                self.state['checkpoint'] = 'model_running'
                self.save()
                logger = RunLog(workspace.output_run(), self.secret)
                budget = LedgerBudget(self, index)
                provider = self.provider_factory(budget, logger)
                attempt = run(workspace, "repair", provider, budget, logger)
                memory = attempt['analysis_snapshot']
                validate_memory(memory)
                self.state['analysis_memory'].append(memory)
                progress = set(attempt['evidence_progress'])
                fresh = progress - set(self.state['progress_seen'])
                accumulated = set(self.state['progress_seen']) | progress
                if len(accumulated) > 16000:
                    raise BudgetError('progress_memory_limit_exhausted')
                self.state['progress_seen'] = sorted(accumulated)
                self.state['no_progress_count'] = 0 if fresh else self.state['no_progress_count'] + 1
                self.state['cycle_history'].append({'decision_cycle': index, 'outcome': attempt['outcome'],
                    'stop_class': attempt['stop_class'], 'new_observations': len(fresh),
                    'candidate_round_before': self.state['candidate_round']})
                self.state['findings'] = []
                finding_bytes = 0
                for e in reversed(attempt['evidence']):
                    if e.get('kind') != 'source' or e.get('stale'):
                        continue
                    finding = {'id': e['id'], 'dependencies': {e['path']: e['file_sha256']},
                        'tree_sha256': context['current_tree_sha256'], 'kind': 'source', 'text': e['text']}
                    size = len(json_bytes(finding))
                    if finding_bytes + size <= 100000:
                        self.state['findings'].append(finding)
                        finding_bytes += size
                self.state['next_steps'] = []
                self.state['prior_evidence'] = []
                if attempt["outcome"] != "candidate_unverified":
                    if attempt['outcome'] == 'diagnosed':
                        tasks = [t for t in attempt['continuation_tasks']
                                 if not self.state['gap_attempts'].get(t['fingerprint'])]
                        if tasks and self.state['no_progress_count'] < 2:
                            self.state['next_steps'] = tasks
                            for task in tasks:
                                self.state['gap_attempts'][task['fingerprint']] = index
                            # Bind cached excerpts to exact code/log, and bound their total size.
                            items = [e for e in attempt['evidence'] if not e.get('stale') and
                                     e.get('kind') in {'source', 'log'}]
                            items.sort(key=lambda e: (e.get('kind') == 'log' and bool(CAUSAL.search(e.get('text', '')))), reverse=True)
                            size = 0
                            for item in items:
                                if size + len(json_bytes(item)) <= 120000 and len(self.state['prior_evidence']) < 200:
                                    self.state['prior_evidence'].append(item)
                                    size += len(json_bytes(item))
                            self.state['checkpoint'] = 'analysis_committed'
                            self.save()
                            if index < self.config.max_rounds:
                                continue
                            return self.finish('limit_reached', 'Decision cycle limit reached with unresolved evidence gaps')
                        if attempt['continuation_tasks']:
                            self.state['checkpoint'] = 'analysis_committed'
                            return self.finish('no_progress', 'Evidence gaps repeated or no new observations across two cycles')
                    self.state['checkpoint'] = 'analysis_committed'
                    return self.finish("budget_exhausted" if "budget_exhausted" in attempt["stop_reason"] else
                                       "no_candidate" if attempt["outcome"] == "diagnosed" else "policy_blocked", attempt["stop_reason"])
                self.check_changes(workspace.repo)
                candidate_index = self.state['candidate_round'] + 1
                candidate = self.directory / "snapshots" / f"candidate-{candidate_index:03d}"
                sha = copy_tree(workspace.repo, candidate)
                if sha == context["current_tree_sha256"] or known_failed(context, sha):
                    raise AgentError("Repeated/unchanged candidate")
                plan = strict_json((logger.output / "edit-plan.json").read_text(encoding="utf-8"))
                changes = [{**edit, "after_sha256": inventory(candidate)[edit["path"]]["sha256"]}
                           for edit in plan["edits"]]
                changes = [{"path": e["path"], "before_sha256": e["before_sha256"], "after_sha256": e["after_sha256"],
                            "old_text": e["old_text"], "new_text": e["new_text"]} for e in changes]
                delta = (logger.output / "candidate.diff").read_bytes()
                atomic_write(round_dir / "candidate.diff", delta)
                write_json(round_dir / "changes.json", changes)
                report = self.start_build(candidate, candidate_index, changes, digest(delta))
                if report:
                    return report
            return self.finish("limit_reached", "Repair round limit reached without verified success")
        except (AgentError, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            reason = str(exc) if isinstance(exc, AgentError) else "Input/backend execution error"
            if self.state is None:
                raise AgentError(reason) from None
            return self.finish("budget_exhausted" if isinstance(exc, BudgetError) else
                               "validation_pending" if self.state.get("active") else "agent_error", reason)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--log", type=Path)
    parser.add_argument("--case-json", type=Path)
    parser.add_argument("--build-profile", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    try:
        if not args.resume and (args.source is None or args.log is None):
            raise AgentError("New run requires --source and --log")
        if args.resume and any((args.source, args.log, args.case_json)):
            raise AgentError("Resume uses recorded source/log/metadata; do not supply new inputs")
        backend = DockerDebianBackend(args.build_profile)
        metadata = strict_json(args.case_json.read_text(encoding="utf-8")) if args.case_json else {}
        report = IterationController(args.run_dir, backend).execute(args.source, args.log, metadata, args.resume)
        print(report["outcome"] + ": " + report["reason"])
        return 0 if report["outcome"] == "verified_success" else 2
    except AgentError as exc:
        print(str(exc))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
