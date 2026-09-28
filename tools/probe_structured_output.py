"""Probe the existing model gateway without printing credentials or model content.

This is a developer-only capability check, not an Agent runtime dependency.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from src.llm_client import ModelConfig
from src.common import AgentError
from src.prompts import STRICT_SCHEMA, validate


def main() -> int:
    config = ModelConfig.from_env()
    body = {"model": config.model, "messages": [
        {"role": "system", "content": "Return one complete JSON object matching the supplied schema."},
        {"role": "user", "content": "Return a diagnosis response for a probe. Use E1 as evidence ID, no hypotheses, requests, edits, checks or gaps. Set stop_class unknown and expected_change empty."}],
        "stream": False, config.token_field: 1000,
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": "repair_response", "strict": True, "schema": STRICT_SCHEMA}}}
    request = urllib.request.Request(config.base_url.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + config.api_key})
    try:
        with urllib.request.urlopen(request, timeout=min(config.timeout, 30)) as response:
            envelope = json.load(response)
        choice = envelope["choices"][0]
        value = json.loads(choice["message"]["content"])
        validate(value)
        supported = choice.get("finish_reason") == "stop" and type(value) is dict and value.get("action") == "diagnosis"
        print(json.dumps({"strict_schema_supported": supported, "transport": "chat/completions"}))
        return 0 if supported else 2
    except urllib.error.HTTPError as exc:
        print(json.dumps({"strict_schema_supported": False, "http_status": exc.code}))
        exc.close()
        return 2
    except (OSError, ValueError, KeyError, IndexError, TypeError, AgentError):
        print(json.dumps({"strict_schema_supported": None, "reason": "transport_or_response_unavailable"}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
