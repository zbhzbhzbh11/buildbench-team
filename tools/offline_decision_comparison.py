#!/usr/bin/env python3
"""Offline synthetic projection comparison. No Agent, build, or model execution.

Run from this checkout with Python's standard library only. The golden labels
are fixture data, frozen before either selector runs; selector scores/audits are
never used to calculate raw coverage. Only `git show <pinned SHA>:<file>` is
permitted as a subprocess. All network sockets are blocked by an audit hook.
"""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import types

BASELINE = "1d135d8c6f0187eee3aa26b5caaf28dc9715235b"
DEPENDENCIES = ("common.py", "paged_findings.py", "candidate_projection.py", "knowledge_selection.py")
GIT_PATHS = {"agent/src/evidence_context.py", *("agent/src/" + name for name in DEPENDENCIES)}
sys.dont_write_bytecode = True


def guard(event, args):
    if event.startswith("socket.") or event in {"urllib.Request", "os.system", "os.posix_spawn", "os.exec"}:
        raise RuntimeError("offline_comparison_forbids_network_and_execution")
    if event == "subprocess.Popen":
        command = args[1]
        allowed = [["git", "show", BASELINE + ":" + name] for name in GIT_PATHS]
        # Windows emits the already-quoted command line in this audit event.
        if command not in allowed and command not in [subprocess.list2cmdline(row) for row in allowed]:
            raise RuntimeError("offline_comparison_allows_only_pinned_git_show")


sys.addaudithook(guard)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    # Independent reproduction of the public history byte contract.
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


@dataclass
class Fixture:
    name: str
    purpose: str
    initial: dict = field(default_factory=lambda: {"package": "synthetic-offline", "target": "arm64"})
    operations: list = field(default_factory=list)
    sources: dict = field(default_factory=dict)
    current: dict = field(default_factory=dict)
    logs: dict = field(default_factory=dict)
    labels: list = field(default_factory=list)
    pairs: list = field(default_factory=list)
    recent_groups: int = 0
    candidate: dict = field(default_factory=dict)
    patch_history: dict = field(default_factory=dict)

    def source(self, alias, path, content, label=None):
        version = sha(content.encode())
        receipt = {"ok": True, "path": path, "sha256": version,
                   "offset": 0, "end_offset": len(content), "content": content}
        self.sources[path, version] = content
        self.current[path] = (version, content)
        self.operations.append({"op": "source", "alias": alias, "receipt": receipt})
        if label:
            self.labels.append({"label": label, "kind": "source", "path": path,
                                "sha256": version, "offset": 0, "end_offset": len(content), "text": content})
        return receipt

    def log(self, alias, number, text, label=None, truncated=False):
        if not truncated:
            self.logs[number] = text
        self.operations.append({"op": "log", "alias": alias, "receipt": {
            "ok": True, "lines": [{"line": number, "text": text, "truncated": truncated}]}})
        if label:
            self.labels.append({"label": label, "kind": "log", "line": number, "text": text})

    def hypothesis(self, supports, counters, claim="generator ABI is incompatible", status="investigating"):
        self.operations.append({"op": "hypothesis", "supports": supports, "counters": counters,
                                "claim": claim, "status": status})

    def native_group(self, alias, receipt, padding=""):
        self.recent_groups = 2
        identity = "offline-" + alias
        self.operations.append({"op": "group", "receipt": receipt, "items": [
            {"type": "function_call", "call_id": identity, "name": "read_file",
             "arguments": json.dumps({"path": receipt["path"]}, ensure_ascii=False)},
            {"type": "function_call_output", "call_id": identity,
             "output": json.dumps({**receipt, **({"audit_padding": padding} if padding else {})}, ensure_ascii=False)}]})


def core(f):
    f.log("failure", 400, "generator.c:41: error: API v2 requires target tag; wrapper failure follows", "error_log")
    f.source("support", "input/src/generator.c", "/* observed ABI condition */\n" +
             "#if API_VERSION >= 2\nreturn construct(target_tag, flags);\n#endif\n" * 3, "support_source")
    f.source("counter", "input/include/compat.h", "/* contrary: legacy build remains supported */\n" +
             "#if API_VERSION < 2\nreturn construct(flags);\n#endif\n" * 3, "counter_source")
    f.pairs = [["support_source", "counter_source"], ["error_log", "support_source", "counter_source"]]


def pressure(f, count=18, length=440):
    for number in range(count):
        f.source("noise" + str(number), f"input/unrelated/recent_{number}.c",
                 f"/* irrelevant observation {number} */\n" + (f"int noise_{number};\n" * 100)[:length])


