from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path


class AgentError(Exception):
    """Messages must be safe to persist; never pass raw HTTP errors here."""


class BudgetError(AgentError):
    pass


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def json_bytes(data: object) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def strict_json(text: str) -> object:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise AgentError("Duplicate JSON key")
            result[key] = value
        return result

    def constant(_):
        raise AgentError("Non-finite JSON number")

    try:
        return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)
    except (ValueError, RecursionError) as exc:
        raise AgentError("Invalid JSON document") from exc


def atomic_write(path: Path, data: bytes, mode: int = 0o600) -> None:
    """Caller owns a checked directory; replace never follows a destination symlink."""
    fd, name = tempfile.mkstemp(prefix=".agent-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(name, mode)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def write_json(path: Path, data: object) -> None:
    atomic_write(path, json_bytes(data))


@dataclass
class Budget:
    seconds: float = 600
    max_calls: int = 10
    max_tools: int = 40
    token_limit: int = 80000
    calls: int = 0
    tools: int = 0
    charged_tokens: int = 0
    started: float = field(default_factory=time.monotonic)

    @classmethod
    def from_env(cls, prefix: str) -> "Budget":
        specs = {
            "seconds": ("RUN_TIMEOUT_S", 600, 30, 3600),
            "max_calls": ("MODEL_MAX_CALLS", 10, 1, 50),
            "max_tools": ("TOOL_MAX_CALLS", 40, 1, 500),
            "token_limit": ("MODEL_TOKEN_BUDGET", 80000, 1000, 2000000),
        }
        values = {}
        for field_name, (suffix, default, minimum, maximum) in specs.items():
            raw = os.environ.get(prefix + suffix, str(default))
            try:
                value = int(raw)
            except ValueError as exc:
                raise AgentError(f"Invalid {prefix} budget configuration") from exc
            if not minimum <= value <= maximum:
                raise AgentError(f"Invalid {prefix} budget configuration")
            values[field_name] = value
        return cls(**values)

    def remaining(self) -> float:
        return self.seconds - (time.monotonic() - self.started) - 10

    def check(self) -> None:
        if self.remaining() <= 0:
            raise BudgetError("time_budget_exhausted")

    def reserve(self, input_bytes: int, output_tokens: int) -> None:
        self.check()
        # Conservative byte-based reservation, not a claimed exact tokenizer count.
        reserve = input_bytes + output_tokens + 512
        if self.calls >= self.max_calls or self.charged_tokens + reserve > self.token_limit:
            raise BudgetError("model_budget_exhausted")
        self.calls += 1
        self.charged_tokens += reserve

    def tool(self) -> None:
        self.check()
        if self.tools >= self.max_tools:
            raise BudgetError("tool_budget_exhausted")
        self.tools += 1
