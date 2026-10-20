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
    (root / 'input/initial-build.log').write_text('Synthetic retrieval acceptance: ' + QUERIES[target], encoding='utf-8')
    (root / 'work/repo/main.c').write_text('int main(void) { return 1; }\n', encoding='utf-8')
    observed = []
    history_observed = []
    requested = False

    def transport(raw):
        nonlocal requested
        payload = json.loads(raw)
        tools = {t['name'] for t in payload['tools']}
        if not requested:
            name, args = 'arch_knowledge_search_tool', {'query': QUERIES[target]}
            requested = True
        else:
            output = next(i for i in reversed(payload['input']) if i.get('type') == 'function_call_output')
            value = json.loads(output['output'])
            if 'searched_libraries' in value:
                hits = [h for h in value['matches'] if h['architecture'] == target]
                assert value['status'] == 'matched' and hits, 'target_reference_missing'
                observed.extend(hits)
                name, args = 'history_case_tool', {'query_log': '_libexecdir tmpfiles.d fail2ban.conf'}
            elif 'matches' in value:
                assert value['status'] == 'matched' and value['matches'], 'history_reference_missing'
                assert value['matches'][0]['id'] == 'obs-issue-10186-row-21', 'wrong_historical_case'
                assert value['matches'][0]['methods'] and not value['matches'][0]['current_repair_verified']
                history_observed.extend(value['matches'])
                if observed[0]['truncated']:
                    name, args = 'arch_knowledge_read_tool', {'record_id': observed[0]['id'], 'start': 0}
                else:
                    name, args = 'get_file_content_tool', {'file_path': 'main.c'}
            elif value.get('status') == 'read':
                assert value['id'] == observed[0]['id'] and value['content'], 'reference_expansion_failed'
                name, args = 'get_file_content_tool', {'file_path': 'main.c'}
            elif value.get('complete'):
                assert observed and history_observed, 'edit_without_both_retrievals'
                name, args = 'modify_file_tool', {'file_path': 'main.c',
                    'new_content': '/* retrieved ' + observed[0]['id'] + ' */\nint main(void) { return 0; }\n',
                    'expected_hash': value['sha256']}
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
    state = json.loads((root / 'output/evidence-state.json').read_text(encoding='utf-8'))
    assert state['knowledge'] and state['historical_knowledge'], 'reference_slots_lost'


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
        assert historical['matches'][0]['id'] == 'obs-issue-10186-row-21'
        runs.append({'direction': workspace.name, 'retrieval_status': lookup['status'],
                     'target_library': target_hits[0]['library_file'],
                     'target_library_sha256': target_hits[0]['library_sha256'],
                     'target_titles': [h['title'] for h in target_hits],
                     'tools': [e['tool'] for e in trajectory if 'tool' in e],
                     'trajectory': str(workspace / 'output/trajectory.json'),
                     'historical_case_ids': [h['id'] for h in historical['matches']],
                     'history_library_sha256': historical['library_sha256'],
                     'model_received_history': True,
                     'model_received_reference': True, 'guarded_edit_verified': True})
    summary = {'verified': len(runs) == 6, 'scope': 'packaged main entrypoint and real architecture CSV plus historical JSONL retrieval',
               'model': 'deterministic offline transport', 'real_model_api_calls': 0,
               'native_builds': 0, 'repair_success_rate_established': False,
               'package': str(archive), 'package_sha256': hashlib.sha256(archive.read_bytes()).hexdigest(),
               'agent_version': json.loads((output / 'run-config.json').read_text(encoding='utf-8'))['agent_version'],
               'libraries': manifest['libraries'], 'history_library': history_manifest, 'runs': runs}
    save(output / 'verification.json', summary)
    print(json.dumps({'verified': summary['verified'], 'directions': len(runs), 'real_model_api_calls': 0}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--worker', action='store_true')
    parser.add_argument('--agent', type=Path)
    parser.add_argument('--source')
    parser.add_argument('--target')
    args = parser.parse_args()
    if args.worker:
        worker(args.agent, args.output, args.source, args.target)
    else:
        validate(args.output.resolve())
