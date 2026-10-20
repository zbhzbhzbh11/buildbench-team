# EvidenT Build-Bench 0.1.8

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

In personal development mode, a Responses max_output_tokens interruption is metered and retried once as a fresh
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
Official Hosted Smoke qualification must be checked against the exact uploaded
ZIP; offline tests or historical versions do not establish this version's readiness.
