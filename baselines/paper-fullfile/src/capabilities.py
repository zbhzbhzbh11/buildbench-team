"""Explicit protocol profiles. Documentation and wire tests are not live validation."""
from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit

PROVIDERS = ('openai', 'deepseek', 'qwen', 'longcat')
BASES = {'openai': 'https://api.openai.com/v1', 'deepseek': 'https://api.deepseek.com',
         'qwen': 'https://dashscope.aliyuncs.com/compatible-mode/v1',
         'longcat': 'https://api.longcat.chat/openai/v1'}


def endpoint(base, provider, protocol):
    if provider not in PROVIDERS or protocol not in ('responses', 'chat_completions'):
        raise ValueError('unsupported_provider_or_protocol')
    url = urlsplit(base)
    if (not url.hostname or url.username or url.password or url.query or url.fragment or
        (url.scheme != 'https' and not (url.scheme == 'http' and url.hostname in ('localhost', '127.0.0.1', '::1')))):
        raise ValueError('invalid_provider_url')
    path = url.path.rstrip('/')
    if path.endswith(('/responses', '/chat/completions')) or '/v1/v1' in path:
        raise ValueError('base_url_must_not_include_operation')
    if provider == 'openai' and not path:
        path = '/v1'
    if provider == 'longcat' and path != '/openai/v1':
        raise ValueError('longcat_requires_openai_v1_base')
    if provider == 'qwen' and not path.endswith('/compatible-mode/v1'):
        raise ValueError('qwen_requires_regional_compatible_mode_base')
    return urlunsplit((url.scheme, url.netloc, path + ('/responses' if protocol == 'responses' else '/chat/completions'), '', ''))


