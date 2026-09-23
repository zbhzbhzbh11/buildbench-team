from __future__ import annotations

import os
from pathlib import Path

from .case_loader import Workspace
from .common import AgentError, Budget, write_json
from .dev_driver import UnavailableProvider
from .llm_client import ModelConfig, OnlineProvider
from .repair_controller import RunLog, run


def main() -> int:
    """Run evidence-driven repair using explicitly configured runtime transport."""
    secret = os.environ.get("BB_RUNTIME_MODEL_API_KEY", "").strip()
    try:
        workspace = Workspace.load(Path(os.environ.get("BB_WORKSPACE", "/workspace")), development=False)
        output = workspace.output_run()
        logger = RunLog(output, secret)
        budget = Budget.from_env("BB_RUNTIME_")
        try:
            provider = OnlineProvider(ModelConfig.from_runtime_env(), budget, logger.event)
        except AgentError as exc:
            provider = UnavailableProvider(str(exc))
        report = run(workspace, "repair", provider, budget, logger)
        message = logger.clean(report["stop_reason"] + "; target validation not run")
        write_json(workspace.root / "output" / "agent-result.json", {
            "schema_version": "0.1", "status": "completed", "message": message,
            "modified_paths": report["modified_paths"]})
        print(logger.clean(f"{report['outcome']}: {message}"))
        return 0
    except AgentError as exc:
        print(str(exc).replace(secret, "[REDACTED]") if secret else str(exc))
        return 1
    except Exception:
        print("Agent input or execution error; no repair claimed")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
