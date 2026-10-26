"""Opt-in local archive replay and real-file mechanical partial-edit checks.

No default paths, credentials, network, package builds, uploads or repair claims.
Archived answers are supplied only by an offline Provider transport. Reports and
copies must go to new, explicitly supplied directories outside active episodes.
"""
import argparse
import copy
import hashlib
import json
import pathlib
import shutil
import socket
import subprocess
import sys
import zipfile
from contextlib import ExitStack
from unittest.mock import patch

REPO = pathlib.Path(__file__).resolve().parents[3]
# Loading the frozen snapshot must not create __pycache__ in that snapshot.
sys.dont_write_bytecode = True
sys.path.insert(0, str(REPO))
from tools.evident_eval.tests.test_success_trace_replay import (
    ArchivedFeedback, ReplayMismatch, SyntheticLedger, instrument_dispatch,
    json_hash, load_agent, normalize_request)


def read(path):
    return json.loads(pathlib.Path(path).read_text(encoding='utf-8-sig'))


def sha(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def save(path, value):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')


class ExplicitRequestDifferences:
    """Allow only disclosed current system prompt and added partial-tool schema.

    Everything else, including embedded evidence, call arguments, model settings
    and returned tool results, remains strictly compared. Full differing values
    are saved; no generic JSON difference is silently discarded.
    """
    def __init__(self, pairs, aliases, agent, agent_root):
        self.pairs = pairs
        self.aliases = aliases
        self.agent = agent
        self.prompt = (agent_root/'src/prompt.txt').read_text(encoding='utf-8')
        self.comparisons = []

    def __call__(self, raw):
        index = len(self.comparisons)
        if index >= len(self.pairs):
            raise ReplayMismatch('unexpected_extra_request')
        actual = normalize_request(json.loads(raw), self.aliases)
        expected = normalize_request(self.pairs[index]['request'], self.aliases)
        differences = []
        if actual['input'][0] != expected['input'][0]:
            if actual['input'][0] != {'role': 'system', 'content': self.prompt}:
                raise ReplayMismatch('unexpected_current_system_prompt')
            differences.append({'path': '/input/0', 'kind': 'disclosed_current_agent_prompt',
                'archived': expected['input'][0], 'current': actual['input'][0]})
        if actual['tools'] != expected['tools']:
            if actual['tools'] != self.agent['controller'].specs():
                raise ReplayMismatch('unexpected_current_tool_schema')
            old_names = [row['name'] for row in expected['tools']]
            filtered = [row for row in actual['tools'] if row['name'] != 'replace_text_tool']
            if filtered != expected['tools'] or [row['name'] for row in actual['tools'] if row['name'] not in old_names] != ['replace_text_tool']:
                raise ReplayMismatch('non_additive_tool_schema_change')
            differences.append({'path': '/tools', 'kind': 'additive_replace_text_tool_schema',
                'archived': expected['tools'], 'current': actual['tools']})
        controlled = copy.deepcopy(actual)
        controlled['input'][0] = expected['input'][0]
        controlled['tools'] = expected['tools']
        exact = controlled == expected
        row = {'round': index+1, 'remaining_request_exact_equal': exact,
            'actual_normalized_sha256': json_hash(actual),
            'archived_normalized_sha256': json_hash(expected),
            'controlled_comparison_sha256': json_hash(controlled),
            'disclosed_differences': differences}
        self.comparisons.append(row)
        if not exact:
            raise ReplayMismatch('unexpected_request_difference_at_round_'+str(index+1))
        return copy.deepcopy(self.pairs[index]['response'])

    def assert_consumed(self):
        if len(self.comparisons) != len(self.pairs):
            raise ReplayMismatch('not_all_archived_responses_consumed')


def replay(args, label, agent_root, reference, agent):
    cid = reference['case_id']
    original = args.native_root/cid
    workspace = args.workspace_root/label/cid
    report = args.report_root/label/cid
    shutil.copytree(original/'input', workspace/'input', symlinks=True)
    shutil.copytree(original/'original-source', workspace/'original-source', symlinks=True)
    shutil.copytree(original/'original-source', workspace/'work/repo', symlinks=True)
    (workspace/'output').mkdir()
    archived_result = read(original/'output/case-result.json')
    expected_events = read(original/'output/trajectory.json')
    initial = agent['file_tools'].tree_hash(workspace/'work/repo')
    assert initial == archived_result['initial_hash'], 'independent_initial_tree_mismatch'
    archive = args.archive_root/'episodes'/cid/'source-original-and-local-failure.zip'
    assert sha(archive) == reference['original_archive_sha256'], 'source_archive_hash_mismatch'
    case = read(original/'input/case.json')
    with zipfile.ZipFile(archive) as z:
        prefix = case['release']['dataset']+'/cases/'+case['platform']['direction']+'/'+cid+'/'
        checks = json.loads(z.read(prefix+case['paths']['source_input_checksums']))
        assert checks['aggregate_sha256'] == reference['source_input_aggregate_sha256']
        assert z.read(prefix+case['paths']['target_failure_log']) == (original/'input/initial-build.log').read_bytes()
        for item in checks['files']:
            actual = (original/'input/source'/item['path']).read_bytes()
            assert actual == z.read(prefix+case['paths']['source_input']+'/'+item['path'])
            assert len(actual) == item['bytes'] and hashlib.sha256(actual).hexdigest() == item['sha256']
    pairs = []
    wire_receipts = []
    for event in expected_events:
        if 'output' not in event:
            continue
        matching = [p for p in (original/'output/wire').glob('*-response.json') if read(p)['output'] == event['output']]
        assert len(matching) == 1, 'wire_response_pairing_not_unique'
        response = matching[0]
        request = response.with_name(response.name.replace('-response.json', '-request.json'))
        pairs.append({'request': read(request), 'response': read(response)})
        wire_receipts.append({'request': str(request), 'request_sha256': sha(request),
            'response': str(response), 'response_sha256': sha(response)})
    assert len(pairs) == archived_result['model_rounds']
    aliases = {str(original/'input/initial-build.log'): '<initial-log>',
               str(workspace/'input/initial-build.log'): '<initial-log>'}
    transport = ExplicitRequestDifferences(pairs, aliases, agent, agent_root)
    expected_tools = [event for event in expected_events if 'tool' in event]
    backend = ArchivedFeedback([event['result'] for event in expected_tools if event['tool'] == 'check_build_result'])
    context = agent['case_adapter'].CaseContext.load(workspace, 'development')
    provider = agent['provider'].Provider('offline-placeholder-never-a-credential', SyntheticLedger(),
        workspace/'output/offline-wire', transport=transport, retries=0, max_output=16000, model='LongCat-2.0')
    client = agent['controller'].AutoRepairClient(context, provider, max_rounds=30, max_builds=3,
        stagnation=7, feedback_backend=backend)
    comparisons = instrument_dispatch(client, expected_tools)
    with ExitStack() as guards:
        for target in ('urllib.request.urlopen', 'socket.create_connection', 'socket.socket', 'subprocess.Popen'):
            guards.enter_context(patch(target, side_effect=ReplayMismatch('network_or_process_forbidden')))
        guards.enter_context(patch.object(agent['provider'].Provider, 'http', side_effect=ReplayMismatch('http_forbidden')))
        result = client.run()
    transport.assert_consumed()
    backend.assert_consumed()
    assert len(comparisons) == len(expected_tools)
    assert client.events == expected_events, 'trajectory_semantic_difference'
    exact_fields = ('case_id', 'mode', 'model_status', 'candidate_status', 'changed_paths',
        'candidate_hash', 'initial_hash', 'build_status', 'stop_reason', 'build_attempts')
    assert {key: result[key] for key in exact_fields} == {key: archived_result[key] for key in exact_fields}
    actual_inventory = agent['file_tools'].inventory(workspace/'work/repo')
    assert actual_inventory == agent['file_tools'].inventory(original/'work/repo'), 'candidate_inventory_mismatch'
    assert agent['file_tools'].tree_hash(workspace/'work/repo') == archived_result['candidate_hash']
    save(report/'request-comparisons.json', transport.comparisons)
    save(report/'tool-comparisons.json', comparisons)
    save(report/'actual-trajectory.json', client.events)
    save(report/'actual-controller-result.json', result)
    save(report/'actual-inventory.json', actual_inventory)
    receipt = {'case_id': cid, 'label': label, 'status': 'matched',
        'kind': 'archived_answer_compatibility_only', 'new_model_calls': 0, 'new_http_calls': 0,
        'new_package_builds': 0, 'archived_responses': len(pairs), 'tool_calls': len(comparisons),
        'trajectory_exact_equal': True, 'tool_results_exact_equal': True, 'candidate_inventory_exact_equal': True,
        'initial_hash': initial, 'candidate_hash': result['candidate_hash'], 'feedback': backend.comparisons,
        'source_archive_sha256': sha(archive), 'verified_original_inputs': True,
        'disclosed_request_difference_count': sum(len(row['disclosed_differences']) for row in transport.comparisons),
        'wire_receipts': wire_receipts,
        'agent_code': {str(p.relative_to(agent_root)): sha(p) for p in sorted((agent_root/'src').glob('*')) if p.is_file()},
        'limits': ['Historical answers and historical candidate-bound feedback only; no new repair capability or build success established.',
            'Prompt changes and the added tool schema are explicitly disclosed, not asserted identical.',
            'Only evidence path aliases and JSON object serialization at known envelopes are normalized.',
            'Legacy synchronous feedback compatibility exercised; this is not a new official evaluation.']}
    save(report/'receipt.json', receipt)
    return receipt


def mechanical(args, agent, label, source):
    before = source.read_bytes()
    first_line = before.decode('utf-8').splitlines(True)[0]
    assert before.count(first_line.encode()) == 1, 'first_line_must_be_unique'
    added = '# Offline mechanical edit probe only; no ABI or repair claim.\n'
    folder = args.workspace_root/'mechanical'/label
    folder.mkdir(parents=True)
    target = folder/source.name
    shutil.copy2(source, target)
    mode = target.stat().st_mode & 0o777
    files = agent['file_tools'].Files(folder)
    args_payload = {'file_path': target.name, 'expected_hash': hashlib.sha256(before).hexdigest(),
        'old_text': first_line, 'new_text': first_line+added}
    result = files.replace_text(target.name, first_line, first_line+added, args_payload['expected_hash'])
    expected = first_line.encode()+added.encode()+before[len(first_line.encode()):]
    after = target.read_bytes()
    assert result['success'] and result['changed'] and after == expected
    assert after[len(first_line.encode())+len(added.encode()):] == before[len(first_line.encode()):]
    assert source.read_bytes() == before, 'read_only_original_changed'
    assert target.stat().st_mode & 0o777 == mode
    receipt = {'case': label, 'kind': 'mechanical_real_file_copy_only', 'source': str(source),
        'source_sha256': hashlib.sha256(before).hexdigest(), 'source_bytes': len(before),
        'source_lines': len(before.splitlines()), 'copy': str(target),
        'replacement_arguments_json_bytes': len(json.dumps(args_payload).encode()),
        'entire_file_not_in_edit_arguments': True, 'non_target_bytes_exact_equal': True,
        'source_bytes_unchanged': True, 'mode_preserved': True, 'result': result,
        'limits': 'A synthetic comment insertion validates editing mechanics only; no proposed symbols repair is judged correct.'}
    save(args.report_root/'mechanical'/label/'receipt.json', receipt)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('agent-root', 'frozen-agent-root', 'archive-root', 'native-root',
                 'references', 'workspace-root', 'report-root', 'seq-file', 'core-file'):
        parser.add_argument('--'+name, type=pathlib.Path, required=True)
    args = parser.parse_args()
    readonly = [args.agent_root, args.frozen_agent_root, args.archive_root,
                args.native_root, args.seq_file.parent, args.core_file.parent]
    for output in (args.workspace_root, args.report_root):
        if any(output.resolve().is_relative_to(path.resolve()) or
               path.resolve().is_relative_to(output.resolve()) for path in readonly):
            raise ValueError('output_overlaps_read_only_input:'+str(output))
        if output.exists():
            raise ValueError('preserve_existing_output:'+str(output))
    args.workspace_root.mkdir(parents=True)
    args.report_root.mkdir(parents=True)
    references = read(args.references)['references']
    rows = []
    for label, path in (('frozen', args.frozen_agent_root), ('changed', args.agent_root)):
        agent = load_agent(path, '_offline_partial_'+label)
        rows.extend(replay(args, label, path, ref, agent) for ref in references)
    changed = load_agent(args.agent_root, '_offline_partial_mechanical')
    edits = [mechanical(args, changed, label, path) for label, path in (('seq', args.seq_file), ('core', args.core_file))]
    for cid in [ref['case_id'] for ref in references]:
        assert read(args.report_root/'frozen'/cid/'actual-inventory.json') == read(args.report_root/'changed'/cid/'actual-inventory.json')
        assert read(args.report_root/'frozen'/cid/'tool-comparisons.json') == read(args.report_root/'changed'/cid/'tool-comparisons.json')
    summary = {'status': 'passed', 'checks_run': len(rows)+len(edits), 'failures': 0, 'skipped': 0,
        'new_model_calls': 0, 'new_http_calls': 0, 'new_package_builds': 0,
        'replays': rows, 'mechanical_real_file_edits': edits}
    save(args.report_root/'summary.json', summary)
    print(json.dumps({'status': 'passed', 'checks_run': summary['checks_run'],
        'replayed_responses': sum(row['archived_responses'] for row in rows),
        'executed_tools': sum(row['tool_calls'] for row in rows), 'failures': 0, 'skipped': 0}))


if __name__ == '__main__':
    main()
