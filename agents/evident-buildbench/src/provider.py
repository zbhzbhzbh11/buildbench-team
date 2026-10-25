"""One metered Responses API provider for the main loop and analysis calls."""
import json, os, pathlib, time, urllib.request, urllib.parse, urllib.error,uuid,re
from decimal import Decimal
from .budget import BudgetExceeded
from .runtime import TimeBudget, TimeBudgetExceeded, bounded_call

DEEPSEEK_ENDPOINT='https://api.deepseek.com/responses'
LONGCAT_ENDPOINT='https://api.longcat.chat/openai/v1/responses'
NOVACODE_ENDPOINT='https://ai.novacode.top/v1/responses'
LOCAL_CHAT_PROTOCOL='bb-local-chat-v1'

class IncompleteResponse(ValueError):
    def __init__(self,reason):
        self.code='response_output_limit' if reason=='max_output_tokens' else 'response_incomplete'
        super().__init__(self.code)

def provider_from_environment(ledger,trace,environ=None):
    env=os.environ if environ is None else environ
    if env.get('EVIDENT_PROVIDER')=='official' or any(name.startswith('BB_MODEL_') for name in env):
        profile=env.get('BB_MODEL_PROVIDER','official')
        if profile!='official':
            from .local_chat import LocalChatProvider
            return LocalChatProvider.from_environment(ledger,trace,env)
        from .official_provider import OfficialProvider
        return OfficialProvider.from_environment(ledger,trace,env)
    name=env.get('EVIDENT_PROVIDER','deepseek')
    if name=='deepseek':
        if env.get('DEEPSEEK_MODEL','deepseek-flash')!='deepseek-flash' or env.get('DEEPSEEK_RESPONSES_URL',DEEPSEEK_ENDPOINT)!=DEEPSEEK_ENDPOINT:
            raise ValueError('deepseek_profile_mismatch')
        billing=env.get('DEEPSEEK_BILLING_MODE','metered')
        if billing not in ('usage_only','metered'):raise ValueError('invalid_deepseek_billing_mode')
        key=env.get('DEEPSEEK_API_KEY','')
        if not key and env.get('DEEPSEEK_API_KEY_FILE'):
            key=pathlib.Path(env['DEEPSEEK_API_KEY_FILE']).read_text().strip()
        return Provider(key,ledger,trace,endpoint=DEEPSEEK_ENDPOINT,model='deepseek-flash',
            store=False if billing=='usage_only' else None,usage_only=billing=='usage_only')
    if name=='longcat':
        endpoint=env.get('LONGCAT_RESPONSES_URL',LONGCAT_ENDPOINT)
        model=env.get('LONGCAT_MODEL','LongCat-2.0')
        if endpoint!=LONGCAT_ENDPOINT or model!='LongCat-2.0':raise ValueError('longcat_profile_mismatch')
        return Provider(env.get('LONGCAT_API_KEY',''),ledger,trace,endpoint=endpoint,model=model,
            input_cny_per_m=env.get('LONGCAT_INPUT_CNY_PER_M','2'),
            cached_input_cny_per_m=env.get('LONGCAT_CACHED_INPUT_CNY_PER_M','0.04'),
            output_cny_per_m=env.get('LONGCAT_OUTPUT_CNY_PER_M','8'))
    if name=='novacode':
        endpoint=env.get('NOVACODE_RESPONSES_URL',NOVACODE_ENDPOINT)
        model=env.get('NOVACODE_MODEL','gpt-5.6-luna')
        if endpoint!=NOVACODE_ENDPOINT or model!='gpt-5.6-luna':raise ValueError('novacode_profile_mismatch')
        fields=('NOVACODE_INPUT_CNY_PER_M','NOVACODE_CACHED_INPUT_CNY_PER_M','NOVACODE_OUTPUT_CNY_PER_M')
        billing=env.get('NOVACODE_BILLING_MODE','usage_only')
        if billing not in ('usage_only','metered'):raise ValueError('invalid_novacode_billing_mode')
        if billing=='metered' and any(not env.get(field) for field in fields):raise ValueError('novacode_pricing_required')
        key=env.get('NOVACODE_API_KEY','')
        if not key and env.get('NOVACODE_API_KEY_FILE'):
            key=pathlib.Path(env['NOVACODE_API_KEY_FILE']).read_text().strip()
        try:timeout_retries=int(env.get('NOVACODE_TIMEOUT_RETRIES','2'))
        except (TypeError,ValueError):raise ValueError('invalid_timeout_retries') from None
        return Provider(key,ledger,trace,endpoint=endpoint,model=model,
            input_cny_per_m=env.get(fields[0],0),cached_input_cny_per_m=env.get(fields[1],0),output_cny_per_m=env.get(fields[2],0),
            https_proxy=env.get('NOVACODE_HTTPS_PROXY'),store=False,usage_only=billing=='usage_only',retries=timeout_retries)
    raise ValueError('provider_not_supported')

