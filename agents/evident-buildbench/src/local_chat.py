"""Local Chat dialects, reusing Provider's original retry/billing/deadline loop."""
import pathlib
import json
import logging
import uuid
from .provider import Provider
from .official_provider import (CONFIG_NAMES, MAX_OUTPUT_TOKENS, MAX_REQUEST_BYTES,
    OfficialProtocolError, chat_messages, chat_tools, chat_usage, native_response)

PROFILES = {
    'deepseek': ('https://api.deepseek.com/v1', 'deepseek-flash'),
    'longcat': ('https://api.longcat.chat/openai/v1', 'LongCat-2.0'),
    'novacode': ('https://ai.novacode.top/v1', 'gpt-5.6-luna'),
}

class LocalChatProvider(Provider):
    @classmethod
    def from_environment(cls, ledger, trace, env):
        name=env.get('BB_MODEL_PROVIDER')
        if name not in PROFILES:raise ValueError('local_chat_profile_not_supported')
        if not all(isinstance(env.get(k),str) and env[k].strip() for k in CONFIG_NAMES):
            raise ValueError('local_chat_configuration_missing')
        base,model=PROFILES[name]
        if env['BB_MODEL_BASE_URL'].rstrip('/')!=base or env['BB_MODEL_NAME']!=model:
            raise ValueError(name+'_profile_mismatch')
        try:key=pathlib.Path(env['BB_MODEL_TOKEN_FILE']).read_text(encoding='utf-8').strip()
        except (OSError,UnicodeError,ValueError):raise ValueError('local_chat_credential_unreadable') from None
        if not key or '\r' in key or '\n' in key:raise ValueError('local_chat_credential_invalid')
        billing=env.get('BB_MODEL_BILLING_MODE','usage_only' if name=='novacode' else 'metered')
        if billing not in ('metered','usage_only'):raise ValueError('invalid_local_billing_mode')
        # LongCat's existing local policy is metered; do not silently unprice it.
        if name=='longcat' and billing!='metered':raise ValueError('longcat_metered_profile_required')
        prices=('BB_MODEL_INPUT_CNY_PER_M','BB_MODEL_CACHED_INPUT_CNY_PER_M','BB_MODEL_OUTPUT_CNY_PER_M')
        if name=='novacode' and billing=='metered' and any(not env.get(k) for k in prices):
            raise ValueError('novacode_pricing_required')
        try:retries=int(env.get('BB_MODEL_TIMEOUT_RETRIES','2' if name=='novacode' else '0'))
        except (TypeError,ValueError):raise ValueError('invalid_timeout_retries') from None
        if name!='novacode' and retries!=0:raise ValueError('local_retry_policy_mismatch')
        defaults=(0,0,0) if name=='novacode' else (2,'.04',8)
        values=[env.get(k,default) for k,default in zip(prices,defaults)]
        if name!='novacode' and env.get('BB_MODEL_HTTPS_PROXY'):raise ValueError('local_proxy_policy_mismatch')
        instance=cls(key,ledger,trace,endpoint=base+'/chat/completions',model=model,retries=retries,
            usage_only=billing=='usage_only',store=False if name=='novacode' or billing=='usage_only' else None,
            input_cny_per_m=values[0],cached_input_cny_per_m=values[1],output_cny_per_m=values[2],
            https_proxy=env.get('BB_MODEL_HTTPS_PROXY'))
        instance.profile=name
        return instance

    def _payload(self,items,tools,force):
        if type(self.max_output) is not int or not 1<=self.max_output<=MAX_OUTPUT_TOKENS:
            raise ValueError('local_chat_output_limit_invalid')
        converted,names=chat_tools(tools)
        if force and force not in names:raise ValueError('local_chat_unknown_forced_tool')
        payload={'model':self.model,'messages':chat_messages(items),'tools':converted,
                 'stream':False,'n':1,'parallel_tool_calls':False}
        if self.store is not None:payload['store']=self.store
        if self.profile=='novacode':payload.update(max_completion_tokens=self.max_output,reasoning_effort='none')
        elif self.profile=='deepseek':payload.update(max_tokens=self.max_output,reasoning_effort='none')
        else:payload.update(max_tokens=self.max_output,thinking={'type':'disabled'})
        if force:payload['tool_choice']={'type':'function','function':{'name':force}}
        return payload

    def _validate_payload(self,raw):
        if len(raw)>MAX_REQUEST_BYTES:raise ValueError('local_chat_request_too_large')

    def _response_usage(self,result):
        try:return chat_usage(result)
        except OfficialProtocolError:return None  # Preserve unknown-cost reservations.

    def _native_response(self,result,usage):
        # Keep the original truncation/refusal/format checks before accepting a
        # complete reply. Provider has already recorded its actual usage.
        normalized=native_response(result,usage)
        if usage is not None and usage['output_tokens']>self.max_output:
            warning={'level':'warning','code':'model_output_limit_ignored',
                     'profile':self.profile,'requested_output_tokens':self.max_output,
                     'actual_output_tokens':usage['output_tokens'],'action':'continue_complete_response'}
            message=json.dumps(warning)
            logging.getLogger(__name__).warning('%s',message)
            try:
                (self.trace/(uuid.uuid4().hex+'-warning.json')).write_text(message+'\n',encoding='utf-8')
            except OSError:pass  # Warning persistence must not reject a valid reply.
        return normalized