def historical_transaction(identity, path, reason, hypothesis_ids):
    # HypothesisLedger.bind_patch producer shape. No patch is executed here.
    return {"transaction_id": identity, "before_candidate_sha256": "a" * 64,
            "candidate_sha256": "b" * 64, "status": "committed", "paths": [path],
            "edits": [{"path": path, "kind": "edit", "reason": reason}],
            "basis": [], "knowledge_refs": [], "hypothesis_ids": hypothesis_ids,
            "hypothesis_snapshots": [], "association": "source_overlap_not_causal_proof",
            "evidence_scope": "historical_pre_edit", "judgment": "model_reported",
            "target_validation": "not_run", "root_cause_verified": False,
            "grants_source_observation": False}


def fixtures():
    result = []
    f = Fixture("recent_pressure", "早期预标注日志、支持和反证受无关近期源码挤压")
    core(f); pressure(f)
    f.hypothesis(["support", "failure"], ["counter"])
    result.append(f)
    f = deepcopy(f)
    f.name = "shared_contradictory_hypotheses"
    f.purpose = "两个相反的模型假设共用同一原文；独立评价不采信 supported"
    f.hypothesis(["counter", "failure"], ["support"], "legacy API branch is the failure", "supported")
    result.append(f)
    f = Fixture("no_hypotheses", "没有假设时应原样回退；覆盖收益不作前提")
    core(f); pressure(f)
    result.append(f)
    f = Fixture("wrong_irrelevant_hypothesis", "错误且无关的 supported 假设优先占位；预期存在退步")
    pressure(f, 5, 1450)
    core(f)  # Critical raw evidence is recent, unlike the wrong hypothesis.
    f.hypothesis(["noise0", "noise1", "noise2"], ["noise3", "noise4"],
                 "unrelated integer declarations explain generator failure", "supported")
    result.append(f)
    f = Fixture("oversized_unicode_and_groups", "超大证据、长路径、中文和 JSON 转义；小证据仍有机会")
    path = "input/" + ('中文目录带引号"反斜杠\\/' * 12) + "generator.c"
    giant = f.source("giant", path, ('const char *x="中文\\n\\\"";\n' * 270), "oversized_support")
    f.native_group("oversized", giant, "x" * 20000)
    f.log("failure", 400, '错误: 目标 ABI "v2" 不匹配\\路径\t请检查定义', "error_log")
    small = f.source("counter", "input/兼容/short.c", '/* 反证不能被吞掉 */\nint ok = 1;\n', "counter_source")
    f.native_group("small", small)
    pressure(f, 6, 320)
    f.hypothesis(["giant", "failure"], ["counter"])
    f.pairs = [["oversized_support", "counter_source"]]
    result.append(f)
    f = Fixture("native_duplicate_raw", "原生调用和返回保持配对；统计原生返回与投影重复的原文")
    core(f)
    ref = next(o["receipt"] for o in f.operations if o.get("alias") == "support")
    f.native_group("support", ref)
    pressure(f, 8, 240)
    f.hypothesis(["support", "failure"], ["counter"])
    result.append(f)
    f = Fixture("stale_hidden_and_truncated", "历史源码不得授权当前编辑；隐藏原文只有实际重现才恢复；截断日志不是完整日志")
    old = f.source("old", "input/src/revised.c", "int ABI = 1; /* historical only */\n")
    f.native_group("old", old)
    f.source("hidden", "input/src/hidden.c", "/* observed, subsequently hidden */\nint fallback = 1;\n", "hidden_current_source")
    f.log("full_log", 420, "fatal: generator output missing ABI v2 target field", "full_log")
    f.hypothesis(["old", "hidden"], ["full_log"])
    f.operations.append({"op": "invalidate", "paths": ["input/src/revised.c"]})
    f.source("current", "input/src/revised.c", "int ABI = 2; /* current observed version */\n", "current_source")
    f.operations.append({"op": "hide", "alias": "hidden"})
    f.log("truncated", 420, "fatal: generator output [line truncated]", truncated=True)
    pressure(f, 7, 200)
    f.pairs = [["hidden_current_source", "full_log"]]
    result.append(f)
    f = Fixture("candidate_historical_reasons", "候选历史修改理由同槽重排；原文覆盖和历史理由分别计分")
    core(f); pressure(f, 8, 220)
    f.hypothesis(["support", "failure"], ["counter"])
    critical_reason = "Preserve ABI v1 branch while passing the observed v2 target tag."
    records = [historical_transaction("critical-edit", "input/src/generator.c", critical_reason, ["H1"])]
    for i in range(8):
        records.append(historical_transaction(f"unrelated-{i}", f"input/other_{i}.c",
                                              "Unrelated historical cleanup. " * 4, []))
    f.patch_history = {"records": records, "omitted_records": 0, "legacy_records": 0}
    f.candidate = {"candidate_sha256": "b" * 64, "modified_paths": ["input/src/generator.c"],
                   "verification_status": "not_run"}
    f.labels.append({"label": "historical_edit_reason", "kind": "reason",
                     "transaction_id": "critical-edit", "text": critical_reason})
    result.append(f)
    return result


