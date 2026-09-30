"""Isolated full-file tool controller for the public competition protocol."""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import stat
import tempfile
import time
from pathlib import Path

PROMPT_VERSION = "paper-fullfile-competition.1"
MAX_FILE = 1024 * 1024
MAX_RESULT = 24000
FORBIDDEN = {'.git', '.env', '.ssh', '.venv', '.pc', '__pycache__', 'node_modules'}
SECRET_NAMES = {'id_rsa', 'id_ed25519', '.netrc', 'credentials', 'secrets.json'}
SECRET_SUFFIXES = ('.pem', '.key', '.p12', '.pfx')


def protected(name: str) -> bool:
    lower = name.lower()
    return lower in FORBIDDEN or lower in SECRET_NAMES or lower.startswith('.env') or lower.endswith(SECRET_SUFFIXES)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def prompt_for(case: dict, template: str) -> str:
    platform = case.get('platform', {})
    source, target = platform.get('source_arch'), platform.get('target_arch')
    if not source or not target:
        case_id = case.get('case_id', '')
        if '-amd64-arm64-' in case_id:
            source, target = 'x86_64', 'aarch64'
        elif '-arm64-amd64-' in case_id:
            source, target = 'aarch64', 'x86_64'
        else:
            source, target = 'unspecified', 'unspecified'
    if source not in ('x86_64', 'aarch64', 'unspecified') or target not in ('x86_64', 'aarch64', 'unspecified') or (source == target and source != 'unspecified'):
        raise ValueError('invalid_case_architecture')
    return template.replace('{source_arch}', source).replace('{target_arch}', target)


def log_excerpt(data: bytes) -> str:
    if len(data) <= 32000:
        return data.decode('utf-8', 'replace')
    head = data[:4000].rsplit(b'\n', 1)[0]
    tail = data[-26000:]
    line_end = tail.find(b'\n')
    if line_end >= 0:
        tail = tail[line_end + 1:]
    return (head + b'\n[... middle of build log omitted ...]\n' + tail).decode('utf-8', 'replace')


class Files:
    def __init__(self, root: Path):
        self.root = root.resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError('missing_repo')

    def path(self, relative: str, existing: bool = True) -> Path:
        if not isinstance(relative, str) or len(relative) > 512 or not relative or '\\' in relative:
            raise ValueError('invalid_path')
        parts = relative.split('/')
        if any(p in ('', '.', '..') or protected(p) or any(ord(c) < 32 for c in p) for p in parts):
            raise ValueError('invalid_path')
        target = self.root.joinpath(*parts)
        current = self.root
        for part in parts:
            current = current / part
            if current.is_symlink():
                raise ValueError('symlink_path')
        if not target.resolve(strict=False).is_relative_to(self.root):
            raise ValueError('path_escape')
        if existing and (not target.is_file() or not stat.S_ISREG(target.stat().st_mode)):
            raise ValueError('missing_file')
        return target

    def list(self, prefix: str = '') -> dict:
        base = self.path(prefix, False) if prefix else self.root
        if not base.is_dir():
            raise ValueError('missing_directory')
        found = []
        for parent, dirs, names in os.walk(base, followlinks=False):
            dirs[:] = sorted(d for d in dirs if not protected(d))
            for name in sorted(names):
                p = Path(parent) / name
                rel = p.relative_to(self.root).as_posix()
                if len(found) >= 200:
                    return {'paths': found, 'truncated': True}
                if not protected(name):
                    found.append({'path': rel, 'kind': 'symlink' if p.is_symlink() else 'file'})
        return {'paths': found, 'truncated': False}

    def read(self, relative: str) -> dict:
        p = self.path(relative)
        if p.stat().st_size > MAX_FILE:
            raise ValueError('file_too_large')
        data = p.read_bytes()
        if b'\0' in data:
            raise ValueError('binary_file')
        try:
            content = data.decode('utf-8')
        except UnicodeDecodeError as exc:
            raise ValueError('non_utf8_file') from exc
        return {'path': relative, 'sha256': sha(data), 'content': content}

    def write(self, relative: str, content: str) -> dict:
        if not isinstance(content, str):
            raise ValueError('invalid_content')
        data = content.encode('utf-8')
        if len(data) > MAX_FILE or b'\0' in data:
            raise ValueError('file_too_large_or_binary')
        p = self.path(relative, False)
        parts = relative.lower().split('/')
        if any(part in ('tests', 'testing', '.github') or part.startswith('test_') for part in parts):
            raise ValueError('test_files_are_read_only')
        if p.name in ('case.json', 'task.json', 'manifest.json', 'agent-result.json', 'build-result.json') or p.suffix in ('.log', '.dsc', '.patch', '.diff', '.zip', '.gz', '.xz'):
            raise ValueError('metadata_or_archive_read_only')
        if p.exists() and not p.is_file():
            raise ValueError('not_regular_file')
        if p.exists() and p.stat().st_nlink != 1:
            raise ValueError('hardlinked_file')
        if not p.parent.is_dir():
            raise ValueError('missing_parent')
        old = p.read_bytes() if p.exists() else b''
        old_text = old.decode('utf-8', 'replace')
        for pattern in (r'\|\|\s*(?:true|:)', r'\b(?:nocheck|skip_tests|skiptests|disable-tests)\b',
                        r'\b(?:exit\s+0|set\s+\+e)\b', r'\b(?:pytest\.skip|unittest\.skip)\b'):
            if len(re.findall(pattern, content, re.I)) > len(re.findall(pattern, old_text, re.I)):
                raise ValueError('possible_test_or_build_bypass')
        if old == data:
            return {'path': relative, 'changed': False, 'sha256': sha(data)}
        mode = stat.S_IMODE(p.stat().st_mode) if p.exists() else 0o644
        fd, temp = tempfile.mkstemp(prefix='.fullfile-', dir=p.parent)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
            os.chmod(temp, mode)
            os.replace(temp, p)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
        diff = ''.join(difflib.unified_diff(old.decode('utf-8', 'replace').splitlines(True), content.splitlines(True),
                                            fromfile='a/' + relative, tofile='b/' + relative))
        return {'path': relative, 'changed': True, 'before_sha256': sha(old), 'sha256': sha(data), 'diff': diff[:MAX_RESULT]}


