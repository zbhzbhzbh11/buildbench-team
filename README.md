# Build-Bench Challenge · Xidian Gouzhi (西电构智)

Our agent repairs software packages that fail to build when moved between AMD64, ARM64, and RISC-V. It receives the failed build log and the package source tree, then submits edits without running a build. After the agent exits, the organizers apply the patch to a clean source tree, rebuild the package on the target architecture, and check the resulting artifacts.

Our team **placed 10th with 223 of 482 weighted points**. The frozen agent passed **105 of 200 cases (52.5%)**, including **5 of the 15 hard cases**, with successful repairs in all six migration directions. [Official leaderboard](https://matrix.cstcloud.cn/build-bench/leaderboard.html)

[Browse the frozen agent](agents/frozen-agent/) · [Download the submitted ZIP](artifacts/my-agent-0.6.1-diag.1.zip?raw=1)

## How the agent repairs a package

[![Figure 1. The repair controller ranks build diagnostics, executes the LLM's tool calls, checks edits against visible source, and reserves tokens to finish. The organizer verifies the patch after the agent exits.](docs/figures/repair-agent.png)](docs/figures/repair-agent.pdf)

*Figure 1 from our competition paper. Select the figure to open the vector PDF.*

1. **Find where to edit.** The repair controller ranks log messages by their content and build stage and returns excerpts around up to three distinct diagnostics. The large language model (LLM) uses each tool result to choose the next file, symbol, or build rule to inspect. The controller executes the tool calls.
2. **Check the proposed replacement.** Before writing a local edit, the agent checks that the file's SHA-256 digest matches the inspected version, the text to replace occurs exactly once, and the matching passage still appears in the LLM's current input. If shortening the history removes that passage, the LLM must read it again.
3. **Reserve enough tokens to finish.** Before another repair step, the controller checks whether the remaining budget covers both the next repair request and a final request that lets the LLM end the run. If necessary, it tries shorter histories and rechecks which source passages remain visible. If none fits both requests, it allows only the final request.

## Official evaluation

Table I of our paper reports the organizers' final case verdicts, including revalidations. An accepted easy, medium, or hard case earns one, three, or five points, respectively.

| Migration | Cases passed / evaluated | Pass rate | Weighted points |
| --- | ---: | ---: | ---: |
| AMD64 → ARM64 | 23 / 50 | 46.0% | 41 / 106 |
| AMD64 → RISC-V | 26 / 41 | 63.4% | 50 / 85 |
| ARM64 → AMD64 | 16 / 31 | 51.6% | 38 / 89 |
| ARM64 → RISC-V | 24 / 42 | 57.1% | 48 / 98 |
| RISC-V → AMD64 | 9 / 19 | 47.4% | 27 / 57 |
| RISC-V → ARM64 | 7 / 17 | 41.2% | 19 / 47 |
| **Overall** | **105 / 200** | **52.5%** | **223 / 482** |

By difficulty, the agent passed **51 of 74 easy**, **49 of 111 medium**, and **5 of 15 hard** cases. The five hard cases spanned four packages. [Official results data](https://matrix.cstcloud.cn/build-bench/leaderboard-results.json?v=20261125-1)

## Two cases from the paper

- **`uhub` — tracing a compiler error to a shared header.** In a local ARM64-to-RISC-V run, the compiler stopped at `CPUINFO` in `src/core/commands.c`. The LLM followed the macro to `src/system.h`, where the RISC-V definition was missing. The agent edited the header. An independent clean rebuild produced two programs and nine plugins, all with RISC-V ELF headers.
- **`xsimd` — deciding whether another repair step fits.** In an offline replay of request 10, the original history put the combined reservation 25,451 tokens over budget. A shorter history reduced it by 39,650 tokens, leaving 14,199 tokens to spare. The replay stopped before the next model call, so it establishes that both requests fit the budget.

## Frozen artifact

| Item | Value |
| --- | --- |
| Agent | `my-agent 0.6.1+diag.1` |
| Managed runtime | Python 3.11, launched with `python -m src.release_061` from the agent package root. [Manifest](agents/frozen-agent/agent.yaml) |
| Build-Bench submission ID | `20261106T131548Z-d933fc5f` |
| Official evaluation ID | `FE-20261111T121035Z-bdb27107` |
| Submitted ZIP SHA-256 | `68ebc97972e40b67c882c2e24822793502c338448c0eede347176461735923a7` |

Our competition paper is titled *LLM Agent-Driven Cross-Architecture Package Repair through Evidence-Checked Source Edits and Joint Token Budgeting*.

## Earlier versions and examples

- [EvidenT 0.1.21](agents/evident-buildbench/README.md) is an earlier development version. Its [integration notes](docs/evident-buildbench/integrated-0.1.21.md) describe the local runner, result summaries, and validation scope.
- [my-agent 0.3.0](agent/README.md) is the earlier general-purpose repair baseline.
- [hello-agent](examples/hello-agent/) is the starter-kit example used to check packaging and hosted execution. Its [smoke-test record](docs/hello-smoke-test.md) documents the demonstration run.
