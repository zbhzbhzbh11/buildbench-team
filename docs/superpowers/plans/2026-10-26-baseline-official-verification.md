# Official adaptation verification

## Identity

- Baseline branch: `evident-baseline-local-20261022`, commit `476e647f5a51377b109875bf5bcf19a3432e94ea`.
- Adaptation branch: `evident-baseline-official-20261025`.
- Final source commit: `a90dcee27f105a5cb75fc7c0f164a1b41a6b5e96`.
- Agent: `evident-buildbench`, version `0.1.5-official.2`, entry `python -m src.main`.
- ZIP SHA256: `bfa353ecaacb535e6fba20d6c6ecdabc31ef2f2c067898974165c061ef9fe53c`, 45776 bytes.
- ZIP: `D:/Build-Bench 挑战赛（ICSE 2027）/文档/baseline官方接口核查-20261025/release-0.1.5-official.2-final/agent-submission.zip`.

## Changes and preservation

Added official Chat transport/configuration/history/usage conversion, terminal malformed-response handling, metadata-only wire diagnostics and safe startup codes. Official settings take precedence over private provider settings. Private provider implementations remain unchanged after the three-line dispatch insertion.

Added official `task.json` input compatibility with legacy `case.json` precedence retained. Task mode adds accurate Case-envelope/package-format context at the model boundary and restricts the native editor's common save point to `input/`, while retaining metadata reads. No case-specific repair or pre-generated patch was introduced.

The original controller, prompt file, managed feedback, native editor, runtime budget/supervisor and budget ledger are unchanged. Twelve pre-existing source files remain identical by Git blob identity. Other existing worktrees and the baseline branch were not switched or reset. Independent reviews found two material boundary issues (invalid falsy tool_calls and unenforced task write prefix); both were reproduced with failing regressions and fixed before final upload.

## Local evidence

- Linux original baseline: 147 tests, OK.
- Linux final adaptation: 189 tests, OK (`final2-reviewed-linux.log`).
- Windows original: 147 tests, 14 failures, 12 POSIX skips.
- Windows final: 189 tests, exactly the same 14 failures, 13 POSIX skips; no new failures (`final2-reviewed-windows.log`, final release `windows-comparison.json`). Windows failures are not reported as passing.
- Final ZIP extracted acceptance: 8 official-entry tests + 15 task-input tests, OK (`package-entry.log`).
- Current official rc.5 checker: valid, 20 files, 124556 bytes. Official deterministic package module produced the ZIP above.
- `bb` shell wrapper could not run because local Docker was unavailable. Ran unchanged `runner.check_agent` and `runner.package_agent` directly; did not modify the Starter Kit, claim `bb ready`, or run real package builds locally.

Evidence directory: `D:/Build-Bench 挑战赛（ICSE 2027）/文档/baseline官方接口核查-20261025/`.

## Hosted evidence

- First .1 submission `20261025T155537Z-77d953ff`, ZIP `93c157b503b69951d5a0c4ba7a96818ce4315c030ac061ad65bf80152aee3b5c`: failed at workspace initialization before model access. Root cause was missing task.json/Case-envelope adaptation. Failed ZIP and local evidence retained.
- Final .2 submission `20261025T160752Z-774cda52`: uploaded exact final ZIP; platform static checks passed, displayed SHA prefix `bfa353ecaacb` matches local artifact.
- Official model access and Agent execution passed. Platform Agent result is completed and modified `input/buildbench-hello.spec`; downloaded as `hosted-agent-result.json` in final release directory.
- Overall current Hosted Smoke: PASSED, 1/1. Official model access, Agent execution and independent final repair validation all passed. Run suffix `6518d2446242`; platform reported `Final validation succeeded`, `hello succeeded`, `Passed: 1/1`. Final logs, screenshot and status snapshot are saved in the final release directory.
- Final competition version confirmation remains untouched. Hosted Smoke does not establish hidden-set repair rate.
