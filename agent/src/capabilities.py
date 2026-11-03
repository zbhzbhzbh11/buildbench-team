"""Explicit wire profiles, adapted from team FullFile source 57e04d777027.

Profiles describe implemented request shapes, not claimed live model validation.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit


PROVIDERS = ("openai", "deepseek", "longcat", "organizer")
HOSTED_TRANSPORT_TIMEOUT = 620


def endpoint(base, provider, protocol):
    if provider not in PROVIDERS or protocol not in ("responses", "chat_completions"):
        raise ValueError("unsupported_provider_or_protocol")
    try:
        url = urlsplit(base)
        _ = url.port
    except (ValueError, TypeError):
        raise ValueError("invalid_provider_url") from None
    if (not url.hostname or url.username or url.password or url.query or url.fragment or
        (url.scheme != "https" and not (url.scheme == "http" and (provider=='organizer' or url.hostname in ("localhost", "127.0.0.1", "::1"))))):
        raise ValueError("invalid_provider_url")
    path = url.path.rstrip("/")
    if provider=='organizer' and (protocol!='chat_completions' or not path.endswith('/v1')):
        raise ValueError('invalid_hosted_protocol_or_base')
    if path.endswith(("/responses", "/chat/completions")) or "/v1/v1" in path:
        raise ValueError("base_url_must_not_include_operation")
    if provider == "openai" and not path:
        path = "/v1"
    if provider == "longcat" and path != "/openai/v1":
        raise ValueError("longcat_requires_openai_v1_base")
    return urlunsplit((url.scheme, url.netloc, path + ("/responses" if protocol == "responses" else "/chat/completions"), "", ""))


@dataclass
class Capabilities:
    provider: str
    protocol: str
    mode: str
    model: str
    base_url: str
    timeout: int = 60
    parameters: dict = field(default_factory=dict)
    output_limit: int = 16000

    def __post_init__(self):
        if (self.provider not in PROVIDERS or self.protocol not in ("responses", "chat_completions") or
            self.mode not in ("native", "json") or not isinstance(self.model, str) or not self.model.strip() or
            type(self.timeout) is not int or not 1 <= self.timeout <= (HOSTED_TRANSPORT_TIMEOUT if self.provider=='organizer' else 60) or
            type(self.output_limit) is not int or not 1 <= self.output_limit <= 16000 or type(self.parameters) is not dict):
            raise ValueError("invalid_provider_config")
        if self.protocol == "responses" and self.provider not in ("openai", "deepseek"):
            raise ValueError("responses_not_implemented_for_provider")
        self.url = endpoint(self.base_url, self.provider, self.protocol)
        self.parameters = deepcopy(self.parameters)
        extra = self.parameters.pop("extra_body", {})
        if type(extra) is not dict or set(extra) & set(self.parameters):
            raise ValueError("invalid_extra_body")
        self.parameters.update(extra)
        self.output_parameter = self.parameters.pop("output_parameter", "max_output_tokens" if self.protocol == "responses" else
                                                    "max_completion_tokens" if self.provider in ("openai","organizer") else "max_tokens")
        allowed_output = {"max_output_tokens"} if self.protocol == "responses" else {"max_completion_tokens"} if self.provider in ("openai","organizer") else {"max_tokens"}
        if self.output_parameter not in allowed_output:
            raise ValueError("unsupported_output_parameter")
        self.strict = self.parameters.pop("strict", False)
        self.json_format = self.parameters.pop("json_format", False)
        self.tool_choice = self.parameters.pop("tool_choice", "auto")
        if self.tool_choice != "auto":
            raise ValueError("unsupported_tool_choice_for_profile")
        for flag, value in (("strict", self.strict), ("json_format", self.json_format)):
            if type(value) is not bool or (value and self.provider != "openai"):
                raise ValueError(flag + "_unverified_for_profile")
        if (self.strict and self.mode != "native") or (self.json_format and self.mode != "json"):
            raise ValueError("parameter_does_not_apply_to_action_mode")
        allowed = {"reasoning"} if self.protocol == "responses" else {"thinking", "reasoning_effort"} if self.provider == "deepseek" else {"thinking"} if self.provider == "longcat" else set()
        if not set(self.parameters).issubset(allowed):
            raise ValueError("unsupported_model_parameter")
        if "thinking" in self.parameters and self.parameters["thinking"] not in ({"type": "enabled"}, {"type": "disabled"}):
            raise ValueError("invalid_thinking_parameter")
        if "reasoning" in self.parameters:
            reasoning = self.parameters["reasoning"]
            efforts = ("none", "low", "high", "max") if self.provider == "deepseek" else ("none", "minimal", "low", "medium", "high", "xhigh")
            if type(reasoning) is not dict or set(reasoning) != {"effort"} or reasoning["effort"] not in efforts:
                raise ValueError("invalid_reasoning_parameter")
        if "reasoning_effort" in self.parameters and self.parameters["reasoning_effort"] not in ("high", "max"):
            raise ValueError("invalid_reasoning_effort")
        self.history_fields = ("reasoning_content",) if self.provider in ("deepseek","organizer") else ()
        self.reasoning_reservation = 0

    def public(self):
        return {"provider": self.provider, "protocol": self.protocol, "action_mode": self.mode,
                "model": self.model, "request_url": self.url, "parameters": deepcopy(self.parameters),
                "output_parameter": self.output_parameter, "output_limit": self.output_limit,
                "timeout": self.timeout, "strict_schema": self.strict,
                "history_fields": list(self.history_fields), "real_interface_validation": "not_run"}