@dataclass
class Capabilities:
    provider: str
    protocol: str
    mode: str
    model: str
    base_url: str
    timeout: int = 60
    parameters: dict = field(default_factory=dict)
    context_tokens: int | None = None
    output_limit: int = 16000

    def __post_init__(self):
        self.provider = 'longcat' if self.provider == 'meituan' else self.provider
        if self.provider not in PROVIDERS or self.protocol not in ('responses', 'chat_completions'):
            raise ValueError('unsupported_provider_or_protocol')
        if (self.mode not in ('native', 'json') or not isinstance(self.model, str) or not self.model.strip() or
            type(self.timeout) is not int or not 1 <= self.timeout <= 180 or
            type(self.output_limit) is not int or not 1 <= self.output_limit <= 16000 or
            (self.context_tokens is not None and (type(self.context_tokens) is not int or self.context_tokens <= 0))):
            raise ValueError('invalid_provider_config')
        if self.protocol == 'responses' and self.provider not in ('openai', 'deepseek'):
            raise ValueError('responses_not_implemented_for_provider')
        if self.protocol == 'chat_completions' and self.provider == 'openai' and self.model in ('gpt-6-astra', 'gpt-6.1-sol'):
            raise ValueError('model_requires_responses_tools')
        self.url = endpoint(self.base_url, self.provider, self.protocol)
        self.parameters = dict(self.parameters)
        extra = self.parameters.pop('extra_body', {})
        if not isinstance(extra, dict) or set(extra) & set(self.parameters):
            raise ValueError('invalid_extra_body')
        self.parameters.update(extra)
        self.output_parameter = self.parameters.pop('output_parameter',
            'max_output_tokens' if self.protocol == 'responses' else
            ('max_completion_tokens' if self.provider == 'openai' else 'max_tokens'))
        allowed_output = {'max_output_tokens'} if self.protocol == 'responses' else (
            {'max_completion_tokens'} if self.provider == 'openai' else
            {'max_tokens', 'max_completion_tokens'} if self.provider == 'qwen' else {'max_tokens'})
        if self.output_parameter not in allowed_output:
            raise ValueError('unsupported_output_parameter')
        if self.provider == 'qwen' and self.output_parameter == 'max_completion_tokens' and not self.model.startswith(('qwen3.7-', 'qwen3.8-')):
            raise ValueError('qwen_model_output_parameter_unverified')
        self.strict = self.parameters.pop('strict', False)
        self.json_format = self.parameters.pop('json_format', False)
        self.tool_choice = self.parameters.pop('tool_choice', 'auto')
        if self.tool_choice != 'auto':
            raise ValueError('unsupported_tool_choice_for_profile')
        for flag, value in (('strict_schema', self.strict), ('json_format', self.json_format)):
            if type(value) is not bool or (value and self.provider != 'openai'):
                raise ValueError(flag + '_unverified_for_profile')
        if (self.strict and self.mode != 'native') or (self.json_format and self.mode != 'json'):
            raise ValueError('parameter_does_not_apply_to_action_mode')
        whitelist = ({'reasoning'} if self.protocol == 'responses' else
                     {'thinking', 'reasoning_effort'} if self.provider == 'deepseek' else
                     {'enable_thinking', 'thinking_budget', 'preserve_thinking', 'parallel_tool_calls'} if self.provider == 'qwen' else
                     {'thinking'} if self.provider == 'longcat' else set())
        if not set(self.parameters).issubset(whitelist):
            raise ValueError('unsupported_model_parameter')
        for name in ('enable_thinking', 'preserve_thinking', 'parallel_tool_calls'):
            if name in self.parameters and type(self.parameters[name]) is not bool:
                raise ValueError('invalid_thinking_or_parallel_parameter')
        if 'thinking_budget' in self.parameters and (type(self.parameters['thinking_budget']) is not int or
                                                   not 1 <= self.parameters['thinking_budget'] <= self.output_limit):
            raise ValueError('thinking_budget_exceeds_output_limit')
        if 'thinking' in self.parameters and self.parameters['thinking'] not in ({'type': 'enabled'}, {'type': 'disabled'}):
            raise ValueError('invalid_thinking_parameter')
        if 'reasoning' in self.parameters and (not isinstance(self.parameters['reasoning'], dict) or
            set(self.parameters['reasoning']) != {'effort'} or self.parameters['reasoning']['effort'] not in (
                ('none', 'low', 'high', 'max') if self.provider == 'deepseek' else ('none', 'minimal', 'low', 'medium', 'high', 'xhigh'))):
            raise ValueError('invalid_reasoning_parameter')
        if 'reasoning_effort' in self.parameters and self.parameters['reasoning_effort'] not in ('high', 'max'):
            raise ValueError('invalid_reasoning_effort')
        # Qwen max_tokens can exclude thinking. Reserve a separate explicit bound; no unlimited defaults.
        self.reasoning_reservation = 0
        if self.provider == 'qwen':
            if 'enable_thinking' not in self.parameters:
                raise ValueError('qwen_thinking_mode_must_be_explicit')
            thinking = self.parameters['enable_thinking']
            if thinking and self.output_parameter == 'max_tokens':
                if 'thinking_budget' not in self.parameters:
                    raise ValueError('qwen_thinking_requires_explicit_budget')
                self.reasoning_reservation = self.parameters['thinking_budget']
            elif self.output_parameter == 'max_completion_tokens':
                self.reasoning_reservation = 10  # documented output-limit rounding tolerance
        self.history_fields = ('reasoning_content',) if self.provider in ('deepseek', 'qwen') else ()

    def public(self):
        return {'provider': self.provider, 'protocol': self.protocol, 'action_mode': self.mode,
                'model': self.model, 'request_url': self.url, 'parameters': self.parameters,
                'output_parameter': self.output_parameter, 'tool_choice': self.tool_choice,
                'parallel_behavior': 'server_ignores_control' if self.provider == 'deepseek' and self.protocol == 'responses' else
                                     ('configured' if 'parallel_tool_calls' in self.parameters else 'unknown'),
                'structured_output': 'explicitly_enabled' if self.json_format else 'not_requested',
                'strict_schema': self.strict, 'history_fields': list(self.history_fields),
                'context_tokens': self.context_tokens, 'output_limit': self.output_limit, 'timeout': self.timeout,
                'reasoning_reservation': self.reasoning_reservation, 'new_files': False,
                'native_protocol_evidence': 'hosted_schema_pending' if self.provider == 'longcat' else 'official_docs',
                'model_capabilities': 'explicit_parameters_only_unverified_model_limits',
                'real_interface_validation': 'not_run', 'real_repair_validation': 'not_run',
                'usage_fields': ['input_tokens', 'output_tokens'] if self.protocol == 'responses' else ['prompt_tokens', 'completion_tokens'],
                'usage_subcounts': 'cached_and_reasoning_are_subsets_not_added', 'docs_access_date': '2026-10-09'}
