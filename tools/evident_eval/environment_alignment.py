"""No-model CLI. Evidence is append-only: choose a fresh RUN for each inventory."""
import argparse
import collections
import json
import pathlib
import platform
import shutil
import subprocess
import sys

from .source import sha
from .environment_contract import load_catalog, make_contract, compare_observation


def local_path(value):
    if sys.platform == 'linux' and len(value) > 2 and value[1] == ':':
        return pathlib.Path('/mnt/'+value[0].lower()+value[2:].replace('\\', '/'))
    return pathlib.Path(value)


def write_once(path, value):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')


def file_identity(path):
    path = pathlib.Path(path)
    return {'path': str(path), 'sha256': sha(path), 'bytes': path.stat().st_size} if path.is_file() else {'path': str(path), 'available': False}


def probe(command):
    try:
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30, text=True)
        return {'command': command, 'exit_code': result.returncode, 'output': result.stdout.strip()}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {'command': command, 'error': type(exc).__name__}


def inventory_inputs(selection, catalog):
    cases = selection['cases']; ids = [c['case_id'] for c in cases]
    if len(ids) != len(set(ids)) or len(ids) != selection['case_count']: raise ValueError('invalid_selection')
    if collections.Counter(c['group'] for c in cases) != selection['group_counts']: raise ValueError('selection_groups')
    if collections.Counter(c['platform']['direction'] for c in cases) != selection['direction_counts']: raise ValueError('selection_directions')
    records = []
    for selected in cases:
        path = local_path(selected['case_json_path']); case = json.loads(path.read_text())
        errors = []
        for key in ('case_id', 'package', 'platform'):
            if case[key] != selected[key]: errors.append('selection_'+key+'_mismatch')
        checks_path = path.parent/case['paths']['source_input_checksums']
        checks = json.loads(checks_path.read_text())
        if checks['aggregate_sha256'] != selected['source_input_aggregate_sha256'] or checks['aggregate_sha256'] != case['integrity']['source_input_aggregate_sha256']:
            errors.append('aggregate_mismatch')
        inputs = []
        for entry in checks['files']:
            name = entry['path']
            if pathlib.PurePosixPath(name).name != name: raise ValueError('unsafe_input')
            identity = file_identity(local_path(selected['source_input_path'])/name)
            identity['verified'] = identity.get('sha256') == entry['sha256'] and identity.get('bytes') == entry['bytes']
            if not identity['verified']: errors.append('input_checksum:'+name)
            inputs.append(identity)
        contract = None
        try:
            contract = make_contract(catalog, selected['case_id'])
            if contract['package'] != case['package'] or contract['original_platform'] != case['platform']: errors.append('official_metadata_mismatch')
        except KeyError:
            if selected['group'] != 'local_riscv6': errors.append('official_entry_missing')
        if selected['group'] == 'local_riscv6' and contract: errors.append('unexpected_official_coverage')
        log = file_identity(local_path(selected['target_failure_log_path']))
        if log.get('sha256') != selected['target_failure_log_sha256']: errors.append('target_log_mismatch')
        records.append({'case_id': selected['case_id'], 'group': selected['group'], 'package': case['package'],
                        'platform': case['platform'], 'case_json': file_identity(path), 'input_checksums': file_identity(checks_path),
                        'inputs': inputs, 'target_failure_log': log, 'source_origin': 'original',
                        'source_verification': 'mismatch' if errors else 'verified', 'blockers': errors,
                        'official_coverage': 'covered' if contract else 'not_in_official_catalog',
                        'contract_sha256': contract['contract_sha256'] if contract else None,
                        'official_entry_sha256': contract['official_entry_sha256'] if contract else None,
                        'build_status': 'not_run', 'validation_level': 'exploratory'})
    return records