def parse_response(response):
    if not isinstance(response,dict):raise ValueError('invalid_response_object')
    if response.get('status')=='incomplete':
        details=response.get('incomplete_details')
        raise IncompleteResponse(details.get('reason') if isinstance(details,dict) else None)
    if response.get('status')!='completed':raise ValueError('response_not_completed')
    output=response.get('output')
    if not isinstance(output,list):raise ValueError('missing_response_output')
    if any(not isinstance(x,dict) for x in output):raise ValueError('invalid_response_output_item')
    calls=[x for x in output if x.get('type')=='function_call'];ids=[]
    for c in calls:
        if not isinstance(c.get('call_id'),str) or not c['call_id'] or c['call_id'] in ids:raise ValueError('invalid_call_pairing')
        ids.append(c['call_id'])
        if not isinstance(c.get('name'),str) or not isinstance(c.get('arguments'),str):raise ValueError('invalid_call_format')
    return calls

class Provider:
    def __init__(self,key,ledger,trace,transport=None,retries=0,max_output=16000,timeout=180,
                 endpoint=DEEPSEEK_ENDPOINT,model='deepseek-flash',input_cny_per_m=2,
                 cached_input_cny_per_m='0.04',output_cny_per_m=8,time_budget=None,https_proxy=None,store=None,usage_only=False):
        if not key:raise ValueError('credential_unavailable')
        if type(retries) is not int or not 0<=retries<=2:raise ValueError('invalid_timeout_retries')
        self.key=key;self.ledger=ledger;self.trace=trace;self.transport=transport or self.http
        self.retries=retries;self.max_output=max_output;self.timeout=timeout
        self.endpoint=endpoint;self.model=model
        if https_proxy:
            proxy=urllib.parse.urlsplit(https_proxy)
            if proxy.scheme!='http' or not proxy.hostname or proxy.username or proxy.password:
                raise ValueError('invalid_provider_proxy')
        self.https_proxy=https_proxy;self.store=store;self.usage_only=usage_only
        self.time_budget=time_budget or TimeBudget.from_environment()
        self._request_timeout=timeout
        self.input_cny_per_m=Decimal(str(input_cny_per_m))
        self.cached_input_cny_per_m=Decimal(str(cached_input_cny_per_m))
        self.output_cny_per_m=Decimal(str(output_cny_per_m))
        if any(not x.is_finite() or x<0 for x in (self.input_cny_per_m,self.cached_input_cny_per_m,self.output_cny_per_m)):
            raise ValueError('invalid_provider_pricing')
    def http(self,data):
        req=urllib.request.Request(self.endpoint,data=data,
            headers={'Authorization':'Bearer '+self.key,'Content-Type':'application/json'})
        if self.https_proxy:
            opener=urllib.request.build_opener(urllib.request.ProxyHandler({'https':self.https_proxy}))
            with opener.open(req,timeout=self._request_timeout) as r:return json.loads(r.read())
        with urllib.request.urlopen(req,timeout=self._request_timeout) as r:return json.loads(r.read())
    def request(self,items,tools,stage,force=None):
        return self._request(items,tools,stage,force)
    def _wait_before_retry(self,attempt):
        self.time_budget.check()
        delay=2**(attempt+1)
        if self.time_budget.remaining()<=delay:raise TimeBudgetExceeded('insufficient_time_for_retry')
        time.sleep(delay)
        self.time_budget.check()
    def _payload(self,items,tools,force):
        payload={'model':self.model,'input':items,'tools':tools,'max_output_tokens':self.max_output,
                 'reasoning':{'effort':'none'},'stream':False}
        if self.store is not None:payload['store']=self.store
        if force:payload['tool_choice']={'type':'function','name':force}
        return payload
    def _validate_payload(self,raw):pass
    def _response_usage(self,result):return result.get('usage')
    def _native_response(self,result,usage):return result
    def _request(self,items,tools,stage,force=None):
        from .tool_history import validate_tool_history
        validate_tool_history(items)
        logical_request_id=uuid.uuid4().hex
        payload=self._payload(items,tools,force)
        raw=json.dumps(payload,ensure_ascii=False).encode('utf-8')
        self._validate_payload(raw)
        reserve=(Decimal(len(raw)+8192)*self.input_cny_per_m+Decimal(self.max_output)*self.output_cny_per_m)/1000000
        for attempt in range(self.retries+1):
            self.time_budget.check()
            ticket=self.ledger.record_unpriced(stage,self.model) if self.usage_only else self.ledger.reserve(reserve,stage)
            self.trace.mkdir(parents=True,exist_ok=True)
            (self.trace/(ticket+'-request.json')).write_bytes(raw)
            started=time.monotonic()
            try:
                self._request_timeout=self.time_budget.request_timeout(self.timeout)
                result=bounded_call(self.transport,self._request_timeout,raw)
            except Exception as exc:
                timeout=isinstance(exc,TimeoutError) or (isinstance(exc,urllib.error.URLError) and isinstance(exc.reason,TimeoutError))
                retry=timeout and not isinstance(exc,TimeBudgetExceeded) and attempt<self.retries
                self._diagnostic(ticket,exc,logical_request_id,stage,attempt,started,retry)
                if not retry:raise
                self._wait_before_retry(attempt)
                continue
            (self.trace/(ticket+'-response.json')).write_text(json.dumps(result,ensure_ascii=False))
            from .usage import usage_facts
            self.ledger.attach_usage_facts(ticket,usage_facts(result))
            try:
                if not isinstance(result,dict):raise ValueError('invalid_response_object')
                usage=self._response_usage(result)
            except (ValueError,TypeError) as exc:
                self._diagnostic(ticket,exc,logical_request_id,stage,attempt,started,False,result,response_received=True)
                raise
            if self.usage_only:
                self.ledger.attach_unpriced_usage(ticket,usage)
            elif isinstance(usage,dict) and all(type(usage.get(k))==int and usage[k]>=0 for k in ('input_tokens','output_tokens')):
                details=usage.get('input_tokens_details')
                cached=details.get('cached_tokens') if isinstance(details,dict) else None
                if type(cached)!=int or not 0<=cached<=usage['input_tokens']:cached=0
                cost=(Decimal(usage['input_tokens']-cached)*self.input_cny_per_m+
                      Decimal(cached)*self.cached_input_cny_per_m+
                      Decimal(usage['output_tokens'])*self.output_cny_per_m)/1000000
                self.ledger.settle(ticket,cost,usage)
            try:
                normalized=self._native_response(result,usage)
                parse_response(normalized)
            except (ValueError,TypeError) as exc:
                self._diagnostic(ticket,exc,logical_request_id,stage,attempt,started,False,result)
                raise
            return normalized
        raise RuntimeError('unreachable')

    def _diagnostic(self,ticket,error,logical,case,attempt,started,retry,response=None,response_received=None):
        # All evidence processing is a non-authoritative side channel.
        if isinstance(error,urllib.error.HTTPError):
            try:
                from .http_error_evidence import scrub
                error.msg=scrub(str(error.msg),(self.key,))
            except Exception:error.msg='HTTP error; detail unavailable'
        try:
            self._write_diagnostic(ticket,error,logical,case,attempt,started,retry,response,response_received)
        except Exception:
            if isinstance(error,urllib.error.HTTPError):
                try:
                    from .http_error_evidence import capture_http_error
                    capture_http_error(error,remaining_seconds=0,redact_values=())
                except Exception:pass

    def _write_diagnostic(self,ticket,error,logical,case,attempt,started,retry,response=None,response_received=None):
        headers=getattr(error,'headers',None)
        server=(headers.get('x-request-id') or headers.get('request-id')) if headers else None
        if server and not re.fullmatch(r'[A-Za-z0-9_.:-]{1,160}',server):server=None
        from .http_error_evidence import scrub
        if isinstance(error,urllib.error.HTTPError):
            # Preserve exception identity/type/status while making propagation safe.
            error.msg=scrub(str(error.msg),(self.key,))
        server=scrub(server,(self.key,)) if server else None
        text=scrub(str(error),(self.key,))
        text=re.sub(r'(?i)(authorization|cookie)\s*[:=][^\r\n]*',r'\1: [REDACTED]',text)
        text=re.sub(r'\bsk-[A-Za-z0-9_-]+','[REDACTED]',text)[:400]
        fact={'type':type(error).__name__,'usage':'unknown_reservation_retained' if response is None else 'response_received',
              'logical_request_id':logical,'attempt_id':ticket,'case_id':case,'attempt':attempt+1,
              'repair_round':getattr(self,'repair_round',None),
              'time':time.time(),'elapsed_seconds':round(time.monotonic()-started,3),
              'requested_model':self.model,'returned_model':response.get('model') if isinstance(response,dict) else None,
              'http_status':error.code if isinstance(error,urllib.error.HTTPError) else None,
              'server_request_id':server,'stage':'response_parsing' if response is not None else 'unknown',
              'summary':text,'retry_scheduled':retry,'retry_policy':'existing_timeout_only',
              'usage_known':isinstance(response,dict) and isinstance(response.get('usage'),dict)}
        from .usage import usage_facts
        received=response is not None if response_received is None else response_received
        row=next((x for x in self.ledger.load()['records'] if x['id']==ticket),{})
        facts=row.get('usage_facts') or usage_facts(response,received)
        fact.update(response_received=received,usage_known=facts['status']=='complete',usage_facts=facts,
                    usage_recorded=row.get('usage') is not None,ledger_status=row.get('status'),
                    stage='response_parsing' if received else 'unknown')
        fact.update(http_response_received=received or isinstance(error,urllib.error.HTTPError),model_payload_received=received)
        if isinstance(error,urllib.error.HTTPError):
            from .http_error_evidence import capture_http_error
            try:fact['http_evidence']=capture_http_error(error,remaining_seconds=self.time_budget.remaining(),redact_values=(self.key,))
            except Exception:fact['http_evidence']={'capture_error':'capture_unavailable'}
        try:(self.trace/(ticket+'-error.json')).write_text(json.dumps(fact))
        except OSError:pass  # The original transport/parse exception remains authoritative.
