from __future__ import annotations

import argparse
import os
from pathlib import Path

from .case_loader import Workspace, prepare
from .common import AgentError, Budget, strict_json, write_json
from .llm_client import ModelConfig, ModelRequest, OnlineProvider
from .repair_controller import RunLog, run


class UnavailableProvider:
    def __init__(self, reason):
        self.reason = reason

    def complete(self, request):
        raise AgentError(self.reason)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Development-only public-case repair agent")
    parser.add_argument("--phase", choices=["prepare", "evidence", "ping", "diagnose", "edit", "repair"], required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--log", type=Path)
    parser.add_argument("--case-json", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--repair-state", type=Path, help="explicit development-only bound state")
    args = parser.parse_args(argv)
    output = None
    try:
        if args.dry_run and args.phase != "edit":
            raise AgentError("--dry-run is only valid with --phase edit; edit is always preview-only")
        if args.phase == "prepare":
            if args.repair_state:
                raise AgentError("--repair-state is used after prepare, not during prepare")
            if not args.source or not args.log:
                raise AgentError("prepare requires --source and --log")
            workspace = prepare(args.source, args.log, args.workspace, args.case_json)
            print(f"Development workspace prepared: {workspace.root}")
            return 0
        if args.source or args.log or args.case_json:
            raise AgentError("Source/log/metadata options are only used during prepare")
        workspace = Workspace.load(args.workspace)
        if args.repair_state:
            from .repair_state import validate
            if args.repair_state.stat().st_size > 1024 * 1024:
                raise AgentError("Repair state too large")
            workspace.repair_state = validate(strict_json(args.repair_state.read_text(encoding="utf-8")))
        output = workspace.output_run()
        logger = RunLog(output, os.environ.get("BB_DEV_MODEL_API_KEY", ""))
        budget = Budget.from_env("BB_DEV_")
        provider = None
        if args.phase != "evidence":
            try:
                config = ModelConfig.from_env()
                provider = OnlineProvider(config, budget, logger.event)
            except AgentError as exc:
                provider = UnavailableProvider(str(exc))
        if args.phase == "ping":
            response = provider.complete(ModelRequest('Return only JSON: {"ok": true}.', {"purpose": "connectivity only; no case content"}))
            if response.data != {"ok": True}:
                raise AgentError("Connectivity response did not match expected JSON")
            logger.save("connectivity.json", {"status": "passed", "model": response.model,
                                             "input_tokens": response.input_tokens, "output_tokens": response.output_tokens,
                                             "request_id": response.request_id})
            print(f"Connectivity passed: {output}")
            return 0
        report = run(workspace, args.phase, provider, budget, logger)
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
