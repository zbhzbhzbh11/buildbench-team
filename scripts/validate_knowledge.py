"""Validate architecture and history retrieval in six isolated packaged repair runs.

The deterministic model transport is a test double. CSV/JSONL reads, model request
payloads, guarded edits and main() are production code; no model API or build is run.
"""
import argparse
import hashlib
import itertools
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

REPO = Path(__file__).resolve().parents[1]
QUERIES = {
    'riscv64': '__riscv_xlen RISC-V ABI -march -mabi',
    'aarch64': 'vaddq_s32 arm_neon.h Neon AArch64',
    'x86_64': '__m256 _mm256 AVX -mavx2 immintrin.h',
}


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def worker(agent, root, source, target):
    sys.path.insert(0, str(agent))
    from src import main
    from src.provider import Provider
    from src import knowledge
    from src import history

    assert Path(knowledge.__file__).resolve().is_relative_to(agent.resolve()), 'loaded_wrong_agent'
    assert Path(history.__file__).resolve().is_relative_to(agent.resolve()), 'loaded_wrong_history_module'
    for rel in ('input', 'work/repo', 'output'):
        (root / rel).mkdir(parents=True)
    save(root / 'input/case.json', {'case_id': source + '-to-' + target,
         'platform': {'source_arch': source, 'target_arch': target},
         'release': {'version': 'synthetic-knowledge-flow'}})
    (root / 'input/initial-build.log').write_text('Synthetic retrieval acceptance: ' + QUERIES[target] +
        '\nlibpython3_8-1_0 3.8.5 python38-base\n', encoding='utf-8')
    (root / 'work/repo/main.c').write_text('int main(void) { return 1; }\n', encoding='utf-8')
    observed = []
    history_observed = []
    pages = []
    phase = 'preflight'

    def transport(raw):
        nonlocal phase
        payload = json.loads(raw)
        tools = {t['name'] for t in payload['tools']}
        if phase == 'preflight':
            preflight = json.loads(payload['input'][1]['content'])['knowledge_preflight']
            assert preflight['architecture']['status'] == 'matched', 'automatic_architecture_lookup_missing'
            observed.extend(h for h in preflight['architecture']['matches'] if h['architecture'] == target)
            assert observed, 'automatic_target_reference_missing'
            history_observed.extend(preflight['history']['matches'])
            assert any(h['id'] == 'obs-issue-10020-row-3' for h in history_observed), 'automatic_history_lookup_missing'
            hit = next(h for h in history_observed if h['id'] == 'obs-issue-10020-row-3')
            assert hit['truncated'] and hit['candidate_methods'], 'history_truncation_not_reported'
            name, args = 'history_case_read_tool', {'record_id': hit['id'], 'library_sha256': hit['library_sha256'], 'start': 0}
            phase = 'history_pages'
        else:
            output = next(i for i in reversed(payload['input']) if i.get('type') == 'function_call_output')
            value = json.loads(output['output'])
            if phase == 'history_pages':
                assert value.get('status') == 'read' and value['id'] == 'obs-issue-10020-row-3', 'history_expansion_failed'
                pages.append(value)
                assert len({p['content_sha256'] for p in pages}) == 1, 'history_pages_changed'
                if value['next_start'] is not None:
                    name, args = 'history_case_read_tool', {'record_id': value['id'],
                        'library_sha256': value['library_sha256'], 'start': value['next_start']}
                else:
                    content = ''.join(p['content'] for p in pages)
                    assert hashlib.sha256(content.encode()).hexdigest() == value['content_sha256'], 'history_expansion_incomplete'
                    expanded = json.loads(content)
                    assert len(expanded['candidate_methods'][0]['evidence'][1]['quote']) == 2285, 'long_evidence_lost'
                    name, args = 'arch_knowledge_read_tool', {'record_id': observed[0]['id'], 'start': 0}
                    phase = 'architecture_page'
            elif phase == 'architecture_page':
                assert value['id'] == observed[0]['id'] and value['content'], 'reference_expansion_failed'
                name, args = 'get_file_content_tool', {'file_path': 'main.c'}
                phase = 'file'
            elif value.get('complete'):
                assert observed and history_observed, 'edit_without_both_retrievals'
                name, args = 'modify_file_tool', {'file_path': 'main.c',
                    'new_content': '/* retrieved ' + observed[0]['id'] + ' */\nint main(void) { return 0; }\n',
                    'expected_hash': value['sha256'],
                    'knowledge_ids': [observed[0]['id'], 'obs-issue-10020-row-3'],
                    'knowledge_reason': 'Synthetic provenance acceptance only: attach delivered architecture and expanded historical references to this test edit; no real applicability or repair claim.'}
            else:
                assert value.get('changed'), 'guarded_edit_failed'
                name, args = 'finish', {'summary': 'Offline flow acceptance; references retrieved, no build performed.'}
        assert name in tools, 'undeclared_tool'
        return {'status': 'completed', 'output': [{'type': 'function_call', 'call_id': name,
                 'name': name, 'arguments': json.dumps(args)}],
                'usage': {'input_tokens': 0, 'output_tokens': 0}}

    # Substitute only the external model transport. The packaged main entrypoint,
    # provider serialization, controller, files and knowledge engine are real.
    main.provider_from_environment = lambda ledger, trace: Provider(
        'offline-test-placeholder', ledger, trace, transport=transport, retries=0,
        model='deterministic-knowledge-acceptance')
    os.environ['BB_WORKSPACE'] = str(root)
    os.environ.pop('EVIDENT_LEDGER', None)
    os.environ['EVIDENT_KNOWLEDGE'] = 'on'
    os.environ['EVIDENT_KNOWLEDGE_LOCAL_CASES'] = 'off'
    os.environ['EVIDENT_HISTORY_MODE'] = 'enriched'
    os.environ['EVIDENT_HISTORY_METHODS'] = 'show'
    os.environ.pop('EVIDENT_HISTORY_EXCLUSIONS_PATH', None)
    assert main.main() == 0, 'entrypoint_failed'
    result = json.loads((root / 'output/case-result.json').read_text(encoding='utf-8'))
    assert result['model_status'] == 'completed' and result['stop_reason'] == 'model_finish', 'repair_loop_did_not_finish'
    assert result['candidate_status'] == 'modified' and result['build_status'] == 'unverified'
    assert observed and 'return 0;' in (root / 'work/repo/main.c').read_text(encoding='utf-8')
    save(root / 'output/model-observed-references.json', observed)
    save(root / 'output/model-observed-history.json', history_observed)
    save(root / 'output/model-observed-history-pages.json', pages)
    state = json.loads((root / 'output/evidence-state.json').read_text(encoding='utf-8'))
    assert state['knowledge'] and state['historical_knowledge'], 'reference_slots_lost'
    edit = next(h for h in state['history'] if 'edit' in h)['edit']
    assert len(edit['knowledge_usage']['references']) == 2 and edit['diff'], 'adoption_not_linked_to_edit'


