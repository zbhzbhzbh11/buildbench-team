from __future__ import annotations

import os
from pathlib import Path

from .case_loader import Workspace
from .common import AgentError, Budget, write_json
from .dev_driver import UnavailableProvider
from .repair_controller import RunLog, run


def main() -> int:
    """Protocol entrypoint; never silently turn on the development network adapter."""
    try:
        workspace = Workspace.load(Path(os.environ.get("BB_WORKSPACE", "/workspace")), development=False)
        output = workspace.output_run()
        logger = RunLog(output)
        provider = UnavailableProvider("Competition model provider is not configured; use dev_driver for online development")
        report = run(workspace, "diagnose", provider, Budget(), logger)
        write_json(workspace.root / "output" / "agent-result.json", {
            "schema_version": "0.1", "status": "completed", "message": report["stop_reason"],
            "modified_paths": report["modified_paths"]})
        print(report["stop_reason"])
        return 0
    except AgentError as exc:
        print(str(exc))
        return 1
    except Exception:
        print("Agent input or execution error; no repair claimed")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
