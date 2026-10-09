"""Post-run validation queue. No model calls, credentials, or build feedback to Agent."""
from __future__ import annotations

import argparse
try:
    import fcntl
except ModuleNotFoundError:
    fcntl = None
import hashlib
import importlib.util
import importlib
import sys
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from tools.fixed_regression import load
from tools.fullfile_eval import (BASELINE, CASE_LIST, SUITE, case_rows, check_source_package,
                                prepare_case, record_build, summarize, write_json)

SERIES = {'focal': '20.04', 'groovy': '20.10', 'hirsute': '21.04', 'impish': '21.10',
          'jammy': '22.04', 'kinetic': '22.10', 'lunar': '23.04', 'mantic': '23.10',
          'noble': '24.04', 'oracular': '24.10', 'plucky': '25.04', 'questing': '25.10',
          'resolute': '26.04'}
package_name = '_paper_fullfile_validation'
if package_name not in sys.modules:
    spec = importlib.util.spec_from_file_location(package_name, BASELINE / 'src/__init__.py',
                                                 submodule_search_locations=[str(BASELINE / 'src')])
    package = importlib.util.module_from_spec(spec)
    sys.modules[package_name] = package
    spec.loader.exec_module(package)
controller = importlib.import_module(package_name + '.core')


@contextmanager
def scoped_umask(mask: int):
    previous = os.umask(mask)
    try:
        yield
    finally:
        os.umask(previous)


def build_profile(case: dict) -> dict:
    platform = case['platform']
    series = platform['series']
    architecture = {'x86_64': 'amd64', 'aarch64': 'arm64'}.get(platform['target_arch'])
    if platform['distribution'] != 'ubuntu' or series not in SERIES or architecture is None:
        raise ValueError('unsupported_case_build_profile')
    return {'image': 'ubuntu:' + SERIES[series], 'platform': 'linux/' + architecture,
            'series': series, 'architecture': architecture}


def classify_exit(exit_code: int, phase: str, artifacts_ok: bool) -> str:
    if exit_code in (124, 137) or phase in ('repositories', 'dependencies', 'copy', 'starting'):
        return 'environment_error'
    if exit_code:
        return 'build_failed'
    return 'success' if artifacts_ok else 'invalid_patch'


def pending_cases(cases: list[dict], runs: Path, retry: bool = False) -> list[dict]:
    pending = []
    for case in cases:
        path = runs / case['case_id'] / 'result.json'
        if not path.is_file():
            continue
        result = json.loads(path.read_text(encoding='utf-8'))
        if result.get('baseline_status') != 'unverified_patch':
            continue
        validation = result.get('validation') or {}
        if not retry and (result.get('final_status') == 'success' or
                          (validation.get('scope') == 'local_target_build_queue' and
                           validation.get('workspace') == result['workspace'])):
            continue
        pending.append(case)
    return pending


def tree_state(root: Path) -> dict:
    inventory = {}
    for path in sorted(root.rglob('*')):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            inventory[relative] = {'link': os.readlink(path)}
        elif path.is_file():
            with path.open('rb') as stream:
                checksum = hashlib.file_digest(stream, 'sha256').hexdigest()
            executable = stat.S_IMODE(path.stat().st_mode) & 0o111
            inventory[relative] = {'sha256': checksum, 'mode': 0o111 if executable else 0}
        elif not path.is_dir():
            raise ValueError('non_regular_source_entry:' + relative)
    return inventory


