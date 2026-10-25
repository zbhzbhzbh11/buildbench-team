"""冻结本地 Chat 配置；凭据只在运行期间转换为匿名内存文件。"""
import contextlib
import ast
import json
from decimal import Decimal, InvalidOperation
import os
from pathlib import Path

PROFILES={'deepseek':('deepseek-flash','https://api.deepseek.com/v1','metered',0),
          'longcat':('LongCat-2.0','https://api.longcat.chat/openai/v1','metered',0),
          'novacode':('gpt-5.6-luna','https://ai.novacode.top/v1','usage_only',2)}

def local_chat_ready(run,*,agent_directory=False):
    source=Path(run)/('src' if agent_directory else 'agent/src')
    required=[source/name for name in ('provider.py','local_chat.py','official_provider.py')]
    if any(not p.is_file() or p.is_symlink() or not p.stat().st_size for p in required):return False
    try:tree=ast.parse((source/'provider.py').read_text(encoding='utf-8'))
    except (OSError,ValueError,SyntaxError):return False
    return any(isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='LOCAL_CHAT_PROTOCOL' for t in node.targets)
               and isinstance(node.value,ast.Constant) and node.value.value=='bb-local-chat-v1' for node in tree.body)

def local_settings(config):
    name=config.get('provider')
    if name not in PROFILES:raise ValueError('unsupported_model_profile')
    model,base,billing,retries=PROFILES[name]
    if config.get('model',model)!=model or config.get('base_url',base).rstrip('/')!=base or config.get('endpoint',base+'/chat/completions')!=base+'/chat/completions':
        raise ValueError('model_profile_mismatch')
    billing=config.get('billing_mode',billing)
    if billing not in ('metered','usage_only') or name=='longcat' and billing!='metered':
        raise ValueError('invalid_local_billing_mode')
    retries=config.get('timeout_retries',retries)
    if type(retries) is not int or not 0<=retries<=2 or name!='novacode' and retries!=0:
        raise ValueError('local_retry_policy_mismatch')
    if config.get('reasoning_effort','none')!='none':raise ValueError('provider_runtime_profile_mismatch')
    result={'provider':name,'model':model,'base_url':base,'endpoint':base+'/chat/completions',
            'model_protocol':'chat_completions','billing_mode':billing,'timeout_retries':retries}
    fields=('input_cny_per_m','cached_input_cny_per_m','output_cny_per_m')
    if name=='novacode' and billing=='metered' and any(config.get(k) is None for k in fields):
        raise ValueError('novacode_pricing_required')
    defaults=(0,0,0) if name=='novacode' else (2,'.04',8)
    for field,default in zip(fields,defaults):
        value=config.get(field,default)
        try:valid=Decimal(str(value)).is_finite() and Decimal(str(value))>=0
        except InvalidOperation:valid=False
        if not valid:raise ValueError('invalid_provider_pricing')
        result[field]=str(value)
    if config.get('https_proxy'):
        from urllib.parse import urlsplit
        parsed=urlsplit(config['https_proxy'])
        if name!='novacode' or parsed.scheme!='http' or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError('invalid_provider_proxy')
        result['https_proxy']=config['https_proxy']
    if config.get('key_env'):
        if config['key_env']!=name.upper()+'_API_KEY' or config.get('key_file'):
            raise ValueError('credential_profile_mismatch')
        result['key_env']=config['key_env']
    return result

def bb_environment(selected,token_file):
    if not token_file:raise ValueError('runtime_token_file_required')
    env={'EVIDENT_PROVIDER':selected['provider'],'BB_MODEL_PROVIDER':selected['provider'],
         'BB_MODEL_BASE_URL':selected['base_url'],'BB_MODEL_NAME':selected['model'],
         'BB_MODEL_TOKEN_FILE':str(token_file),'BB_MODEL_BILLING_MODE':selected['billing_mode'],
         'BB_MODEL_TIMEOUT_RETRIES':str(selected['timeout_retries'])}
    for field in ('input_cny_per_m','cached_input_cny_per_m','output_cny_per_m','https_proxy'):
        if field in selected:env['BB_MODEL_'+field.upper()]=selected[field]
    return env

@contextlib.contextmanager
def memory_token(token):
    """/proc/parent/fd remains readable through supervised grandchildren; close on exit."""
    token=token.strip()
    if not token or '\n' in token or '\r' in token:raise ValueError('credential_unavailable')
    if not hasattr(os,'memfd_create'):raise ValueError('anonymous_credentials_require_linux')
    descriptor=os.memfd_create('buildbench-model-token',flags=os.MFD_CLOEXEC)
    try:
        os.fchmod(descriptor,0o600);os.write(descriptor,token.encode('utf-8'));token=None
        yield '/proc/'+str(os.getpid())+'/fd/'+str(descriptor)
    finally:os.close(descriptor)

@contextlib.contextmanager
def model_credential(config):
    source=config.get('key_env')
    if not source:
        yield config['key_file'];return
    if config.get('model_protocol')!='chat_completions' or source!=config['provider'].upper()+'_API_KEY':
        raise ValueError('credential_profile_mismatch')
    with memory_token(os.environ.get(source,'')) as path:yield path

@contextlib.contextmanager
def stdin_credential(config,stream):
    selected=local_settings(config)
    source=selected.get('key_env')
    if not source:raise ValueError('credential_env_profile_required')
    try:
        raw=stream.read(16385)
        if len(raw)>16384:raise ValueError()
        packet=json.loads(raw)
        token=packet.get('key') if isinstance(packet,dict) else None
        if not isinstance(token,str) or not token.strip() or '\n' in token or '\r' in token:raise ValueError()
    except (ValueError,TypeError):raise ValueError('credential_input_invalid') from None
    previous=os.environ.get(source)
    try:
        os.environ[source]=token;token=None;packet=None;raw=None
        yield
    finally:
        if previous is None:os.environ.pop(source,None)
        else:os.environ[source]=previous
