"""python -m tools.buildbench_results; all actions are offline statistics."""
import argparse
import json
import pathlib
import sys

from .coverage import build_coverage, write_coverage
from .identity import identity_digest, validate_config
from .pipeline import import_experiment, render_snapshot, store_writer
from .snapshot import Snapshot, strict_json


def main(argv=None):
    parser = argparse.ArgumentParser(description='Build-Bench 双口径计分和只读证据台账（无执行/网络能力）')
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ['validate', 'import', 'run']:
        p = commands.add_parser(name)
        p.add_argument('--config', required=True, action='append', help='冻结实验JSON；可重复，分别输出')
        if name != 'validate':
            p.add_argument('--store', required=True)
        if name == 'run':
            p.add_argument('--output', required=True)
    p = commands.add_parser('report')
    p.add_argument('--store', required=True)
    p.add_argument('--snapshot', required=True)
    p.add_argument('--output', required=True)
    p = commands.add_parser('coverage')
    p.add_argument('--config', required=True)
    p.add_argument('--store', required=True)
    p.add_argument('--output', required=True)
    for name in ['overview','overview-published']:
        p=commands.add_parser(name)
        p.add_argument('--config',required=True);p.add_argument('--store',required=True);p.add_argument('--output',required=True)
    p=commands.add_parser('overview-report')
    p.add_argument('--store',required=True);p.add_argument('--snapshot',required=True);p.add_argument('--output',required=True)
    args = parser.parse_args(argv)
    try:
        result = []
        if args.command in {'overview','overview-published'}:
            from .overview import generate_overview,generate_published_overview
            generate=generate_published_overview if args.command=='overview-published' else generate_overview
            result=generate(args.config,args.store,args.output)
        elif args.command=='overview-report':
            from .overview import render_overview
            result={'output':str(render_overview(args.store,args.snapshot,args.output)),'snapshot':args.snapshot}
        elif args.command == 'report':
            result = {'output':str(render_snapshot(args.store,args.snapshot,args.output)), 'snapshot':args.snapshot}
        elif args.command == 'coverage':
            config_path = pathlib.Path(args.config).resolve()
            with store_writer(args.store) as root:
                s = Snapshot(root,base=config_path.parent)
                config = s.json({'path':str(config_path)})
                value = build_coverage(config,s)
                if not s.finish():
                    raise ValueError('coverage_input_changed_retry_with_stable_snapshot')
                from .identity import digest
                for path in s.files:
                    if pathlib.Path(path).resolve().is_relative_to(pathlib.Path(args.output).resolve()):
                        raise ValueError('output_overlaps_input:'+path)
                sid = digest(value)
                output = write_coverage(value,pathlib.Path(args.output)/sid)
                s.save({'schema_version':'buildbench.coverage-snapshot.v1','config':config,'coverage':value,'files':s.files})
                result = {'output':str(output),'coverage_id':sid,'experiment_status':value['experiment_status']}
        else:
            for name in args.config:
                if args.command == 'validate':
                    config = validate_config(strict_json(pathlib.Path(name).read_bytes()))
                    result.append({'experiment_id':config['experiment_id'], 'N':len(config['cases']), 'identity_sha256':identity_digest(config)})
                else:
                    sid = import_experiment(name,args.store)
                    entry = {'snapshot':sid,'config':str(pathlib.Path(name).resolve())}
                    if args.command == 'run':
                        entry['output'] = str(render_snapshot(args.store,sid,args.output))
                    result.append(entry)
        print(json.dumps(result,ensure_ascii=False,sort_keys=True))
        return 0
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(json.dumps({'error':str(exc)},ensure_ascii=False),file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
