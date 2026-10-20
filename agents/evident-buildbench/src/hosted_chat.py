"""Organizer-injected Chat Completions transport for the existing controller.

Protocol: matrix model-access-v0.1-20261016. No personal-key fallback,
automatic retry, shared server conversation, or invented CNY accounting.
"""
import copy
import json
import pathlib
import urllib.error
import urllib.parse
import urllib.request
import uuid

from .provider import IncompleteResponse, parse_response
from .deadline import Deadline

CONFIG_KEYS=('BB_MODEL_BASE_URL','BB_MODEL_NAME','BB_MODEL_TOKEN_FILE')


class HostedModelError(RuntimeError):
    def __init__(self,code,http_status=None):
        self.safe_code=code if code in ('hosted_http_error','hosted_usage_unconfirmed','hosted_previous_request_failed') else 'hosted_model_error'
        super().__init__(self.safe_code);self.http_status=http_status


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


def chat_messages(items):
    messages=[];paired=set();pending=set()
    for item in items:
        kind=item.get('type')
        if kind=='chat_assistant':
            if pending:raise ValueError('hosted_missing_tool_result')
            message=copy.deepcopy(item['message']);messages.append(message)
            for call in message.get('tool_calls') or []:
                if call['id'] in paired:raise ValueError('hosted_duplicate_call_id')
                paired.add(call['id'])
                pending.add(call['id'])
        elif kind=='function_call':
            if item.get('call_id') not in paired:raise ValueError('hosted_missing_assistant_tool_call')
        elif kind=='function_call_output':
            if item.get('call_id') not in pending:raise ValueError('hosted_unpaired_tool_result')
            pending.remove(item['call_id'])
            messages.append({'role':'tool','tool_call_id':item['call_id'],'content':item['output']})
        elif item.get('role') in ('system','user','assistant'):
            if pending:raise ValueError('hosted_missing_tool_result')
            messages.append({'role':item['role'],'content':item['content']})
        else:raise ValueError('hosted_invalid_message')
    if pending:raise ValueError('hosted_missing_tool_result')
    if not messages:raise ValueError('hosted_empty_messages')
    return messages


def validate_arguments(value,schema):
    kind=schema.get('type');types={'object':dict,'array':list,'string':str,'integer':int,'boolean':bool}
    if kind in types and type(value) is not types[kind]:raise ValueError('hosted_invalid_tool_arguments')
    if kind=='object':
        props=schema.get('properties',{})
        if not set(schema.get('required',[]))<=set(value) or schema.get('additionalProperties') is False and not set(value)<=set(props):
            raise ValueError('hosted_invalid_tool_arguments')
        for key,item in value.items():
            if key in props:validate_arguments(item,props[key])
    if kind=='array':
        if len(value)<schema.get('minItems',0):raise ValueError('hosted_invalid_tool_arguments')
        for item in value:validate_arguments(item,schema.get('items',{}))


