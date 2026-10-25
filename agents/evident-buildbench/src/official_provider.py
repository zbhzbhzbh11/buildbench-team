"""Official Chat Completions transport; keep the native repair loop representation."""
import copy
import json
import pathlib
import re
import threading
import time
import urllib.parse
import urllib.request
import uuid

from .provider import IncompleteResponse, Provider
from .runtime import bounded_call

MAX_REQUEST_BYTES = 16 * 1024 * 1024
MAX_OUTPUT_TOKENS = 32768
CONFIG_NAMES = ('BB_MODEL_BASE_URL', 'BB_MODEL_NAME', 'BB_MODEL_TOKEN_FILE')
TASK_CONTEXT = (
    '\nOfficial Runner task.json input mode: the worktree is a complete Case envelope. '
    'Package source and recipes are under input/; inspect the initial failure log and actual files '
    'to determine the package format. The earlier Debian-only/source-root assumptions do not apply '
    'in this mode: RPM .spec files are valid repair targets when the Case contains RPM input. '
    'Only modify files under input/; do not modify manifest.json, config/, dependencies/ or logs. '
    'Architectures omitted from task.json are unspecified; do not invent them. '
    'Use the existing general file tools with paths relative to this worktree, including input/. '
    'Apply an evidence-based repair and finish for independent validation; no in-run official builds.')


class OfficialProtocolError(IncompleteResponse):
    def __init__(self, code):
        self.code = code
        ValueError.__init__(self, code)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        # A redirect is a failed call, never permission to forward a task token.
        return None


def _text(content):
    if content is None or isinstance(content, str):
        return content
    if isinstance(content, list) and all(isinstance(part, dict) and
            part.get('type') in ('input_text', 'output_text') and isinstance(part.get('text'), str)
            for part in content):
        return ''.join(part['text'] for part in content)
    raise ValueError('official_invalid_message_content')


def chat_messages(items):
    """Pair every native function call with its result before sending Chat history."""
    if not isinstance(items, list) or not items:
        raise ValueError('official_messages_required')
    messages, pending, identifiers = [], set(), set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError('official_invalid_message')
        kind = item.get('type')
        if kind == 'function_call':
            identifier, name, arguments = (item.get(k) for k in ('call_id', 'name', 'arguments'))
            if (not isinstance(identifier, str) or not identifier or identifier in identifiers or
                    not isinstance(name, str) or not name or not isinstance(arguments, str)):
                raise ValueError('official_invalid_tool_history')
            if pending and (not messages or messages[-1]['role'] != 'assistant'):
                raise ValueError('official_unpaired_tool_history')
            if not messages or messages[-1]['role'] != 'assistant':
                messages.append({'role':'assistant', 'content':None})
            messages[-1].setdefault('tool_calls', []).append({'id':identifier, 'type':'function',
                'function':{'name':name, 'arguments':arguments}})
            pending.add(identifier); identifiers.add(identifier)
        elif kind == 'function_call_output':
            identifier = item.get('call_id')
            if identifier not in pending or not isinstance(item.get('output'), str):
                raise ValueError('official_unpaired_tool_history')
            messages.append({'role':'tool', 'tool_call_id':identifier, 'content':item['output']})
            pending.remove(identifier)
        else:
            if pending:
                raise ValueError('official_unpaired_tool_history')
            if kind not in (None, 'message') or item.get('role') not in ('system', 'user', 'assistant'):
                raise ValueError('official_invalid_message')
            messages.append({'role':item['role'], 'content':_text(item.get('content'))})
    if pending:
        raise ValueError('official_unpaired_tool_history')
    return messages


def chat_tools(tools):
    if not isinstance(tools, list):
        raise ValueError('official_invalid_tools')
    converted, names = [], set()
    for tool in tools:
        if (not isinstance(tool, dict) or tool.get('type') != 'function' or
                not isinstance(tool.get('name'), str) or not tool['name'] or tool['name'] in names or
                not isinstance(tool.get('parameters'), dict)):
            raise ValueError('official_invalid_tools')
        names.add(tool['name'])
        function = {key:copy.deepcopy(tool[key]) for key in ('name', 'description', 'parameters') if key in tool}
        converted.append({'type':'function', 'function':function})
    return converted, names


