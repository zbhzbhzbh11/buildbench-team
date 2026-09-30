"""Bounded OpenAI-compatible Chat Completions and Responses adapters."""
import json
import os
import socket
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Provider:
    def __init__(self, base_url: str, api_key: str, model: str, timeout: int = 60,
                 protocol: str = 'chat_completions', json_mode: bool = False,
                 diagnostic_dir: Path | None = None):
        url = urllib.parse.urlsplit(base_url)
        if not url.hostname or url.username or url.password or url.query or url.fragment or (
            url.scheme != 'https' and not (url.scheme == 'http' and url.hostname in ('127.0.0.1', 'localhost', '::1'))
        ):
            raise ValueError('invalid_provider_url')
        if not api_key or not model or not 1 <= timeout <= 180 or protocol not in ('chat_completions', 'responses'):
            raise ValueError('invalid_provider_config')
        self.url = base_url.rstrip('/') + ('/responses' if protocol == 'responses' else '/chat/completions')
        self.key = api_key
        self.model = model
        self.timeout = timeout
        self.protocol = protocol
        self.json_mode = json_mode
        self.diagnostic_dir = diagnostic_dir
        self.opener = urllib.request.build_opener(NoRedirect())

    @staticmethod
    def _usage(envelope, protocol):
        usage = envelope.get('usage')
        if not isinstance(usage, dict):
            raise ValueError('model_response_missing_usage')
        fields = ('input_tokens', 'output_tokens') if protocol == 'responses' else ('prompt_tokens', 'completion_tokens')
        counts = [usage.get(name) for name in fields]
        if any(type(value) is not int or value < 0 for value in counts):
            raise ValueError('model_response_invalid_usage')
        return {'prompt_tokens': counts[0], 'completion_tokens': counts[1],
                'request_id': envelope.get('id'), 'model': envelope.get('model')}

    @classmethod
    def _parse(cls, envelope, protocol):
        if not isinstance(envelope, dict):
            raise ValueError('model_response_not_object')
        if protocol == 'responses':
            if envelope.get('status') != 'completed':
                raise ValueError('model_response_incomplete')
            messages = []
            for item in envelope.get('output', []):
                if isinstance(item, dict) and item.get('type') == 'message' and item.get('role') == 'assistant':
                    chunks = []
                    for content in item.get('content', []):
                        if isinstance(content, dict) and content.get('type') == 'output_text' and isinstance(content.get('text'), str):
                            chunks.append(content['text'])
                    if chunks:
                        messages.append(''.join(chunks))
            if not messages:
                raise ValueError('model_response_missing_output_text')
            if any(message != messages[0] for message in messages[1:]):
                raise ValueError('model_response_ambiguous_output')
            content = messages[0]
        else:
            try:
                choice = envelope['choices'][0]
                if choice.get('finish_reason') != 'stop':
                    raise ValueError('model_response_incomplete')
                content = choice['message']['content']
            except (KeyError, IndexError, TypeError):
                raise ValueError('model_response_missing_chat_message') from None
            if not isinstance(content, str):
                raise ValueError('model_response_nontext_chat_message')
        try:
            decision = json.loads(content)
        except json.JSONDecodeError:
            raise ValueError('model_response_invalid_json') from None
        if not isinstance(decision, dict):
            raise ValueError('model_response_json_not_object')
        return decision, cls._usage(envelope, protocol)

    def complete(self, prompt, history, max_output):
        if self.protocol == 'responses':
            payload = {'model': self.model, 'instructions': prompt, 'input': history,
                       'max_output_tokens': max_output, 'stream': False}
            if self.json_mode:
                payload['text'] = {'format': {'type': 'json_object'}}
        else:
            payload = {'model': self.model, 'messages': [{'role': 'system', 'content': prompt}, *history],
                       'stream': False, 'max_completion_tokens': max_output,
                       'response_format': {'type': 'json_object'}}
        body = json.dumps(payload, ensure_ascii=False).encode()
        request = urllib.request.Request(self.url, body, {'Content-Type': 'application/json',
                                                         'Authorization': 'Bearer ' + self.key})
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError('model_response_too_large')
            try:
                try:
                    envelope = json.loads(raw)
                except json.JSONDecodeError:
                    raise ValueError('model_response_invalid_envelope_json') from None
                return self._parse(envelope, self.protocol)
            except ValueError:
                if self.diagnostic_dir is not None:
                    try:
                        self.diagnostic_dir.mkdir(parents=True, exist_ok=True)
                        fd, _ = tempfile.mkstemp(prefix='model-response-invalid-', suffix='.json',
                                                  dir=self.diagnostic_dir)
                        with os.fdopen(fd, 'wb') as stream:
                            stream.write(raw)
                    except OSError:
                        pass
                raise
        except urllib.error.HTTPError as exc:
            code = exc.code
            exc.close()
            raise RuntimeError(f'model_http_{code}') from None
        except (urllib.error.URLError, TimeoutError, socket.timeout):
            raise RuntimeError('model_connection_error') from None
