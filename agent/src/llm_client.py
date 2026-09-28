from __future__ import annotations

import json
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Protocol

from .common import AgentError, Budget, digest, json_bytes, strict_json
from .prompts import STRICT_SCHEMA


@dataclass(frozen=True)
class ModelRequest:
    system_prompt: str
    data: dict


@dataclass(frozen=True)
class ModelResponse:
    data: dict
    model: str
    request_id: str | None
    input_tokens: int | None
    output_tokens: int | None


class ModelProvider(Protocol):
    def complete(self, request: ModelRequest) -> ModelResponse: ...


class ModelFormatError(AgentError):
    """Recoverable invalid model content, without persisting its raw text."""

    def __init__(self, category: str):
        self.category = category
        super().__init__(f"Model content is not valid JSON: {category}")

    def feedback(self):
        if self.category == "multiple_json_objects":
            return {"category": "json_multiple_objects", "path": "response",
                    "expected": ("Return exactly one complete JSON object. Choose one action "
                                 "(inspect, diagnosis, or edit_plan) and discard all other candidate "
                                 "objects; do not concatenate responses."),
                    "detail": self.category}
        return {"category": "json_type" if self.category == "top_level_type" else "json_syntax",
                "path": "response",
                "expected": "one complete JSON object with no Markdown, duplicate keys or non-finite numbers",
                "detail": self.category}


@dataclass(frozen=True)
class ModelConfig:
    base_url: str
    model: str
    api_key: str = field(repr=False)
    timeout: int = 60
    max_output: int = 4000
    token_field: str = "max_completion_tokens"
    json_mode: bool = True
    structured_output: bool = False

    @classmethod
    def from_env(cls):
        return cls._from_env("BB_DEV_")

    @classmethod
    def from_runtime_env(cls):
        """Load project-defined runtime transport without reusing development credentials."""
        return cls._from_env("BB_RUNTIME_")

    @classmethod
    def _from_env(cls, prefix):
        if os.environ.get(prefix + "ALLOW_NETWORK") != "1":
            raise AgentError(f"Set {prefix}ALLOW_NETWORK=1 only in an authorized model runtime")
        if os.environ.get(prefix + "MODEL_PROVIDER", "openai-compatible") != "openai-compatible":
            raise AgentError("Only openai-compatible provider is implemented")
        values = [os.environ.get(k, "").strip() for k in
                  (prefix + "MODEL_BASE_URL", prefix + "MODEL_NAME", prefix + "MODEL_API_KEY")]
        if not all(values):
            raise AgentError(f"Set {prefix}MODEL_BASE_URL, {prefix}MODEL_NAME and {prefix}MODEL_API_KEY")
        try:
            config = cls(*values, timeout=int(os.environ.get(prefix + "MODEL_TIMEOUT_S", "60")),
                         max_output=int(os.environ.get(prefix + "MODEL_MAX_OUTPUT", "4000")),
                         token_field=os.environ.get(prefix + "MODEL_TOKEN_FIELD", "max_completion_tokens"),
                         json_mode=os.environ.get(prefix + "MODEL_JSON_MODE", "1") == "1",
                         structured_output=os.environ.get(prefix + "MODEL_STRICT_SCHEMA", "0") == "1")
        except ValueError as exc:
            raise AgentError("Invalid numeric model configuration") from exc
        config.validate()
        return config

    def validate(self):
        try:
            url = urllib.parse.urlsplit(self.base_url)
            _ = url.port
        except ValueError as exc:
            raise AgentError("Invalid model URL") from exc
        local = url.hostname in {"127.0.0.1", "localhost", "::1"}
        if (not url.hostname or url.username or url.password or url.query or url.fragment
                or not (url.scheme == "https" or (url.scheme == "http" and local))):
            raise AgentError("Use HTTPS base URL without embedded credentials/query; HTTP is loopback-only")
        if not self.model or not self.api_key or any(c in self.api_key for c in "\r\n"):
            raise AgentError("Invalid model name or credential")
        if not 1 <= self.timeout <= 180 or not 128 <= self.max_output <= 16000:
            raise AgentError("Model timeout/output limit out of range")
        if self.token_field not in {"max_completion_tokens", "max_tokens"}:
            raise AgentError("Unsupported output-token parameter")
        if self.structured_output and not self.json_mode:
            raise AgentError("Strict schema requires JSON mode")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def json_failure_kind(text):
    """Classify without exporting the response text or repairing invalid JSON."""
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('duplicate_key')
            result[key] = value
        return result
    def constant(value):
        raise ValueError('non_finite_number')
    decoder = json.JSONDecoder(object_pairs_hook=pairs, parse_constant=constant)
    try:
        json.loads(text, object_pairs_hook=pairs, parse_constant=constant)
    except json.JSONDecodeError:
        # Classify only complete adjacent objects; never pick a candidate for the model.
        try:
            remainder = text.lstrip()
            objects = 0
            while remainder:
                value, end = decoder.raw_decode(remainder)
                if type(value) is not dict:
                    return 'syntax'
                objects += 1
                remainder = remainder[end:].lstrip()
            return 'multiple_json_objects' if objects > 1 else 'syntax'
        except (json.JSONDecodeError, ValueError, RecursionError):
            return 'syntax'
    except RecursionError:
        return 'depth_limit'
    except ValueError as exc:
        return str(exc) if str(exc) in {'duplicate_key', 'non_finite_number'} else 'syntax'
    return 'structure'


