# EvidenT Log Search Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give the Agent a deterministic full-log search when automatic excerpts do not locate the blocking failure.

**Architecture:** Add a streaming literal-search module sharing existing log decoding and identity checks. Register search_log against the current feedback log; retain existing summary and read_log contracts and allow recovery from unavailable initial summaries.

**Tech Stack:** Python 3.11 standard library, unittest, existing in-process tool dispatcher.

**Spec:** docs/superpowers/specs/2026-10-27-evident-log-search-design.md

## Global Constraints

- Case-insensitive single-line literal query; required query:string and start:integer, no caller-controlled path.
- Stream to EOF; return raw-byte SHA256, original line numbers, match counts and explicit continuation.
- At most 50 returned match lines, two context lines on either side, 800-character display lines, 16000-character complete JSON.
- Keep original summary/read_log semantics and all current editing guards, Provider, budgets and knowledge resources.
- Offline verification only. Preserve original worktree reports and paused experiments.

## Review Focus

- Dense matches and long context must page without dropping a matching line.
- Long-line previews must retain an interior match and disclose shortening.
- Invalid UTF-8/CRLF/chunk boundaries must preserve exact existing line references and byte hashes.
- Changed/missing/oversized logs must fail explicitly rather than imply no failure exists.
- Search must follow latest feedback and remain available when the summary raises.

### Task 1: Search tool and recovery integration

**Files:** Create agents/evident-buildbench/src/log_search.py and tests/test_log_search.py; modify src/controller.py, src/prompt.txt, agent.yaml and README.md under the same Agent.

**Interfaces:** Produce search_log(path,query,start=1)->dict; expose tool search_log(query:string,start:integer). Return matched_lines, match_count, matches_omitted, excerpt, selected_ranges, truncated_lines, next_start, scan_complete, searched_range, path, sha256 and total_lines.

- [x] Write behavioral tests for omitted middle failures, literal matching, paging, empty results, long lines, streaming encodings, identity changes and limits; exercise real dispatcher and summary-error recovery.
- [x] Run `python3 -m unittest discover -s tests -p test_log_search.py -q`; expected failure because the new tool/module is absent.
- [x] Implement bounded two-pass search, current-log dispatch, recoverable initial summary and concise fallback guidance. Version becomes 0.1.19.
- [x] Run the targeted tests; expected all pass (18 on Linux and Windows).
- [x] Run `python3 -m unittest discover -s tests -q`; all 281 pass (baseline 263).
- [x] Check archived receptor/v2ray logs read-only, record hashes and exact failure-line hits, then review the diff. All seven expected failure lines recovered; independent review reports no issues.
- [x] Update external 文档/开发进度.md before committing; commit only this feature and record verification and remaining limits. Implementation commit 2085917.