def budget_worker(agent, root, scenario):
    """Exercise packaged main() with a real persistent ledger, no external API."""
    sys.path.insert(0, str(agent))
    from src import main
    from src.provider import Provider
    for rel in ('input', 'work/repo', 'output'):
        (root / rel).mkdir(parents=True)
    save(root / 'input/case.json', {'case_id': scenario,
         'platform': {'source_arch': 'x86_64', 'target_arch': 'riscv64'}})
    (root / 'input/initial-build.log').write_text('error: __riscv_xlen -march -mabi\n', encoding='utf-8')
    (root / 'work/repo/main.c').write_bytes(b'int main(void) { return 1; }\n')
    calls = []
    def factory(ledger, trace):
        if scenario == 'budget-low':
            ledger.settle(ledger.reserve('29.7', 'synthetic-prior'), '29.7', {})
        if scenario == 'budget-empty':
            ledger.reserve(30, 'synthetic-unknown-prior')
        def transport(raw):
            body = json.loads(raw); calls.append(body)
            if scenario == 'budget-low':
                assert not {t['name'] for t in body['tools']} & {
                    'history_case_tool', 'history_case_read_tool', 'arch_knowledge_search_tool', 'arch_knowledge_read_tool'}
            if len(calls) == 1:
                name, args = 'get_file_content_tool', {'file_path': 'main.c'}
            elif len(calls) == 2:
                previous = json.loads(body['input'][-1]['output'])
                name, args = 'modify_file_tool', {'file_path': 'main.c', 'new_content': 'int main(void) { return 0; }\n',
                    'expected_hash': previous['sha256'], 'knowledge_ids': [],
                    'knowledge_reason': 'Synthetic budget acceptance; preserve the test candidate using source evidence.'}
                if scenario == 'budget-exhausted':
                    ledger.reserve(ledger.summary()['remaining_cny'], 'synthetic-unknown-prior')
            else:
                name, args = 'finish', {'summary': 'Candidate saved; no build performed.'}
            value = {'status': 'completed', 'output': [{'type': 'function_call', 'call_id': 'budget-' + str(len(calls)),
                'name': name, 'arguments': json.dumps(args)}]}
            if not (scenario == 'budget-exhausted' and len(calls) == 2):
                value['usage'] = {'input_tokens': 20, 'output_tokens': 10}
            return value
        return Provider('offline-placeholder', ledger, trace, transport=transport, retries=0)
    main.provider_from_environment = factory
    os.environ['BB_WORKSPACE'] = str(root)
    os.environ.pop('EVIDENT_LEDGER', None)
    assert main.main() == 0
    value = json.loads((root / 'output/case-result.json').read_text(encoding='utf-8'))
    assert value['build_status'] == 'unverified'
    assert value['budget']['spent_cny'] + value['budget']['reserved_cny'] <= 30.000000001
    if scenario == 'budget-low':
        assert value['model_status'] == 'completed' and value['candidate_status'] == 'modified'
        assert value['retrieval_policy']['status'] == 'budget_closed'
    else:
        assert value['model_status'] == 'budget_exhausted' and value['closure']['origin'] == 'controller'
        assert value['candidate_status'] == ('unchanged' if scenario == 'budget-empty' else 'modified')
        assert len(calls) == (0 if scenario == 'budget-empty' else 2)
    save(root / 'output/model-requests.json', calls)