class OnlineProvider:
    def __init__(self, config: ModelConfig, budget: Budget, event=lambda **kw: None):
        config.validate()
        self.config, self.budget, self.event = config, budget, event
        self.opener = urllib.request.build_opener(NoRedirect())

    def complete(self, request: ModelRequest) -> ModelResponse:
        cfg = self.config
        user_text = json.dumps(request.data, ensure_ascii=False, allow_nan=False)
        if len(user_text.encode("utf-8")) > 40000:
            raise AgentError("Context exceeds 40 KiB; narrow the evidence")
        body = {"model": cfg.model, "messages": [
            {"role": "system", "content": request.system_prompt},
            {"role": "user", "content": user_text}],
            "stream": False, cfg.token_field: cfg.max_output}
        if cfg.structured_output:
            body["response_format"] = {"type": "json_schema",
                "json_schema": {"name": "repair_response", "strict": True, "schema": STRICT_SCHEMA}}
        elif cfg.json_mode:
            body["response_format"] = {"type": "json_object"}
        payload = json_bytes(body)
        url = cfg.base_url.rstrip("/") + "/chat/completions"
        for attempt in range(3):
            self.budget.reserve(len(payload), cfg.max_output)
            started = time.monotonic()
            req = urllib.request.Request(url, data=payload, method="POST", headers={
                "Content-Type": "application/json", "Authorization": "Bearer " + cfg.api_key})
            retry_after = 0
            stage, json_text, finish_reason, raw_size = 'envelope', '', None, 0
            try:
                with self.opener.open(req, timeout=min(cfg.timeout, self.budget.remaining())) as response:
                    raw = response.read(1024 * 1024 + 1)
                    raw_size = len(raw)
                    if len(raw) > 1024 * 1024:
                        raise AgentError("Model response exceeds 1 MiB")
                    json_text = raw.decode("utf-8")
                    envelope = strict_json(json_text)
                stage = 'content'
                if type(envelope) is dict and type(envelope.get('choices')) is list and envelope['choices']:
                    choice = envelope['choices'][0]
                    if type(choice) is dict:
                        finish_reason = choice.get('finish_reason')
                        message = choice.get('message')
                        if type(message) is dict and type(message.get('content')) is str:
                            json_text = message['content']
                result = self._parse(envelope)
            except urllib.error.HTTPError as exc:
                code = exc.code
                try:
                    retry_after = min(15, max(0, float(exc.headers.get("Retry-After", "0"))))
                except (ValueError, TypeError):
                    pass
                exc.close()
                self.event(event="model_http_error", status_code=code, attempt=attempt + 1)
                if code not in {429, 500, 502, 503, 504} or attempt == 2:
                    raise AgentError(f"Model HTTP {code}; check credentials/model/API configuration") from None
            except (TimeoutError, socket.timeout, urllib.error.URLError, OSError) as exc:
                self.event(event="model_network_error", attempt=attempt + 1,
                           error_type=type(exc).__name__)
                if attempt >= 1:
                    raise AgentError("Model connection failed or timed out") from None
            except AgentError as exc:
                category = json_failure_kind(json_text) if str(exc) in {'Invalid JSON document', 'Duplicate JSON key', 'Non-finite JSON number'} else (
                    'refusal' if str(exc) == 'Model refused the request' else
                    'incomplete_output' if str(exc) == 'Model output is incomplete or not a JSON completion' else 'structure')
                fields = {'stage': stage, 'category': category, 'response_bytes': raw_size,
                          'finish_reason': finish_reason if finish_reason in {'stop', 'length', 'content_filter', 'tool_calls'} else 'unknown',
                          'request_sha256': digest(payload)}
                if stage == 'content' and str(exc) in {'Invalid JSON document', 'Duplicate JSON key', 'Non-finite JSON number',
                                                       'Model content must be a JSON object'}:
                    self.event(event="model_invalid_json", attempt=attempt + 1, **fields)
                    raise ModelFormatError('top_level_type' if str(exc) == 'Model content must be a JSON object' else category) from None
                self.event(event='model_protocol_error', attempt=attempt + 1, **fields)
                raise
            except (UnicodeDecodeError, KeyError, TypeError, IndexError, ValueError, AttributeError):
                self.event(event='model_protocol_error', attempt=attempt + 1, stage=stage,
                           category='envelope_structure', response_bytes=raw_size, request_sha256=digest(payload))
                raise AgentError("Malformed model response envelope") from None
            else:
                self.event(event="model_response", request_sha256=digest(payload),
                           model=result.model, request_id=result.request_id,
                           input_tokens=result.input_tokens, output_tokens=result.output_tokens,
                           elapsed_seconds=round(time.monotonic() - started, 3))
                return result
            delay = max(retry_after, 1 + attempt)
            if self.budget.remaining() <= delay:
                raise AgentError("Insufficient time for model retry")
            time.sleep(delay)
        raise AgentError("Model retry limit reached")

    @staticmethod
    def _parse(envelope) -> ModelResponse:
        if not isinstance(envelope, dict):
            raise AgentError("Model envelope must be an object")
        choice = envelope["choices"][0]
        message = choice["message"]
        if message.get("refusal"):
            raise AgentError("Model refused the request")
        if choice.get("finish_reason") != "stop":
            raise AgentError("Model output is incomplete or not a JSON completion")
        content = message["content"]
        if not isinstance(content, str):
            raise AgentError("Model content must be JSON text")
        data = strict_json(content)
        if not isinstance(data, dict):
            raise AgentError("Model content must be a JSON object")
        usage = envelope.get("usage") or {}
        def count(name):
            value = usage.get(name)
            return value if type(value) is int and value >= 0 else None
        model = envelope.get("model")
        request_id = envelope.get("id")
        return ModelResponse(data, model if isinstance(model, str) else "unknown",
                             request_id if isinstance(request_id, str) else None,
                             count("prompt_tokens"), count("completion_tokens"))