def manifest(f):
    return {"name": f.name, "purpose": f.purpose, "operations": f.operations,
            "golden_labels": f.labels, "co_retention_sets": f.pairs, "recent_groups": f.recent_groups,
            "candidate": f.candidate, "patch_history": f.patch_history}


def build_context(f, cls, InquiryState, HypothesisLedger):
    log_sha = sha(encoded(f.logs))
    context = cls({**f.initial, "failure_log_sha256": log_sha})
    inquiry = InquiryState(log_sha256=log_sha)
    issue = inquiry.open("Explain observed generator ABI failure")["issue_id"]
    ledger = HypothesisLedger(inquiry)
    ids = {}
    for op in f.operations:
        action = op["op"]
        if action in {"source", "log"}:
            tool = "read_file" if action == "source" else "search_log"
            receipt = op["receipt"]
            context.observe(tool, receipt)
            probe = {"issue_id": issue, "purpose": "synthetic observation", "association": "explicit"}
            got = inquiry.observe(tool, {}, receipt, probe)
            ids[op["alias"]] = got["evidence_ids"][0]
        elif action == "hypothesis":
            ledger.record(claim=op["claim"], status=op["status"], explanation="Synthetic model judgment; not proof.",
                          support_ids=[ids[x] for x in op["supports"]], counter_ids=[ids[x] for x in op["counters"]])
        elif action == "group":
            context.append_group(op["items"], [op["receipt"]])
        elif action == "invalidate":
            context.invalidate(op["paths"]); inquiry.invalidate(op["paths"])
        elif action == "hide":
            inquiry.evidence[ids[op["alias"]]]["visible"] = False
    if f.candidate:
        context.set_candidate(f.candidate)
    return context, {"hypotheses": list(ledger.items.values()), "evidence": inquiry.evidence,
                     "issues": inquiry.issues, "focus": inquiry.focus}


def read_raw(history):
    """Parse actual raw occurrences; IDs, candidate diffs and locators never count."""
    sources, logs, packets = [], [], []
    calls, outputs = [], []
    for item in history:
        if item.get("type") == "function_call":
            calls.append(item["call_id"])
        if item.get("type") == "function_call_output":
            outputs.append(item["call_id"])
            raw = item.get("output")
        elif item.get("role") in {"user", "tool"}:
            raw = item.get("content")
        else:
            continue
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if not isinstance(data, dict):
            continue
        packets.append(data)
        refs = [data, *data.get("source_evidence", [])]
        if isinstance(data.get("matches"), list):
            refs.extend(data["matches"])
        for row in refs:
            content = row.get("content", row.get("text"))
            if row.get("path") and row.get("sha256") and type(row.get("offset")) is int and isinstance(content, str):
                sources.append({**row, "content": content, "end_offset": row["offset"] + len(content)})
        logs.extend([*data.get("log_evidence", []), *data.get("lines", [])])
        for line in data.get("text", "").splitlines():
            matched = re.match(r"^(\d+): (.*)$", line)
            if matched:
                logs.append({"line": int(matched[1]), "text": matched[2],
                             "truncated": matched[2].endswith(" [line truncated]")})
    return sources, logs, packets, Counter(calls) == Counter(outputs) and all(n == 1 for n in Counter(calls).values())


class MemoryTools:
    """Only supplies already-created fixture text; never reads source from disk."""
    def __init__(self, current):
        self.current = current
        self._observed = {}

    def _text(self, path):
        version, text = self.current[path]
        return None, text, version

    def _observe(self, path, version, start, end):
        self._observed.setdefault(path, {"sha256": version, "ranges": []})["ranges"].append((start, end))


