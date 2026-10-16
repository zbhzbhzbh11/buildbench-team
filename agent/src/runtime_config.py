"""Explicit runtime profiles; credentials are bound to a provider, never inferred."""
from __future__ import annotations
import math
import os
from dataclasses import dataclass, field
from .common import AgentError, strict_json
from .budget import DEFAULT_CASE_TOKEN_LIMIT, MAX_CASE_TOKEN_LIMIT

PROFILES = {
    'openai': ('https://ai.novacode.top/v1', 'gpt-5.6-luna', 'responses', 'native', 'LUNA_API_KEY', {'reasoning':{'effort':'none'}}),
    'deepseek': ('https://api.deepseek.com', 'deepseek-flash', 'responses', 'native', 'DEEPSEEK_API_KEY', {'reasoning':{'effort':'none'}}),
    'longcat': ('https://api.longcat.chat/openai/v1', 'LongCat-2.0', 'chat_completions', 'json', 'LONGCAT_API_KEY', {'thinking':{'type':'disabled'}})}


@dataclass
class RuntimeConfig:
    provider: str
    base_url: str
    model: str
    protocol: str
    mode: str
    api_key: str = field(repr=False)
    parameters: dict = field(default_factory=dict)
    max_output: int = 4096
    max_attempts: int = 12
    max_seconds: int = 600
    token_limit: int = DEFAULT_CASE_TOKEN_LIMIT
    input_price: float = 0
    output_price: float = 0
    pricing_basis: str = ''
    max_cny: float = 10
    rag_enabled: bool = True
    checkpoint_rounds: int = 2
    convergence_fraction: float = .35

    @classmethod
    def from_env(cls):
        if os.environ.get('BB_AGENT_ALLOW_NETWORK') != '1':
            raise AgentError('model_network_not_explicitly_enabled')
        provider = os.environ.get('BB_AGENT_PROVIDER','')
        if provider not in PROFILES:
            raise AgentError('explicit_provider_required')
        base, model, protocol, mode, key_name, parameters = PROFILES[provider]
        key = os.environ.get(key_name,'').strip()
        if not key or any(c.isspace() for c in key):
            raise AgentError('provider_specific_credential_missing')
        # An explicit profile is not a general-purpose credential router.
        if os.environ.get('BB_AGENT_BASE_URL',base).rstrip('/') != base:
            raise AgentError('configured_endpoint_does_not_match_credential_profile')
        if os.environ.get('BB_AGENT_MODEL',model) != model:
            raise AgentError('configured_model_does_not_match_profile')
        try:
            values = dict(max_output=int(os.environ.get('BB_AGENT_MAX_OUTPUT','4096')),
                max_attempts=int(os.environ.get('BB_AGENT_MAX_ATTEMPTS','12')),
                max_seconds=int(os.environ.get('BB_AGENT_MAX_SECONDS','600')),
                token_limit=int(os.environ.get('BB_AGENT_TOKEN_LIMIT',str(DEFAULT_CASE_TOKEN_LIMIT))),
                input_price=float(os.environ.get('BB_AGENT_INPUT_CNY_PER_M','0')),
                output_price=float(os.environ.get('BB_AGENT_OUTPUT_CNY_PER_M','0')),
                max_cny=float(os.environ.get('BB_AGENT_MAX_CNY','10')),
                checkpoint_rounds=int(os.environ.get('BB_AGENT_CHECKPOINT_ROUNDS','2')),
                convergence_fraction=float(os.environ.get('BB_AGENT_CONVERGENCE_FRACTION','0.35')))
        except ValueError:
            raise AgentError('invalid_numeric_runtime_config') from None
        if not (512 <= values['max_output'] <= 16000 and 1 <= values['max_attempts'] <= 30 and
                1 <= values['max_seconds'] <= 600 and 1 <= values['token_limit'] <= MAX_CASE_TOKEN_LIMIT and
                0 < values['max_cny'] <= 10 and 1<=values['checkpoint_rounds']<=30 and
                math.isfinite(values['convergence_fraction']) and .1<=values['convergence_fraction']<=.8):
            raise AgentError('runtime_limit_out_of_range')
        if any(not math.isfinite(values[k]) or values[k] <= 0 for k in ('input_price','output_price')):
            raise AgentError('explicit_positive_pricing_required')
        basis = os.environ.get('BB_AGENT_PRICING_BASIS','')
        if not basis:
            raise AgentError('pricing_basis_required')
        rag = os.environ.get('BB_AGENT_RAG','1')
        if rag not in ('0','1'):
            raise AgentError('invalid_rag_switch')
        return cls(provider,base,model,protocol,mode,key,parameters,
                   **values,pricing_basis=basis,rag_enabled=rag == '1')

    def public(self):
        return {k:v for k,v in vars(self).items() if k != 'api_key'}