def inventory(args):
    run = args.run; run.mkdir(parents=True, exist_ok=True)
    catalog = load_catalog(args.catalog); selection = json.loads(args.selection.read_text(encoding='utf-8'))
    mapping = inventory_inputs(selection, catalog)
    write_once(run/'case-mapping.json', mapping)
    snapshots = run/'inputs'; snapshots.mkdir(exist_ok=True)
    for path in (args.catalog, args.selection):
        with (snapshots/path.name).open('xb') as output: output.write(path.read_bytes())
    refs = []
    for reference in selection['source_references']:
        for key in ('archive', 'manifest', 'selection_source'):
            identity = file_identity(local_path(reference[key+'_path']))
            identity['expected_sha256'] = reference[key+'_sha256']
            identity['verified'] = identity.get('sha256') == identity['expected_sha256']
            refs.append(identity)
    write_once(run/'source-references.json', refs)
    for record in mapping:
        try: value = make_contract(catalog, record['case_id'])
        except KeyError: value = {'case_id': record['case_id'], 'coverage': 'not_in_official_catalog', 'contract_sha256': None}
        write_once(run/'contracts'/(record['case_id']+'.json'), value)
    manifest = {'argv': sys.argv, 'platform': platform.platform(), 'python': sys.version,
                'catalog': file_identity(args.catalog), 'selection': file_identity(args.selection), 'source_references_verified': all(r['verified'] for r in refs),
                'disk': dict(zip(('total','used','free'), shutil.disk_usage(run))),
                'probes': [probe(c) for c in (['uname','-a'], ['docker','version'], ['docker','images','--digests','--no-trunc'],
                                            ['git','log','-1','--format=%H'], ['git','worktree','list','--porcelain'])],
                'module_source_commit': '45700afc59d10f233dedb25fa9db499eea0a99c5',
                'base_main': '26b5725e8e04652ce8f78d9ce29bfcf862f29b82', 'model_calls': 0, 'model_cost_cny': 0}
    write_once(run/'run-manifest.json', manifest)
    print(json.dumps({'cases': len(mapping), 'covered': sum(m['official_coverage']=='covered' for m in mapping),
                      'blocked': [m['case_id'] for m in mapping if m['blockers']], 'source_references_verified': manifest['source_references_verified']}))


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument('action', choices=['inventory', 'audit', 'build', 'report'])
    for name in ('catalog', 'selection', 'run'): parser.add_argument('--'+name, type=pathlib.Path, required=True)
    parser.add_argument('--observation', type=pathlib.Path)
    parser.add_argument('--case-id'); parser.add_argument('--source-dsc', type=pathlib.Path)
    parser.add_argument('--source-origin', choices=['original', 'candidate', 'original_fallback'])
    parser.add_argument('--execution-lock', type=pathlib.Path)
    args = parser.parse_args()
    if args.action == 'inventory': inventory(args)
    elif args.action == 'audit':
        contract = make_contract(load_catalog(args.catalog), args.case_id)
        observation = json.loads(args.observation.read_text()) if args.observation else {}
        write_once(args.run/'observations'/(args.case_id+'.json'), compare_observation(contract, observation))
    elif args.action == 'build':
        from .locked_builder import build_source
        if not all((args.case_id, args.source_dsc, args.source_origin, args.execution_lock)): parser.error('build requires --case-id --source-dsc --source-origin --execution-lock')
        contract = make_contract(load_catalog(args.catalog), args.case_id)
        execution = json.loads(args.execution_lock.read_text())
        print(json.dumps(build_source(args.source_dsc, contract, args.run/'builds'/args.case_id, source_origin=args.source_origin, execution=execution)))
    else:
        mapping = json.loads((args.run/'case-mapping.json').read_text())
        text = '# 环境对齐盘点\n\n绿色构建不代表官网等价。未观测项保持未知。\n\n| Case | 分组 | 源输入 | 官方覆盖 | 构建 |\n|---|---|---|---|---|\n'
        for case in mapping: text += '|'+ '|'.join(str(case[k]) for k in ('case_id','group','source_verification','official_coverage','build_status'))+'|\n'
        with (args.run/'alignment-report.md').open('x', encoding='utf-8') as output: output.write(text)


if __name__ == '__main__': main()
