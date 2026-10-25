from __future__ import annotations

import os
from pathlib import Path

from .case_loader import Workspace
from .common import AgentError, Budget, write_json
from .dev_driver import UnavailableProvider
from .llm_client import ModelConfig, OnlineProvider
from .repair_controller import RunLog, run


def main() -> int:
    """Run the protocol entrypoint with an explicitly configured model provider."""
    try:
        workspace = Workspace.load(Path(os.environ.get("BB_WORKSPACE", "/workspace")), development=False)
        output = workspace.output_run()
        secret = os.environ.get("BB_DEV_MODEL_API_KEY", "")
        logger = RunLog(output, secret)
        budget = Budget()
        try:
            config = ModelConfig.from_env()
            provider = OnlineProvider(config, budget, logger.event)
        except AgentError as exc:
            provider = UnavailableProvider(str(exc))
        report = run(workspace, "repair", provider, budget, logger)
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