def _json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def run(root: Path, provider, model: str, template: str, *, max_rounds: int = 12,
        max_tokens: int = 80000, max_seconds: int = 600, max_cost: float = 0,
        input_price_per_m: float = 0, output_price_per_m: float = 0, currency: str = 'USD',
        code_commit: str = 'unknown', provider_base_url: str = 'unknown',
        pricing_basis: str = 'configured_per_million_token_prices',
        dataset_sha256: str = 'unknown') -> dict:
    if currency not in ('USD', 'CNY'):
        raise ValueError('unsupported_currency')
    started = time.monotonic()
    output = root / 'output'
    output.mkdir(exist_ok=True)
    events_path = output / 'events.jsonl'
    events_path.write_text('', encoding='utf-8')
    metadata_path = root / 'input/case.json'
    if not metadata_path.is_file():
        metadata_path = root / 'input/task.json'
    case = json.loads(metadata_path.read_text(encoding='utf-8'))
    case_id = case.get('case_id', 'unknown')
    prompt = prompt_for(case, template)
    fs = Files(root / 'work/repo')
    log_path = root / 'input/initial-build.log'
    log_data = log_path.read_bytes()
    log = log_excerpt(log_data)
    history = [{'role': 'user', 'content': json.dumps({'case': case, 'initial_failure_log': log}, ensure_ascii=False)}]
    usage = {'input_tokens': 0, 'output_tokens': 0, 'total_tokens': 0, 'cost': 0.0,
             'unmetered_reserved_cost': 0.0, 'currency': currency, 'model_calls': 0}
    changed = {}
    read_paths = set()
    calls = set()
    last_input_bytes = None
    last_prompt_tokens = None
    status, error, message = 'completed', None, ''

    def event(value):
        with events_path.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(value, ensure_ascii=False, sort_keys=True) + '\n')

    protocol = getattr(provider, 'protocol', None)
    event({'event': 'start', 'case_id': case_id, 'model': model, 'prompt_version': PROMPT_VERSION,
           'prompt_sha256': sha(prompt.encode()), 'code_commit': code_commit, 'dataset_sha256': dataset_sha256,
           'initial_log_sha256': sha(log_data), 'initial_log_bytes': len(log_data),
           'initial_log_excerpt': 'full' if len(log_data) <= 32000 else 'head4000_tail26000',
           'provider_base_url': provider_base_url, 'pricing_basis': pricing_basis,
           'dataset_version': case.get('release', {}).get('version', 'unknown'),
           'model_parameters': {'protocol': protocol if isinstance(protocol, str) else 'test_double',
                                'max_output_tokens': 16000,
                                'json_mode': getattr(provider, 'json_mode', None) if isinstance(protocol, str) else None},
           'limits': {'rounds': max_rounds, 'tokens': max_tokens, 'seconds': max_seconds,
                      'max_cost': max_cost, 'currency': currency,
                      'input_price_per_m': input_price_per_m, 'output_price_per_m': output_price_per_m}})
    try:
        for round_number in range(1, max_rounds + 1):
            if time.monotonic() - started > max_seconds:
                raise RuntimeError('time_budget_exhausted')
            if usage['total_tokens'] >= max_tokens or (max_cost and usage['cost'] + usage['unmetered_reserved_cost'] >= max_cost):
                raise RuntimeError('model_budget_exhausted')
            input_bytes = len(prompt.encode()) + len(json.dumps(history, ensure_ascii=False).encode())
            estimated_input = (input_bytes if last_prompt_tokens is None else
                               last_prompt_tokens + max(0, input_bytes - last_input_bytes) + 256)
            if usage['total_tokens'] + estimated_input + 16000 > max_tokens:
                raise RuntimeError('token_reservation_exhausted')
            estimated_cost = (estimated_input * input_price_per_m + 16000 * output_price_per_m) / 1_000_000
            if max_cost and usage['cost'] + usage['unmetered_reserved_cost'] + estimated_cost > max_cost:
                raise RuntimeError('cost_reservation_exhausted')
            usage['model_calls'] += 1
            try:
                decision, meter = provider.complete(prompt, history, 16000)
            except Exception:
                usage['unmetered_reserved_cost'] = round(usage['unmetered_reserved_cost'] + estimated_cost, 8)
                raise
            if type(decision) is not dict or type(meter) is not dict:
                raise ValueError('malformed_model_response')
            ins, outs = meter.get('prompt_tokens'), meter.get('completion_tokens')
            if type(ins) is not int or type(outs) is not int or min(ins, outs) < 0:
                raise ValueError('missing_token_usage')
            usage['input_tokens'] += ins
            usage['output_tokens'] += outs
            usage['total_tokens'] += ins + outs
            last_input_bytes, last_prompt_tokens = input_bytes, ins
            usage['cost'] = round((usage['input_tokens'] * input_price_per_m + usage['output_tokens'] * output_price_per_m) / 1_000_000, 8)
            event({'event': 'model_decision', 'round': round_number, 'decision': decision, 'usage': meter})
            if usage['total_tokens'] > max_tokens or (max_cost and usage['cost'] + usage['unmetered_reserved_cost'] > max_cost):
                raise RuntimeError('model_budget_exhausted')
            action = decision.get('action')
            if action == 'finish':
                message = str(decision.get('message', ''))[:1000]
                break
            if action not in {'list_files', 'read_file', 'write_file'}:
                raise ValueError('unknown_action')
            args = {k: decision.get(k) for k in ('path', 'prefix', 'content') if k in decision}
            signature = sha(json.dumps({'action': action, 'args': args}, sort_keys=True).encode())
            if signature in calls:
                raise ValueError('repeated_tool_call')
            calls.add(signature)
            try:
                if action == 'list_files':
                    result = fs.list(decision.get('prefix', ''))
                elif action == 'read_file':
                    result = fs.read(decision['path'])
                    read_paths.add(decision['path'])
                else:
                    if decision['path'] not in read_paths:
                        raise ValueError('read_before_write_required')
                    result = fs.write(decision['path'], decision['content'])
                    if result['changed']:
                        changed[decision['path']] = result['sha256']
                feedback = {'ok': True, 'result': result}
            except (ValueError, KeyError, TypeError) as exc:
                feedback = {'ok': False, 'error': str(exc)[:200]}
            event({'event': 'tool_result', 'round': round_number, 'action': action, 'args_sha256': signature,
                   'feedback': feedback if action != 'write_file' else {'ok': feedback['ok'], 'result': feedback.get('result'), 'error': feedback.get('error')}})
            history.append({'role': 'assistant', 'content': json.dumps(decision, ensure_ascii=False)})
            history.append({'role': 'user', 'content': json.dumps(feedback, ensure_ascii=False)[:MAX_RESULT]})
            if len(json.dumps(history).encode()) > 240000:
                raise RuntimeError('context_budget_exhausted')
        else:
            raise RuntimeError('round_budget_exhausted')
    except ValueError as exc:
        status, error = 'model_error', str(exc)
    except RuntimeError as exc:
        status, error = 'model_error', str(exc)
    except Exception as exc:
        status, error = 'model_error', type(exc).__name__
    result = {'schema_version': '0.1', 'status': 'completed', 'message': message or error or 'Repair attempt completed.',
              'baseline_status': status if status != 'completed' else ('unverified_patch' if changed else 'no_repair'),
              'error': error, 'case_id': case_id, 'changed_paths': sorted(changed), 'usage': usage,
              'elapsed_seconds': round(time.monotonic() - started, 3), 'model': model,
              'prompt_version': PROMPT_VERSION, 'prompt_sha256': sha(prompt.encode()),
              'code_commit': code_commit, 'dataset_sha256': dataset_sha256,
              'dataset_version': case.get('release', {}).get('version', 'unknown'),
              'provider_base_url': provider_base_url, 'pricing_basis': pricing_basis}
    _json(output / 'agent-result.json', result)
    event({'event': 'finish', 'baseline_status': result['baseline_status'], 'changed_paths': sorted(changed)})
    return result