def validate(output):
    sys.path.insert(0, str(REPO))
    from tools.evident_eval.runner import stage_agent
    output.mkdir(parents=True, exist_ok=False)
    save(output / 'run-config.json', {'frozen': False})
    stage = stage_agent(output)
    archive = output / 'agent-knowledge.zip'
    with zipfile.ZipFile(archive, 'x', zipfile.ZIP_DEFLATED) as writer:
        for path in sorted(stage.rglob('*')):
            if path.is_file():
                info = zipfile.ZipInfo(path.relative_to(stage).as_posix(), (1980, 1, 1, 0, 0, 0))
                info.external_attr = 0o100644 << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                writer.writestr(info, path.read_bytes())
    package = output / 'unpacked-agent'
    with zipfile.ZipFile(archive) as reader:
        assert reader.testzip() is None
        reader.extractall(package)
    manifest = json.loads((package / 'src/knowledge_data/manifest.json').read_text(encoding='utf-8'))
    for spec in manifest['libraries'].values():
        assert hashlib.sha256((package / 'src/knowledge_data' / spec['file']).read_bytes()).hexdigest() == spec['sha256']
    history_manifest = json.loads((package / 'src/history_data/manifest.json').read_text(encoding='utf-8'))
    assert hashlib.sha256((package / 'src/history_data/build_history_enriched.jsonl').read_bytes()).hexdigest() == history_manifest['sha256']
    runs = []
    for source, target in itertools.permutations(QUERIES, 2):
        workspace = output / (source + '-to-' + target)
        completed = subprocess.run([sys.executable, '-B', str(Path(__file__).resolve()), '--worker',
            '--agent', str(package), '--output', str(workspace), '--source', source, '--target', target],
            cwd=package, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        (output / (workspace.name + '.console.txt')).write_bytes(completed.stdout)
        if completed.returncode:
            raise RuntimeError('worker_failed: ' + str(workspace))
        trajectory = json.loads((workspace / 'output/trajectory.json').read_text(encoding='utf-8'))
        lookup = next(e['result'] for e in trajectory if e.get('tool') == 'arch_knowledge_search_tool')
        assert any(e.get('tool') == 'finish' and e['result'].get('finish') for e in trajectory), 'missing_finish_call'
        target_hits = [h for h in lookup['matches'] if h['architecture'] == target]
        assert target_hits[0]['library_sha256'] == manifest['libraries'][target]['sha256']
        historical = next(e['result'] for e in trajectory if e.get('tool') == 'history_case_tool')
        assert historical['library_sha256'] == history_manifest['sha256']
        assert any(h['id'] == 'obs-issue-10020-row-3' for h in historical['matches'])
        edit_index = next(i for i, e in enumerate(trajectory) if e.get('tool') == 'modify_file_tool')
        assert all(next(i for i, e in enumerate(trajectory) if e.get('tool') == name) < edit_index
                   for name in ('arch_knowledge_search_tool', 'history_case_tool', 'history_case_read_tool'))
        runs.append({'direction': workspace.name, 'retrieval_status': lookup['status'],
                     'target_library': target_hits[0]['library_file'],
                     'target_library_sha256': target_hits[0]['library_sha256'],
                     'target_titles': [h['title'] for h in target_hits],
                     'tools': [e['tool'] for e in trajectory if 'tool' in e],
                     'trajectory': str(workspace / 'output/trajectory.json'),
                     'historical_case_ids': [h['id'] for h in historical['matches']],
                     'history_library_sha256': historical['library_sha256'],
                     'automatic_pre_edit_retrieval': True, 'history_expansion_verified': True,
                     'adoption_linked_to_diff': True,
                     'model_received_history': True,
                     'model_received_reference': True, 'guarded_edit_verified': True})
    budget_runs = []
    for scenario in ('budget-low', 'budget-exhausted', 'budget-empty'):
        workspace = output / scenario
        completed = subprocess.run([sys.executable, '-B', str(Path(__file__).resolve()), '--worker',
            '--scenario', scenario, '--agent', str(package), '--output', str(workspace)],
            cwd=package, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        (output / (scenario + '.console.txt')).write_bytes(completed.stdout)
        assert completed.returncode == 0, 'budget_worker_failed: ' + str(workspace)
        result = json.loads((workspace / 'output/case-result.json').read_text(encoding='utf-8'))
        budget_runs.append({'scenario': scenario, 'model_status': result['model_status'],
            'candidate_status': result['candidate_status'], 'build_status': result['build_status'],
            'budget': result['budget'], 'result': str(workspace / 'output/case-result.json')})
    summary = {'verified': len(runs) == 6 and len(budget_runs) == 3, 'scope': 'packaged controller preflight, real corpus expansion, edit provenance and budget closure',
               'model': 'deterministic offline transport', 'real_model_api_calls': 0,
               'native_builds': 0, 'repair_success_rate_established': False,
               'package': str(archive), 'package_sha256': hashlib.sha256(archive.read_bytes()).hexdigest(),
               'agent_version': json.loads((output / 'run-config.json').read_text(encoding='utf-8'))['agent_version'],
               'libraries': manifest['libraries'], 'history_library': history_manifest, 'runs': runs, 'budget_runs': budget_runs}
    save(output / 'verification.json', summary)
    print(json.dumps({'verified': summary['verified'], 'directions': len(runs), 'real_model_api_calls': 0}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--worker', action='store_true')
    parser.add_argument('--agent', type=Path)
    parser.add_argument('--source')
    parser.add_argument('--target')
    parser.add_argument('--scenario', choices=('budget-low', 'budget-exhausted', 'budget-empty'))
    args = parser.parse_args()
    if args.worker:
        if args.scenario:budget_worker(args.agent, args.output, args.scenario)
        else:worker(args.agent, args.output, args.source, args.target)
    else:
        validate(args.output.resolve())
