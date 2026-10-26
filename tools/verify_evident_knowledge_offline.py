"""Equivalent offline disabled-path comparison with an exact frozen Agent.

Uses synthetic source and recorded tool responses, never a model or Case build.
Compares every model request, tool result, evidence slot and final candidate.
"""
import argparse
import copy
import hashlib
import importlib
import importlib.util
import json
import pathlib
import socket
import sys
from unittest.mock import patch


def load(root, name):
    spec = importlib.util.spec_from_file_location(name, root/'src/__init__.py',
                                                 submodule_search_locations=[str(root/'src')])
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return {part: importlib.import_module(name+'.'+part) for part in ('controller', 'case_adapter', 'file_tools')}


def call(name, args, cid):
    return {'status': 'completed', 'output': [{'type': 'function_call', 'name': name,
            'arguments': json.dumps(args), 'call_id': cid}]}


def normalized(value, log_path):
    if isinstance(value, list):
        return [normalized(item, log_path) for item in value]
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if key in ('log_path', 'path') and item == log_path:
                result[key] = '<initial-log>'
            elif key in ('content', 'output') and isinstance(item, str):
                try:
                    decoded = json.loads(item)
                except ValueError:
                    result[key] = item
                else:
                    result[key] = json.dumps(normalized(decoded, log_path), ensure_ascii=False, sort_keys=True)
            else:
                result[key] = normalized(item, log_path)
        return result
    return value


def run(agent, root, disabled, scenario):
    for name in ('input', 'work/repo', 'output'):
        (root/name).mkdir(parents=True)
    (root/'input/case.json').write_text(json.dumps({'case_id': 'offline-compatibility',
        'platform': {'source_arch': 'x86_64', 'target_arch': 'riscv64'}}), encoding='utf-8')
    (root/'input/initial-build.log').write_bytes(b'fatal error: portable_api unavailable\n')
    (root/'work/repo/source.c').write_bytes(b'portable_api();\n')
    sequence = [call('arch_knowledge_search_tool', {'query': 'portable_api'}, 'q1'),
                call('get_file_content_tool', {'file_path': 'source.c'}, 'r1')]
    if scenario in ('candidate', 'external_history'):
        sequence += [call('replace_text_tool', {'file_path': 'source.c',
            'expected_hash': hashlib.sha256(b'portable_api();\n').hexdigest(),
            'old_text': 'portable_api', 'new_text': 'portable_api_v2'}, 'e1')]
    else:
        sequence += [call('replace_text_tool', {'file_path': 'source.c', 'expected_hash': 'stale',
            'old_text': 'portable_api', 'new_text': 'portable_api_v2'}, 'e1')]
    sequence += [call('arch_knowledge_search_tool', {'query': ''}, 'q2'),
                 call('check_build_result', {}, 'b1'),
                 call('finish', {'summary': 'Offline compatibility only; unverified candidate.'}, 'f1')]

    class RecordedProvider:
        def __init__(self):
            self.requests = []

        def request(self, items, tools, stage, force=None):
            self.requests.append(copy.deepcopy({'items': items, 'tools': tools, 'stage': stage, 'force': force}))
            return copy.deepcopy(sequence[len(self.requests)-1])

    provider = RecordedProvider()
    context = agent['case_adapter'].CaseContext.load(root)
    if scenario == 'external_history':
        context.raw['external_round'] = {'number': 2, 'max_rounds': 3, 'case_id': context.case_id,
            'feedback_source': 'local_development', 'round_start_hash': agent['file_tools'].tree_hash(context.repo),
            'log_sha256': hashlib.sha256(context.log.read_bytes()).hexdigest(),
            'history': [{'case_id': context.case_id, 'round': 1, 'audit_note': 'unique_archived_history',
                         'feedback': {'feedback_source': 'local_development', 'status': 'build_failed', 'dsc_sha256': 'synthetic-dsc'}}]}
    original = copy.deepcopy(context.raw)
    client = agent['controller'].AutoRepairClient(context, provider, delivery_policy='after_delivery',
                                                 **({'knowledge_enabled': False} if disabled else {}))
    with patch.object(socket, 'create_connection', side_effect=AssertionError('network forbidden')), \
         patch('subprocess.Popen', side_effect=AssertionError('process/build forbidden')):
        result = client.run()
    if len(provider.requests) != len(sequence) or result['build_attempts'] != 0:
        raise AssertionError('request/attempt count changed')
    if context.raw != original:
        raise AssertionError('input_mutated')
    return {'requests': normalized(provider.requests, str(context.log)),
            'events': normalized(client.events, str(context.log)),
            'evidence': normalized(client.state.current(result['candidate_hash']), str(context.log)),
            'result': {k: v for k, v in result.items() if k not in ('elapsed_seconds', 'worktree')},
            'candidate_inventory': agent['file_tools'].inventory(context.repo)}


def verify(frozen_root, agent_root, output):
    if output.exists():
        raise ValueError('preserve_existing_output')
    if any(output.resolve().is_relative_to(p.resolve()) or p.resolve().is_relative_to(output.resolve())
           for p in (frozen_root, agent_root)):
        raise ValueError('output_overlaps_input')
    output.mkdir(parents=True)
    frozen = load(frozen_root, '_knowledge_off_frozen')
    changed = load(agent_root, '_knowledge_off_changed')
    checks = []
    for scenario in ('candidate', 'stale_guard', 'external_history'):
        before = run(frozen, output/scenario/'frozen', False, scenario)
        after = run(changed, output/scenario/'disabled', True, scenario)
        controlled = copy.deepcopy(before)
        if scenario == 'external_history':
            for request in controlled['requests']:
                payload = json.loads(request['items'][1]['content'])
                history = payload['external_round'].pop('history')
                if payload['evidence']['history'] != history:
                    raise AssertionError('history_not_complete_in_evidence')
                request['items'][1]['content'] = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        checks.append({'scenario': scenario, 'raw_exact_equal': before == after,
                       'equal_except_authorized_history_dedup': controlled == after,
                       'authorized_difference': '/model_user/external_round/history omitted; full evidence history and raw input retained' if scenario == 'external_history' else None,
                       'requests': len(before['requests']),
                       'candidate_hash': after['result']['candidate_hash']})
        for label, value in (('frozen', before), ('disabled', after)):
            (output/(scenario+'-'+label+'.json')).write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        if controlled != after:
            raise AssertionError('disabled_path_difference:'+scenario)
    report = {'status': 'passed', 'kind': 'equivalent_synthetic_offline_compatibility', 'checks': checks,
              'normalization': 'Only exact initial log_path aliases and known JSON envelope object order; all prompts, tools and source bytes compared.',
              'new_model_calls': 0, 'new_case_builds': 0,
              'limitation': 'Synthetic compatibility is not archived wlrctl/uhub replay or a fresh repair success.'}
    (output/'summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('frozen-root', 'agent-root', 'output'):
        parser.add_argument('--'+name, type=pathlib.Path, required=True)
    args = parser.parse_args()
    sys.dont_write_bytecode = True
    print(json.dumps(verify(args.frozen_root, args.agent_root, args.output), ensure_ascii=False))


if __name__ == '__main__':
    main()