def chat_usage(response):
    usage = response.get('usage') if isinstance(response, dict) else None
    if not isinstance(usage, dict) or not all(type(usage.get(key)) is int and usage[key] >= 0
            for key in ('prompt_tokens', 'completion_tokens')):
        raise OfficialProtocolError('official_usage_unconfirmed')
    result = {'input_tokens':usage['prompt_tokens'], 'output_tokens':usage['completion_tokens']}
    details = usage.get('prompt_tokens_details')
    cached = details.get('cached_tokens') if isinstance(details, dict) else None
    if type(cached) is int and 0 <= cached <= result['input_tokens']:
        result['input_tokens_details'] = {'cached_tokens':cached}
    if isinstance(usage.get('completion_tokens_details'), dict):
        result['output_tokens_details'] = copy.deepcopy(usage['completion_tokens_details'])
    return result


def native_response(response, usage):
    if not isinstance(response, dict) or response.get('error'):
        raise OfficialProtocolError('official_model_error')
    choices = response.get('choices')
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        raise OfficialProtocolError('official_invalid_choices')
    choice = choices[0]
    message = choice.get('message')
    if not isinstance(message, dict) or message.get('role') != 'assistant':
        raise OfficialProtocolError('official_invalid_message')
    if message.get('refusal'):
        raise OfficialProtocolError('official_response_refusal')
    reason = choice.get('finish_reason')
    if reason == 'length':
        raise IncompleteResponse('max_output_tokens')
    if reason == 'content_filter':
        raise OfficialProtocolError('official_response_content_filter')
    calls = message.get('tool_calls')
    if calls is None:
        calls = []
    if not isinstance(calls, list):
        raise OfficialProtocolError('official_invalid_tool_calls')
    if reason not in ('stop', 'tool_calls') or bool(calls) != (reason == 'tool_calls'):
        raise OfficialProtocolError('official_finish_reason_mismatch')
    output, identifiers = [], set()
    content = message.get('content')
    if content is not None and not isinstance(content, str):
        raise OfficialProtocolError('official_invalid_message')
    if content:
        output.append({'type':'message', 'role':'assistant',
                       'content':[{'type':'output_text', 'text':content}]})
    for call in calls:
        if not isinstance(call, dict):
            raise OfficialProtocolError('official_invalid_tool_calls')
        identifier, function = call.get('id'), call.get('function')
        if (call.get('type') != 'function' or not isinstance(identifier, str) or not identifier or
                identifier in identifiers or not isinstance(function, dict) or
                not isinstance(function.get('name'), str) or not function['name'] or
                not isinstance(function.get('arguments'), str)):
            raise OfficialProtocolError('official_invalid_tool_calls')
        identifiers.add(identifier)
        output.append({'type':'function_call', 'call_id':identifier,
                       'name':function['name'], 'arguments':function['arguments']})
    return {'status':'completed', 'output':output, 'usage':usage, 'model':response.get('model')}


