"""One metered Responses API provider for the main loop and analysis calls."""
import json, os, time, urllib.request
from decimal import Decimal
from .budget import BudgetExceeded

DEEPSEEK_ENDPOINT='https://api.deepseek.com/responses'
LONGCAT_ENDPOINT='https://api.longcat.chat/openai/v1/responses'

class IncompleteResponse(ValueError):
    def __init__(self,reason):
        self.code='response_output_limit' if reason=='max_output_tokens' else 'response_incomplete'
        super().__init__(self.code)

def provider_from_environment(ledger,trace,environ=None,*,mode='competition',deadline=None):
    env=os.environ if environ is None else environ
    if mode not in ('competition','development'):raise ValueError('invalid_mode')
    if any(key in env for key in ('BB_MODEL_BASE_URL','BB_MODEL_NAME','BB_MODEL_TOKEN_FILE')):
        from .hosted_chat import HostedChatProvider
        return HostedChatProvider(env,trace,deadline=deadline)
    if mode!='development':raise ValueError('hosted_configuration_required')
    name=env.get('EVIDENT_PROVIDER','deepseek')
    if name=='deepseek':
        return Provider(env.get('DEEPSEEK_API_KEY',''),ledger,trace,
            endpoint=DEEPSEEK_ENDPOINT,model='deepseek-flash',
            input_cny_per_m=env.get('DEEPSEEK_INPUT_CNY_PER_M','2'),
            cached_input_cny_per_m=env.get('DEEPSEEK_CACHED_INPUT_CNY_PER_M','0.04'),
            output_cny_per_m=env.get('DEEPSEEK_OUTPUT_CNY_PER_M','8'))
    if name=='longcat':
        endpoint=env.get('LONGCAT_RESPONSES_URL',LONGCAT_ENDPOINT)
        model=env.get('LONGCAT_MODEL','LongCat-2.0')
        if endpoint!=LONGCAT_ENDPOINT or model!='LongCat-2.0':raise ValueError('longcat_profile_mismatch')
        return Provider(env.get('LONGCAT_API_KEY',''),ledger,trace,endpoint=endpoint,model=model,
            input_cny_per_m=env.get('LONGCAT_INPUT_CNY_PER_M','2'),
            cached_input_cny_per_m=env.get('LONGCAT_CACHED_INPUT_CNY_PER_M','0.04'),
            output_cny_per_m=env.get('LONGCAT_OUTPUT_CNY_PER_M','8'))
    raise ValueError('provider_not_supported')

def parse_response(response):
    if response.get('status')=='incomplete':
        details=response.get('incomplete_details')
        raise IncompleteResponse(details.get('reason') if isinstance(details,dict) else None)
    if response.get('status')!='completed':raise ValueError('response_not_completed')
    output=response.get('output')
    if not isinstance(output,list):raise ValueError('missing_response_output')
    calls=[x for x in output if x.get('type')=='function_call'];ids=[]
    for c in calls:
        if not isinstance(c.get('call_id'),str) or not c['call_id'] or c['call_id'] in ids:raise ValueError('invalid_call_pairing')
        ids.append(c['call_id'])
        if not isinstance(c.get('name'),str) or not isinstance(c.get('arguments'),str):raise ValueError('invalid_call_format')
    return calls

class Provider:
    def __init__(self,key,ledger,trace,transport=None,retries=2,max_output=16000,timeout=180,
                 endpoint=DEEPSEEK_ENDPOINT,model='deepseek-flash',input_cny_per_m=2,
                 cached_input_cny_per_m='0.04',output_cny_per_m=8):
        if not key:raise ValueError('credential_unavailable')
        self.key=key;self.ledger=ledger;self.trace=trace;self.transport=transport or self.http
        self.retries=retries;self.max_output=max_output;self.timeout=timeout
        self.endpoint=endpoint;self.model=model
        self.input_cny_per_m=Decimal(str(input_cny_per_m))
        self.cached_input_cny_per_m=Decimal(str(cached_input_cny_per_m))
        self.output_cny_per_m=Decimal(str(output_cny_per_m))
        if any(not x.is_finite() or x<0 for x in (self.input_cny_per_m,self.cached_input_cny_per_m,self.output_cny_per_m)):
            raise ValueError('invalid_provider_pricing')
    def http(self,data):
        req=urllib.request.Request(self.endpoint,data=data,
            headers={'Authorization':'Bearer '+self.key,'Content-Type':'application/json'})
        with urllib.request.urlopen(req,timeout=self.timeout) as r:return json.loads(r.read())
    def request(self,items,tools,stage,force=None):
        # One fresh regeneration; never splice incomplete arguments into a tool call.
        try:return self._request(items,tools,stage,force)
        except IncompleteResponse as exc:
            if exc.code!='response_output_limit':raise
        partial=any(tool.get('name')=='apply_edits' for tool in tools)
        recovery={'role':'user','content':'The previous response exceeded the output limit and none of its tool calls were executed. Regenerate one complete declared tool call without lengthy explanation. '+('Use apply_edits for small changes to a large file, with current hash and exact unique context; reread if needed. ' if partial else '')+'For modify_file_tool provide the ENTIRE updated file, never a fragment. If no complete edit can fit, call finish honestly with the unresolved limitation.'}
        return self._request([*items,recovery],tools,stage,force)
    def _request(self,items,tools,stage,force=None):
        payload={'model':self.model,'input':items,'tools':tools,'max_output_tokens':self.max_output,
                 'reasoning':{'effort':'none'},'stream':False}
        if force:payload['tool_choice']={'type':'function','name':force}
        raw=json.dumps(payload,ensure_ascii=False).encode('utf-8')
        reserve=(Decimal(len(raw)+8192)*self.input_cny_per_m+Decimal(self.max_output)*self.output_cny_per_m)/1000000
        for attempt in range(self.retries+1):
            ticket=self.ledger.reserve(reserve,stage)
            self.trace.mkdir(parents=True,exist_ok=True)
            (self.trace/(ticket+'-request.json')).write_bytes(raw)
            try:
                result=self.transport(raw)
            except Exception as exc:
                (self.trace/(ticket+'-error.json')).write_text(json.dumps({'type':type(exc).__name__,'usage':'unknown_reservation_retained'}))
                if attempt==self.retries:raise
                time.sleep(min(2**attempt,4));continue
            (self.trace/(ticket+'-response.json')).write_text(json.dumps(result,ensure_ascii=False))
            usage=result.get('usage')
            if isinstance(usage,dict) and all(type(usage.get(k))==int and usage[k]>=0 for k in ('input_tokens','output_tokens')):
                details=usage.get('input_tokens_details')
                cached=details.get('cached_tokens') if isinstance(details,dict) else None
                if type(cached)!=int or not 0<=cached<=usage['input_tokens']:cached=0
                cost=(Decimal(usage['input_tokens']-cached)*self.input_cny_per_m+
                      Decimal(cached)*self.cached_input_cny_per_m+
                      Decimal(usage['output_tokens'])*self.output_cny_per_m)/1000000
                self.ledger.settle(ticket,cost,usage)
            parse_response(result)
            return result
        raise RuntimeError('unreachable')
