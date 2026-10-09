"""Shared bounded controller for the independently numbered FullFile method .2."""
from __future__ import annotations
import hashlib
import json
import math
import time
from pathlib import Path
from .files import Files, MAX_FILE
from .provider import ModelResponse, ToolCall, TransportError, action

PROMPT_VERSION = 'paper-fullfile-reliability.2'
MAX_OUTPUT = 16000
MAX_CONTEXT_BYTES = 240000


def sha(data):
    return hashlib.sha256(data).hexdigest()


def prompt_for(case, template):
    platform = case.get('platform', {})
    source, target = platform.get('source_arch'), platform.get('target_arch')
    if not source or not target:
        cid = case.get('case_id', '')
        source, target = (('x86_64', 'aarch64') if '-amd64-arm64-' in cid else
                          ('aarch64', 'x86_64') if '-arm64-amd64-' in cid else ('unspecified', 'unspecified'))
    if source not in ('x86_64', 'aarch64', 'unspecified') or target not in ('x86_64', 'aarch64', 'unspecified') or (source == target and source != 'unspecified'):
        raise ValueError('invalid_case_architecture')
    return template.replace('{source_arch}', source).replace('{target_arch}', target)


def log_excerpt(data):
    if len(data) <= 32000:
        return data.decode('utf-8', 'replace')
    head = data[:4000].rsplit(b'\n', 1)[0]
    tail = data[-26000:]
    end = tail.find(b'\n')
    if end >= 0:
        tail = tail[end + 1:]
    return (head + b'\n[... middle of build log omitted ...]\n' + tail).decode('utf-8', 'replace')


def _json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')


class Stop(RuntimeError):
    def __init__(self, code, kind='protocol_failure', stage='controller', cause=None, evidence=None):
        super().__init__(code)
        self.details = {'code': code, 'stage': stage, 'cause': cause or code,
                        'recoverable': False, 'evidence': evidence}
        self.kind = kind


