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
    max_attempts: int = 120
    max_seconds: int = 600
    token_limit: int = DEFAULT_CASE_TOKEN_LIMIT
    input_price: float = 0
    output_price: float = 0
    pricing_basis: str = ''
    max_cny: float | None = None
    rag_enabled: bool = True
    checkpoint_rounds: int = 2
    convergence_fraction: float = .35
    context_bytes: int = 120000
    transport_retries: int = 5
    repeated_action_limit: int = 8
    protocol_retries: int = 8
    resume: bool = True
    cached_input_price: float | None = None
    hosted: bool = False
    model_timeout: int = 60
    ledger_path: str | None = None
    decision_evidence_selection: bool = False
    joint_delivery_projection: bool = False

    @classmethod
    def from_env(cls):
        from .hosted_provider import CONFIG_KEYS, configuration, HOSTED_TRANSPORT_TIMEOUT
        decision_selection=os.environ.get('BB_AGENT_DECISION_EVIDENCE_SELECTION','0')
        if decision_selection not in ('0','1'):
            raise AgentError('invalid_decision_evidence_selection_switch')
        joint_projection=os.environ.get('BB_AGENT_JOINT_DELIVERY_PROJECTION','0')
        if joint_projection not in ('0','1'):
            raise AgentError('invalid_joint_delivery_projection_switch')
        if any(k in os.environ for k in CONFIG_KEYS):
            base,model,key=configuration(os.environ)
            try:
                values={name:int(os.environ.get(env,default)) for name,env,default in (
                    ('max_seconds','BB_AGENT_MAX_SECONDS','1200'),('max_attempts','BB_AGENT_MAX_ATTEMPTS',str(2**63-1)),
                    ('token_limit','BB_AGENT_TOKEN_LIMIT',str(2**63-1)),('max_output','BB_AGENT_MAX_OUTPUT','16000'),
                    ('model_timeout','BB_AGENT_MODEL_TIMEOUT',str(HOSTED_TRANSPORT_TIMEOUT)),('context_bytes','BB_AGENT_CONTEXT_BYTES','120000'))}
            except ValueError:raise AgentError('invalid_hosted_limits') from None
            if (any(v<1 for v in values.values()) or values['max_output']>16000 or values['model_timeout']>HOSTED_TRANSPORT_TIMEOUT or values['context_bytes']<4096):
                raise AgentError('invalid_hosted_limits')
            return cls('organizer',base,model,'chat_completions','native',key,{},**values,
                       hosted=True,input_price=0,output_price=0,pricing_basis='platform_managed',transport_retries=0,protocol_retries=0,
                       decision_evidence_selection=decision_selection=='1',joint_delivery_projection=joint_projection=='1')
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
                max_attempts=int(os.environ.get('BB_AGENT_MAX_ATTEMPTS','120')),
                max_seconds=int(os.environ.get('BB_AGENT_MAX_SECONDS','600')),
                token_limit=int(os.environ.get('BB_AGENT_TOKEN_LIMIT',str(DEFAULT_CASE_TOKEN_LIMIT))),
                input_price=float(os.environ.get('BB_AGENT_INPUT_CNY_PER_M','0')),
                output_price=float(os.environ.get('BB_AGENT_OUTPUT_CNY_PER_M','0')),
                max_cny=(None if os.environ.get('BB_AGENT_MAX_CNY','unlimited') == 'unlimited'
                         else float(os.environ['BB_AGENT_MAX_CNY'])),
                checkpoint_rounds=int(os.environ.get('BB_AGENT_CHECKPOINT_ROUNDS','2')),
                convergence_fraction=float(os.environ.get('BB_AGENT_CONVERGENCE_FRACTION','0.35')),
                context_bytes=int(os.environ.get('BB_AGENT_CONTEXT_BYTES','120000')),
                transport_retries=int(os.environ.get('BB_AGENT_TRANSPORT_RETRIES','0')),
                repeated_action_limit=int(os.environ.get('BB_AGENT_REPEATED_ACTION_LIMIT','3')),
                protocol_retries=int(os.environ.get('BB_AGENT_PROTOCOL_RETRIES','8')))
        except ValueError:
            raise AgentError('invalid_numeric_runtime_config') from None
        if not (512 <= values['max_output'] <= 16000 and values['max_attempts'] >= 1 and
                values['max_seconds'] >= 1 and 1 <= values['token_limit'] <= MAX_CASE_TOKEN_LIMIT and
                (values['max_cny'] is None or (math.isfinite(values['max_cny']) and values['max_cny'] > 0)) and values['checkpoint_rounds']>=1 and
                values['context_bytes']>=4096 and values['transport_retries']>=0 and values['repeated_action_limit']>=0 and values['protocol_retries']>=0 and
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
        resume=os.environ.get('BB_AGENT_RESUME','1')
        if resume not in ('0','1'):raise AgentError('invalid_resume_switch')
        cached=os.environ.get('BB_AGENT_CACHED_INPUT_CNY_PER_M')
        try:cached=float(cached) if cached is not None else None
        except ValueError:raise AgentError('invalid_cached_input_price') from None
        if cached is not None and (not math.isfinite(cached) or not 0<=cached<=values['input_price']):
            raise AgentError('invalid_cached_input_price')
        return cls(provider,base,model,protocol,mode,key,parameters,
                   **values,pricing_basis=basis,rag_enabled=rag == '1',resume=resume=='1',cached_input_price=cached,
                   ledger_path=os.environ.get('BB_AGENT_LEDGER'),decision_evidence_selection=decision_selection=='1',
                   joint_delivery_projection=joint_projection=='1')

    def public(self):
        return {k:v for k,v in vars(self).items() if k != 'api_key' and (k!='joint_delivery_projection' or v)}