def replay_patch(original: Path, repaired: Path, output: Path) -> dict:
    """Derive all actual edits and apply the Git diff to an untouched source tree."""
    before, after = tree_state(original), tree_state(repaired)
    changed = sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name))
    if not changed:
        raise ValueError('no_actual_patch')
    with tempfile.TemporaryDirectory(prefix='fullfile-policy-') as temporary:
        policy = Path(temporary) / 'repo'
        shutil.copytree(original, policy, symlinks=True)
        files = controller.Files(policy)
        for name in changed:
            old, new = before.get(name), after.get(name)
            if not new or 'link' in new or (old and ('link' in old or old['mode'] != new['mode'])):
                raise ValueError('unsupported_fullfile_tree_change:' + name)
            content = (repaired / name).read_text(encoding='utf-8')
            if name == 'debian/rules':
                old_content = (original / name).read_text(encoding='utf-8') if old else ''
                blocks = re.findall(r'^override_dh_auto_test[^\n]*:\s*\n((?:[\t ].*(?:\n|$))*)', content, re.M)
                for block in blocks:
                    if (block not in old_content and not re.search(
                            r'\b(?:dh_auto_test|pytest|nosetests\w*|ctest|prove|make|python\w*)\b', block)):
                        raise ValueError('test_override_requires_review')
            if name == 'debian/control' and old:
                original_packages = re.findall(r'^Package:\s*(\S+)', (original / name).read_text(), re.M)
                current_packages = re.findall(r'^Package:\s*(\S+)', content, re.M)
                if original_packages != current_packages:
                    raise ValueError('binary_package_inventory_changed')
            files.write(name, content)
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='fullfile-diff-') as temporary:
        root = Path(temporary)
        shutil.copytree(original, root / 'original', symlinks=True)
        shutil.copytree(repaired, root / 'repaired', symlinks=True)
        diff = subprocess.run(['git', 'diff', '--no-index', '--no-ext-diff', '--no-renames',
                               '--binary', '--', 'original', 'repaired'], cwd=root,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        if diff.returncode != 1:
            raise ValueError('canonical_diff_generation_failed')
        patch = diff.stdout.replace(b'a/original/', b'a/').replace(b'b/repaired/', b'b/')
    patch_path = output / 'repair.diff'
    patch_path.write_bytes(patch)
    replay = output / 'replay'
    shutil.copytree(original, replay, symlinks=True)
    for check in (True, False):
        command = ['git', 'apply', '--binary', *(['--check'] if check else []), str(patch_path.resolve())]
        applied = subprocess.run(command, cwd=replay, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if applied.returncode:
            (output / 'replay-error.log').write_bytes(applied.stdout)
            raise ValueError('canonical_diff_replay_failed')
    replayed = tree_state(replay)
    if replayed != after:
        raise ValueError('canonical_diff_tree_mismatch')
    tree_hash = hashlib.sha256(json.dumps(after, sort_keys=True).encode()).hexdigest()
    evidence = {'status': 'passed', 'changed_paths': changed, 'tree_sha256': tree_hash,
                'canonical_diff_sha256': hashlib.sha256(patch).hexdigest(),
                'scope': 'local_fullfile_policy_and_clean_replay', 'official_policy_checked': False}
    write_json(output / 'replay-check.json', evidence)
    return evidence


BUILD_SCRIPT = r'''set -eu
printf repositories > /results/phase
opts='-o Acquire::https::CaInfo=/host-ca.crt -o Acquire::Retries=2'
find /etc/apt -maxdepth 2 -type f \( -name '*.sources' -o -name '*.list' \) -exec sed -i 's@http://@https://@g' {} +
if ! apt-get $opts update; then
  rm -f /etc/apt/sources.list.d/ubuntu.sources
  printf 'deb https://old-releases.ubuntu.com/ubuntu/ %s main universe multiverse restricted\ndeb https://old-releases.ubuntu.com/ubuntu/ %s-updates main universe multiverse restricted\n' "$BB_SERIES" "$BB_SERIES" > /etc/apt/sources.list
  apt-get $opts update || exit 11
fi
printf dependencies > /results/phase
apt-get $opts install -y --no-install-recommends build-essential dpkg-dev devscripts equivs fakeroot ca-certificates || exit 12
printf copy > /results/phase
mkdir /build
cp -a /source /build/repo
cd /build/repo
printf dependencies > /results/phase
mk-build-deps --install --remove --tool "apt-get $opts -y --no-install-recommends -o Debug::pkgProblemResolver=yes" debian/control || exit 12
dpkg-checkbuilddeps || exit 13
dpkg-query -W > /results/installed-packages.txt
printf build > /results/phase
set +e
DEB_BUILD_OPTIONS=parallel=2 dpkg-buildpackage -b -uc -us
build_exit=$?
set -e
if [ "$build_exit" -ne 0 ]; then exit "$build_exit"; fi
printf artifacts > /results/phase
for file in /build/*.changes /build/*.deb /build/*.ddeb /build/*.buildinfo; do
  if [ -f "$file" ]; then cp "$file" /results/; fi
done
'''


def validate_case(archive: Path, runs: Path, case: dict, timeout: int) -> dict:
    case_dir = runs / case['case_id']
    result_path = case_dir / 'result.json'
    result = json.loads(result_path.read_text(encoding='utf-8'))
    workspace = Path(result['workspace']).resolve(strict=True)
    if not workspace.is_relative_to(case_dir.resolve()):
        raise ValueError('workspace_outside_run_root')
    attempts = list((workspace / 'output').glob('validation-*/validation.json'))
    number = max([int(path.parent.name.split('-')[1]) for path in attempts] + [0]) + 1
    out = workspace / 'output' / f'validation-{number:03d}'
    out.mkdir()
    evidence = {'schema_version': 'fullfile.local-validation.1', 'case_id': case['case_id'],
                'workspace': str(workspace), 'started_utc': datetime.now(timezone.utc).isoformat(),
                'model_feedback': False, 'official_feedback': False, 'validation_attempt': number,
                'validation_code_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()}
    start = time.monotonic()
    container = 'bb-fullfile-' + hashlib.sha256((str(workspace) + str(number)).encode()).hexdigest()[:20]
    status, reason = 'environment_error', None
    try:
        with tempfile.TemporaryDirectory(prefix='fullfile-clean-input-') as temporary:
            original = Path(temporary) / 'workspace'
            with scoped_umask(0o077):
                prepare_case(archive, case, original)
            if tree_state(original / 'input') != tree_state(workspace / 'input'):
                raise ValueError('original_input_changed')
            evidence['replay'] = replay_patch(original / 'work/repo', workspace / 'work/repo', out)
        source = check_source_package(runs, case)
        evidence['source_package'] = source
        if source['status'] != 'repacked':
            raise ValueError('source_package_invalid:' + str(source.get('error')))
        profile = build_profile(case)
        evidence['profile'] = profile
        artifacts = out / 'artifacts'
        artifacts.mkdir()
        log = out / 'target-build.log'
        command = ['docker', 'run', '-d', '--name', container, '--platform', profile['platform'],
                   '--cpus', '2', '--memory', '4g', '--pids-limit', '1024',
                   '-e', 'DEBIAN_FRONTEND=noninteractive', '-e', 'BB_SERIES=' + profile['series'],
                   '-v', '/etc/ssl/certs/ca-certificates.crt:/host-ca.crt:ro',
                   '-v', str(out / 'replay') + ':/source:ro', '-v', str(artifacts) + ':/results',
                   profile['image'], 'timeout', str(timeout), 'sh', '-c', BUILD_SCRIPT]
        evidence.update({'command': command, 'container': container, 'timeout_seconds': timeout,
                         'build_mode': 'all_binary_packages', 'status': 'running'})
        write_json(out / 'launch.json', evidence)
        launched = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
        (out / 'docker-launch.log').write_bytes(launched.stdout)
        if launched.returncode:
            raise RuntimeError('docker_container_launch_failed')
        with log.open('wb') as stream:
            logger = subprocess.Popen(['docker', 'logs', '-f', container], stdout=stream, stderr=subprocess.STDOUT)
            try:
                subprocess.run(['docker', 'wait', container], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               check=True, timeout=timeout + 60)
            except subprocess.TimeoutExpired:
                subprocess.run(['docker', 'kill', container], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                raise RuntimeError('host_build_wait_timeout')
            finally:
                logger.wait(timeout=30)
        inspected = json.loads(subprocess.check_output(['docker', 'inspect', container], text=True))[0]
        evidence['exit_code'] = inspected['State']['ExitCode']
        evidence['image_sha256'] = inspected['Image']
        evidence['oom_killed'] = inspected['State']['OOMKilled']
        phase = (artifacts / 'phase').read_text() if (artifacts / 'phase').is_file() else 'starting'
        evidence['phase'] = phase
        status = classify_exit(evidence['exit_code'], phase, False)
        if evidence['exit_code'] == 0:
            changes = list(artifacts.glob('*.changes'))
            if len(changes) != 1:
                raise ValueError('expected_one_changes_file')
            evidence['build'] = record_build(runs, case, container, changes[0], log)
            status = 'success'
        else:
            reason = 'target_build_exit_' + str(evidence['exit_code']) + ':' + phase
    except (ValueError, UnicodeError) as exc:
        status = 'invalid_patch'
        reason = str(exc)[:500]
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        status = 'environment_error'
        reason = str(exc)[:500]
    evidence.update({'status': status, 'reason': reason, 'elapsed_seconds': round(time.monotonic() - start, 3),
                     'finished_utc': datetime.now(timezone.utc).isoformat()})
    write_json(out / 'validation.json', evidence)
    latest = json.loads(result_path.read_text(encoding='utf-8'))
    if latest['workspace'] == str(workspace):
        latest['final_status'] = status
        latest['validation'] = {'scope': 'local_target_build_queue', 'status': status,
                                'workspace': str(workspace), 'evidence': str(out / 'validation.json'), 'reason': reason}
        write_json(result_path, latest)
    print(case['case_id'], status, reason or '', flush=True)
    # Replay is only a disposable build input; immutable diff/hash/logs and model tree remain.
    if (out / 'replay').is_dir():
        shutil.rmtree(out / 'replay')
    return evidence


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', required=True, type=Path)
    parser.add_argument('--runs', required=True, type=Path)
    parser.add_argument('--ids', nargs='*', default=[])
    parser.add_argument('--watch', action='store_true')
    parser.add_argument('--model-pid', type=int)
    parser.add_argument('--retry-validation', action='store_true')
    parser.add_argument('--timeout', type=int, default=3600)
    args = parser.parse_args()
    if os.name != 'posix' or str(args.runs.resolve()).startswith('/mnt/') or not 60 <= args.timeout <= 7200:
        parser.error('requires_native_linux_runs_and_60_to_7200_seconds_timeout')
    suite, cases, by_id = load(args.archive, SUITE, True)
    frozen = json.loads(CASE_LIST.read_text())
    if frozen['archive_sha256'] != suite['archive_sha256']:
        parser.error('frozen_case_list_mismatch')
    if args.retry_validation and (len(args.ids) != 1 or args.watch):
        parser.error('explicit_validation_retry_requires_one_case_without_watch')
    if args.ids and (len(args.ids) != len(set(args.ids)) or any(name not in by_id for name in args.ids)):
        parser.error('invalid_case_selection')
    selected = [by_id[name] for name in args.ids] if args.ids else cases
    args.runs.mkdir(parents=True, exist_ok=True)
    with (args.runs / '.validation-queue.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while True:
            pending = pending_cases(selected, args.runs, args.retry_validation)
            for case in pending:
                validate_case(args.archive, args.runs, case, args.timeout)
                write_json(args.runs / 'validation-summary.json', summarize(cases, args.runs))
                write_json(args.runs / 'validation-case-results.json', case_rows(cases, args.runs, 'run_in_progress'))
            parent = Path(f'/proc/{args.model_pid}/cmdline') if args.model_pid else None
            model_running = bool(parent and parent.is_file() and b'fullfile_eval.py\x00run' in parent.read_bytes())
            if not args.watch or (args.model_pid and not model_running and not pending_cases(selected, args.runs)):
                break
            time.sleep(30)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
