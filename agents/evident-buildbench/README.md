# EvidenT Build-Bench 0.2.12 (experimental)

Readonly investigation now receives advisory checkpoints at one-third and
two-thirds of the existing round budget (10/20 turns with the default30).
They ask for one falsifiable hypothesis and a bounded edit/build experiment,
or a specific discriminating read. They keep every safe tool available and
do not force edits, extend deadlines or increase the round/build budgets.

Both edit tools refuse removing or changing existing Debian symbols entries,
tags and minimum versions before writing. Adding new exports is allowed.
This conservative guard may reject legitimate ABI migrations, which need
separate review; it cannot prove the resulting implementation is ABI correct.
The independent host quality review and final-source validation remain intact.

Log diagnosis retains warning/setup context while prioritizing explicit build
errors, including hidden linker symbols. Zero-error test summaries are not
failure diagnostics. The first_error field remains a diagnostic hint, not an
automatic adjudication of ignored probes or the final build result.

Successful new source, log, directory or dependency findings reset the no-progress
counter even before an edit. Repeated facts, empty searches and tool errors do
not. Log ranges are deduplicated by numbered lines, searches by actual hits;
changing a query or range alone is not new evidence. The existing 30-turn limit
and seven consecutive no-progress turns remain unchanged. Active model finish,
forced stagnation finish and forced round-limit finish have separate stop reasons.
Archived readonly investigation prefixes and an offline provider test this control
flow; the only test edit changes a synthetic probe. No historical repair patch or
real model is used. These tests do not demonstrate a new real-Case repair.

This version remains experimental until the original24 official regression meets
the 0.1.3+LongCat baseline (at least14/24 builds passed), with each previously
passing Case compared and every regression explained. Functional/ABI quality is
reviewed separately. No baseline replacement, superiority or readiness is claimed.

This version allows one guarded edit-argument correction when a rejected edit
reaches the stagnation boundary. Only edit tools and finish are available in
that extra response. Repeated schema errors or new reads cannot extend it;
the existing round limit, hash guards and deadlines still take priority.
For applied Debian quilt trees, upstream edits belong in the applied source;
the development exporter records the additional patch and verifies its unpack.
The host also flags existing enabled CMake feature subdirectories newly hidden
behind dependency_FOUND conditions; keeping an option ON must not silently skip
the requested feature. Build success alone does not resolve that quality hold.
This ZIP has no Hosted Smoke qualification. The current evaluation scope is
personal configured LongCat development only; official interfaces are tested offline.

Official hosted execution reads BB_MODEL_BASE_URL, BB_MODEL_NAME and
BB_MODEL_TOKEN_FILE under the matrix model-access v0.1 protocol. It uses
non-streaming Chat Completions, preserves assistant tool calls and result IDs,
and retains the same guarded single repair controller. Partial injected
configuration fails. Competition mode also fails when all three settings are
absent; it never falls back to a personal provider. Hosted calls
have no automatic retry or invented CNY fee, and traces omit credentials and
request/response bodies. Model failures exit nonzero and are not completed.
0.2.5 passed actual new Hosted Smoke1/1, including official model access and
independent final repair. That result applies only to its immutable ZIP.
0.2.6's separate failed receipt remains historical; no qualification transfers
to later ZIPs.

0.2.6 accepts the development host's functional_check_failed feedback as a real
candidate-bound failure with its target log. A failed target check is not a
successful repair. The host separately rejects stale final source exports whose
candidate identity differs from the final edited tree; it must not bundle an old
source package after new edits. Historical failures and correction receipts remain.

0.2.4's actual Hosted Smoke failed before model access because the official rc.4
workspace provides input/task.json, while the development adapter required
input/case.json. 0.2.5 supports both layouts. For Starter Kit tasks it reads the
worktree manifest's declared target, recipe and patch policy; source architecture
stays unspecified when absent. It does not infer a migration or hardcode an
Example Case repair. Frozen manifest/config/dependencies cannot be edited.
Actual provider/repair qualification must be rerun for this new ZIP.