def metrics(f, context, history, visible, stats, provider, prompt):
    sources, logs, packets, paired = read_raw(history)
    coordinates = Counter()
    invalid_sources, historical_bytes = [], 0
    for ref in sources:
        key = ref["path"], ref["sha256"]
        original = f.sources.get(key)
        start = ref["offset"]
        if original is None or original[start:start + len(ref["content"])] != ref["content"]:
            invalid_sources.append({k: ref[k] for k in ("path", "sha256", "offset")})
            continue
        if f.current[ref["path"]][0] != ref["sha256"]:
            historical_bytes += len(ref["content"].encode())
        for pos, char in enumerate(ref["content"], start):
            coordinates[(key, pos, char)] += 1
    exact_logs = Counter()
    truncated = 0
    for row in logs:
        if row.get("truncated"):
            truncated += 1
        elif f.logs.get(row.get("line")) == row.get("text"):
            exact_logs[row["line"]] += 1
    labels = []
    reasons = [row for p in packets for row in (p.get("candidate_overview") or {}).get("edit_history", {}).get("records", [])]
    marker_refs = [r for p in packets for r in p.get("decision_evidence", {}).get("references", [])]
    for label in f.labels:
        expected = len(label["text"].encode())
        if label["kind"] == "source":
            present = sum(len(char.encode()) for pos, char in enumerate(label["text"], label["offset"])
                          if coordinates[((label["path"], label["sha256"]), pos, char)])
            located = any(r.get("kind") == "source" and r.get("path") == label["path"]
                          and r.get("sha256") == label["sha256"] and r.get("offset", -1) <= label["offset"]
                          and r.get("end_offset", -1) >= label["end_offset"]
                          and r.get("visibility") in {"omitted", "partial"} for r in marker_refs)
        elif label["kind"] == "log":
            present = expected if exact_logs[label["line"]] else 0
            located = any(r.get("kind") == "log" and r.get("line") == label["line"]
                          and r.get("visibility") == "omitted" for r in marker_refs)
        else:
            present = expected if any(r.get("transaction_id") == label["transaction_id"]
                                      and r.get("status") == "committed"
                                      and any(edit.get("reason") == label["text"] for edit in r.get("edits", []))
                                      for r in reasons) else 0
            located = False
        labels.append({"label": label["label"], "kind": label["kind"], "expected_raw_bytes": expected,
                       "covered_raw_bytes": present, "full": expected == present, "missing_locator_marker": located})
    tools = MemoryTools(f.current)
    context.restrict_observations(tools, visible)
    unauthorized = 0
    authorized = 0
    for path, value in tools._observed.items():
        for a, b in value["ranges"]:
            for pos in range(a, b):
                char = f.current[path][1][pos]
                authorized += len(char.encode())
                unauthorized += len(char.encode()) * (not coordinates[((path, value["sha256"]), pos, char)])
    body = provider.prepare(prompt, history, 512)
    raw_labels = [r for r in labels if r["kind"] != "reason"]
    full = {r["label"]: r["full"] for r in labels}
    missing = [r for r in raw_labels if not r["full"]]
    by_name = {r["label"]: r for r in labels}
    without_index = deepcopy(history)
    if "decision_evidence" in packets[0]:
        first = json.loads(without_index[0]["content"])
        first.pop("decision_evidence")
        without_index[0]["content"] = json.dumps(first, ensure_ascii=False)
    return {
        "history_bytes": len(encoded(history)), "prepared_mock_provider_bytes": len(body),
        "prepared_mock_body_sha256": sha(body), "history_sha256": sha(encoded(history)),
        "selector_reported_history_bytes": stats["body_history_bytes"],
        "critical_raw_expected_bytes": sum(r["expected_raw_bytes"] for r in raw_labels),
        "critical_raw_covered_bytes": sum(r["covered_raw_bytes"] for r in raw_labels),
        "critical_raw_full": sum(r["full"] for r in raw_labels), "critical_raw_total": len(raw_labels),
        "critical_labels": labels,
        "co_retention": [{"labels": pair, "full": all(full[name] for name in pair),
                          "raw_bytes": sum(by_name[name]["covered_raw_bytes"] for name in pair)} for pair in f.pairs],
        "duplicate_raw_source_bytes_including_native": sum((n - 1) * len(key[2].encode()) for key, n in coordinates.items()),
        "duplicate_raw_log_bytes_including_native": sum((n - 1) * len(f.logs[line].encode()) for line, n in exact_logs.items()),
        "historical_source_raw_bytes": historical_bytes, "truncated_log_occurrences_not_counted_as_full": truncated,
        "invalid_source_occurrences": invalid_sources, "unauthorized_edit_raw_bytes": unauthorized,
        "authorized_raw_bytes_with_overlap": authorized, "native_call_output_pairs_complete": paired,
        "missing_critical_raw_total": len(missing),
        "missing_critical_raw_with_locator_marker": sum(r["missing_locator_marker"] for r in missing),
        "generic_omission_markers": {key: packets[0].get(key) for key in ("omitted_source_ranges", "omitted_log_lines", "candidate_overview_omitted")},
        "decision_fallback": stats.get("decision_selection", {}).get("fallback_reason"),
        "decision_index_incremental_history_bytes": len(encoded(history)) - len(encoded(without_index)),
        "decision_selection_audit_serialized_bytes": len(encoded(stats["decision_selection"])) if "decision_selection" in stats else 0,
        "complete_projection_stats_serialized_bytes": len(encoded(stats)),
        "decision_index_bytes_as_history_string": len(encoded([{"role": "user", "content": json.dumps({"decision_evidence": packets[0]["decision_evidence"]}, ensure_ascii=False)}])) if "decision_evidence" in packets[0] else 0,
    }


