#!/usr/bin/env python3
"""OFFLINE ONLY five-way raw evidence projection comparison; standard library.

A=pinned 1d135d8, B=pinned c990531, C=A plus offline exact raw dedup,
D=current v2 enabled, E=current disabled. Never runs a repair Agent or build.
All fixtures are frozen before projection. Model calls, sockets, DNS, HTTP and
subprocesses other than exact whitelisted pinned git-show reads are blocked.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter
from copy import deepcopy
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import types

sys.dont_write_bytecode = True
import decision_dedup_baseline as dedup

A_SHA = "1d135d8c6f0187eee3aa26b5caaf28dc9715235b"
B_SHA = "c990531532a3c3ad68ee278268fab1bb164bd1f8"
SHARED = ("common.py", "paged_findings.py", "candidate_projection.py", "knowledge_selection.py",
          "inquiry_state.py", "hypothesis_ledger.py", "providers.py", "capabilities.py",
          "tool_registry.py", "inquiry_tools.py", "repair_witness.py", "knowledge_context.py")
PINNED = {(A_SHA, "agent/src/evidence_context.py"),
          *((A_SHA, "agent/src/" + name) for name in SHARED[:4]),
          *((B_SHA, "agent/src/" + name) for name in SHARED),
          (B_SHA, "agent/src/evidence_context.py"), (B_SHA, "agent/src/decision_evidence_selection.py"),
          (B_SHA, "agent/src/direct_controller.py"), (B_SHA, "tools/offline_decision_comparison.py")}
sys.dont_write_bytecode = True


def guard(event, args):
    if event.startswith("socket.") or event in {"urllib.Request", "os.system", "os.posix_spawn", "os.exec", "os.startfile", "os.startfile/2"}:
        raise RuntimeError("offline_v2_forbids_network_and_execution")
    if event == "subprocess.Popen":
        allowed = [["git", "show", commit + ":" + path] for commit, path in PINNED]
        if args[1] not in allowed and args[1] not in [subprocess.list2cmdline(row) for row in allowed]:
            raise RuntimeError("offline_v2_allows_only_pinned_git_show")


sys.addaudithook(guard)


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load_module(name, source, package=None, additions=None):
    module = types.ModuleType(name)
    module.__package__ = package or name.rpartition(".")[0]
    module.__dict__.update(additions or {})
    sys.modules[name] = module
    exec(compile(source, "offline-pinned:" + name, "exec"), module.__dict__)
    return module


def frozen_harness(source):
    # The only suppressed top-level statement is registration of the old guard;
    # our stricter guard also permits the newly pinned B reads. Fixture builders
    # and independent v1 raw scorer are executed unchanged from c990531 bytes.
    tree = ast.parse(source)
    tree.body = [node for node in tree.body if not (
        isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Attribute) and node.value.func.attr == "addaudithook")]
    return load_module("offline_v1_frozen_harness", tree)


def isolated_package(name):
    package = types.ModuleType(name)
    package.__path__ = []
    sys.modules[name] = package
    for filename in SHARED:
        short = filename[:-3]
        sys.modules[name + "." + short] = importlib.import_module("src." + short)
    return package


def new_fixtures(v1):
    def make(name, purpose):
        return v1.Fixture("v2_" + name, purpose)

    def issue(f, alias):
        f.operations.append({"op": "open_issue", "alias": alias, "question": "Synthetic question " + alias})

    def focus(f, alias):
        f.operations.append({"op": "focus_issue", "alias": alias})

    def old_material(f, count=6):
        v1.pressure(f, count, 520)
        f.hypothesis(["noise0", "noise1"], ["noise2"], "old unrelated integer declarations", "supported")

    def mark(f, begin, issue_alias, association="explicit"):
        for op in f.operations[begin:]:
            if op["op"] in {"source", "log"}:
                op.update(issue_alias=issue_alias, association=association)

    cases = []
    f = make("current_issue_switch", "旧问题的假设保留在账本；切到当前问题后共同保留其早期支持、反证和日志")
    old_material(f)
    issue(f, "current"); v1.core(f)
    f.hypothesis(["support", "failure"], ["counter"])
    start = len(f.operations); v1.pressure(f, 12, 360); mark(f, start, "initial", "inherited_focus")
    focus(f, "current"); cases.append(f)

    f = make("historical_paths_no_focus", "旧阅读路径仍在缓存但没有当前焦点或候选修改；应只做原文去重，不按历史路径激活假设")
    v1.core(f); f.hypothesis(["support", "failure"], ["counter"]); v1.pressure(f, 14, 400)
    focus(f, None); cases.append(f)

    f = make("many_old_unrelated_hypotheses", "许多旧问题假设不应与当前问题平均轮转占位")
    v1.pressure(f, 14, 340)
    for i in range(12):
        f.hypothesis(["noise" + str(i)], ["noise" + str((i + 1) % 14)], "unrelated old hypothesis " + str(i))
    issue(f, "current"); v1.core(f); f.hypothesis(["support", "failure"], ["counter"])
    start = len(f.operations); v1.pressure(f, 12, 420); mark(f, start, "initial")
    focus(f, "current"); cases.append(f)

    for association in ("explicit", "inherited_focus"):
        f = make(association + "_current_probe", "实际当前问题探查关联为 " + association + "；关联本身仍不是因果证明")
        old_material(f)
        issue(f, "current")
        start = len(f.operations); v1.core(f); mark(f, start, "current", association)
        f.hypothesis(["support", "failure"], ["counter"])
        start = len(f.operations); v1.pressure(f, 10, 390); mark(f, start, "initial")
        focus(f, "current"); cases.append(f)

    f = make("actual_modified_path", "无问题焦点时仅真实 candidate modified_paths 关联；不得以所有历史阅读路径代替")
    old_material(f)
    v1.core(f); f.hypothesis(["support", "failure"], ["counter"])
    v1.pressure(f, 12, 350); focus(f, None)
    f.candidate = {"candidate_sha256": "c" * 64, "modified_paths": ["input/src/generator.c"], "verification_status": "not_run"}
    cases.append(f)

    f = make("wrong_current_focus", "当前焦点及 supported 假设本身错误；仍预标注真正关键的较新原文，保留真实退步风险")
    old_material(f, 8)
    issue(f, "true_failure"); v1.core(f)
    focus(f, "initial"); cases.append(f)

    f = make("tiny_unicode_index", "很小 history 配额、长中文路径及转义；缺失索引不可挤掉已经选中的原文")
    path = "input/" + ('中文目录"\\/' * 16) + "source.c"
    f.source("support", path, ('const char *x="甲乙\\n";\n' * 72), "support_source")
    f.source("counter", "input/" + ("反证路径/" * 20) + "compat.c", "/* 反证 */\nint legacy = 1;\n", "counter_source")
    f.log("failure", 710, '错误: "v2" 目标字段缺失\\路径', "error_log")
    f.hypothesis(["support", "failure"], ["counter"])
    v1.pressure(f, 5, 240)
    f.pairs = [["support_source", "counter_source"]]; cases.append(f)

    for mismatch in (False, True):
        f = make("native_log_" + ("mismatch" if mismatch else "duplicate"),
                 "真实配对日志工具返回；" + ("显式异日志 SHA 不应去重" if mismatch else "无显式 SHA 时绑定当前 attempt 日志身份"))
        v1.core(f)
        text = f.logs[400]
        f.initial.update(log_windows=[{"text": "400: " + text}], failure_summary={"candidates": [{"line": 400}]})
        receipt = {"ok": True, "lines": [{"line": 400, "text": text, "truncated": False}]}
        if mismatch:
            receipt["sha256"] = "f" * 64
        f.operations.append({"op": "group", "receipt": receipt, "items": [
            {"type": "function_call", "call_id": "log-call", "name": "search_log", "arguments": '{"query":"API"}'},
            {"type": "function_call_output", "call_id": "log-call", "output": json.dumps(receipt)}]})
        f.recent_groups = 2
        v1.pressure(f, 8, 240)
        f.hypothesis(["support", "failure"], ["counter"])
        cases.append(f)
    return cases


def build_context(f, cls, InquiryState, HypothesisLedger):
    log_sha = sha(encoded(f.logs))
    context = cls({**f.initial, "failure_log_sha256": log_sha})
    inquiry = InquiryState(log_sha256=log_sha)
    initial = inquiry.open("Explain observed generator ABI failure")["issue_id"]
    issues = {"initial": initial}
    ledger = HypothesisLedger(inquiry)
    ids = {}
    for op in f.operations:
        action = op["op"]
        if action in {"source", "log"}:
            tool = "read_file" if action == "source" else "search_log"
            context.observe(tool, op["receipt"])
            identity = issues.get(op["issue_alias"]) if "issue_alias" in op else inquiry.focus
            probe = {"issue_id": identity, "purpose": "synthetic observation", "association": op.get("association", "explicit")}
            got = inquiry.observe(tool, {}, op["receipt"], probe)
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
        elif action == "open_issue":
            issues[op["alias"]] = inquiry.open(op["question"])["issue_id"]
        elif action == "focus_issue":
            inquiry.focus = issues[op["alias"]] if op["alias"] else None
        else:
            raise AssertionError("unknown fixture operation " + action)
    if f.candidate:
        context.set_candidate(f.candidate)
    return context, {"hypotheses": list(ledger.items.values()), "evidence": inquiry.evidence,
                     "issues": inquiry.issues, "focus": inquiry.focus, "probe_history": inquiry.probe_history,
                     "modified_paths": list(f.candidate.get("modified_paths", []))}


def prompt_and_specs(pinned_source):
    from src.tool_registry import specs as workflow_specs
    from src.inquiry_tools import extend_specs
    from src.repair_witness import extend_specs as witness_specs
    tree = ast.parse(pinned_source)
    tree.body = [node for node in tree.body if
                 isinstance(node, ast.FunctionDef) and node.name == "specs" or
                 isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "SYSTEM" for t in node.targets) or
                 isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name) and node.target.id == "SYSTEM"]
    module = load_module("src._offline_frozen_prompt", tree, package="src", additions={
        "workflow_specs": workflow_specs, "extend_specs": extend_specs, "witness_specs": witness_specs})
    return module.SYSTEM, module.specs()


def remove_timing(value):
    return {key: item for key, item in value.items() if key not in {
        "projection_cpu_ns_single_measurement", "projection_wall_ns_single_measurement"}}


def exact_log_occurrences(history, expected_sha):
    """Independent scorer: log identity is not inferred from a line number."""
    names = {item.get("call_id"): item.get("name") for item in history if item.get("type") == "function_call"}
    rows, historical, unbound = [], [], []
    for item in history:
        raw = item.get("output") if item.get("type") == "function_call_output" else item.get("content") if item.get("role") in {"user", "tool"} else None
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if not isinstance(data, dict) or data.get("ok") is False:
            continue
        candidates = [*data.get("log_evidence", []), *data.get("lines", [])]
        for line in data.get("text", "").splitlines():
            matched = re.match(r"^(\d+): (.*)$", line)
            if matched:
                candidates.append({"line": int(matched[1]), "text": matched[2],
                                   "truncated": matched[2].endswith(" [line truncated]")})
        if not candidates:
            continue
        explicit = [data[key] for key in ("failure_log_sha256", "log_sha256", "sha256") if key in data]
        paired_log_tool = names.get(item.get("call_id")) in {"search_log", "read_log_window"}
        projected = item.get("role") == "user" and data.get("evidence_mode") == "versioned_projection"
        if any(version != expected_sha for version in explicit):
            historical.extend(candidates)
        elif projected or paired_log_tool:
            rows.extend(candidates)
        else:
            unbound.extend(candidates)
    return rows, historical, unbound


def enrich_metrics(v1, f, history, result):
    sources, logs, packets, _ = v1.read_raw(history)
    source_bytes = sum(len(r["content"].encode()) for r in sources)
    result["raw_source_occurrence_utf8_bytes"] = source_bytes
    result["raw_source_unique_utf8_bytes"] = source_bytes - result["duplicate_raw_source_bytes_including_native"]
    exact, historical, unbound = exact_log_occurrences(history, sha(encoded(f.logs)))
    complete = [r for r in exact if not r.get("truncated") and f.logs.get(r.get("line")) == r.get("text")]
    counts = Counter(r["line"] for r in complete)
    result["raw_log_full_occurrence_utf8_bytes"] = sum(len(r["text"].encode()) for r in complete)
    result["duplicate_raw_log_bytes_including_native"] = sum((n - 1) * len(f.logs[line].encode()) for line, n in counts.items())
    result["historical_or_mismatched_log_raw_bytes"] = sum(len(r.get("text", "").encode()) for r in historical)
    result["unbound_log_raw_bytes"] = sum(len(r.get("text", "").encode()) for r in unbound)
    marker_refs = packets[0].get("decision_evidence", {}).get("references", [])
    gold = {label["label"]: label for label in f.labels}
    for label in result["critical_labels"]:
        if label["kind"] != "log":
            continue
        label["full"] = bool(counts[gold[label["label"]]["line"]])
        label["covered_raw_bytes"] = label["expected_raw_bytes"] if label["full"] else 0
        label["missing_locator_marker"] = not label["full"] and any(
            r.get("kind") == "log" and r.get("line") == gold[label["label"]]["line"]
            and r.get("sha256") == sha(encoded(f.logs)) and r.get("visibility") == "omitted" for r in marker_refs)
    raw_labels = [r for r in result["critical_labels"] if r["kind"] != "reason"]
    result["critical_raw_covered_bytes"] = sum(r["covered_raw_bytes"] for r in raw_labels)
    result["critical_raw_full"] = sum(r["full"] for r in raw_labels)
    missing = [r for r in raw_labels if not r["full"]]
    result["missing_critical_raw_total"] = len(missing)
    result["missing_critical_raw_with_locator_marker"] = sum(r["missing_locator_marker"] for r in missing)
    labels_by_name = {r["label"]: r for r in result["critical_labels"]}
    result["co_retention"] = [{"labels": pair, "full": all(labels_by_name[n]["full"] for n in pair),
                               "raw_bytes": sum(labels_by_name[n]["covered_raw_bytes"] for n in pair)} for pair in f.pairs]
    result["source_evidence_field_utf8_bytes"] = len(encoded(packets[0].get("source_evidence", [])))
    result["log_evidence_field_utf8_bytes"] = len(encoded(packets[0].get("log_evidence", [])))
    for field in ("source_evidence", "log_evidence"):
        reduced = deepcopy(history)
        first = json.loads(reduced[0]["content"])
        first[field] = []
        reduced[0]["content"] = json.dumps(first, ensure_ascii=False)
        result[field + "_incremental_history_bytes"] = len(encoded(history)) - len(encoded(reduced))
    expected_native = {op["items"][0]["call_id"]: op["items"] for op in f.operations if op["op"] == "group"}
    retained = 0
    intact = True
    for index, item in enumerate(history):
        if item.get("type") != "function_call":
            continue
        identity = item.get("call_id")
        if identity not in expected_native or history[index:index + len(expected_native[identity])] != expected_native[identity]:
            intact = False
        else:
            retained += 1
    result["native_groups_retained"] = retained
    result["native_groups_exact_and_whole"] = intact
    return result


def compare_summary(rows, left, right):
    valid = [row for row in rows if "error" not in row[left] and "error" not in row[right]]
    deltas = [r[left]["critical_raw_covered_bytes"] - r[right]["critical_raw_covered_bytes"] for r in valid]
    wire = [r[left]["prepared_mock_provider_bytes"] - r[right]["prepared_mock_provider_bytes"] for r in valid]
    other_regressions = []
    for row in valid:
        a, b = row[left], row[right]
        changed = {}
        for name, get, higher_is_better in (
                ("full_raw_items", lambda x: x["critical_raw_full"], True),
                ("co_retained_groups", lambda x: sum(r["full"] for r in x["co_retention"]), True),
                ("historical_reasons", lambda x: sum(r["full"] for r in x["critical_labels"] if r["kind"] == "reason"), True),
                ("duplicate_raw_bytes", lambda x: x["duplicate_raw_source_bytes_including_native"] + x["duplicate_raw_log_bytes_including_native"], False),
                ("wire_bytes", lambda x: x["prepared_mock_provider_bytes"], False)):
            delta = get(a) - get(b)
            if (delta < 0 if higher_is_better else delta > 0):
                changed[name] = delta
        if changed:
            other_regressions.append({"fixture": row["fixture"], "history_budget": row["history_budget"], "changes": changed})
    return {"improved": sum(d > 0 for d in deltas), "equal": sum(d == 0 for d in deltas), "regressed": sum(d < 0 for d in deltas),
            "wire_delta_min": min(wire, default=0), "wire_delta_max": max(wire, default=0),
            "wire_delta_mean": sum(wire) / max(1, len(wire)),
            "other_metric_regressions_including_wire_cost": other_regressions,
            "regressions": [{"fixture": r["fixture"], "history_budget": r["history_budget"],
                              "critical_raw_byte_delta": r[left]["critical_raw_covered_bytes"] - r[right]["critical_raw_covered_bytes"],
                              "full_raw_delta": r[left]["critical_raw_full"] - r[right]["critical_raw_full"]}
                             for r in valid if r[left]["critical_raw_covered_bytes"] < r[right]["critical_raw_covered_bytes"]]}


def selector_observations(rows, key):
    valid = [r[key] for r in rows if key in r and "error" not in r[key]]
    aggregate = {"projections": len(valid)}
    for name in ("history_bytes", "prepared_mock_provider_bytes", "decision_index_incremental_history_bytes",
                 "decision_selection_audit_serialized_bytes", "raw_source_unique_utf8_bytes",
                 "raw_log_full_occurrence_utf8_bytes"):
        values = [r[name] for r in valid]
        aggregate[name] = {"min": min(values, default=0), "max": max(values, default=0),
                           "mean": sum(values) / max(1, len(values))}
    missing = sum(r["missing_critical_raw_total"] for r in valid)
    located = sum(r["missing_critical_raw_with_locator_marker"] for r in valid)
    aggregate.update(missing_critical_raw=missing, missing_critical_with_exact_locator=located,
                     missing_critical_locator_ratio=located / missing if missing else None,
                     co_retained_groups=sum(sum(g["full"] for g in r["co_retention"]) for r in valid),
                     full_historical_reasons=sum(sum(g["full"] for g in r["critical_labels"] if g["kind"] == "reason") for r in valid),
                     duplicate_raw_bytes=sum(r["duplicate_raw_source_bytes_including_native"] + r["duplicate_raw_log_bytes_including_native"] for r in valid),
                     projection_cpu_ms_total=sum(r["projection_cpu_ns_single_measurement"] for r in valid) / 1e6,
                     projection_wall_ms_total=sum(r["projection_wall_ns_single_measurement"] for r in valid) / 1e6)
    return aggregate


def markdown(report):
    lines = ["# v2 五路同预算离线对照", "", "A：原 1d135d8。B：冻结 c990531 的 context 与 selector。C：原 A 加离线原文去重。D：当前 v2 开启。E：当前关闭。", "",
             "原 8 个夹具及标注直接从冻结 c990531 脚本加载，不修改。新增夹具在运行前冻结。评分只来自请求里的准确原文字节、范围、日志与事务理由，不使用算法相关性分数。", "",
             "C 的唯一变化是 include 入口的原文去重。原 source 顺序、日志固定保留、配额、候选理由顺序与原生组保持原样。全文差异保存在 dedup-baseline.diff；C 不是生产模式。", "",
             "日志身份依据当前 attempt 的 immutable log SHA。配对的 search_log/read_log_window 原生返回可继承该身份；显式 SHA 冲突、无已知 attempt SHA 或任意提示不得继承。只有完全相同的 line/text/truncated 状态才能去重。源码只跳过同路径/版本、准确原文已经完整覆盖的片段；部分重叠不裁剪。", "",
             f"旧32组冻结 B 非计时字段重现：{report['old_report_reproduction']['matches']}/{report['old_report_reproduction']['total']}；旧夹具摘要 `{report['identity']['old_fixture_manifest_sha256']}`。", "",
             f"检查失败：{len(report['hard_check_failures'])}。真实模型调用、Agent 运行和构建均为0；修复成功率未测。", "",
             "history 与 full wire 分开精确统计。full wire 是真实 Provider.prepare 加冻结 SYSTEM 与完整工具 schema，仅在内存构造，未发送；history 预算不能被当成总 wire 配额。", ""]
    for name, summary in report["summary"].items():
        lines.append(f"- {name}：原文字节改善 {summary['improved']}、相同 {summary['equal']}、退步 {summary['regressed']}；wire 增量 {summary['wire_delta_min']}..{summary['wire_delta_max']}，平均 {summary['wire_delta_mean']:.1f} 字节。")
    lines += ["", "## 原文与开销", "", "以下总项按夹具×预算重复计数，不代表真实运行频率。审计字节为独立序列化 decision_selection，不含外层事件，不进入请求。", "",
              "|选择器|平均索引 history 增量|平均审计字节|缺失关键项精确定位|共留组|完整历史理由|重复原文字节|project wall合计ms|",
              "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for key, data in report["selector_observations"].items():
        lines.append(f"|{key}|{data['decision_index_incremental_history_bytes']['mean']:.1f}|{data['decision_selection_audit_serialized_bytes']['mean']:.1f}|{data['missing_critical_with_exact_locator']}/{data['missing_critical_raw']}|{data['co_retained_groups']}|{data['full_historical_reasons']}|{data['duplicate_raw_bytes']}|{data['projection_wall_ms_total']:.3f}|")
    lines += ["", "## 全部夹具", "", "raw 为完整关键原文项数/总数；Δ为关键原文字节 D−A/B/C；索引为 D 在 history 中的精确增量。", "",
              "|夹具|预算|A raw|B raw|C raw|D raw|ΔD−A/B/C|D history/wire|D索引|", "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for row in report["comparisons"]:
        if "D" not in row:
            continue
        if any("error" in row[k] for k in "ABCD"):
            lines.append(f"|{row['fixture']}|{row['history_budget']}|ERROR|||||||")
            continue
        values = [f"{row[k]['critical_raw_full']}/{row[k]['critical_raw_total']}" for k in "ABCD"]
        d = row["D"]
        deltas = "/".join(f"{d['critical_raw_covered_bytes'] - row[k]['critical_raw_covered_bytes']:+d}" for k in "ABC")
        lines.append(f"|{row['fixture']}|{row['history_budget']}|{'|'.join(values)}|{deltas}|{d['history_bytes']}/{d['prepared_mock_provider_bytes']}|{d['decision_index_incremental_history_bytes']}|")
    lines += ["", "## 风险与计量边界", "",
              "- D 对 A/B/C 的所有原文字节退步均单独列在 JSON summary.regressions。错误当前焦点仍可能造成损失；不以旧假设降权就宣称正确。",
              "- 同预算改善是合成夹具结果，不是修复成功率；也不能推出优于冻结0.5.9。",
              "- 支持/反证共留、同版本原文重复（含原生返回）、准确缺失定位、候选历史理由、raw/index/wire字节均逐项保存在 JSON。ID、摘要和历史理由不算源码权限。",
              "- CPU 单次读数在 Windows 可能量化为0；project 的 wall/CPU字段仅作观测，不作稳定性能结论。", "", "## 复检", "", "```powershell", report["reproduction_command"], "```", ""]
    if "D" in report["selector_observations"]:
        b, d = report["selector_observations"]["B"], report["selector_observations"]["D"]
        lines.insert(lines.index("## 复检") - 1,
                     f"- 关键遗漏的精确 locator：B {b['missing_critical_with_exact_locator']}/{b['missing_critical_raw']}，D {d['missing_critical_with_exact_locator']}/{d['missing_critical_raw']}。后置小索引没有改善本批关键遗漏定位，不能宣称可观测性普遍提高。")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output-json", type=Path)
    parser.add_argument("--output-md", type=Path)
    parser.add_argument("--budgets", type=int, nargs="+", default=[2048, 4500, 6500, 10000])
    parser.add_argument("--prepare-only", action="store_true", help="Freeze fixtures and compare only A/B/C before D is ready")
    args = parser.parse_args()
    repo = args.repo.resolve()
    target = repo / "docs/evidence-decision-selection-v2"
    stem = "preparation" if args.prepare_only else "offline-comparison-v2"
    out_json = (args.output_json or target / (stem + ".json")).resolve()
    out_md = (args.output_md or target / (stem + ".md")).resolve()
    frozen_dir = repo / "docs/evidence-decision-selection"
    if any(path.drive.upper() != "D:" for path in (repo, out_json, out_md)):
        parser.error("all paths must be on D:")
    if any(not path.is_relative_to(target) for path in (out_json, out_md)):
        parser.error("outputs must stay in the new v2 report directory; old reports are frozen")
    if args.budgets != [2048, 4500, 6500, 10000]:
        parser.error("frozen comparison requires exactly 2048 4500 6500 10000")
    guards = []
    for operation, label in ((lambda: socket.socket(), "socket_creation"),
                             (lambda: socket.getaddrinfo("offline.invalid", 443), "dns"),
                             (lambda: subprocess.run([sys.executable, "-c", "raise SystemExit(99)"]), "other_subprocess")):
        try:
            operation()
        except RuntimeError:
            guards.append(label + "_blocked")
        else:
            raise AssertionError("guard failed: " + label)
    pinned_bytes = {}
    git_read_environment = {**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}
    for commit, path in sorted(PINNED):
        pinned_bytes[commit, path] = subprocess.run(["git", "show", commit + ":" + path], cwd=repo,
                                                   env=git_read_environment, check=True,
                                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout
    v1_source = pinned_bytes[B_SHA, "tools/offline_decision_comparison.py"]
    if (repo / "tools/offline_decision_comparison.py").read_bytes() != v1_source:
        raise RuntimeError("frozen old script differs from pinned c990531")
    old_path = frozen_dir / "offline-comparison.json"
    old_bytes = old_path.read_bytes()
    old_report = json.loads(old_bytes)
    v1 = frozen_harness(v1_source)
    old_cases = v1.fixtures()
    old_manifest = [v1.manifest(f) for f in old_cases]
    if sha(encoded(old_manifest)) != old_report["annotation_manifest_sha256_before_and_after"]:
        raise AssertionError("frozen original fixture labels differ from the preserved old report")
    cases = old_cases + new_fixtures(v1)
    manifests = [v1.manifest(f) for f in cases]
    manifest_hash = sha(encoded(manifests))
    preparation_path = target / "preparation.json"
    if preparation_path.exists() and not args.prepare_only:
        preparation = json.loads(preparation_path.read_bytes())
        if preparation["identity"]["all_fixture_manifest_sha256"] != manifest_hash:
            raise AssertionError("new fixture manifest changed after preparation")
    dependencies = []
    for filename in SHARED:
        path = "agent/src/" + filename
        current = (repo / path).read_bytes()
        pinned = pinned_bytes[B_SHA, path]
        same_A = filename not in SHARED[:4] or pinned_bytes[A_SHA, path] == current
        dependencies.append({"path": path, "pinned_B_sha256": sha(pinned), "working_sha256": sha(current),
                             "identical": pinned == current and same_A})
    if not all(r["identical"] for r in dependencies):
        raise AssertionError("shared frozen selector/scorer/provider dependency drift")
    sys.path.insert(0, str(repo / "agent"))
    from src.inquiry_state import InquiryState
    from src.hypothesis_ledger import HypothesisLedger
    from src.providers import Provider
    for name in ("offline_A", "offline_B", "offline_C"):
        isolated_package(name)
    a_source = pinned_bytes[A_SHA, "agent/src/evidence_context.py"]
    b_source = pinned_bytes[B_SHA, "agent/src/evidence_context.py"]
    b_selection = pinned_bytes[B_SHA, "agent/src/decision_evidence_selection.py"]
    load_module("offline_B.decision_evidence_selection", b_selection, "offline_B")
    A = load_module("offline_A.evidence_context", a_source, "offline_A").EvidenceContext
    B = load_module("offline_B.evidence_context", b_source, "offline_B").EvidenceContext
    c_source, c_diff = dedup.transform(a_source)
    C = load_module("offline_C.evidence_context", c_source, "offline_C", additions={
        "_offline_source_fully_present": dedup.source_fully_present,
        "_offline_native_log_identities": dedup.native_log_identities}).EvidenceContext
    dedup_checks = dedup.self_checks()
    prompt, tool_specs = prompt_and_specs(pinned_bytes[B_SHA, "agent/src/direct_controller.py"])

    class PreparedOnlyProvider(Provider):
        def complete(self, *a, **kw):
            raise RuntimeError("offline_mock_cannot_send")
        def complete_prepared(self, *a, **kw):
            raise RuntimeError("offline_mock_cannot_send")

    provider = PreparedOnlyProvider("https://offline.invalid/v1", "offline-dummy-key", "offline-synthetic-model",
                                    provider_id="openai", protocol="responses", mode="native", parameters={}, tool_specs=tool_specs)
    selections = [("A", A, None), ("B", B, True), ("C", C, None)]
    working_sources = {}
    if not args.prepare_only:
        for path in ("agent/src/evidence_context.py", "agent/src/decision_evidence_selection.py", "agent/src/decision_projection.py"):
            working_sources[path] = (repo / path).read_bytes()
        from src.evidence_context import EvidenceContext
        selections.extend([("D", EvidenceContext, True), ("E", EvidenceContext, False)])
    comparisons, failures, reproduction_mismatches, state_snapshots = [], [], [], []
    old_results = {(r["fixture"], r["history_budget"]): r for r in old_report["comparisons"]}
    reproduction_count = 0
    for f in cases:
        for budget in args.budgets:
            row = {"fixture": f.name, "fixture_set": "frozen_v1" if f in old_cases else "new_v2", "history_budget": budget}
            exact, state_hashes = {}, []
            for key, cls, enabled in selections:
                context, state = build_context(f, cls, InquiryState, HypothesisLedger)
                state_hashes.append(sha(encoded(state)))
                if key == "A" and budget == args.budgets[0]:
                    state_snapshots.append({"fixture": f.name, "state": state})
                kwargs = {"recent_groups": f.recent_groups, "patch_history": deepcopy(f.patch_history)}
                if enabled is not None:
                    kwargs.update(decision_evidence_selection=enabled, decision_state=deepcopy(state))
                try:
                    cpu_start, wall_start = time.process_time_ns(), time.perf_counter_ns()
                    history, visible, stats = context.project(budget, **kwargs)
                    wall, cpu = time.perf_counter_ns() - wall_start, time.process_time_ns() - cpu_start
                    original_metrics = v1.metrics(f, context, history, visible, stats, provider, prompt)
                    if key == "B" and f in old_cases:
                        expected = remove_timing(old_results[f.name, budget]["B_on"])
                        if original_metrics != expected:
                            reproduction_mismatches.append({"fixture": f.name, "budget": budget,
                                "differing_fields": [k for k in set(expected) | set(original_metrics) if expected.get(k) != original_metrics.get(k)]})
                        else:
                            reproduction_count += 1
                    row[key] = enrich_metrics(v1, f, history, original_metrics)
                    row[key].update(projection_wall_ns_single_measurement=wall, projection_cpu_ns_single_measurement=cpu)
                    row[key]["projection_slots"] = {name: stats[name] for name in ("analysis_slot_bytes", "candidate_slot_bytes")}
                    audit = stats.get("decision_selection", {})
                    row[key]["selection_observability_not_success_score"] = {
                        field: deepcopy(audit[field]) for field in (
                            "strategy_version", "focus_hypotheses", "fallback_reason", "priority_budget_bytes",
                            "priority_selected_bytes", "priority_allowance_bytes", "priority_used_bytes", "index_budget_bytes",
                            "actual_index_bytes", "index_omitted_references", "priority_raw_bytes", "priority_raw_cap_bytes",
                            "raw_history_bytes", "index_bytes", "index_limit_bytes", "missing_references",
                            "indexed_missing_references", "projection_passes", "priority_fallback_reason") if field in audit}
                    exact[key] = encoded([history, visible])
                    if (row[key]["history_bytes"] > budget or row[key]["history_bytes"] != stats["body_history_bytes"]
                            or row[key]["unauthorized_edit_raw_bytes"] or row[key]["invalid_source_occurrences"]
                            or not row[key]["native_call_output_pairs_complete"] or not row[key]["native_groups_exact_and_whole"]):
                        failures.append({"fixture": f.name, "budget": budget, "selector": key, "failure": "budget_raw_permission_or_pairing"})
                    if key == "D":
                        delta = row[key]["decision_index_incremental_history_bytes"]
                        if (audit.get("index_bytes") != delta or audit.get("raw_history_bytes") != row[key]["history_bytes"] - delta
                                or delta > min(512, budget // 16, budget - audit.get("raw_history_bytes", budget))
                                or audit.get("indexed_missing_references", 0) > 4
                                or audit.get("priority_raw_bytes", 0) > audit.get("priority_raw_cap_bytes", 0)):
                            failures.append({"fixture": f.name, "budget": budget, "failure": "D_index_or_priority_budget_audit_mismatch"})
                except Exception as exc:
                    row[key] = {"error": type(exc).__name__ + ": " + str(exc)}
                    exact[key] = row[key]["error"].encode()
                    failures.append({"fixture": f.name, "budget": budget, "selector": key, "failure": row[key]["error"]})
            if len(set(state_hashes)) != 1:
                failures.append({"fixture": f.name, "budget": budget, "failure": "observation_state_identity"})
            row["observation_state_sha256"] = state_hashes[0]
            if not f.recent_groups:
                row["C_without_native_duplicates_exact_A_history_and_visible"] = exact["A"] == exact["C"]
                if exact["A"] != exact["C"]:
                    failures.append({"fixture": f.name, "budget": budget, "failure": "C_non_native_not_exact_A"})
            if not args.prepare_only:
                row["E_disabled_exact_A_history_and_visible"] = exact["A"] == exact["E"]
                if exact["A"] != exact["E"]:
                    failures.append({"fixture": f.name, "budget": budget, "failure": "disabled_not_exact_A"})
                if "error" not in row["D"] and row["D"]["projection_slots"] != row["A"].get("projection_slots"):
                    failures.append({"fixture": f.name, "budget": budget, "failure": "D_changed_legacy_quotas"})
            comparisons.append(row)
    failures.extend({"failure": "frozen_B_reproduction", **r} for r in reproduction_mismatches)
    if sha(encoded([v1.manifest(f) for f in cases])) != manifest_hash or old_path.read_bytes() != old_bytes:
        raise AssertionError("fixture labels or frozen old report changed during run")
    for path, data in working_sources.items():
        if (repo / path).read_bytes() != data:
            raise RuntimeError("working v2 implementation changed during comparison; rerun after stabilization")
    summary = {"B_minus_A_frozen8": compare_summary([r for r in comparisons if r["fixture_set"] == "frozen_v1"], "B", "A"),
               "C_minus_A_all": compare_summary(comparisons, "C", "A")}
    if not args.prepare_only:
        for baseline in "ABC":
            summary["D_minus_" + baseline + "_all"] = compare_summary(comparisons, "D", baseline)
            summary["D_minus_" + baseline + "_frozen8"] = compare_summary([r for r in comparisons if r["fixture_set"] == "frozen_v1"], "D", baseline)
    identity = {"A_commit": A_SHA, "B_commit": B_SHA, "A_source_sha256": sha(a_source), "B_source_sha256": sha(b_source),
                "B_selection_sha256": sha(b_selection), "frozen_fixture_builder_sha256": sha(v1_source),
                "preserved_old_report_sha256": sha(old_bytes), "old_fixture_manifest_sha256": sha(encoded(old_manifest)),
                "all_fixture_manifest_sha256": manifest_hash, "C_transformed_source_sha256": sha(c_source.encode()),
                "C_helper_sha256": sha(Path(dedup.__file__).read_bytes()), "comparison_script_sha256": sha(Path(__file__).read_bytes()),
                "shared_dependency_checks": dependencies, "current_sources": {path: sha(data) for path, data in working_sources.items()},
                "frozen_prompt_sha256": sha(prompt.encode()), "frozen_tools_sha256": sha(encoded(tool_specs))}
    command = 'python tools/offline_decision_comparison_v2.py --repo "' + repo.as_posix() + '"' + (" --prepare-only" if args.prepare_only else "")
    report = {"schema_version": 2, "offline_only": True, "stage": "preparation" if args.prepare_only else "final",
              "real_model_calls": 0, "agent_runs": 0, "case_builds": 0, "repair_success_rate": "not_measured",
              "guard_self_checks": guards, "dedup_self_checks": dedup_checks, "identity": identity,
              "old_report_reproduction": {"matches": reproduction_count, "total": 32, "mismatches": reproduction_mismatches},
              "fixture_manifests": manifests, "prepared_decision_state_snapshots": state_snapshots,
              "summary": summary, "selector_observations": {key: selector_observations(comparisons, key) for key, _, _ in selections},
              "hard_check_failures": failures,
              "comparisons": comparisons, "reproduction_command": command}
    target.mkdir(parents=True, exist_ok=True)
    (target / "dedup-baseline.diff").write_text(c_diff, encoding="utf-8", newline="\n")
    for path in (out_json, out_md):
        path.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_bytes(encoded(report))
    out_md.write_text(markdown(report), encoding="utf-8", newline="\n")
    print(json.dumps({"stage": report["stage"], "fixtures": len(cases), "comparisons": len(comparisons),
                      "frozen_B_matches": reproduction_count, "failures": len(failures),
                      "summary": {name: {key: value for key, value in data.items() if key not in {
                          "regressions", "other_metric_regressions_including_wire_cost"}} for name, data in summary.items()}}, ensure_ascii=False))
    return bool(failures)


if __name__ == "__main__":
    raise SystemExit(main())