class HostedChatProvider:
    def __init__(self,env,trace,deadline=None):
        if any(not env.get(key) for key in CONFIG_KEYS):raise ValueError('hosted_configuration_incomplete')
        base=env['BB_MODEL_BASE_URL'].rstrip('/');url=urllib.parse.urlsplit(base)
        if url.scheme not in ('http','https') or not url.netloc or url.username or url.query or url.fragment or not url.path.endswith('/v1'):
            raise ValueError('hosted_base_url_invalid')
        try:key=pathlib.Path(env['BB_MODEL_TOKEN_FILE']).read_text().strip()
        except OSError:raise ValueError('hosted_credential_unavailable') from None
        if not key:raise ValueError('hosted_credential_unavailable')
        self.key=key;self.endpoint=base+'/chat/completions';self.model=env['BB_MODEL_NAME'];self.trace=pathlib.Path(trace)
        self.calls=0;self.successful=0;self.last_error=None;self.max_output=16000;self.timeout=600
        self.deadline=deadline or Deadline(1200);self.seen_call_ids=set()

    def http(self,raw):
        request=urllib.request.Request(self.endpoint,data=raw,headers={
            'Authorization':'Bearer '+self.key,'Content-Type':'application/json','Accept-Encoding':'identity'})
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
        with self.deadline.guard(min(self.timeout,600)):
            with opener.open(request,timeout=self.deadline.remaining(min(self.timeout,600))) as response:return json.loads(response.read())

    def request(self,items,tools,stage,force=None):
        if self.last_error:raise HostedModelError('hosted_previous_request_failed')
        self.deadline.remaining()
        if type(self.max_output) is not int or not 1<=self.max_output<=32768:raise ValueError('hosted_invalid_output_limit')
        payload={'model':self.model,'messages':chat_messages(items),'tools':[{'type':'function','function':{
            key:tool[key] for key in ('name','description','parameters') if key in tool}} for tool in tools],
            'max_completion_tokens':self.max_output,'store':False,'n':1,'stream':False,'parallel_tool_calls':False}
        if force:payload['tool_choice']={'type':'function','function':{'name':force}}
        raw=json.dumps(payload,ensure_ascii=False).encode()
        if len(raw)>16*1024*1024:raise ValueError('hosted_request_too_large')
        self.calls+=1;audit={'stage':stage,'protocol':'chat_completions','model_alias':self.model,'http_call':self.calls,
                            'request_body_bytes':len(raw),'cost_cny':None,'accounting':'platform_managed'}
        try:
            response=self.http(raw)
            choices=response.get('choices')
            if not isinstance(choices,list) or len(choices)!=1:raise ValueError('hosted_invalid_choices')
            choice=choices[0];reason=choice.get('finish_reason')
            if reason not in ('stop','tool_calls'):raise IncompleteResponse('max_output_tokens' if reason=='length' else None)
            raw_message=choice.get('message')
            if not isinstance(raw_message,dict) or raw_message.get('role')!='assistant':raise ValueError('hosted_invalid_assistant')
            if raw_message.get('refusal'):raise IncompleteResponse(None)
            message=copy.deepcopy(raw_message)
            if message.get('content') is not None and not isinstance(message['content'],str):raise ValueError('hosted_invalid_content')
            if message.get('reasoning_content') is not None and not isinstance(message['reasoning_content'],str):raise ValueError('hosted_invalid_reasoning_content')
            calls=message.get('tool_calls')
            if calls is None:calls=[]
            if not isinstance(calls,list) or bool(calls)!=(reason=='tool_calls'):raise ValueError('hosted_tool_finish_mismatch')
            output=[{'type':'chat_assistant','message':message}]
            for call in calls:
                if call.get('type')!='function' or not isinstance(call.get('function'),dict):raise ValueError('hosted_invalid_tool_call')
                function=call['function'];output.append({'type':'function_call','call_id':call.get('id'),
                    'name':function.get('name'),'arguments':function.get('arguments')})
            normalized={'status':'completed','output':output};parsed=parse_response(normalized)
            schemas={tool['name']:tool['parameters'] for tool in tools}
            for call in parsed:
                if call['call_id'] in self.seen_call_ids:raise ValueError('hosted_duplicate_call_id')
                if call['name'] not in schemas:raise ValueError('hosted_unknown_tool')
                validate_arguments(json.loads(call['arguments']),schemas[call['name']])
            usage=response.get('usage')
            if not isinstance(usage,dict) or any(type(usage.get(key)) is not int or usage[key]<0 for key in ('prompt_tokens','completion_tokens')):
                raise HostedModelError('hosted_usage_unconfirmed')
            normalized['usage']={'input_tokens':usage['prompt_tokens'],'output_tokens':usage['completion_tokens']}
            audit.update(status='completed',finish_reason=reason,usage=normalized['usage']);self.successful+=1
            self.seen_call_ids.update(call['call_id'] for call in parsed)
            return normalized
        except Exception as exc:
            status=exc.code if isinstance(exc,urllib.error.HTTPError) else getattr(exc,'http_status',None)
            self.last_error={'error_type':type(exc).__name__,'http_status':status,
                             'error_code':'hosted_http_error' if isinstance(exc,urllib.error.HTTPError) else getattr(exc,'safe_code',type(exc).__name__)}
            audit.update(status='failed',failure_stage='model_access',**self.last_error)
            if isinstance(exc,urllib.error.HTTPError):raise HostedModelError('hosted_http_error',status) from None
            raise
        finally:
            self.trace.mkdir(parents=True,exist_ok=True)
            (self.trace/(uuid.uuid4().hex+'.json')).write_text(json.dumps(audit,ensure_ascii=False,indent=2)+'\n')

    def summary(self):
        return {'provider':'organizer_injected','protocol':'chat_completions','model_alias':self.model,
                'http_calls':self.calls,'successful_calls':self.successful,'cost_cny':None,
                'accounting':'platform_managed; no debit to personal CNY ledger','last_error':self.last_error}
