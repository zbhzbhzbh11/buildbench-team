from __future__ import annotations

import argparse
import os
from pathlib import Path

from .case_loader import Workspace
from .common import AgentError, write_json
from .dev_driver import UnavailableProvider, development_budget_from_env
from .llm_client import ModelConfig, ModelRequest, OnlineProvider
from .repair_controller import RunLog, run


def main(argv=None) -> int:
    """Run a network-enabled, development-only repair inside an isolated container."""
    parser = argparse.ArgumentParser(description="Networked Docker development driver; not official ready")
    parser.add_argument("--phase", choices=["ping", "diagnose", "edit", "repair"], default="repair")
    parser.add_argument("--workspace", type=Path, default=Path("/workspace"))
    args = parser.parse_args(argv)
    output = None
    try:
        if os.environ.get("BB_DEV_NETWORKED_CONTAINER") != "1":
            raise AgentError("Set BB_DEV_NETWORKED_CONTAINER=1 for this development-only entrypoint")
        workspace = Workspace.load(args.workspace, development=False)
        output = workspace.output_run()
        secret = os.environ.get("BB_DEV_MODEL_API_KEY", "")
        logger = RunLog(output, secret)
        budget = development_budget_from_env()
        try:
            provider = OnlineProvider(ModelConfig.from_env(), budget, logger.event)
        except AgentError as exc:
            provider = UnavailableProvider(str(exc))
        if args.phase == "ping":
            response = provider.complete(ModelRequest(
                'Return only JSON: {"ok": true}.',
                {"purpose": "networked container connectivity only; no case content"},
            ))
            if response.data != {"ok": True}:
                raise AgentError("Connectivity response did not match expected JSON")
            logger.save("connectivity.json", {
                "status": "passed",
                "mode": "development_networked_container",
                "model": response.model,
                "input_tokens": response.input_tokens,
                "output_tokens": response.output_tokens,
                "request_id": response.request_id,
            })
            write_json(workspace.root / "output" / "agent-result.json", {
                "schema_version": "0.1",
                "status": "completed",
                "message": "Networked development container connectivity passed",
                "modified_paths": [],
            })
            print(f"Connectivity passed: {output}")
            return 0
        report = run(workspace, args.phase, provider, budget, logger,
                     report_mode="development_networked_container")
        write_json(workspace.root / "output" / "agent-result.json", {
            "schema_version": "0.1",
            "status": "completed",
            "message": report["stop_reason"] + "; development-only networked Docker run",
            "modified_paths": report["modified_paths"],
        })
        print(f"{report['outcome']}: {output}")
        return 2 if report["outcome"] == "blocked" else 0
    except (AgentError, OSError) as exc:
        reason = str(exc) if isinstance(exc, AgentError) else "Filesystem operation failed"
        secret = os.environ.get("BB_DEV_MODEL_API_KEY", "")
        if secret:
            reason = reason.replace(secret, "[REDACTED]")
        if output:
            write_json(output / "error.json", {"status": "error", "reason": reason})
        print(reason)
        return 2
    except Exception:
        if output:
            write_json(output / "error.json", {"status": "error", "reason": "Internal agent error"})
        print("Internal agent error; no success claimed")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
