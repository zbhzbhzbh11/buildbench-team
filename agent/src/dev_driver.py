from __future__ import annotations

import argparse
import os
from pathlib import Path

from .case_loader import Workspace, prepare
from .common import AgentError, Budget, write_json
from .llm_client import ModelConfig, ModelRequest, OnlineProvider
from .repair_controller import RunLog, run


class UnavailableProvider:
    def __init__(self, reason):
        self.reason = reason

    def complete(self, request):
        raise AgentError(self.reason)


def development_budget_from_env() -> Budget:
    """Load bounded, development-only budget overrides from the environment."""
    fields = {
        "seconds": ("BB_DEV_RUN_TIMEOUT_S", 600.0, 60.0, 3600.0, float),
        "max_calls": ("BB_DEV_MODEL_MAX_CALLS", 10, 1, 50, int),
        "max_tools": ("BB_DEV_TOOL_MAX_CALLS", 40, 1, 200, int),
        "token_limit": ("BB_DEV_MODEL_TOKEN_BUDGET", 80000, 10000, 1000000, int),
    }
    values = {}
    for field, (name, default, minimum, maximum, parser) in fields.items():
        raw = os.environ.get(name)
        try:
            value = default if raw is None else parser(raw)
        except ValueError as exc:
            raise AgentError(f"{name} must be a number") from exc
        if not minimum <= value <= maximum:
            raise AgentError(f"{name} must be between {minimum:g} and {maximum:g}")
        values[field] = value
    return Budget(**values)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Development-only public-case repair agent")
    parser.add_argument("--phase", choices=["prepare", "evidence", "ping", "diagnose", "edit", "repair"], required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--log", type=Path)
    parser.add_argument("--case-json", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    output = None
    try:
        if args.dry_run and args.phase != "edit":
            raise AgentError("--dry-run is only valid with --phase edit; edit is always preview-only")
        if args.phase == "prepare":
            if not args.source or not args.log:
                raise AgentError("prepare requires --source and --log")
            workspace = prepare(args.source, args.log, args.workspace, args.case_json)
            print(f"Development workspace prepared: {workspace.root}")
            return 0
        if args.source or args.log or args.case_json:
            raise AgentError("Source/log/metadata options are only used during prepare")
        workspace = Workspace.load(args.workspace)
        output = workspace.output_run()
        logger = RunLog(output, os.environ.get("BB_DEV_MODEL_API_KEY", ""))
        budget = development_budget_from_env()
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
