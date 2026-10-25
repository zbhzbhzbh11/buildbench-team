# Baseline official model adaptation

User-approved scope: branch from `476e647f5a51377b109875bf5bcf19a3432e94ea`, selectively reuse the existing official adapter, retain the native repair loop and existing capabilities. User explicitly requested planning followed by execution without another approval gate.

## Approach

Add a Chat Completions boundary adapter selected by injected official settings. Preserve internal Responses-style items and tools so controller, editing, feedback, prompt, architecture support, runtime supervision and private providers retain their behavior. Reuse the earliest self-contained official adapter from the existing development history; avoid the newer investigation and layered-evidence features. Whole-branch replacement was rejected because it changes repair behavior beyond interface adaptation.

Official selection takes priority over personal settings. Incomplete official configuration fails closed. Use task token, injected model alias, store=false, n=1, max_completion_tokens<=32768, <=16MiB body, no automatic retries or same-Case concurrency. Non-streaming responses must have valid finish reason, tool pairing and usage before tools execute. No in-run official build client. Keep the 1200/1140/1190 second runtime policy and the existing 16000 token/180 second conservative request defaults.

Official usage is unpriced; never apply provider-specific prices. Diagnostics expose safe stages/codes and redact credentials. Existing provider flows retain their pricing, configuration and retry policies. Do not promise unchanged real repair rate from offline tests alone.

## Acceptance

Original Agent suite has no additional failures; unchanged repair/controller/tool modules are byte-identical to baseline. New adapter tests cover configuration, wire format, history, usage, refusal/truncation, HTTP failure, payload limits and no retries/concurrency. Exercise actual `python -m src.main` from the deliverable layout with synthetic HTTP replies. Run current rc.5 checks/package against a whitelist staging directory, record ZIP hash and version. Upload this exact ZIP and run Hosted Smoke if an authenticated official session is available; record both official-call qualification and independent repair validation. Never confirm the irreversible final competition version as part of this task.

Evidence: `D:/Build-Bench 挑战赛（ICSE 2027）/文档/baseline官方接口核查-20261025/核查结论.txt`; current official rc.5 ZIP SHA256 `1bd384afbf39f467a8a5820a38e98ce9fbf499f06fdd6c940e166fd994dcfb56`.

## Hosted input correction (2026-10-26)

Actual rc.5 Runner supplies input/task.json and a complete Case envelope at work/repo. Retain legacy case.json precedence/normalization, add safe task schema/path/ID checks, and leave omitted architecture unspecified. For task input only, append format/worktree guidance at the official model boundary and install a Files subclass limiting the existing shared write commit point to input/. Reads of manifest/config remain available. This minimal contract correction does not change the native loop, original prompt file, legacy editor, runtime or feedback behavior. The initial .1 failed run is retained as evidence rather than described as model or repair validation.