The default entrypoint budget follows Hosted Smoke:1200 seconds for initialization,
model and tools, with each model call capped at600 seconds and the remaining Agent
time. Linux SIGALRM/ITIMER_REAL cancels the absolute wall-clock deadline, including
dripping socket responses; a socket inactivity timeout alone is insufficient.
Initialization and tool time count from the first Python entrypoint statement.
Interpreter startup and final timing-file write/exit are outside the recorded
application clock and remain subject to the platform's own process timer.
Other evaluation budgets must be explicit: `python -m src.main --run-config FILE`.
FILE is JSON with `mode` (competition or development), `agent_timeout_seconds`
and `model_timeout_seconds` (positive, at most600). No unannounced platform
environment variables are assumed. Cancellation is required; unsupported platforms
or non-main-thread entry fail rather than silently lose this protection.
The factory accepts optional `deadline` and explicit `mode='development'` for
personal Provider use. Hosted accounting remains separate from the CNY ledger.
Repeated tool IDs, unknown tools, malformed arguments, missing/duplicate results
and incomplete replies fail before tool execution. A fatal model failure forbids
another request from that provider instance. Already applied edits remain auditable.

Feedback is scoped to both candidate and environment. Historical logs remain
available without overwriting the requested environment's current status.
New factual reads may continue within the fixed total round and time limits.
The host rejects repeated unchanged validation without a new explicit experiment,
rechecks cached evidence bytes and packages the already-built DSC directly.

Guarded local `apply_edits` changes small spans in large existing UTF8 files.
Every old_text matches uniquely in the original current hash. Ambiguous, stale
or overlapping edits fail without writes. Whole-file editing, path/mode guards
and atomic replacement remain. This is a method change from the original
full-file baseline, not a claim of original-method reproduction.

Locked-local development explicitly selects host candidate review and final-DSC
export/build feedback. Source fallback is never a verified candidate repair.

`EVIDENT_BUDGET_LIMIT_CNY` selects an already-authorized persistent ledger limit
(legacy default30); it does not create authorization. DeepSeek prices may be
configured through `DEEPSEEK_INPUT_CNY_PER_M`, `DEEPSEEK_CACHED_INPUT_CNY_PER_M`
and `DEEPSEEK_OUTPUT_CNY_PER_M`. Provider/IncompleteResponse class identities are
preserved. Peak defaults remain2/0.04/8. Truncation recovery can request local
edits instead of repeatedly asking for a large whole file.

Independent Debian competition adaptation of zcyyc/EvidenT, upstream commit
5eb128f95159edd91aa86ec0c02c7828f03b70ac (MIT; license in src/LICENSE).
Preserves a single iterative repair loop, four evidence slots and full-file edits.
The existing repository Agent and Hello example are separate implementations.

Python3.11 standard library only; entrypoint `python -m src.main`.
Reads BB_WORKSPACE/input; edits BB_WORKSPACE/work/repo; writes output including
agent-result.json, case-result.json and candidate-bound evidence/trajectory.
Only explicit development mode without injected hosted settings can supply DEEPSEEK_API_KEY.
Its separate, explicitly configured Responses profile remains deepseek-flash,
reasoning effort none, with the persistent metered personal ledger. This private
development endpoint is not the organizer's hosted model interface.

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

A Responses max_output_tokens interruption is metered and retried once as a fresh
complete response at the same output limit. Partial tool calls are never executed
or appended to the conversation. Every transport attempt reserves budget first;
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
No ready claim: official bb ready has not been executed.

Version0.2.7 preserves allowlisted hosted failure codes through audit and the
final Agent receipt. HTTP failures retain status; missing usage remains fatal.
No response body, credentials, retries or personal fallback are added.
This diagnostic correction does not establish the unknown cause of the0.2.6
website failure. Each changed ZIP requires its own Hosted Smoke qualification.
Version0.2.8 also exposes the sanitized numeric HTTP status in the platform-visible
Agent result message. It does not log response bodies or retry a failed call.
Version0.2.9 preserves the original validated assistant message across tool
turns, including optional reasoning_content. It does not enable thinking or
change the injected model alias. Tool validation and incomplete-usage guards
remain mandatory; malformed continuation fields fail before tool execution.
