"""Responses / Chat Completions native adapters and strict text JSON mode."""
from __future__ import annotations
import json
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from .capabilities import Capabilities

PARAMETERS = {'list_files': ({'prefix': str, 'offset': int, 'limit': int}, []),
              'read_file': ({'path': str, 'offset': int, 'limit': int}, ['path']),
              'write_file': ({'path': str, 'content': str}, ['path', 'content']),
              'finish': ({'message': str}, [])}


def strict_json(text):
    def pairs(items):
        if len(items) != len({k for k, _ in items}):
            raise ValueError('duplicate_json_keys')
        return dict(items)
    if not isinstance(text, str):
        raise ValueError('invalid_arguments_json')
    try:
        return json.loads(text, object_pairs_hook=pairs,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite_json')))
    except json.JSONDecodeError:
        raise ValueError('invalid_arguments_json') from None


def utf8_value(value):
    if isinstance(value, str):
        try:
            value.encode('utf-8')
            return True
        except UnicodeEncodeError:
            return False
    if isinstance(value, list):
        return all(utf8_value(item) for item in value)
    if isinstance(value, dict):
        return all(utf8_value(k) and utf8_value(v) for k, v in value.items())
    return True


def action(name, arguments):
    if not isinstance(name, str) or name not in PARAMETERS:
        raise ValueError('unknown_tool')
    fields, required = PARAMETERS[name]
    if (type(arguments) is not dict or not set(required).issubset(arguments) or
        not set(arguments).issubset(fields) or any(type(v) is not fields[k] for k, v in arguments.items())):
        raise ValueError('invalid_tool_parameters')
    if any(n in arguments and (arguments[n] < 0 or (n == 'limit' and arguments[n] == 0)) for n in ('offset', 'limit')):
        raise ValueError('invalid_page_range')
    try:
        for value in arguments.values():
            if isinstance(value, str):
                value.encode('utf-8')
    except UnicodeEncodeError:
        raise ValueError('invalid_utf8_text') from None
    return {'action': name, **arguments}


@dataclass
class ToolCall:
    id: str | None
    name: str | None
    arguments: str | None
    decision: dict | None = None
    error: str | None = None


@dataclass
class ModelResponse:
    calls: list[ToolCall] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)
    usage: dict | None = None
    error: str | None = None
    pairable: bool = True
    status: str | None = None
    evidence: str | None = None


