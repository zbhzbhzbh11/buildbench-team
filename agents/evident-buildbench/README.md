# EvidenT Build-Bench 0.2.1

Feedback is scoped to both candidate and environment. Historical logs remain
available without overwriting the requested environment's current status.
Different file reads add information but do not indefinitely reset stagnation.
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
Supply DEEPSEEK_API_KEY in runtime environment and explicitly enable external
model connectivity through competition policy. Endpoint/model are the configured
official DeepSeek Responses deepseek-flash, reasoning effort none.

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
