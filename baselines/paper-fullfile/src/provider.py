"""Minimal OpenAI-compatible JSON responder with bounded network behavior."""
import json
import urllib.error
import urllib.parse
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Provider:
    def __init__(self, base_url: str, api_key: str, model: str, timeout: int = 60):
        url = urllib.parse.urlsplit(base_url)
        if not url.hostname or url.username or url.password or url.query or url.fragment or (
            url.scheme != 'https' and not (url.scheme == 'http' and url.hostname in ('127.0.0.1', 'localhost', '::1'))
        ):
            raise ValueError('invalid_provider_url')
        if not api_key or not model or not 1 <= timeout <= 180:
            raise ValueError('invalid_provider_config')
        self.url = base_url.rstrip('/') + '/chat/completions'
        self.key = api_key
        self.model = model
        self.timeout = timeout
        self.opener = urllib.request.build_opener(NoRedirect())

    def complete(self, prompt, history, max_output):
        body = json.dumps({'model': self.model, 'messages': [{'role': 'system', 'content': prompt}, *history],
                           'stream': False, 'max_completion_tokens': max_output,
                           'response_format': {'type': 'json_object'}}, ensure_ascii=False).encode()
        request = urllib.request.Request(self.url, body, {'Content-Type': 'application/json',
                                                         'Authorization': 'Bearer ' + self.key})
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError('model_response_too_large')
            envelope = json.loads(raw)
            choice = envelope['choices'][0]
            if choice.get('finish_reason') != 'stop':
                raise ValueError('model_output_incomplete')
            decision = json.loads(choice['message']['content'])
            usage = envelope['usage']
            return decision, {'prompt_tokens': usage['prompt_tokens'],
                              'completion_tokens': usage['completion_tokens'],
                              'request_id': envelope.get('id'), 'model': envelope.get('model')}
        except urllib.error.HTTPError as exc:
            code = exc.code
            exc.close()
            raise RuntimeError(f'model_http_{code}') from None
        except urllib.error.URLError:
            raise RuntimeError('model_connection_error') from None
        except (KeyError, IndexError, TypeError, json.JSONDecodeError):
            raise ValueError('malformed_model_response') from None
