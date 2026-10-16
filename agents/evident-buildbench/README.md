# EvidenT Build-Bench 0.1.4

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