class OfficialProvider(Provider):
    @classmethod
    def from_environment(cls, ledger, trace, env):
        if not all(isinstance(env.get(key), str) and env[key].strip() for key in CONFIG_NAMES):
            raise ValueError('official_configuration_missing')
        base = env['BB_MODEL_BASE_URL'].rstrip('/')
        try:
            parsed = urllib.parse.urlsplit(base)
            valid = (parsed.scheme in ('http', 'https') and parsed.hostname and
                     not parsed.username and not parsed.password and not parsed.query and not parsed.fragment and
                     parsed.path.endswith('/v1') and not any(ch.isspace() for ch in base))
            parsed.port
        except ValueError:
            valid = False
        if not valid:
            raise ValueError('official_base_url_invalid')
        try:
            key = pathlib.Path(env['BB_MODEL_TOKEN_FILE']).read_text(encoding='utf-8').strip()
        except (OSError, UnicodeError, ValueError):
            raise ValueError('official_credential_unreadable') from None
        if not key or '\r' in key or '\n' in key:
            raise ValueError('official_credential_invalid')
        return cls(key, ledger, trace, endpoint=base+'/chat/completions', model=env['BB_MODEL_NAME'])

    def __init__(self, key, ledger, trace, *, endpoint, model):
        super().__init__(key, ledger, trace, endpoint=endpoint, model=model, retries=0,
                         store=False, usage_only=True, input_cny_per_m=0,
                         cached_input_cny_per_m=0, output_cny_per_m=0)
        self._lock = threading.Lock()
        self._stopped = False
        self.input_format = 'case.json'

    def http(self, data):
        request = urllib.request.Request(self.endpoint, data=data, headers={
            'Authorization':'Bearer '+self.key, 'Content-Type':'application/json', 'Accept-Encoding':'identity'})
        # Do not route the task credential through an ambient personal proxy.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        with opener.open(request, timeout=self._request_timeout) as response:
            try:
                return json.loads(response.read())
            except (ValueError, UnicodeError):
                raise OfficialProtocolError('official_invalid_json') from None

    def _trace(self, ticket, suffix, value):
        # Retain operational facts, never source/prompt/response text.
        if suffix == 'request':
            value = {'message_count':len(value['messages']), 'tool_count':len(value.get('tools', [])),
                     'max_completion_tokens':value['max_completion_tokens']}
        elif suffix == 'response':
            usage = value.get('usage') if isinstance(value, dict) else None
            value = {'response_received':True, 'usage':{
                key:usage[key] for key in ('prompt_tokens', 'completion_tokens', 'total_tokens')
                if isinstance(usage, dict) and type(usage.get(key)) is int and usage[key] >= 0}}
        text = json.dumps(value, ensure_ascii=False).replace(self.key, '[REDACTED]')
        text = re.sub(r'\bsk-[A-Za-z0-9_-]+', '[REDACTED]', text)
        (self.trace/(ticket+'-'+suffix+'.json')).write_text(text+'\n', encoding='utf-8')

    def _request(self, items, tools, stage, force=None):
        if not self._lock.acquire(blocking=False):
            raise ValueError('official_request_in_progress')
        try:
            if self._stopped:
                raise ValueError('official_channel_stopped')
            if type(self.max_output) is not int or not 0 < self.max_output <= MAX_OUTPUT_TOKENS:
                raise ValueError('official_output_limit_invalid')
            converted, names = chat_tools(tools)
            messages = chat_messages(items)
            if self.input_format == 'task.json':
                if messages[0]['role'] == 'system' and isinstance(messages[0].get('content'), str):
                    messages[0]['content'] += TASK_CONTEXT
                else:
                    messages.insert(0, {'role':'system', 'content':TASK_CONTEXT})
            payload = {'model':self.model, 'messages':messages, 'store':False, 'n':1,
                       'max_completion_tokens':self.max_output, 'stream':False, 'parallel_tool_calls':False}
            if converted:
                payload['tools'] = converted
            if force:
                if force not in names:
                    raise ValueError('official_forced_tool_not_declared')
                payload['tool_choice'] = {'type':'function', 'function':{'name':force}}
            raw = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            if len(raw) > MAX_REQUEST_BYTES:
                raise ValueError('official_payload_too_large')
            self._request_timeout = self.time_budget.request_timeout(self.timeout)
            ticket = self.ledger.record_unpriced(stage, self.model)
            self.trace.mkdir(parents=True, exist_ok=True)
            self._trace(ticket, 'request', payload)
            started = time.monotonic()
            try:
                response = bounded_call(self.transport, self._request_timeout, raw)
                self._trace(ticket, 'response', response)
                if not isinstance(response, dict) or response.get('error'):
                    raise OfficialProtocolError('official_model_error')
                usage = chat_usage(response)
                self.ledger.attach_unpriced_usage(ticket, usage)
                return native_response(response, usage)
            except Exception as error:
                # A timed-out transport may still be running. Never start another one.
                self._stopped = True
                # Error messages can contain URLs or echoed request content.
                fact = {'type':type(error).__name__, 'elapsed_seconds':round(time.monotonic()-started,3),
                        'logical_request_id':uuid.uuid4().hex, 'retry_policy':'never', 'provider':'official',
                        'stage':'model_request_or_response', 'retry_scheduled':False}
                code = getattr(error, 'code', None)
                if type(code) is int or (isinstance(code, str) and re.fullmatch(r'(official|response)_[a-z_]+', code)):
                    fact['code'] = code
                try:
                    self._trace(ticket, 'error', fact)
                except (OSError, ValueError):
                    pass
                raise
        finally:
            self._lock.release()
