"""Real Docker build acceptance with explicitly synthetic C/Debian fixtures.

Exercises the production controller and builder with a deterministic test model.
No API calls, supplied case answers, official score, or real-package repair claim.
"""
import argparse
import copy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'agents/evident-buildbench'))
from src.case_adapter import CaseContext
from src.controller import AutoRepairClient
from tools.evident_eval.environment import architecture_profile, BuildEnvironment
from tools.evident_eval.source import save, export_worktree, clean_replay
from tools.evident_eval.validator import Builder, candidate_digest

FOUR = [('x86_64', 'riscv64'), ('aarch64', 'riscv64'),
        ('riscv64', 'x86_64'), ('riscv64', 'aarch64')]
FENCES = {'x86_64': 'mfence', 'aarch64': 'dmb ish', 'riscv64': 'fence rw,rw'}


def fixture(root, source, target):
    def write(path, text):
        path.write_text(text, encoding='utf-8', newline='\n')
    repo = root / 'work/repo'
    (repo / 'debian/source').mkdir(parents=True)
    (root / 'input/source').mkdir(parents=True)
    (root / 'output').mkdir()
    cid = 'synthetic-fence-' + architecture_profile(source)['debian'] + '-to-' + architecture_profile(target)['debian']
    case = {'case_id': cid, 'release': {'version': 'synthetic-acceptance-1'},
            'package': {'name': 'evident-fence', 'version': '1.0', 'source_format': 'debian-source-package'},
            'platform': {'source_arch': source, 'target_arch': target,
                         'direction': source + '-to-' + target, 'distribution': 'ubuntu', 'series': 'noble'}}
    save(root / 'input/case.json', case)
    write(root / 'input/initial-build.log', 'Preparing real target failure baseline.\n')
    write(repo / 'fence.c', '#include <stdio.h>\n'
        'static void fence(void) { __asm__ __volatile__("' + FENCES[source] + '" ::: "memory"); }\n'
        'int main(void) { fence(); puts("fence_test_passed"); return 0; }\n')
    write(repo / 'Makefile', 'all: fence-check\nfence-check: fence.c\n\t$(CC) -Wall -Werror -O2 fence.c -o fence-check\n'
                                'check: fence-check\n\t./fence-check\nclean:\n\trm -f fence-check\n')
    write(repo / 'debian/control', 'Source: evident-fence\nSection: misc\nPriority: optional\n'
        'Maintainer: EvidenT Fixture <fixture@example.invalid>\nBuild-Depends: gcc, make, libc6-dev, dpkg-dev\n'
        'Standards-Version: 4.6.2\n\nPackage: evident-fence\nArchitecture: any\nDescription: Synthetic architecture acceptance fixture\n')
    write(repo / 'debian/changelog', 'evident-fence (1.0) unstable; urgency=low\n\n  * Synthetic validation.\n\n'
        ' -- EvidenT Fixture <fixture@example.invalid>  Thu, 15 Oct 2026 00:00:00 +0000\n')
    write(repo / 'debian/source/format', '3.0 (native)\n')
    write(repo / 'debian/rules', '#!/usr/bin/make -f\n'
        '.PHONY: clean build build-arch build-indep binary binary-arch binary-indep\n'
        'clean:\n\t$(MAKE) clean\n\trm -rf debian/evident-fence debian/files\n'
        'build build-arch:\n\t$(MAKE) check\nbuild-indep binary-indep:\n\t:\n'
        'binary: binary-arch\nbinary-arch: build\n'
        '\tmkdir -p debian/evident-fence/DEBIAN debian/evident-fence/usr/bin\n'
        '\tcp fence-check debian/evident-fence/usr/bin/\n'
        '\tdpkg-gencontrol -Pdebian/evident-fence\n'
        '\tdpkg-deb --build --root-owner-group debian/evident-fence ../evident-fence_1.0_$(shell dpkg --print-architecture).deb\n'
        '\tdpkg-distaddfile evident-fence_1.0_$(shell dpkg --print-architecture).deb misc optional\n')
    (repo / 'debian/rules').chmod(0o755)
    shutil.copytree(repo, root / 'original-source')
    return case


class FixtureProvider:
    """Declared test model: a portable C11 fence replaces fixture-only assembly."""
    def __init__(self):
        self.calls = 0

    def request(self, items, tools, stage, force=None):
        self.calls += 1
        if self.calls == 1:
            name, args = 'get_file_content_tool', {'file_path': 'fence.c'}
        elif self.calls == 2:
            read = json.loads(next(x['output'] for x in reversed(items)
                                  if x.get('type') == 'function_call_output'))
            lines = read['content'].splitlines()
            lines[0:1] = ['#include <stdio.h>', '#include <stdatomic.h>']
            lines[2] = 'static void fence(void) { atomic_thread_fence(memory_order_seq_cst); }'
            name, args = 'modify_file_tool', {'file_path': 'fence.c',
                'new_content': '\n'.join(lines) + '\n', 'expected_hash': read['sha256']}
        else:
            name, args = 'finish', {'summary': 'Synthetic C11 portability test; validate with external builder.'}
        return {'status': 'completed', 'output': [{'type': 'function_call',
            'call_id': 'fixture-' + str(self.calls), 'name': name, 'arguments': json.dumps(args)}]}


