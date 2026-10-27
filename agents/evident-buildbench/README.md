# EvidenT Build-Bench 0.1.22 (mandatory competition-rule boundaries)

Continues integrated 0.1.21 (`e469b0a`). After checking the live
[competition rules](https://matrix.cstcloud.cn/build-bench/rules.html?lang=zh)
and [submission guide](https://matrix.cstcloud.cn/build-bench/submission.html?lang=zh),
adds a mandatory `src/competition_rules.txt` block to every system prompt,
independent of knowledge on/off, protocol or feedback mode. It covers all seven
Section 6 prohibitions, hidden-asset handling, declared model/network/credential
and supplied resource limits, direct worktree delivery and real build acceptance.
In particular, passing by skipping necessary tests or removing supported targets
is prohibited. Existing functionality, artifact, architecture and ABI protections
remain. Legitimate package source and build-file repairs remain allowed.

Missing/blank rule assets, missing/duplicate prohibition sections and
missing/duplicate template slots fail before a
model request. The tests verify delivery and fail-closed wiring; prompt text is
not a semantic sandbox and cannot certify that a generated patch follows rules.
Keep path/permission/budget controls and independent candidate policy review.
Team registration, package hygiene, source licensing, method disclosure and
exact-version qualification still require release review outside the prompt.

The repair loop, tool schemas, Provider, knowledge resources, Runner and reporting
code remain unchanged. Only prompt assembly/assets, version and documentation
change. The inherited integration manifest and historical verification scope are
in `docs/evident-buildbench/integrated-0.1.21.md`; they do not qualify this identity.

The Runner is a host-side component and is not bundled into the Agent ZIP.
Its fixes include consistent Agent/tree identities, raw symlink preservation,
safe task recovery, precise initialization errors and epoch attachment names.
Reporting keeps build evidence and independent quality judgments distinct.
Uncommitted peak-budget work is excluded. Existing frozen experiments, STOP
files, shared ledgers and run registrations are not changed by this release.

This development release needs its own qualification before it replaces a
frozen experiment. Offline checks do not establish real repair success or
`bb ready` acceptance.

## Agent behavior inherited from 0.1.20

Combines the prompt refinement (`52e5a88`) with the independently verified
0.1.19 full-log search (`2085917`, archived at `c4b09ba`), both based on
0.1.18 (`e4ee0c3`). Clarifies the goal as the smallest complete
causal repair, including necessary related edits. Removes evidence-slot jargon,
knowledge process-lifetime explanations and repeated delivery instructions.
The Case still supplies its package type, recipe, architectures and patch policy.
Task/validator/environment settings and their dependency locks stay fixed;
allowed package build files can be repaired. Functionality, components, tests,
assertions, documentation/diagrams, installed contents, binary inventory and
architectures remain protected. Symbol edits must corroborate required exports
against source/API declarations or existing binary/ABI records; passing a build
alone is insufficient. Required exports and checks cannot be weakened.

A single template slot still renders the delivery policy. Apart from the log
search and initial-summary error recovery inherited from 0.1.19, execution,
other tool interfaces, Provider, knowledge data/switch, request/time limits,
closing/recovery messages and editing guards are unchanged. The separate
0.1.17 paragraph is not included.
Offline tests establish wiring and compatibility only. No real-model repair,
real Case build, Hosted Smoke, bb ready or official acceptance has been run for
this identity. Do not automatically replace or register it in the frozen R1.

## Full-log search inherited from 0.1.19

If automatic excerpts are unavailable or do not locate the blocking failure,
use `search_log(query,start)`, then `read_log` around the original line numbers.
Follow `next_start` for omitted matches; an empty result does not establish that
the log or failure is absent. An initial summary error leaves this recovery
path available. The prompt states the recovery rule once; tool descriptions
supply parameters and paging details.

Search uses case-insensitive single-line literal queries (1-256 characters),
streams all original bytes and returns SHA256, total lines and complete match
counts for the requested suffix. Each page includes at most 50 matching lines,
two neighboring lines on either side, 800-character marked display previews and
at most 16000 characters of complete JSON. Long matching lines retain the query
in their preview. Search accepts no arbitrary path, performs no model/network
requests, and does not write package sources. Exact `read_log` semantics remain.

## Source windows inherited from 0.1.15

Continues verified 0.1.14 at `75c93451acf1b0260c29bde52fe6ec3c0b864b50`.
Adds `read_file_lines_tool(file_path,start,end)` without changing the full-file
read/write tools. Ranges use 1-based inclusive physical LF lines; CRLF, Unicode
and missing final newlines are preserved. Line numbers and raw text are separate
fields. Each response contains the full original-byte SHA256, total lines,
requested/returned ranges, omitted lines and explicit partial/complete status.
End is clamped visibly to EOF; invalid starts/ranges are rejected, with start=1
permitted on an empty file. Limits are 200 returned rows, 2000 display characters
per row, 1024 path characters and 12000 characters for the complete JSON response.
Long-line text is a marked prefix; its remaining characters require the original
full-read tool. Partial text never supplies a full-file replacement payload.
Read sufficient context and use a unique exact replacement with the full-file
hash; writes still validate the current complete raw bytes and existing guards.
Non-UTF-8 content remains escaped and read-only.

Literal case-insensitive `search_files` now adds merged three-line neighboring
context candidates. Its existing hit path/line/text fields remain. Hits have a
28000-character list budget and priority over optional context; the entire JSON
is capped at 32000 characters, 100 hits and 120 displayed context rows. Long hit
lines are displayed around the actual match up to 1000 characters, context rows
up to 500. Cropped text carries original character offsets and flags. Encoding
inventory is separately bounded at 1500 JSON characters, with observed omissions
counted. Incomplete scans return an unknown total; exact totals count matching
lines, not occurrences. Context, hit and inventory omissions are distinct.
Narrow the path/query or use the line-read tool to obtain omitted context.
Results are stable and contain no timing/random fields. This is content search,
not regex or filename lookup. Full-file read/write semantics and hash error text
are unchanged; no new read-provenance cache or writing permission is introduced.

Retains 0.1.14 edit evidence updates, local knowledge on/off and external-history
dedup. Provider, budget, rounds, deadlines, finish/stagnation, repair scoring and
edit/ABI/functionality guards are unchanged. Archive input-size comparisons are
read-only mechanical observations, not proof of fewer real model requests or a
higher repair rate. This new exact ZIP requires separate Smoke qualification.

## Log and evidence behavior inherited from 0.1.14

Continues the verified 0.1.13 code at `98e5d5a4d23c38de0b306558de697079f62dba03`.
Automatic build-log excerpts recognize explicit CMake, Python traceback/exception,
linker and permission failures as candidates, retaining early causes and late
results. Overlapping context is merged. The entire automatic JSON response is
capped at 16000 characters; displayed lines are capped at 800 with head/tail,
an explicit truncation marker and an exact `read_log` reference. Omitted line
ranges are visible. Exact requested `read_log` ranges retain their old behavior.
Heuristic candidates are not proof of a root cause; warnings and labelled
examples are not promoted to failure candidates.

Successful changed full/partial edit returns now include a compact
`evidence_update`: actual candidate/build status, latest feedback binding/scope
and log hash, invalidated findings count and knowledge applicability warning.
This reaches the next existing Provider request without reinjecting full slots
or adding requests. Restoring an evidenced candidate reports its actual status.
Failed and unchanged edits do not report invalidation.

Knowledge content/ranking, on/off behavior and external-history dedup are retained.
Provider, request/time/round limits, stagnation/finish rules and edit/ABI guards
are unchanged. The inspectable fixed ten-Case manifest is entirely Debian source
packages; conditional non-Debian metadata changes were therefore skipped. This
does not establish RPM metadata correctness for a future unconfirmed batch.
The 0.1.13 ZIP and older frozen baseline remain separate rollback artifacts.
Offline verification does not establish this ZIP's Smoke qualification, improved
repair rate or competition readiness.

## Knowledge retrieval inherited from 0.1.13

Based on the exact frozen 0.1.12 Agent at
`42b3326893e0652e641293b78d571880548af097`. Adds optional local keyword
retrieval to the existing `arch_knowledge_search_tool` and reference-only
knowledge slot. No repair-loop, Provider, deadline, finish, edit, build or
scoring rule is changed. This ZIP is a new experimental identity.

A separately authorized context fix removes the duplicate `history` field only
from the `external_round` copy sent to the model. Full history remains in the
evidence slot and saved audit, and the original input and identity checks stay
intact. This fix applies with knowledge enabled or disabled; disabled external
round requests therefore differ from 0.1.12 by this disclosed omission.

Knowledge is enabled by default. To disable it, pass `--run-config` with
`{"knowledge_enabled": false}`. The disabled path does not instantiate or load
the index and uses the frozen prompt and tool description. The original
`prompt.txt` stays byte-identical; only the enabled path appends
`knowledge_prompt.txt`. No unconditional search or additional model turn exists.

The process lazily reads `src/knowledge/manifest.json` and `records.jsonl` once
on its first search. It verifies the resource/content hashes and schema, then
ranks exact technical tokens and Chinese bigrams. Titles and explicit failure
keywords have higher weights; target architecture is a boost, not a filter.
Empty, architecture-only and unrelated queries return no filler. At most three
excerpts fit in 6000 JSON characters including metadata. Scope, versions,
evidence limitations and provenance are never silently shortened. Oversized
metadata is omitted with a visible count. References in the knowledge slot are
deduplicated by ID and capped at 12000 JSON characters. Edits preserve them but
mark applicability for review. This is one process's memory; external rounds
may query again. No cross-process persistence or current-build fact is implied.

Missing/corrupt resources return `unavailable` with a reason; the existing
repair loop continues. Search timing, actual loaded count, version and hit count
are recorded as trajectory diagnostics outside the evidence value so repeated
queries do not defeat the existing stagnation guard.

Generate the local resource from the three original CSVs using
`tools/prepare_evident_knowledge.py --input-dir PATH --output-dir
agents/evident-buildbench/src/knowledge`. The initial audit enables 2997 of 3008
records and excludes nine historical Case repairs and two concrete upstream
patch examples. Original CSVs remain untouched. Generated references are
ignored by Git: 859 retained entries have unknown licenses, and 2138 contain
declarations whose terms/required notices have not been verified this round.
Package the local resources only after generation; a Git checkout without them
is code-only and cannot be presented as a complete knowledge-enabled package.
Do not automatically publish this local-data ZIP.

Offline tests and simulated Provider calls only establish wiring and regression
compatibility. This package needs its own Hosted Smoke and separately authorized
same-Case/model/environment on/off evaluation. No improved repair rate is claimed.

## Earlier implementation notes

Based on the exact frozen 0.1.9 Agent at
`9c7b0acb49f89536557e461ce4317cb869180d5a`. Adds `replace_text_tool`
for a small exact unique UTF-8 replacement guarded by a current SHA256.
Empty/missing/ambiguous old text is rejected without writing. Both editing
tools share path, patch policy, encoding, permission, atomic write and
cumulative shrinkage protection. The partial receipt contains before/after
hashes, modified/unchanged status and a diff capped at 80 lines / 8192 characters.
Whole-file editing remains available for ordinary complete-file changes.

Output-limit recovery now belongs to the controller: at most one recovery per
run consumes the next existing tool turn, time and budget. No truncated calls
or assistant messages are executed or retained. After truncation, full-file
editing is disabled; use a local replacement or finish. A second truncation,
the last turn, or exhausted time/budget stops without another regeneration.
Output stays 16000; after_delivery stays 30 turns and 1200 seconds.
Transport protocols, HTTP retry policy and budget accounting are unchanged.
The host only extends its first-edit observation to the new tool.

This version has only free offline verification. Simulations and archived
success replays do not demonstrate fresh repair success or ABI correctness.
No new real model, website upload, Smoke or paid evaluation was run. A future
new ZIP needs its own Smoke qualification before separately authorized
independent evaluation. The active frozen three-round experiment is unchanged.

## Earlier baseline notes

Also retains numeric upstream HTTP status fields and explicit HTTP/status-code
mentions in error messages. The 0.1.7 category-only diagnostic could discard
these useful numbers. Free-form messages remain unlogged; no retry is added.

Adds per-request diagnostic metadata to stdout and trajectory: elapsed time,
message field shapes and byte sizes, tool names and argument sizes, bounded
HTTP error codes and request IDs. Raw source, messages, arguments, credentials
and free-form server error text are not logged. Error bodies are read up to
8193 bytes within the existing request deadline and a two-second diagnostic
cap. Failures still stop without retries; repair strategy and model inputs
are unchanged. This release diagnoses HTTP 502; it does not claim to fix it.

Restores package-type and three-architecture guidance from the verified 0.2.5
prompt while retaining the cross-architecture baseline repair loop and full-file
tools. Hosted receipts and stdout include request counts, confirmed successful
response counts and failed request position. They contain no tokens or request
bodies. This diagnostic change does not claim to fix an upstream HTTP 502.

Supports x86_64/amd64, aarch64/arm64 and riscv64 as both source and target
architectures, including all six cross-architecture directions. Direction
metadata is checked against the normalized source/target pair. This adaptation
uses Debian/Ubuntu source packages; it is independent of the legacy RPM client.
See `docs/evident-buildbench/riscv-directions.md` for pinned local profiles,
custom manifests, environment preparation and reproducible acceptance commands.

Cross-architecture acceptance uses synthetic native-C Debian packages, actual
Docker builds, ELF verification, program execution and source-architecture
regression. Its model provider is explicitly deterministic and makes zero API
calls. These results verify the implementation pipeline, not real-package
repair rates or competition readiness.

Independent Debian competition adaptation of zcyyc/EvidenT, upstream commit
5eb128f95159edd91aa86ec0c02c7828f03b70ac (MIT; license in src/LICENSE).
Preserves a single iterative repair loop, four evidence slots and full-file edits.
The existing repository Agent and Hello example are separate implementations.

Python3.11 standard library only; entrypoint `python -m src.main`.
Reads BB_WORKSPACE/input; edits BB_WORKSPACE/work/repo; writes output including
agent-result.json, case-result.json and candidate-bound evidence/trajectory.
Competition mode requires organizer-injected BB_MODEL_BASE_URL, BB_MODEL_NAME
and BB_MODEL_TOKEN_FILE. It calls /v1/chat/completions with store=false, n=1,
max_completion_tokens and complete assistant/tool history. No personal-key
fallback or automatic HTTP retry is allowed; platform usage is recorded separately
from personal CNY accounting. HTTP errors and incomplete responses produce failed
receipts. Both case.json and Starter Kit task.json/manifest.json layouts are
supported; Starter Kit manifest patch paths are enforced.

The managed Linux entrypoint defaults to a 1200-second wall-clock budget from
initialization through controller execution and 600 seconds per complete model
response, capped by the remaining Agent budget. Final receipt serialization follows.
These are current Hosted Smoke limits, not a claim about unpublished formal Case
limits. Linux signal cancellation is required; unsupported platforms fail closed.

Personal LongCat/DeepSeek Responses access is retained only for explicit development
mode: pass --run-config with a JSON file containing {"mode":"development"}.
Existing personal-provider credentials, endpoints and rate configuration still apply.

EVIDENT_LEDGER optionally points to one persistent external ledger shared across
smoke, pilots and evaluation. Default limit30CNY, peak no-cache input2/output8
per million. Verified input cache hits settle at peak0.04/million; absent/invalid
cache metadata settles at no-cache price. Prior no-cache debits remain intact.
Accounting is a conservative estimate, not a provider invoice.
Unknown usage retains the entire reserved maximum. No cumulative HTTP/token cap.
Never package credentials, runtime ledgers or source Case archives.

Full-file replacement refuses blanking a nonempty file. For files with at least
100 lines or 4096 bytes, it also refuses a replacement retaining less than half
the bytes or lines. The original stays intact and the model receives the reason.
This is a conservative fragment guard, not proof of semantic completeness; large
legitimate reductions may be rejected. Full-file editing semantics are unchanged.

In personal development mode, a Responses max_output_tokens interruption is metered; the
controller may recover once on a subsequent existing turn using compact tools.
Partial tool calls are never executed or appended to the conversation. Every transport attempt reserves budget first;
unknown usage stays reserved. Persistent truncation stops as response_output_limit;
other incomplete responses stop as response_incomplete. No real-model validation
of this recovery has been performed. Log excerpts retain early and late errors.

Competition mode has no internal Docker build. Build results remain unverified.
Development mode uses the same AutoRepairClient and evidence state with a host
callback that binds feedback to the current candidate hash. Only the host can
run builds and export Debian source bundles; it does not diagnose or edit.
The development host uses a fresh build directory even in cached images, checks
the replayed candidate hash, compares copied source contents, and verifies source
name/version/architecture plus checksums and identities of binary artifacts.

Run tests outside the submission: python -m unittest discover -s tests -q.
Official Hosted Smoke qualification must be checked against the exact uploaded
ZIP; offline tests or historical versions do not establish this version's readiness.
# 外部多轮实验版本 0.1.9

本版从 12f158d 的已验证 Agent 迁入。保留 RISC-V、官网模型注入、完整读取与搜索、
编辑保护和原有诊断策略。入口默认采用 `after_delivery`：运行中不构建，检查请求返回
“本轮不可请求构建，验收在交付后进行”，Agent 可继续编辑并正常 `finish`。
每轮最多 30 轮工具交互，最后一轮只允许 `finish`；不把 Provider 内部 HTTP 重试算作工具轮。
没有正常完成或交付失败时不能称为成功。旧宿主策略仍由旧配置显式选用。

独立实验宿主为 `tools.evident_eval.platform_rounds`。外部最多三轮，每轮 Agent 1200 秒，
这是本地设置，不代表官网已确定的正式跨轮规则。后轮接续实际交付源包、候选绑定的新日志
和本实验历史；质量审查始终与原始源码比较，并保留此前标记。禁止历史成功补丁。
按 Case 独立推进，有可用完整诊断日志才续轮；其他 Case 排队不阻塞已失败 Case 的修复。
超时保留阶段和诊断，不因超时删测试或放宽断言。包构建通过与功能、测试和 ABI 质量分开。

付费入口同时要求此确切 ZIP 的新版官网三阶段 Smoke 回执，以及既有失败任务日志的实际
读取归档身份核验。没有资格时不能通过旧 Smoke 或个人 Key 绕过。尚未运行 `bb ready`。

# 0.1.16：大日志流式读取

日志工具分块解码、计算完整原文SHA256并保留旧splitlines行号语义。
默认摘要保留原筛选和16000字符预算；精确read_log仍最多2001行。
不再把完整日志或全部错误索引留在内存。单行超过8 Mi字符或精确范围
累计超过8 Mi字符时明确报错，不静默裁剪；请缩小读取范围。
摘要两次扫描核对原文哈希和文件状态，拒绝扫描中变化。
修复循环、源码工具、知识资源、Provider、费用、时限及编辑保护不变。
此项不构成自身Smoke、bb ready或真实Case修复通过证据。