def run(root, provider, model, template, *, max_rounds=12, max_tokens=80000, max_seconds=600,
        max_cost=0, input_price_per_m=0, output_price_per_m=0, currency='USD', code_commit='unknown',
        provider_base_url='unknown', pricing_basis='configured_per_million_token_prices', dataset_sha256='unknown'):
    if currency not in ('USD', 'CNY'):
        raise ValueError('unsupported_currency')
    if any(type(x) is not int or x <= 0 for x in (max_rounds, max_tokens, max_seconds)) or any(
        not math.isfinite(x) or x < 0 for x in (max_cost, input_price_per_m, output_price_per_m)):
        raise ValueError('invalid_controller_budget')
    started = time.monotonic()
    output = root / 'output'; output.mkdir(exist_ok=True)
    events_path = output / 'events.jsonl'; events_path.write_text('', encoding='utf-8')
    def event(value):
        with events_path.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(value, ensure_ascii=False, sort_keys=True) + '\n')
    metadata = root / 'input/case.json'
    if not metadata.is_file():
        metadata = root / 'input/task.json'
    case = json.loads(metadata.read_text(encoding='utf-8'))
    prompt = prompt_for(case, template)
    mode = getattr(provider, 'mode', 'json')
    if not isinstance(mode, str):  # legacy local test doubles only; real Provider always has an explicit mode
        mode = 'json'
    prompt += ('\nUse declared native tools only. Do not emit action JSON in prose. Finish alone.' if mode == 'native' else
               '\nReturn exactly one JSON action object per turn. No prose, fences or DSML.\n'
               '{"action":"list_files","prefix":"","offset":0,"limit":100}\n'
               '{"action":"read_file","path":"relative/path","offset":0,"limit":4096}\n'
               '{"action":"write_file","path":"relative/path","content":"ENTIRE current UTF-8 file"}\n'
               '{"action":"finish","message":"candidate summary"}')
    fs = Files(root / 'work/repo')
    initial_tree = fs.snapshot()
    log_data = (root / 'input/initial-build.log').read_bytes()
    history = [{'role': 'user', 'content': json.dumps({'case': case, 'initial_failure_log': log_excerpt(log_data)}, ensure_ascii=False)}]
    usage = {'input_tokens': 0, 'output_tokens': 0, 'total_tokens': 0, 'cost': 0.0,
             'unmetered_reserved_cost': 0.0, 'unmetered_reserved_tokens': 0, 'unmetered_calls': 0,
             'currency': currency, 'model_calls': 0, 'ledger': []}
    cap = getattr(provider, 'capabilities', None)
    cap = cap if hasattr(cap, 'public') and isinstance(getattr(cap, 'reasoning_reservation', None), int) else None
    extra_output = cap.reasoning_reservation if cap else 0
    reads, written, semantic, tool_errors = {}, set(), [], []
    seen_ids = set()
    corrections = transport_retries = repeated = 0
    previous_signature = previous_state = None
    completed, error, details, message, kind = False, None, None, '', 'protocol_failure'
    event({'event': 'start', 'case_id': case.get('case_id', 'unknown'), 'model': model,
           'prompt_version': PROMPT_VERSION, 'prompt_sha256': sha(prompt.encode()), 'code_commit': code_commit,
           'dataset_sha256': dataset_sha256, 'initial_log_sha256': sha(log_data), 'initial_log_bytes': len(log_data),
           'initial_log_excerpt': 'full' if len(log_data) <= 32000 else 'head4000_tail26000',
           'provider_base_url': provider_base_url, 'pricing_basis': pricing_basis,
           'model_parameters': cap.public() if cap else {'action_mode': mode, 'protocol': 'local_test_double'},
           'limits': {'rounds': max_rounds, 'tokens': max_tokens, 'seconds': max_seconds,
                      'output_tokens': MAX_OUTPUT, 'context_bytes': MAX_CONTEXT_BYTES, 'max_cost': max_cost}})

    def hard_limits():
        if time.monotonic() - started >= max_seconds:
            raise Stop('time_budget_exhausted', 'budget_termination', 'budget')
        if usage['total_tokens'] + usage['unmetered_reserved_tokens'] > max_tokens or (
            max_cost and usage['cost'] + usage['unmetered_reserved_cost'] > max_cost):
            raise Stop('model_budget_exhausted', 'budget_termination', 'budget')

    def meter_request(batch, reserve_tokens, reserve_cost):
        meter = batch.usage
        record = {'call': usage['model_calls'], 'evidence': batch.evidence, 'raw_usage': meter.get('raw') if meter else None,
                  'usage_known': meter is not None}
        if meter:
            ins, outs = meter['prompt_tokens'], meter['completion_tokens']
            usage['input_tokens'] += ins; usage['output_tokens'] += outs
            usage['total_tokens'] += ins + outs
            usage['cost'] = round((usage['input_tokens'] * input_price_per_m + usage['output_tokens'] * output_price_per_m) / 1_000_000, 8)
            record.update(input_tokens=ins, output_tokens=outs, reserved_tokens=0, reserved_cost=0)
        else:
            usage['unmetered_calls'] += 1
            usage['unmetered_reserved_tokens'] += reserve_tokens
            usage['unmetered_reserved_cost'] = round(usage['unmetered_reserved_cost'] + reserve_cost, 8)
            record.update(reserved_tokens=reserve_tokens, reserved_cost=reserve_cost)
        usage['ledger'].append(record)
        event({'event': 'usage', **record})

    def track_read(result):
        path = result['path']
        current = reads.get(path)
        if not current or current['hash'] != result['sha256']:
            current = {'hash': result['sha256'], 'total': result['total_chars'], 'ranges': []}
            reads[path] = current
        current['ranges'].append((result['offset'], result['end']))
        end = 0
        for a, b in sorted(current['ranges']):
            if a > end:
                break
            end = max(end, b)
        current['complete'] = end == current['total']

    try:
        while not completed:
            hard_limits()
            if usage['model_calls'] >= max_rounds:
                raise Stop('round_budget_exhausted', 'budget_termination', 'budget')
            # Count the actual serialized request, including schemas and provider extras.
            request = provider.payload(prompt, history, MAX_OUTPUT) if cap else {'prompt': prompt, 'history': history}
            input_bytes = len(json.dumps(request, ensure_ascii=False).encode())
            if input_bytes > MAX_CONTEXT_BYTES:
                raise Stop('context_budget_exhausted', 'tool_capability_limit', 'capability')
            estimated_input = input_bytes  # UTF-8 bytes conservatively upper-bound normal tokenizer counts
            reserve_tokens = estimated_input + MAX_OUTPUT + extra_output
            reserve_cost = (estimated_input * input_price_per_m + (MAX_OUTPUT + extra_output) * output_price_per_m) / 1_000_000
            if usage['total_tokens'] + usage['unmetered_reserved_tokens'] + reserve_tokens > max_tokens:
                raise Stop('token_reservation_exhausted', 'budget_termination', 'budget')
            if max_cost and usage['cost'] + usage['unmetered_reserved_cost'] + reserve_cost > max_cost:
                raise Stop('cost_reservation_exhausted', 'budget_termination', 'budget')
            usage['model_calls'] += 1
            original_timeout = getattr(provider, 'timeout', None)
            if cap:
                provider.timeout = min(original_timeout, max(0.001, max_seconds - (time.monotonic() - started)))
            try:
                returned = provider.complete(prompt, history, MAX_OUTPUT)
            except TransportError as exc:
                meter_request(ModelResponse(), reserve_tokens, reserve_cost)
                hard_limits()
                event({'event': 'error', 'code': exc.code, 'stage': exc.stage, 'recoverable': exc.recoverable})
                if not exc.recoverable or transport_retries >= 2:
                    raise Stop(exc.code, 'protocol_failure', exc.stage)
                transport_retries += 1
                if usage['model_calls'] >= max_rounds:
                    raise Stop('round_budget_exhausted', 'budget_termination', 'budget')
                delay = min(0.1 * (2 ** (transport_retries - 1)), 0.5, max(0, max_seconds - (time.monotonic() - started)))
                time.sleep(delay)
                continue
            except Exception as exc:
                meter_request(ModelResponse(), reserve_tokens, reserve_cost)
                raise Stop(str(exc) if isinstance(exc, (ValueError, RuntimeError)) else type(exc).__name__, stage='provider') from None
            finally:
                if cap:
                    provider.timeout = original_timeout
            if isinstance(returned, ModelResponse):
                batch = returned
            else:  # retained local offline test-provider contract, never used to switch real API modes
                try:
                    decision, meter = returned
                    validated = action(decision.get('action'), {k: v for k, v in decision.items() if k != 'action'})
                    batch = ModelResponse([ToolCall(None, validated['action'], None, validated)], usage=meter)
                except (ValueError, TypeError, AttributeError):
                    batch = ModelResponse(error='malformed_model_response')
            receipts = []
            meter_request(batch, reserve_tokens, reserve_cost)
            hard_limits()  # even rejected raw responses count before any tool action
            if batch.usage and batch.usage['completion_tokens'] > MAX_OUTPUT + extra_output:
                raise Stop('output_token_limit_exhausted', 'budget_termination', 'budget', evidence=batch.evidence)
            transport_retries = 0
            if mode == 'native' and batch.pairable and any(c.id in seen_ids for c in batch.calls):
                batch.error, batch.pairable = 'reused_call_id', False
            if mode == 'native' and batch.pairable:
                seen_ids.update(c.id for c in batch.calls)
            mixed_finish = len(batch.calls) > 1 and any(c.name == 'finish' for c in batch.calls)
            if mixed_finish:
                batch.error = batch.error or 'finish_must_be_alone'
            write_paths = [c.decision['path'] for c in batch.calls if c.decision and c.name == 'write_file']
            conflicts = {p for p in write_paths if write_paths.count(p) > 1}
            reads_before = {p: dict(v) for p, v in reads.items()}
            receipts, invalid = [], bool(batch.error)
            cause = batch.error
            for c in batch.calls:
                hard_limits()
                code = batch.error or c.error
                decision = c.decision
                if decision and c.name == 'write_file' and decision['path'] in conflicts:
                    code = code or 'conflicting_writes'
                if not code and decision:
                    sig = sha(json.dumps(decision, ensure_ascii=False, sort_keys=True).encode())
                    state = fs.state(decision)
                    repeated = repeated + 1 if sig == previous_signature and state == previous_state else 1
                    previous_signature, previous_state = sig, state
                    if repeated >= 3:
                        raise Stop('repeated_tool_call', 'protocol_failure', 'loop_guard', evidence=batch.evidence)
                    try:
                        if c.name == 'finish':
                            message = decision.get('message', '')[:1000]
                            completed = True
                            result = {'candidate_only': True, 'build_result': 'not_run'}
                        elif c.name == 'list_files':
                            result = fs.list(decision.get('prefix', ''), decision.get('offset', 0), decision.get('limit', 100))
                        elif c.name == 'read_file':
                            result = fs.read(decision['path'], decision.get('offset', 0), decision.get('limit', 4096))
                            track_read(result)
                        else:
                            path = decision['path']; prior = reads_before.get(path)
                            if not prior:
                                raise ValueError('read_before_write_required')
                            if not prior.get('complete'):
                                raise ValueError('full_read_required')
                            if len(decision['content'].encode()) > MAX_OUTPUT * 4:
                                raise ValueError('fullfile_output_capability_limit')
                            result = fs.write(path, decision['content'], expected_sha256=prior['hash'], before_replace=hard_limits)
                            if result['changed']:
                                written.add(path)
                                reads.pop(path, None)
                            # State after a successful change permits the subsequent read/list to differ.
                        feedback = {'ok': True, 'result': result}
                    except (ValueError, OSError, KeyError, TypeError) as exc:
                        code = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
                        feedback = {'ok': False, 'error': code, 'stage': 'tool_permission', 'recoverable': True}
                        tool_errors.append({'code': code, 'path': decision.get('path'), 'stage': 'tool_permission',
                                            'recoverable': True, 'evidence': batch.evidence})
                        if code == 'semantic_review_required':
                            semantic.append({'path': decision.get('path'), 'code': code, 'evidence': batch.evidence})
                else:
                    feedback = {'ok': False, 'error': code or 'invalid_tool_parameters', 'stage': 'protocol', 'recoverable': True}
                if code:
                    # Tool permissions are normal feedback; malformed calls consume format correction slots.
                    if batch.error or c.error or code == 'conflicting_writes':
                        invalid = True; cause = cause or code
                receipts.append(feedback)
                event({'event': 'tool_result', 'call': usage['model_calls'], 'tool_call_id': c.id, 'action': c.name,
                       'feedback': feedback, 'evidence': batch.evidence})
            correction = None
            if invalid:
                event({'event': 'error', 'stage': 'output' if cause == 'output_incomplete' else 'protocol',
                       'code': cause, 'recoverable': corrections < 2, 'evidence': batch.evidence})
                if corrections >= 2:
                    raise Stop('format_corrections_exhausted', 'protocol_failure', 'output' if cause == 'output_incomplete' else 'protocol',
                               cause, batch.evidence)
                corrections += 1
                correction = {'code': cause, 'attempt': corrections, 'remaining': 2 - corrections}
            else:
                corrections = 0
            if cap:
                provider.feedback(history, batch, receipts, correction)
            elif batch.calls:
                history.append({'role': 'assistant', 'content': json.dumps(batch.calls[0].decision)})
                history.append({'role': 'user', 'content': json.dumps(receipts[0], ensure_ascii=False)})
            event({'event': 'model_response', 'call': usage['model_calls'], 'response_status': batch.status,
                   'call_count': len(batch.calls), 'error': batch.error, 'evidence': batch.evidence})
    except Stop as exc:
        error, details, kind = str(exc), exc.details, exc.kind
    except Exception as exc:
        error, kind = type(exc).__name__, 'protocol_failure'
        details = {'code': error, 'stage': 'controller_internal', 'cause': error, 'recoverable': False,
                   'evidence': batch.evidence if 'batch' in locals() else None}
        event({'event': 'error', **details})
    if error and 'batch' in locals() and batch.pairable:
        # No next API request follows termination, but all matchable calls still get an audit receipt.
        for c in batch.calls[len(receipts) if 'receipts' in locals() else 0:]:
            event({'event': 'tool_result', 'call': usage['model_calls'], 'tool_call_id': c.id, 'action': c.name,
                   'feedback': {'ok': False, 'error': error, 'stage': details['stage'], 'recoverable': False},
                   'evidence': batch.evidence})
    final_tree = fs.snapshot()
    changed = sorted(p for p in set(initial_tree) | set(final_tree) if initial_tree.get(p) != final_tree.get(p))
    if completed:
        kind = 'semantic_review' if semantic else ('candidate_patch' if changed else 'no_net_change')
    result = {'schema_version': '0.2', 'method_id': PROMPT_VERSION, 'status': 'completed',
              'message': message or error or 'Candidate repair attempt ended.',
              'baseline_status': 'model_error' if error else ('semantic_review' if semantic else 'unverified_patch' if changed else 'no_repair'),
              'model_completed': completed, 'net_tree_change': bool(changed), 'changed_paths': changed,
              'written_paths': sorted(written), 'semantic_review': semantic, 'tool_errors': tool_errors, 'build_result': 'not_run',
              'termination_kind': kind, 'error': error, 'error_details': details, 'case_id': case.get('case_id', 'unknown'),
              'usage': usage, 'elapsed_seconds': round(time.monotonic() - started, 3), 'model': model,
              'prompt_version': PROMPT_VERSION, 'prompt_sha256': sha(prompt.encode()), 'code_commit': code_commit,
              'dataset_sha256': dataset_sha256, 'dataset_version': case.get('release', {}).get('version', 'unknown'),
              'provider_base_url': provider_base_url, 'pricing_basis': pricing_basis,
              'capabilities': cap.public() if cap else None}
    _json(output / 'agent-result.json', result)
    event({'event': 'finish', 'baseline_status': result['baseline_status'], 'changed_paths': changed,
           'model_completed': completed, 'termination_kind': kind})
    return result
