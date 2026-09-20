# Build-Bench Team Agent

This directory contains the team's Build-Bench Repair Agent, bootstrapped from
the official Starter Kit v0.1.0-rc.2 managed-Python template.

The Agent reads task metadata and the initial failure log from
`/workspace/input`, modifies only `/workspace/work/repo`, and writes
`/workspace/output/agent-result.json`.

The current implementation is an interface baseline for the bundled `hello`
Example Case. It does not use an LLM and is not a competition-ready Agent.

From the Starter Kit root, run:

```bash
./bb check --agent /path/to/buildbench-team/agent
./bb test --agent /path/to/buildbench-team/agent
./bb ready --agent /path/to/buildbench-team/agent --json
```