def markdown(report):
    summary = report["summary"]
    lines = ["# 同预算离线原文对照", "", "这是合成证据选择检查。真实修复成功率、0.5.9 对照、Smoke 和参赛资格均未测。", "",
             f"A 直接加载 `{BASELINE}` 中的原始 EvidenceContext 文件；文件 SHA-256：`{report['identity']['baseline_source_sha256']}`。",
             "B-on 使用当前文件并开启选择器；B-off 关闭开关。依赖文件逐项与原提交比较，全部相同。", "",
             "预标注夹具先于选择器执行冻结。覆盖统计只解析实际请求中的原始源码区间和完整日志行；不使用新策略自己的相关性分数、audit 或证据 ID 作为成功依据。", "",
             "每个 A/B 使用相同观察、原文、候选理由和 history 预算。history 精确计算使用原有缩进 JSON 契约；完整 wire 使用真实 Provider.prepare、当前 direct SYSTEM、全部真实工具 schema 和固定 512 输出上限，仅在内存构造。它没有发送，也没有启动 controller。", "",
             "history 预算不等于完整请求预算：完整 wire 还包含 system、model、tools 等固定字段，并使用紧凑 JSON。表内两者分别显示；本报告不声称二者相同，也未执行 controller 的最终整请求预算规划。", "",
             "## 汇总", "",
             f"- {summary['fixture_count']} 个预标注夹具，{summary['comparison_count']} 组同预算 A/B 比较。",
             f"- B-on 按关键原文字节覆盖：改善 {summary['improved']}，相同 {summary['equal']}，退步 {summary['regressed']}。这是夹具计数，不是修复成功率。",
             f"- B-off 与原 A 的完整 history/visible 字节一致：{summary['disabled_exact_matches']}/{summary['comparison_count']}。",
             f"- 完成原生配对、history 预算、原文版本及编辑权限检查：{summary['hard_check_failures']} 项失败。",
             f"- 完整 mock Provider 请求增量 B−A：最小 {summary['wire_delta_min']}，最大 {summary['wire_delta_max']} 字节；平均 {summary['wire_delta_mean']:.1f} 字节。", "",
             f"- B-on 的 decision 索引在 history 内的精确增量：{summary['index_bytes_min']}..{summary['index_bytes_max']} 字节，平均 {summary['index_bytes_mean']:.1f}。它已占用相同 history 配额。",
             f"- 独立序列化每次 decision_selection 审计：{summary['audit_bytes_min']}..{summary['audit_bytes_max']} 字节，平均 {summary['audit_bytes_mean']:.1f}；{summary['comparison_count']} 次共 {summary['audit_bytes_total']} 字节。审计不放入模型请求；完整事件外壳不计入这个值。",
             f"- project 的 process_time CPU 读数合计：A {summary['projection_cpu_A_ms']:.3f} ms、B-on {summary['projection_cpu_B_ms']:.3f} ms。Windows 单次读数可能量化为 0；零值不表示没有 CPU 消耗，不能据此声称稳定速度。",
             f"- 补充 perf_counter 高精度 wall 计时（仅 project，不含导入、观察、评估器和 Provider.prepare）：A 合计 {summary['projection_wall_A_ms']:.3f} ms、B-on 合计 {summary['projection_wall_B_ms']:.3f} ms；平均 B−A {summary['projection_wall_delta_mean_ms']:.3f} ms/次。单次测量可能受调度影响。", "",
             f"- 缺失/部分关键原文中，带精确省略 locator 的项：A {summary['missing_locator_A_count']}/{summary['missing_raw_A_count']}，B-on {summary['missing_locator_B_count']}/{summary['missing_raw_B_count']}。分母按每个夹具×预算重复计数；通用省略数量不算精确定位。", "",
             "## 逐项结果", "",
             "覆盖列为完整关键原文项数/总数；部分区间仍计入 JSON 的精确字节覆盖。Δraw 为 B−A 的关键原文字节。理由列仅统计原样保留的历史修改理由。", "",
             "|夹具|history 预算|A history/wire|B history/wire|A→B 原文项|Δraw|共留组 A→B|重复原文字节 A→B|理由 A→B|",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for row in report["comparisons"]:
        a, b = row["A"], row["B_on"]
        if "error" in a or "error" in b:
            lines.append(f"|{row['fixture']}|{row['history_budget']}|{a.get('error', 'ok')}|{b.get('error', 'ok')}||||||")
            continue
        pair = lambda x: sum(r["full"] for r in x["co_retention"])
        dup = lambda x: x["duplicate_raw_source_bytes_including_native"] + x["duplicate_raw_log_bytes_including_native"]
        reason = lambda x: sum(r["full"] for r in x["critical_labels"] if r["kind"] == "reason")
        lines.append(f"|{row['fixture']}|{row['history_budget']}|{a['history_bytes']}/{a['prepared_mock_provider_bytes']}|{b['history_bytes']}/{b['prepared_mock_provider_bytes']}|{a['critical_raw_full']}→{b['critical_raw_full']}/{a['critical_raw_total']}|{b['critical_raw_covered_bytes'] - a['critical_raw_covered_bytes']:+d}|{pair(a)}→{pair(b)}|{dup(a)}→{dup(b)}|{reason(a)}→{reason(b)}|")
    lines += ["", "## 退步与限制", "",
              "- 错误或无关假设仍可能得到优先位置。supported 是模型判断；反证没有被刻意降权，但索引和无关原文会挤掉真正关键的近期证据。退步必须保留，不能据合成目标夹具宣称普遍更好。",
              "- 很小的预算、长路径和超大组可能只保留部分内容，或因为索引放不下而回退。完整支持/反对组不是新门禁。超大原生调用和返回会整体省略；其余小项可以继续填充。",
              "- 无假设时 B-on 应与 A 原样一致。共享引用是否去重由实际原文统计；原生返回也计入重复字节。",
              "- 历史源码可能存在于保留的原生返回里。只有本次请求中原文版本匹配的当前源码，才进入内存编辑权限；过期源码、locator、ID 和历史理由不授予权限。",
              "- 截断日志不算完整日志。曾隐藏但仍在已观察缓存内的原文，仅在这次请求实际重现后才重新获得可见性。",
              "- omission 分别记录通用计数与缺失关键原文的精确 locator 标记；没有 locator 时不把通用计数冒充可重取定位。",
              "- 原文重复采用同一路径/版本/字符偏移或同一完整日志行计算 UTF-8 字节；不统计 JSON 转义、schema、自然语言含义上的重复。候选理由单独统计，不能授权源码编辑。",
              "- 夹具并非真实 attempt。没有验证模型是否使用证据、真实修复结果、Hosted 完整接口行为或收费预算；这些均不能由本表推出。", "",
              "## 复检", "", "```powershell", report["reproduction_command"], "```", "",
              "脚本只允许读取固定 SHA 的 git show；audit hook 禁止所有 sockets、URL 请求和其他子进程。所有输出都限定 D 盘；无第三方依赖。JSON 保存预标注 manifest、摘要、每项覆盖、退步、缺失标记与权限检查。", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output-json", type=Path)
    parser.add_argument("--output-md", type=Path)
    parser.add_argument("--budgets", type=int, nargs="+", default=[2048, 4500, 6500, 10000])
    args = parser.parse_args()
    repo = args.repo.resolve()
    output_json = (args.output_json or repo / "docs/evidence-decision-selection/offline-comparison.json").resolve()
    output_md = (args.output_md or repo / "docs/evidence-decision-selection/offline-comparison.md").resolve()
    if any(path.drive.upper() != "D:" for path in (repo, output_json, output_md)):
        parser.error("Repository and all output paths must be on D:")
    if any(b < 1024 for b in args.budgets):
        parser.error("History budgets must be at least 1024 bytes")
    # Freeze the annotation and observation manifests before loading either selector.
    cases = fixtures()
    frozen = [manifest(f) for f in cases]
    frozen_hash = sha(encoded(frozen))
    try:
        socket.socket()
        raise AssertionError("network guard was not active")
    except RuntimeError as exc:
        assert str(exc) == "offline_comparison_forbids_network_and_execution"
    guard_checks = ["socket_creation_blocked"]
    for operation, expected, name in (
            (lambda: socket.getaddrinfo("offline.invalid", 443), "offline_comparison_forbids_network_and_execution", "dns_blocked"),
            (lambda: subprocess.run([sys.executable, "-c", "raise SystemExit(99)"]), "offline_comparison_allows_only_pinned_git_show", "non_git_subprocess_blocked")):
        try:
            operation()
        except RuntimeError as exc:
            assert str(exc) == expected
            guard_checks.append(name)
        else:
            raise AssertionError(name + " guard failed")

    def baseline_file(path):
        return subprocess.run(["git", "show", BASELINE + ":" + path], cwd=repo,
                              check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout

    original = baseline_file("agent/src/evidence_context.py")
    dependencies = []
    for name in DEPENDENCIES:
        before = baseline_file("agent/src/" + name)
        after = (repo / "agent/src" / name).read_bytes()
        dependencies.append({"path": "agent/src/" + name, "baseline_sha256": sha(before),
                             "working_sha256": sha(after), "identical": before == after})
    if not all(row["identical"] for row in dependencies):
        raise RuntimeError("Baseline dependency drift: cannot claim an original selector comparison")
    sys.path.insert(0, str(repo / "agent"))
    from src.evidence_context import EvidenceContext
    from src.inquiry_state import InquiryState
    from src.hypothesis_ledger import HypothesisLedger
    from src.providers import Provider
    from src.direct_controller import SYSTEM, specs
    module = types.ModuleType("src._offline_pinned_evidence_context")
    module.__package__ = "src"
    exec(compile(original, f"git:{BASELINE}:agent/src/evidence_context.py", "exec"), module.__dict__)

    class PreparedOnlyProvider(Provider):
        def complete(self, *a, **kw):
            raise RuntimeError("offline_mock_cannot_send")

        def complete_prepared(self, *a, **kw):
            raise RuntimeError("offline_mock_cannot_send")

    provider = PreparedOnlyProvider("https://offline.invalid/v1", "offline-dummy-key", "offline-synthetic-model",
                                    provider_id="openai", protocol="responses", mode="native", parameters={}, tool_specs=specs())
    comparisons = []
    failures = []
    for f in cases:
        for budget in args.budgets:
            row = {"fixture": f.name, "history_budget": budget}
            exact = {}
            for key, cls, enabled in (("A", module.EvidenceContext, None), ("B_on", EvidenceContext, True), ("B_off", EvidenceContext, False)):
                context, state = build_context(f, cls, InquiryState, HypothesisLedger)
                kwargs = {"recent_groups": f.recent_groups, "patch_history": deepcopy(f.patch_history)}
                if enabled is not None:
                    kwargs.update(decision_evidence_selection=enabled, decision_state=deepcopy(state))
                try:
                    cpu_start = time.process_time_ns()
                    wall_start = time.perf_counter_ns()
                    history, visible, stats = context.project(budget, **kwargs)
                    projection_wall_ns = time.perf_counter_ns() - wall_start
                    projection_cpu_ns = time.process_time_ns() - cpu_start
                    row[key] = metrics(f, context, history, visible, stats, provider, SYSTEM)
                    row[key]["projection_cpu_ns_single_measurement"] = projection_cpu_ns
                    row[key]["projection_wall_ns_single_measurement"] = projection_wall_ns
                    exact[key] = encoded([history, visible])
                    if (row[key]["history_bytes"] > budget or row[key]["history_bytes"] != row[key]["selector_reported_history_bytes"]
                            or row[key]["unauthorized_edit_raw_bytes"] or row[key]["invalid_source_occurrences"]
                            or not row[key]["native_call_output_pairs_complete"]):
                        failures.append({"fixture": f.name, "budget": budget, "selector": key, "failure": "budget_raw_permission_or_pairing"})
                except Exception as exc:
                    row[key] = {"error": type(exc).__name__ + ": " + str(exc)}
                    exact[key] = row[key]["error"].encode()
                    failures.append({"fixture": f.name, "budget": budget, "selector": key, "failure": row[key]["error"]})
            row["disabled_exact_history_and_visible_identity"] = exact["A"] == exact["B_off"]
            if not row["disabled_exact_history_and_visible_identity"]:
                failures.append({"fixture": f.name, "budget": budget, "failure": "disabled_identity"})
            if f.name == "no_hypotheses":
                row["no_hypothesis_fallback_exact_history_and_visible_identity"] = exact["A"] == exact["B_on"]
                if exact["A"] != exact["B_on"]:
                    failures.append({"fixture": f.name, "budget": budget, "failure": "no_hypothesis_fallback_identity"})
            comparisons.append(row)
    if frozen_hash != sha(encoded([manifest(f) for f in cases])):
        raise AssertionError("golden annotations or observations were mutated")
    valid = [r for r in comparisons if "error" not in r["A"] and "error" not in r["B_on"]]
    delta = [r["B_on"]["critical_raw_covered_bytes"] - r["A"]["critical_raw_covered_bytes"] for r in valid]
    wire_delta = [r["B_on"]["prepared_mock_provider_bytes"] - r["A"]["prepared_mock_provider_bytes"] for r in valid]
    index_bytes = [r["B_on"]["decision_index_incremental_history_bytes"] for r in valid]
    audit_bytes = [r["B_on"]["decision_selection_audit_serialized_bytes"] for r in valid]
    cpu_A = sum(r["A"]["projection_cpu_ns_single_measurement"] for r in valid) / 1e6
    cpu_B = sum(r["B_on"]["projection_cpu_ns_single_measurement"] for r in valid) / 1e6
    wall_A = sum(r["A"]["projection_wall_ns_single_measurement"] for r in valid) / 1e6
    wall_B = sum(r["B_on"]["projection_wall_ns_single_measurement"] for r in valid) / 1e6
    summary = {"fixture_count": len(cases), "comparison_count": len(comparisons), "improved": sum(d > 0 for d in delta),
               "equal": sum(d == 0 for d in delta), "regressed": sum(d < 0 for d in delta),
               "disabled_exact_matches": sum(r["disabled_exact_history_and_visible_identity"] for r in comparisons),
               "hard_check_failures": len(failures), "wire_delta_min": min(wire_delta, default=0),
               "wire_delta_max": max(wire_delta, default=0), "wire_delta_mean": sum(wire_delta) / max(1, len(wire_delta)),
               "index_bytes_min": min(index_bytes, default=0), "index_bytes_max": max(index_bytes, default=0),
               "index_bytes_mean": sum(index_bytes) / max(1, len(index_bytes)),
               "audit_bytes_min": min(audit_bytes, default=0), "audit_bytes_max": max(audit_bytes, default=0),
               "audit_bytes_mean": sum(audit_bytes) / max(1, len(audit_bytes)), "audit_bytes_total": sum(audit_bytes),
               "projection_cpu_A_ms": cpu_A, "projection_cpu_B_ms": cpu_B,
               "projection_cpu_delta_mean_ms": (cpu_B - cpu_A) / max(1, len(valid)),
               "projection_wall_A_ms": wall_A, "projection_wall_B_ms": wall_B,
               "projection_wall_delta_mean_ms": (wall_B - wall_A) / max(1, len(valid))}
    for selector, name in (("A", "A"), ("B_on", "B")):
        missing = sum(r[selector]["missing_critical_raw_total"] for r in valid)
        located = sum(r[selector]["missing_critical_raw_with_locator_marker"] for r in valid)
        summary.update({f"missing_raw_{name}_count": missing, f"missing_locator_{name}_count": located,
                        f"missing_locator_{name}_ratio": located / missing if missing else None})
    reproduction = ('python tools/offline_decision_comparison.py --repo "' + repo.as_posix() +
                    '" --output-json "' + output_json.as_posix() + '" --output-md "' + output_md.as_posix() +
                    '" --budgets ' + " ".join(map(str, args.budgets)))
    report = {"schema_version": 1, "offline_only": True, "network_socket_guard_verified": True,
              "guard_self_checks": guard_checks,
              "real_model_calls": 0, "agent_runs": 0, "case_builds": 0, "repair_success_rate": "not_measured",
              "identity": {"baseline_commit": BASELINE, "baseline_source_sha256": sha(original),
                           "new_source_sha256": sha((repo / "agent/src/evidence_context.py").read_bytes()),
                           "strategy_source_sha256": sha((repo / "agent/src/decision_evidence_selection.py").read_bytes()),
                           "evaluation_script_sha256": sha(Path(__file__).read_bytes()), "baseline_dependencies": dependencies},
              "annotation_manifest_sha256_before_and_after": frozen_hash, "fixture_manifests": frozen,
              "prepared_mock_request": {"method": "actual Provider.prepare only; complete/complete_prepared disabled",
                                        "protocol": "responses", "mode": "native", "prompt": "current direct_controller.SYSTEM",
                                        "tools": "current direct_controller.specs, all tools", "output_limit": 512,
                                        "provider_budget_planner_run": False, "sent": False},
              "summary": summary, "hard_check_failures": failures, "comparisons": comparisons,
              "reproduction_command": reproduction}
    for path in (output_json, output_md):
        path.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_bytes(encoded(report))
    output_md.write_text(markdown(report), encoding="utf-8", newline="\n")
    print(json.dumps({"summary": summary, "baseline_source_sha256": sha(original),
                      "json": str(output_json), "markdown": str(output_md)}, ensure_ascii=False))
    return bool(failures)


if __name__ == "__main__":
    raise SystemExit(main())
