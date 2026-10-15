"""Check chat and an agent-style tool roundtrip using synthetic input only."""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from openai import OpenAI

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    key = os.getenv('OPENAI_API_KEY') or os.getenv('API_KEY')
    base_url = os.getenv('OPENAI_API_BASE_URL') or os.getenv('API_BASE')
    model = os.getenv('LLM_MODEL')
    field = os.getenv('LLM_TOKEN_FIELD', 'max_completion_tokens')
    if not key or not base_url or not model or field not in {'max_tokens', 'max_completion_tokens'}:
        print('Load a complete model profile first; no request was sent.', file=sys.stderr)
        return 2
    output = PROJECT_ROOT / 'runs/model-probes' / datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    output.mkdir(parents=True)
    result = {'model': model, 'base_url': base_url, 'token_field': field,
              'profile': os.getenv('EVIDENT_MODEL_PROFILE'), 'status': 'failed',
              'chat_passed': False, 'tool_call_passed': False, 'tool_roundtrip_passed': False,
              'requests': 0, 'token_usage': [], 'input': 'synthetic probe; no RPM source or build logs'}
    started = time.monotonic()
    sdk = None

    def request(messages, tools=None):
        result['requests'] += 1
        kwargs = {'model': model, 'messages': messages, field: 1024}
        if tools is not None:
            kwargs['tools'] = tools
        response = sdk.chat.completions.create(**kwargs)
        if response.usage:
            result['token_usage'].append(response.usage.model_dump(exclude_none=True))
        return response

    try:
        sdk = OpenAI(api_key=key, base_url=base_url, timeout=180, max_retries=0)
        answer = request([{'role': 'user', 'content': 'Reply with the single word OK.'}])
        if not answer.choices or not answer.choices[0].message.content:
            raise ValueError('empty_chat_response')
        result['chat_passed'] = True
        tools = [{'type': 'function', 'function': {'name': 'echo_probe',
            'description': 'Return the value supplied to the probe tool.',
            'parameters': {'type': 'object', 'properties': {'value': {'type': 'string'}},
                           'required': ['value'], 'additionalProperties': False}}}]
        messages = [{'role': 'user', 'content':
            'Call echo_probe with value="evident-probe-ok", then report the tool result. You must use the tool.'}]
        first = request(messages, tools)
        message = first.choices[0].message
        calls = message.tool_calls or []
        if not calls:
            raise ValueError('tool_not_called')
        # Match the existing repair loop's message envelope, without special provider fields.
        messages.append(message.model_dump(include={'role', 'content', 'tool_calls'}, exclude_none=True))
        for call in calls:
            if call.type != 'function' or call.function.name != 'echo_probe':
                raise ValueError('unexpected_tool')
            args = json.loads(call.function.arguments)
            if args != {'value': 'evident-probe-ok'}:
                raise ValueError('wrong_tool_arguments')
            messages.append({'role': 'tool', 'tool_call_id': call.id,
                             'content': json.dumps({'value': 'evident-probe-ok'})})
        result['tool_call_passed'] = True
        final = request(messages, tools)
        final_message = final.choices[0].message
        if final_message.tool_calls or 'evident-probe-ok' not in (final_message.content or ''):
            raise ValueError('tool_roundtrip_incomplete')
        result['tool_roundtrip_passed'] = True
        result['status'] = 'passed'
    except Exception as exc:
        # Provider error bodies can contain echoed request data; save only class/status.
        result['error_type'] = type(exc).__name__
        if isinstance(getattr(exc, 'status_code', None), int):
            result['http_status'] = exc.status_code
        if isinstance(exc, ValueError) and str(exc) in {
            'empty_chat_response', 'tool_not_called', 'unexpected_tool',
            'wrong_tool_arguments', 'tool_roundtrip_incomplete'}:
            result['reason'] = str(exc)
    finally:
        if sdk is not None:
            sdk.close()
        result['elapsed_seconds'] = round(time.monotonic() - started, 3)
        (output / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'status': result['status'], 'model': model,
                      'requests': result['requests'], 'result_path': str(output / 'result.json')}, ensure_ascii=False))
    return 0 if result['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