def execute_artifact(result, profile, output):
    artifact = next(x for x in result['artifacts'] if x['name'].endswith('.deb'))
    path = Path(result['log_path']).parent
    script = 'set -eu; dpkg-deb -x /artifacts/' + artifact['name'] + ' /tmp/payload; /tmp/payload/usr/bin/fence-check'
    proc = subprocess.run(['docker', 'run', '--rm', '--pull', 'never', '--network', 'none',
        '--read-only', '--tmpfs', '/tmp:rw,exec,nosuid,size=64m,mode=1777', '--platform',
        architecture_profile(profile['architecture'])['docker'], '--cpus', '1', '--memory', '256m',
        '--pids-limit', '64', '-v', str(path) + ':/artifacts:ro', '--entrypoint', '/bin/sh',
        profile['image'], '-c', script], capture_output=True, timeout=120)
    output.write_bytes(proc.stdout + proc.stderr)
    if proc.returncode or b'fence_test_passed' not in proc.stdout:
        raise ValueError('target_artifact_runtime_failed')
    return {'status': 'passed', 'log': str(output), 'artifact': artifact['name']}


def validate_direction(destination, source, target, profiles):
    destination.mkdir()
    root = destination / 'target'
    case = fixture(root, source, target)
    source_root = destination / 'source'
    shutil.copytree(root, source_root)
    source_case = copy.deepcopy(case)
    source_case['platform'].update(target_arch=source, direction=source + '-to-' + source)
    source_builder = Builder(source_root, source_case, destination, environment=profiles[source])
    target_builder = Builder(root, case, destination, environment=profiles[target])
    original = candidate_digest(root / 'work/repo')
    source_baseline = source_builder(original)
    if source_baseline['status'] != 'success':
        raise ValueError('source_baseline_failed:' + source_baseline['log_path'])
    source_test = execute_artifact(source_baseline, profiles[source], destination / 'source-baseline-test.log')
    baseline = target_builder(original)
    if baseline['status'] != 'build_failed':
        raise ValueError('expected_target_failure_not_reproduced:' + baseline['log_path'])
    shutil.copyfile(baseline['log_path'], root / 'input/initial-build.log')
    model = FixtureProvider()
    result = AutoRepairClient(CaseContext.load(root, 'development'), model,
                             feedback_backend=target_builder).run()
    if result['build_status'] != 'success' or result['candidate_status'] != 'modified':
        raise ValueError('repaired_target_failed:' + str(root / 'output/case-result.json'))
    feedback = json.loads((root / 'output/build-02/feedback.json').read_text(encoding='utf-8-sig'))
    target_test = execute_artifact(feedback, profiles[target], destination / 'target-test.log')
    # The same candidate is replayed into the original source architecture.
    for path in (root / 'work/repo').rglob('*'):
        if path.is_file():
            relative = path.relative_to(root / 'work/repo')
            shutil.copy2(path, source_root / 'work/repo' / relative)
    regression = source_builder(candidate_digest(source_root / 'work/repo'))
    if regression['status'] != 'success':
        raise ValueError('source_regression_failed:' + regression['log_path'])
    regression_test = execute_artifact(regression, profiles[source], destination / 'source-regression-test.log')
    replay = clean_replay(root, destination / 'final-replay')
    export = export_worktree(root, destination / 'source-export')
    report = {'case_id': case['case_id'], 'direction': source + '-to-' + target,
        'status': 'passed', 'evidence_kind': 'synthetic_fixture_real_builds',
        'model': 'deterministic_test_provider', 'model_api_calls': 0,
        'initial_sha256': original, 'candidate_sha256': result['candidate_hash'],
        'source_baseline': source_baseline, 'source_baseline_test': source_test,
        'original_target_failure': baseline, 'agent_result': result,
        'repaired_target': feedback, 'target_test': target_test,
        'source_regression': regression, 'source_regression_test': regression_test,
        'clean_replay': replay, 'source_export': export}
    save(destination / 'report.json', report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profiles', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--regress-existing', action='store_true')
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError('preserve_existing_acceptance_directory')
    args.output.mkdir(parents=True)
    profiles = json.loads(args.profiles.read_text(encoding='utf-8-sig'))
    rows = []
    for source, target in FOUR + ([('x86_64', 'aarch64'), ('aarch64', 'x86_64')] if args.regress_existing else []):
        folder = args.output / (source + '-to-' + target)
        try:
            row = validate_direction(folder, source, target, profiles)
        except Exception as exc:
            row = {'direction': source + '-to-' + target, 'status': 'failed',
                   'error': type(exc).__name__, 'reason': str(exc)}
            save(folder / 'failure.json', row)
        rows.append(row)
        save(args.output / 'summary.json', {'evidence_kind': 'synthetic_fixture_real_builds',
             'model_api_calls': 0, 'directions': rows})
        print(row['direction'], row['status'], row.get('reason', ''), flush=True)
    return 0 if all(x['status'] == 'passed' for x in rows) else 1


if __name__ == '__main__':
    raise SystemExit(main())