class TransportError(RuntimeError):
    def __init__(self, code, stage='transport', recoverable=True):
        super().__init__(code)
        self.code, self.stage, self.recoverable = code, stage, recoverable


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Provider:
    def __init__(self, base_url, api_key, model, timeout=60, protocol='chat_completions',
                 json_mode=False, diagnostic_dir: Path | None = None, native_tools=False,
                 native_call_policy=None, provider_id='openai', mode=None, parameters=None):
        if not api_key:
            raise ValueError('missing_provider_key')
        if native_call_policy not in (None, 'batch'):
            raise ValueError('obsolete_native_call_policy')
        self.mode = mode or ('native' if native_tools else 'json')
        self.capabilities = Capabilities(provider_id, protocol, self.mode, model, base_url, timeout, parameters or {})
        self.url, self.model, self.timeout = self.capabilities.url, model, timeout
        self.protocol, self.key, self.diagnostic_dir = protocol, api_key, diagnostic_dir
        self.native_tools, self.json_mode = self.mode == 'native', self.mode == 'json'
        self.opener = urllib.request.build_opener(NoRedirect())
        self.response_number = 0

    @staticmethod
    def _usage(envelope, protocol):
        raw = envelope.get('usage')
        if not isinstance(raw, dict):
            return None
        names = ('input_tokens', 'output_tokens') if protocol == 'responses' else ('prompt_tokens', 'completion_tokens')
        counts = [raw.get(n) for n in names]
        if any(type(x) is not int or x < 0 for x in counts):
            return None
        return {'prompt_tokens': counts[0], 'completion_tokens': counts[1], 'raw': raw,
                'request_id': envelope.get('id'), 'model': envelope.get('model')}

    def tools(self):
        result = []
        for name, (fields, required) in PARAMETERS.items():
            properties = {k: {'type': 'string' if t is str else 'integer'} for k, t in fields.items()}
            if self.capabilities.strict:
                for k in set(fields) - set(required):
                    properties[k]['type'] = [properties[k]['type'], 'null']
                required = list(fields)
            function = {'name': name, 'description': {
                'list_files': 'Page paths; offset counts entries, limit at most 200.',
                'read_file': 'Page UTF-8 by Unicode code points, at most 4096. Read all pages of one hash before replacing.',
                'write_file': 'Replace an existing fully read current version with ENTIRE UTF-8 text. New files unsupported.',
                'finish': 'End alone with a candidate summary; never proves build success.'}[name],
                'parameters': {'type': 'object', 'properties': properties, 'required': required, 'additionalProperties': False}}
            if self.capabilities.provider == 'openai':
                function['strict'] = self.capabilities.strict
            result.append({'type': 'function', **function} if self.protocol == 'responses' else {'type': 'function', 'function': function})
        return result

    def payload(self, prompt, history, max_output):
        cap = self.capabilities
        if type(max_output) is not int or not 1 <= max_output <= cap.output_limit:
            raise ValueError('output_limit_exceeds_profile')
        if self.protocol == 'responses':
            body = {'model': self.model, 'instructions': prompt, 'input': history, cap.output_parameter: max_output, 'stream': False}
            if cap.provider == 'openai':
                body.update(store=False, include=['reasoning.encrypted_content'])
        else:
            body = {'model': self.model, 'messages': [{'role': 'system', 'content': prompt}, *history],
                    cap.output_parameter: max_output, 'stream': False}
        body.update(cap.parameters)
        if self.native_tools:
            body.update(tools=self.tools(), tool_choice=cap.tool_choice)
            if cap.provider == 'openai':
                body['parallel_tool_calls'] = False
        elif cap.json_format:
            body.update({'text': {'format': {'type': 'json_object'}}} if self.protocol == 'responses' else {'response_format': {'type': 'json_object'}})
        return body

    def parse(self, envelope):
        batch = ModelResponse()
        if not isinstance(envelope, dict):
            batch.error = 'invalid_response_envelope'
            return batch
        batch.usage = self._usage(envelope, self.protocol)
        if not utf8_value(envelope):
            batch.error, batch.pairable = 'invalid_utf8_text', False
            return batch
        texts, raw_calls = [], []
        if self.protocol == 'responses':
            batch.status = envelope.get('status')
            output = envelope.get('output')
            if not isinstance(output, list):
                batch.error = 'invalid_response_output'
                return batch
            for item in output:
                if not isinstance(item, dict):
                    batch.error = 'invalid_response_item'
                elif item.get('type') == 'function_call':
                    raw_calls.append((item.get('call_id'), item.get('name'), item.get('arguments')))
                    batch.history.append({k: item[k] for k in ('type', 'id', 'call_id', 'name', 'arguments') if k in item})
                elif item.get('type') == 'reasoning':
                    fields = ('type', 'id', 'content') if self.capabilities.provider == 'deepseek' else ('type', 'id', 'summary', 'content', 'encrypted_content')
                    batch.history.append({k: item[k] for k in fields if k in item})
                elif item.get('type') == 'message' and item.get('role') == 'assistant':
                    chunks = item.get('content')
                    if not isinstance(chunks, list) or any(not isinstance(c, dict) or c.get('type') != 'output_text' or not isinstance(c.get('text'), str) for c in chunks):
                        batch.error = 'unsupported_output_content'
                    else:
                        texts.append(''.join(c['text'] for c in chunks))
                else:
                    batch.error = 'unsupported_response_item'
            if batch.status != 'completed':
                batch.error = 'output_incomplete'
        else:
            choices = envelope.get('choices')
            if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
                batch.error = 'invalid_chat_choices'
                return batch
            choice, message = choices[0], choices[0].get('message')
            if not isinstance(message, dict):
                batch.error = 'invalid_chat_message'
                return batch
            batch.status = choice.get('finish_reason')
            if batch.status not in ('stop', 'tool_calls'):
                batch.error = 'output_incomplete'
            content = message.get('content')
            if content is not None:
                if isinstance(content, str):
                    texts.append(content)
                else:
                    batch.error = 'unsupported_output_content'
            calls = message.get('tool_calls', [])
            if not isinstance(calls, list):
                batch.error = 'invalid_tool_calls'
                return batch
            for c in calls:
                if not isinstance(c, dict) or c.get('type') != 'function' or not isinstance(c.get('function'), dict):
                    batch.error, batch.pairable = 'invalid_tool_call', False
                else:
                    raw_calls.append((c.get('id'), c['function'].get('name'), c['function'].get('arguments')))
            if calls or self.mode == 'json' or any(isinstance(message.get(k), str) for k in self.capabilities.history_fields):
                assistant = {'role': 'assistant', 'content': content}
                if calls:
                    # Keep only wire fields, never blindly re-serialize the SDK object.
                    assistant['tool_calls'] = [{'id': c.get('id'), 'type': 'function', 'function': {
                        k: c['function'][k] for k in ('name', 'arguments') if k in c['function']}}
                        for c in calls if isinstance(c, dict) and isinstance(c.get('function'), dict)]
                for name in self.capabilities.history_fields:
                    if isinstance(message.get(name), str):
                        assistant[name] = message[name]
                batch.history.append(assistant)
        ids = []
        for cid, name, arguments in raw_calls:
            tool = ToolCall(cid, name, arguments)
            if not isinstance(cid, str) or not cid.strip() or not isinstance(name, str) or not isinstance(arguments, str):
                batch.pairable = False
            ids.append(cid)
            try:
                args = strict_json(arguments)
                if self.capabilities.strict and isinstance(args, dict) and name in PARAMETERS:
                    if not set(args).issubset(PARAMETERS[name][0]):
                        raise ValueError('invalid_tool_parameters')
                    args = {k: v for k, v in args.items() if v is not None or k in PARAMETERS[name][1]}
                tool.decision = action(name, args)
            except (ValueError, TypeError) as exc:
                tool.error = str(exc) if isinstance(exc, ValueError) else 'invalid_tool_parameters'
            batch.calls.append(tool)
        if len(set(str(i) for i in ids)) != len(ids):
            batch.pairable = False
        if not batch.pairable:
            batch.error = 'invalid_or_duplicate_call_id'
        if self.native_tools:
            if texts and any(t.strip() for t in texts) and not batch.error:
                batch.error = 'body_dsml' if any('DSML' in t for t in texts) else 'body_text_in_native_mode'
            if not batch.calls and not batch.error:
                batch.error = 'no_action'
        else:
            if raw_calls:
                batch.error, batch.pairable = 'native_calls_in_json_mode', False
            elif len(texts) != 1:
                batch.error = batch.error or ('multiple_text_actions' if len(texts) > 1 else 'no_action')
            elif not batch.error:
                try:
                    parsed = strict_json(texts[0])
                    if type(parsed) is not dict:
                        raise ValueError('json_action_not_object')
                    tool = ToolCall(None, parsed.get('action'), texts[0])
                    tool.decision = action(parsed.get('action'), {k: v for k, v in parsed.items() if k != 'action'})
                    batch.calls = [tool]
                    if self.protocol == 'responses':
                        batch.history.append({'role': 'assistant', 'content': texts[0]})
                except (ValueError, TypeError) as exc:
                    batch.error = 'body_dsml' if 'DSML' in texts[0] else (str(exc) if isinstance(exc, ValueError) else 'invalid_tool_parameters')
        if len(batch.calls) > 8:
            batch.error = 'too_many_tool_calls'
        return batch

    def complete(self, prompt, history, max_output):
        body = json.dumps(self.payload(prompt, history, max_output), ensure_ascii=False).encode()
        request = urllib.request.Request(self.url, body, {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + self.key})
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                raw = response.read(1024 * 1024 + 1)
        except urllib.error.HTTPError as exc:
            code = exc.code
            exc.close()
            raise TransportError(f'model_http_{code}', 'authentication' if code in (401, 403) else
                                 ('configuration' if code in (400, 404, 422) else 'transport'), code in (408, 429, 500, 502, 503, 504, 524)) from None
        except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError):
            raise TransportError('model_connection_error') from None
        self.response_number += 1
        evidence = None
        if self.diagnostic_dir is not None:
            self.diagnostic_dir.mkdir(parents=True, exist_ok=True)
            evidence = f'model-response-{self.response_number:04d}.json'
            (self.diagnostic_dir / evidence).write_bytes(raw)
        try:
            batch = self.parse(strict_json(raw.decode('utf-8')))
            if len(raw) > 1024 * 1024:
                batch.error = 'model_response_too_large'
        except (ValueError, UnicodeDecodeError):
            batch = ModelResponse(error='invalid_response_envelope')
        batch.evidence = evidence
        if self.diagnostic_dir is not None:
            with (self.diagnostic_dir / 'provider-usage.jsonl').open('a', encoding='utf-8') as stream:
                stream.write(json.dumps({'response': evidence, 'usage': batch.usage, 'error': batch.error}) + '\n')
        return batch

    def feedback(self, history, batch, receipts, correction=None):
        if self.mode == 'native' and batch.pairable and batch.calls:
            history.extend(batch.history)
            for call, receipt in zip(batch.calls, receipts):
                content = json.dumps(receipt, ensure_ascii=False)
                history.append({'type': 'function_call_output', 'call_id': call.id, 'output': content} if self.protocol == 'responses' else
                               {'role': 'tool', 'tool_call_id': call.id, 'content': content})
        elif self.mode == 'json' and not batch.error:
            history.extend(batch.history)
            history.append({'role': 'user', 'content': json.dumps(receipts[0], ensure_ascii=False)})
        elif self.protocol == 'chat_completions' and not batch.calls and batch.history:
            # DeepSeek requires reasoning_content even for no-tool turns during a tools conversation.
            history.extend(batch.history)
        elif self.protocol == 'responses':
            history.extend(item for item in batch.history if item.get('type') == 'reasoning')
        if correction:
            history.append({'role': 'user', 'content': json.dumps({'correction': correction, 'acceptable':
                'Call declared tools only; finish alone.' if self.native_tools else
                'Exactly one JSON action object; no prose, fences, DSML or duplicate keys.'})})
