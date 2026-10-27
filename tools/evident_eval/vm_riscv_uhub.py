"""One exact uhub source package on the independent RISC-V development route.

No Agent, provider, package installation, website or ARM validator entry exists.
The immutable historical Builder is loaded under its own package namespace.
"""
import argparse
from email.parser import Parser
import hashlib
import importlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time

from . import vm_posix_archive as arc
from .source import save, sha
from .vm_bridge import VM_UUID, ENGINE, GLOBAL_LOCK

CASE = 'lp-noble-uhub-6d84782cad'
VERSION = '0.4.1-3.2build2'
IMAGE = 'sha256:724946853810af598d6014a3a31d0da278d3a0d362abe212a71eee72a79b4c3d'
INSTALLED_SHA = '84ac6abf40b3206277ade2f1858a525b1238adb7703d0974360ad24a515709a4'
CASE_SHA = 'e8afc160b7ab09cdc3cfb18eb7bfa333c15a8dd50c9b56250b190e4e0d35f932'
DIFF_IDS = (
    'sha256:8f92f58a066eeb2dbaf9e18f5a5a356b9729623c0fe0e6419c45023a4f74a7ef',
    'sha256:5f13a2e5349dc8beb3b6b7034a3d7aaa61fbb013003b75998c42031a19c00dee',
    'sha256:5a4f88558fe5c2f8f20bc46e3cf59cf3d49c08839fdc6f04947d4e7c54d2ef07',
    'sha256:3b0eb5f5bb4fe9252c7e8cc48b30cb749f6dad539cd67e68b74df71aaaee7237',
    'sha256:73a3320d991cc934f1597576d937c8baaddde7c25c1af2e4ee4105eac920a6b1')
BACKEND = {
    'tools/evident_eval/__init__.py': ('01ba4719c80b6fe911b091a7c05124b64eeece964e09c058ef8f9805daca546b', 1),
    'tools/evident_eval/validator.py': ('cfd3f87d571189e55488948716aed7bde638a6dd2c38f24c3b5c61cee49ceab7', 10770),
    'tools/evident_eval/source.py': ('97234e4a889c7c915e15ef981058a4a5c85beca3bfc259a929e1a3f0d3fcc740', 12308),
    'tools/evident_eval/host_tools.py': ('9716c89c8566e7fff2886cd7ba0c86600ccd760c85340e21d0923d13f8cfeeae', 5165),
    'tools/evident_eval/environment.py': ('6430a9378a71cd63d0d08f7009e704134c0bc0278d14cd3d185d4016ae03a175', 3639),
    'tools/evident_eval/elf.py': ('aeeb63efc5fa6f019ed5767bdc7e5efb442dcef4aba619374aafbcb40ee5c7df', 2599),
    'agents/evident-buildbench/src/architecture.py': ('60d69409a26db48bbd2445cfaeada757a7b2177c3c1cdc88a679239f9923f7ed', 1430)}
SOURCES = {
    'original': ('f091d0c8f0b26c9cda4295274489d425082f268f94449f935181459f29c34f6c',
                 'cc19f38b5902f89766e993ca233528c5044e6a3c97e973446d45c14146d5e3da'),
    'candidate': ('27c32b23cb83883da219e851c51e06b9063299bf5665005a5ae9545e76c646eb',
                  '3c89fc2612d886fa6a5af4dfe1690468e6c8084714d37d57eb36cd7dba96aed8')}


def need(ok, reason):
    if not ok: raise ValueError('uhub_' + reason)


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def plain(path):
    path = Path(path).absolute()
    need('..' not in path.parts, 'path_traversal')
    for item in (path, *path.parents):
        need(not item.is_symlink() and not (item.exists() and
            getattr(item.lstat(), 'st_file_attributes', 0) & 0x400), 'path_reparse')
    return path


def ref(path):
    path = plain(path)
    need(path.is_file(), 'regular_file_required')
    return dict(path=str(path), bytes=path.stat().st_size, sha256=sha(path))


def verify_backend(root, rows):
    root = plain(root)
    table = {r['relative_path']: (r['sha256'], r['bytes']) for r in rows}
    need(len(rows) == 7 and table == BACKEND, 'backend_manifest_changed')
    result = []
    for name, (digest, size) in BACKEND.items():
        item = ref(root/name)
        need((item['sha256'], item['bytes']) == (digest, size), 'backend_bytes_changed')
        result.append(item)
    return result


def load_backend(root, rows):
    verify_backend(root, rows)
    directory = plain(root)/'tools/evident_eval'
    unique = '_uhub_frozen_' + hashlib.sha256(str(directory).encode()).hexdigest()[:20]
    # Never share tools.evident_eval.validator with the modern VM helpers.
    sys.dont_write_bytecode = True
    if unique not in sys.modules:
        spec = importlib.util.spec_from_file_location(unique, directory/'__init__.py',
            submodule_search_locations=[str(directory)])
        package = importlib.util.module_from_spec(spec)
        sys.modules[unique] = package
        spec.loader.exec_module(package)
    return importlib.import_module(unique + '.validator')


def verify_image(value):
    need(value.get('Id') == IMAGE and value.get('Descriptor', {}).get('digest') == IMAGE,
         'image_manifest_identity_changed')
    need(value.get('Architecture') == 'riscv64' and value.get('Os') == 'linux'
         and tuple(value.get('RootFS', {}).get('Layers', [])) == DIFF_IDS, 'image_platform_or_layers_changed')
    env = dict(item.split('=', 1) for item in value.get('Config', {}).get('Env', []) if '=' in item)
    need(env.get('DEB_BUILD_OPTIONS', '') in ('', 'parallel=2')
         and not env.get('DEB_BUILD_PROFILES') and env.get('QEMU_CPU', '') in ('', 'rv64')
         and not any(env.get(k) for k in ('LD_PRELOAD', 'LD_LIBRARY_PATH', 'LD_AUDIT')), 'inherited_build_environment')
    return dict(image_id=IMAGE, descriptor_digest=IMAGE, architecture='riscv64',
                rootfs_diff_ids=list(DIFF_IDS), config_env=env,
                default_command_executed=False)


def verify_packages(data, expected):
    need(hashlib.sha256(data).hexdigest() == expected, 'installed_packages_changed')
    rows = data.decode().splitlines()
    need(len(rows) == 228 and all(len(r.split('\t')) == 4 and r.endswith('\tinstalled') for r in rows),
         'installed_228_rows_required')
    return len(rows)


def verify_source(manifest, role):
    need(manifest.get('schema') == 'evident-uhub-source-v1' and manifest.get('case_id') == CASE
         and role in SOURCES and manifest.get('role') == role, 'source_identity')
    need(re.fullmatch('[0-9a-f]{64}', manifest.get('tree_sha256', '')), 'source_tree_digest')
    dsc = plain(manifest['dsc']); rows = manifest['files']; table = {}
    for item in rows:
        name = item['name']
        need(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~-]*', name) and name not in table,
             'source_filename_or_duplicate')
        actual = ref(dsc.parent/name)
        need((actual['bytes'], actual['sha256']) == (item['bytes'], item['sha256']), 'source_bytes_changed')
        table[name] = dict(item)
    need(dsc.name in table and sum(n.endswith('.dsc') for n in table) == 1, 'one_dsc_required')
    text = dsc.read_text()
    if text.startswith('-----BEGIN PGP SIGNED MESSAGE-----\n'):
        signed = re.fullmatch(r'-----BEGIN PGP SIGNED MESSAGE-----\n(?:[A-Za-z-]+: [^\n]+\n)+\n'
            r'(.*?)\n-----BEGIN PGP SIGNATURE-----\n.*?-----END PGP SIGNATURE-----\n?', text, re.S)
        need(signed is not None, 'malformed_clearsigned_dsc')
        text = '\n'.join(line[2:] if line.startswith('- ') else line for line in signed[1].splitlines())+'\n'
    need('-----BEGIN PGP' not in text and '-----END PGP' not in text, 'ambiguous_dsc_armor')
    fields = Parser().parsestr(text)
    need(all(len(fields.get_all(key, [])) == 1 for key in ('Source', 'Version', 'Checksums-Sha256'))
         and not fields.get_payload().strip(), 'duplicate_or_ambiguous_dsc_fields')
    need(fields.get('Source') == 'uhub' and fields.get('Version') == VERSION, 'package_identity_changed')
    attachments = {}
    for line in fields.get('Checksums-Sha256', '').splitlines():
        if not line.strip(): continue
        digest, size, name = line.split()
        need(name not in attachments and name != dsc.name, 'duplicate_dsc_attachment')
        attachments[name] = dict(name=name, bytes=int(size), sha256=digest)
    need(attachments and attachments == {k: v for k, v in table.items() if k != dsc.name},
         'dsc_attachment_binding')
    return dict(dsc_sha256=table[dsc.name]['sha256'], files=sorted(table.values(), key=lambda r: r['name']),
                tree_sha256=manifest['tree_sha256'], role=role)


def claim_once(session, role, config_sha256, source_sha256, output):
    need(role in SOURCES, 'role')
    directory = plain(plain(session)/'claims'); directory.mkdir(exist_ok=True)
    value = dict(schema='evident-uhub-build-intent-v1', role=role, case_id=CASE,
                 config_sha256=config_sha256, source_manifest_sha256=source_sha256,
                 output=str(output), maximum_attempts=1, Agent_started=False, model_calls=0,
                 pid=os.getpid(), started_at=time.time())
    with (directory/(role+'.json')).open('xb') as stream:
        stream.write(arc.encoded(value)); stream.flush(); os.fsync(stream.fileno())
    return value


def adapt_build_command(argv, owned, token):
    args = list(argv)
    need(args[:2] == ['docker', 'run'] and args.count(IMAGE) == 1, 'build_command_required')
    for key, value in {'--name': owned, '--pull': 'never', '--network': 'none',
                       '--platform': 'linux/riscv64', '--cpus': '2', '--memory': '4g',
                       '--pids-limit': '1024', '--entrypoint': '/usr/bin/env'}.items():
        need(args.count(key) == 1 and args[args.index(key)+1] == value, 'build_boundary_changed:'+key)
    tail = args[args.index(IMAGE)+1:]
    need(len(tail) == 5 and tail[:4] == ['timeout', '1800', 'sh', '-c'], 'build_timeout_or_entrypoint')
    script = tail[-1]
    need('DEB_BUILD_OPTIONS=parallel=2 dpkg-buildpackage -b -uc -us' in script
         and not re.search(r'\b(?:nocheck|notest)\b', script), 'normal_recipe_required')
    args[2:2] = ['--label', 'evident.uhub.owner='+token, '-e', 'QEMU_CPU=rv64',
                  '-e', 'DEB_BUILD_OPTIONS=parallel=2', '-e', 'DEB_BUILD_PROFILES=']
    return args


def classify_result(feedback, phase, log):
    code = feedback.get('exit_code')
    if feedback.get('status') == 'success' and code == 0:
        return dict(status='success', phase='build', actionable=False)
    if feedback.get('status') == 'timeout' or code in (124, 137, 143):
        return dict(status='timeout', phase=phase, actionable=False)
    environment = re.search(r'qemu:|QEMU internal|No space left|out of memory|Cannot allocate memory|timed out', log, re.I)
    source = re.search(r'error:|undefined reference|FAILED|AssertionError', log)
    if phase == 'build' and type(code) is int and code != 0 and source and not environment:
        return dict(status='build_failed', phase='build', actionable=True)
    return dict(status='environment_error' if environment or phase != 'build' else 'unclassified_failure',
                phase=phase, actionable=False)


class NativeRuntime:
    """Bounded external process boundary. Docker deletion always checks our label."""
    def __init__(self, output, token):
        self.output, self.token = Path(output), token
        self.owned = set(); self.commands = []
        self.env = dict(PATH='/usr/bin:/bin', LANG='C.UTF-8', LC_ALL='C.UTF-8',
                        HOME='/root', DOCKER_HOST='unix:///var/run/docker.sock',
                        TMPDIR=str(self.output/'tmp'))
        (self.output/'tmp').mkdir()

    def run(self, args, **kwargs):
        timeout = kwargs.pop('timeout', 60); check = kwargs.pop('check', False)
        if kwargs.pop('capture_output', False):
            kwargs.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        kwargs['env'] = self.env; kwargs['start_new_session'] = True
        kwargs.setdefault('stdin', subprocess.DEVNULL)
        started = time.monotonic(); code = None; proc = None; timed_out = False
        try:
            proc = subprocess.Popen(args, **kwargs)
            stdout, stderr = proc.communicate(timeout=timeout)
            code = proc.returncode
            result = subprocess.CompletedProcess(args, code, stdout, stderr)
            if check: result.check_returncode()
            return result
        except BaseException as error:
            timed_out = isinstance(error, subprocess.TimeoutExpired)
            if proc is not None:
                # A successful wait on the group leader is not proof that its
                # descendants exited. Send KILL to the owned group regardless.
                for sig in (signal.SIGTERM, 9):
                    try: os.killpg(proc.pid, sig)
                    except ProcessLookupError: pass
                proc.wait(timeout=5)
            raise
        finally:
            self.commands.append(dict(argv=list(args), seconds=time.monotonic()-started,
                exit_code=code, timeout_seconds=timeout, timed_out=timed_out))
            save(self.output/'commands.json', self.commands)

    def capture(self, args, timeout=60):
        result = self.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        need(result.returncode == 0, 'command_failed:'+args[0]+':'+result.stderr.decode(errors='replace')[-500:])
        return result.stdout

    def cleanup(self):
        results = []
        for name in sorted(self.owned):
            check = self.run(['docker', 'inspect', name], capture_output=True, timeout=20)
            if check.returncode:
                # Distinguish absent container from a dead/unreachable daemon.
                self.verify_absence(check, name)
                results.append(dict(name=name, absent=True)); continue
            value = json.loads(check.stdout)[0]
            need(value.get('Config', {}).get('Labels', {}).get('evident.uhub.owner') == self.token,
                 'foreign_container_cleanup_refused')
            self.capture(['docker', 'rm', '-f', value['Id']], timeout=30)
            results.append(dict(name=name, id=value['Id'], removed=True))
        return results

    def verify_absence(self, result, name):
        message = result.stderr.decode('utf-8', errors='strict').strip()
        need(result.returncode == 1 and result.stdout.strip() == b'[]' and
             re.fullmatch(r'(?:error(?: response from daemon)?: )?no such (?:object|container): '+
                          re.escape(name), message, re.I) is not None, 'container_cleanup_unknown')
        need(self.capture(['docker', 'info', '--format', '{{.ID}}'], timeout=20).decode().strip() == ENGINE,
             'cleanup_engine_identity_changed')


class BuildProcesses:
    def __init__(self, runtime, owned, token):
        self.runtime, self.owned, self.token = runtime, owned, token

    def __getattr__(self, key):
        return getattr(subprocess, key)

    def run(self, argv, **kwargs):
        args = list(argv)
        if args[:2] == ['docker', 'run']:
            args = adapt_build_command(args, self.owned, self.token)
            self.runtime.owned.add(self.owned)
            need(kwargs.get('timeout') == 1920, 'outer_build_timeout_changed')
        elif args[:3] == ['docker', 'image', 'inspect']:
            need(args[-1] == IMAGE, 'image_inspect_changed'); kwargs['timeout'] = 30
        elif args[:2] == ['docker', 'kill']:
            need(args == ['docker', 'kill', self.owned], 'foreign_kill_refused')
            self.runtime.cleanup()
            return subprocess.CompletedProcess(args, 0)
        else:
            raise ValueError('uhub_unexpected_backend_process')
        try:
            return self.runtime.run(args, **kwargs)
        except BaseException:
            self.runtime.cleanup()
            raise


class Controller:
    """Uses the verified historical Builder for the complete package recipe."""
    def __init__(self, backend, runtime, output, token):
        self.backend, self.runtime, self.output, self.token = backend, runtime, Path(output), token

    def do_build(self, workspace, case, tree_sha256):
        workspace = Path(workspace)
        owned = 'bb-evident-' + hashlib.sha256((str(workspace)+'1').encode()).hexdigest()[:20]
        previous = self.backend.subprocess
        self.backend.subprocess = BuildProcesses(self.runtime, owned, self.token)
        profile = dict(image=IMAGE, architecture='riscv64', platform='linux/riscv64',
                       distribution='ubuntu', release='24.04', series='noble', network='none', timeout_seconds=1800)
        try:
            return self.backend.Builder(workspace, case, self.output, environment=profile)(tree_sha256)
        finally:
            self.backend.subprocess = previous


def verify_config(config):
    need(config.get('schema') == 'evident-uhub-native-config-v1', 'config_schema')
    expected = dict(vm_uuid=VM_UUID, engine_id=ENGINE, global_lock=GLOBAL_LOCK,
        image_id=IMAGE, image_descriptor_digest=IMAGE, cpu='rv64', jobs=2,
        inner_timeout_seconds=1800, outer_timeout_seconds=1920,
        case_sha256=CASE_SHA, installed_sha256=INSTALLED_SHA)
    need(all(config.get(k) == v for k, v in expected.items()), 'frozen_route_changed')
    need(tuple(config.get('image_rootfs_diff_ids', [])) == DIFF_IDS, 'frozen_layers_changed')
    session = plain(config['session_root'])
    need(session.is_relative_to(Path('/opt/buildbench-results/runner-vm-v1/sessions'))
         and session.name.startswith('riscv-uhub-'), 'independent_session_required')
    for key in ('backend_root', 'case_path', 'installed_path'):
        need(plain(config[key]).is_relative_to(session), 'input_outside_session')
    need(sha(plain(config['case_path'])) == CASE_SHA and sha(plain(config['installed_path'])) == INSTALLED_SHA,
         'frozen_control_bytes_changed')
    verify_backend(config['backend_root'], config['backend_files'])
    verify_packages(Path(config['installed_path']).read_bytes(), INSTALLED_SHA)
    return session


def verify_frozen_source(config, source_manifest_path, role):
    """Bind source bytes to host admission; this Builder does not judge Agent policy.

    Candidate legality and delivery budget are the upstream archive-admission
    responsibility. A new job requires a fresh session; existing claims stay final.
    """
    need(role in SOURCES, 'role')
    raw = plain(source_manifest_path).read_bytes()
    source_sha = hashlib.sha256(raw).hexdigest()
    need(source_sha == config['source_manifest_sha256'].get(role), 'source_manifest_changed')
    manifest = json.loads(raw.decode('utf-8-sig'))
    source = verify_source(manifest, role)
    pair = (source['dsc_sha256'], source['tree_sha256'])
    if role == 'original':
        need(pair == SOURCES['original'], 'historical_source_changed')
        kind = 'historical_original'
    else:
        kind = 'historical_calibration' if pair == SOURCES['candidate'] else 'host_frozen_candidate'
    return source_sha, manifest, source, kind


def native_run(config_path, source_manifest_path, role, output):
    need(sys.platform.startswith('linux'), 'native_Linux_required')
    from .vm_worker import Executor, held_lock, check_guest_resources
    config_path, source_manifest_path = plain(config_path), plain(source_manifest_path)
    config = read(config_path); session = verify_config(config)
    need(config_path.is_relative_to(session) and source_manifest_path.is_relative_to(session), 'freeze_outside_session')
    source_sha, manifest, source, source_kind = verify_frozen_source(config, source_manifest_path, role)
    need(plain(manifest['dsc']).is_relative_to(session), 'source_outside_session')
    output = plain(output)
    need(output.is_relative_to(session) and output != session and not output.exists(), 'new_output_required')
    token = hashlib.sha256((str(output)+source_sha).encode()).hexdigest()[:24]
    receipt = dict(schema='evident-uhub-native-receipt-v1', case_id=CASE, role=role,
        config_sha256=sha(config_path), source_manifest_sha256=source_sha, source=source,
        candidate_hash=source['tree_sha256'], dsc_sha256=source['dsc_sha256'],
        source_kind=source_kind, candidate_policy_authority='upstream_archive_admission',
        official_environment=False, validation_scope='controlled_local_riscv64',
        Agent_started=False, model_calls=0, maximum_attempts=1, status='preflight',
        started_at=time.time(), operator=ref(__file__))
    with held_lock(config['global_lock']):
        probe = Executor().probe()
        need(probe.get('complete') is True and probe.get('processes') == [] and probe.get('containers') == []
             and probe.get('vm_uuid') == VM_UUID and probe.get('engine_id') == ENGINE, 'VM_identity_or_idle')
        receipt['initial_probe'] = probe; receipt['resources'] = check_guest_resources()
        output.mkdir(parents=True, exist_ok=False)
        runtime = NativeRuntime(output, token)
        saved_signals = {}
        def interrupted(signum, frame):
            raise InterruptedError('uhub_signal_'+str(signum))
        for signum in (signal.SIGTERM, signal.SIGINT):
            saved_signals[signum] = signal.signal(signum, interrupted)
        try:
            receipt['image'] = verify_image(json.loads(runtime.capture(['docker', 'image', 'inspect', IMAGE]))[0])
            package_name = 'bb-uhub-packages-'+token; runtime.owned.add(package_name)
            query = "dpkg-query -W -f='${Package}\\t${Version}\\t${Architecture}\\t${db:Status-Status}\\n'"
            package_args = ['docker', 'run', '--rm', '--pull', 'never', '--network', 'none',
                '--name', package_name, '--label', 'evident.uhub.owner='+token,
                '--platform', 'linux/riscv64', '--cpus', '2', '--memory', '4g', '--pids-limit', '1024',
                '-e', 'QEMU_CPU=rv64', '--entrypoint', '/bin/sh', IMAGE, '-c', query]
            packages = runtime.capture(package_args, timeout=120)
            (output/'installed.tsv').write_bytes(packages)
            receipt['installed_rows'] = verify_packages(packages, INSTALLED_SHA)
            receipt['intent'] = claim_once(session, role, receipt['config_sha256'], source_sha, output)
            ws = output/'workspace'; (ws/'input/source').mkdir(parents=True)
            (ws/'work').mkdir(); (ws/'output').mkdir()
            dsc = Path(manifest['dsc'])
            for row in source['files']: shutil.copy2(dsc.parent/row['name'], ws/'input/source'/row['name'])
            case = read(config['case_path']); save(ws/'input/case.json', case)
            with (output/'source-unpack.log').open('wb') as log:
                result = runtime.run(['dpkg-source', '-x', str(ws/'input/source'/dsc.name), str(ws/'work/repo')],
                    stdout=log, stderr=subprocess.STDOUT, timeout=300)
            need(result.returncode == 0, 'source_unpack_failed')
            backend = load_backend(config['backend_root'], config['backend_files'])
            need(backend.candidate_digest(ws/'work/repo') == source['tree_sha256'], 'unpacked_tree_changed')
            index = arc.capture_trees({'source': ws/'work/repo'}, output/'source-tree.tar')
            save(output/'source-tree-index.json', index)
            shutil.copytree(ws/'work/repo', ws/'original-source', symlinks=True)
            receipt.update(status='building', source_tree_archive=ref(output/'source-tree.tar'),
                           source_tree_index=ref(output/'source-tree-index.json'))
            save(output/'receipt.json', receipt)
            start = time.monotonic()
            feedback = Controller(backend, runtime, output, token).do_build(ws, case, source['tree_sha256'])
            build = ws/'output/build-01'; phase = (build/'phase').read_text().strip() if (build/'phase').is_file() else 'starting'
            log = build/'build.log'; need(log.is_file() and log.stat().st_size > 0, 'complete_build_log_required')
            receipt.update(feedback=feedback, build_seconds=time.monotonic()-start, build_exit_code=feedback.get('exit_code'),
                phase=phase, log=ref(log), launch=ref(build/'launch.json'),
                classification=classify_result(feedback, phase, log.read_text(errors='replace')))
            receipt['status'] = receipt['classification']['status']
            if receipt['status'] == 'success':
                artifacts = backend.verify_artifacts(build, case, 'riscv64', ws/'work/repo')
                main = [a for a in artifacts if a['identity']['Package'] == 'uhub']
                need(len(main) == 1 and main[0]['identity']['Architecture'] == 'riscv64', 'main_uhub_artifact_required')
                paths = {r['path'].lstrip('./') for r in main[0]['elf_payload']}
                need({'usr/bin/uhub', 'usr/bin/uhub-passwd'} <= paths and
                     len([p for p in paths if p.startswith('usr/lib/uhub/') and p.endswith('.so')]) == 9,
                     'complete_uhub_payload_required')
                receipt['artifacts'] = [dict(a, path=str(build/a['name'])) for a in artifacts]
            after = arc.capture_trees({'source': ws/'work/repo'}, output/'source-tree-after.tar')
            need(after['entries'] == index['entries'], 'source_tree_mutated')
            verify_source(manifest, role); verify_backend(config['backend_root'], config['backend_files'])
            receipt['source_tree_unchanged'] = True
        except BaseException as error:
            receipt.update(status='environment_error', error=type(error).__name__+': '+str(error), actionable=False)
            raise
        finally:
            try:
                receipt['cleanup'] = runtime.cleanup()
                final = Executor().probe(); receipt['final_probe'] = final
                need(final.get('complete') is True and final.get('processes') == [] and final.get('containers') == [],
                     'final_VM_not_idle')
            except BaseException as error:
                receipt.update(status='environment_error', finalization_error=type(error).__name__+': '+str(error),
                               actionable=False)
                raise
            finally:
                for signum, previous in saved_signals.items(): signal.signal(signum, previous)
                receipt['ended_at'] = time.time(); receipt['commands'] = runtime.commands
                save(output/'receipt.json', receipt)
    return receipt


def verify_original_postflight(receipt, source, log):
    """Admit only the completed original build masked by the known cleanup bug."""
    need(receipt.get('schema') == 'evident-uhub-native-receipt-v1' and
         receipt.get('case_id') == CASE and receipt.get('role') == 'original' and
         receipt.get('status') == 'environment_error' and 'error' not in receipt and
         receipt.get('finalization_error') == 'ValueError: uhub_container_cleanup_unknown',
         'not_cleanup_only_original_failure')
    need(receipt.get('operator', {}).get('sha256') ==
         '362bda6942d5d694d520eb8c9ef3ade415d3e010c21603fb41f7586c3e8ee3c6', 'unknown_original_operator')
    need(receipt.get('source_tree_unchanged') is True and receipt.get('source') == source and
         (receipt.get('dsc_sha256'), receipt.get('candidate_hash')) == SOURCES['original'] and
         receipt.get('Agent_started') is False and receipt.get('model_calls') == 0 and
         receipt.get('maximum_attempts') == 1 and receipt.get('official_environment') is False,
         'original_evidence_incomplete')
    feedback = receipt['feedback']
    classified = classify_result(feedback, receipt.get('phase'), log)
    need(classified == dict(status='build_failed', phase='build', actionable=True) and
         receipt.get('classification') == classified and receipt.get('build_exit_code') == 2 and
         feedback.get('exit_code') == 2 and feedback.get('status') == 'build_failed' and
         feedback.get('candidate_hash') == source['tree_sha256'] and feedback.get('image') == IMAGE and
         feedback.get('verification_error') is None and feedback.get('artifacts') == [] and 'CPUINFO' in log,
         'original_build_result_changed')
    return classified


def reconcile_original_postflight(config_path, source_manifest_path, old_output, new_evidence_output):
    """Read-only postflight over one saved build; writes only a new derived receipt.

    No build, source extraction, intent claim, container deletion or old-file write
    is reachable here. The global lock covers all evidence checks and idle probes.
    """
    need(sys.platform.startswith('linux'), 'native_Linux_required')
    from .vm_worker import Executor, held_lock
    config_path, source_manifest_path = plain(config_path), plain(source_manifest_path)
    config = read(config_path); session = verify_config(config)
    old, output = plain(old_output), plain(new_evidence_output)
    need(all(p.is_relative_to(session) and p != session for p in
             (config_path, source_manifest_path, old, output)) and old.is_dir() and
         not output.exists() and not output.is_relative_to(old) and not old.is_relative_to(output),
         'reconciliation_path_scope')
    source_sha = sha(source_manifest_path)
    need(source_sha == config['source_manifest_sha256']['original'], 'source_manifest_changed')
    manifest = read(source_manifest_path); source = verify_source(manifest, 'original')
    need((source['dsc_sha256'], source['tree_sha256']) == SOURCES['original'] and
         plain(manifest['dsc']).is_relative_to(session), 'historical_source_changed')
    with held_lock(config['global_lock']):
        bound = []
        def bind(path):
            item = ref(path); bound.append(item); return item
        old_ref = bind(old/'receipt.json'); receipt = read(old/'receipt.json')
        need(receipt['config_sha256'] == sha(config_path) and
             receipt['source_manifest_sha256'] == source_sha, 'old_freeze_changed')
        for path in (config_path, source_manifest_path, session/'claims/original.json'):
            bind(path)
        claim = read(session/'claims/original.json')
        need(claim == receipt.get('intent') and claim.get('output') == str(old) and
             claim.get('role') == 'original' and claim.get('maximum_attempts') == 1 and
             claim.get('config_sha256') == sha(config_path) and
             claim.get('source_manifest_sha256') == source_sha, 'original_intent_changed')
        ws = old/'workspace'; build = ws/'output/build-01'
        for key, path in [('log', build/'build.log'), ('launch', build/'launch.json'),
                          ('source_tree_archive', old/'source-tree.tar'),
                          ('source_tree_index', old/'source-tree-index.json')]:
            need(receipt.get(key) == bind(path), 'saved_evidence_changed:'+key)
        operator = plain(receipt['operator']['path'])
        need(operator.is_relative_to(session) and receipt['operator'] == bind(operator), 'old_operator_changed')
        log = (build/'build.log').read_text(errors='replace')
        classified = verify_original_postflight(receipt, source, log)
        need(sha(build/'build.log') == 'f451ed6d5186b8fd82d1cfe9237fd94e40543ca46786910d13583b925a9e7270',
             'original_log_changed')
        for path in (build/'feedback.json', build/'phase', old/'commands.json', old/'installed.tsv',
                     ws/'input/case.json', old/'build-meter.json', old/'source-tree-after.tar'):
            bind(path)
        need(read(build/'feedback.json') == receipt['feedback'] and
             (build/'phase').read_text().strip() == 'build' and
             read(ws/'input/case.json') == read(config['case_path']),
             'saved_build_metadata_changed')
        verify_packages((old/'installed.tsv').read_bytes(), INSTALLED_SHA)
        meter = read(old/'build-meter.json')['attempts']
        need(len(meter) == 1 and meter[0] == dict(case_id=CASE, candidate_hash=source['tree_sha256'],
             feedback=str(build/'feedback.json'), status='build_failed'), 'saved_build_meter_changed')
        copied = dict(manifest, dsc=str(ws/'input/source'/Path(manifest['dsc']).name))
        need(verify_source(copied, 'original') == source, 'copied_source_changed')
        for row in source['files']:
            bind(Path(manifest['dsc']).parent/row['name']); bind(ws/'input/source'/row['name'])
        token = hashlib.sha256((str(old)+source_sha).encode()).hexdigest()[:24]
        owned = 'bb-evident-'+hashlib.sha256((str(ws)+'1').encode()).hexdigest()[:20]
        names = [owned, 'bb-uhub-packages-'+token]
        launch = read(build/'launch.json')
        backend = load_backend(config['backend_root'], config['backend_files'])
        need(launch.get('candidate_hash') == source['tree_sha256'] and launch.get('image') == IMAGE and
             launch.get('official_environment') is False and launch['command'][-1] == backend.SCRIPT,
             'saved_launch_changed')
        adapted = adapt_build_command(launch['command'], owned, token)
        commands = read(old/'commands.json')
        need(commands == receipt.get('commands'), 'saved_commands_changed')
        builds = [r for r in commands if r['argv'][:2] == ['docker', 'run'] and '--name' in r['argv'] and
                  r['argv'][r['argv'].index('--name')+1] == owned]
        need(len(builds) == 1 and builds[0]['argv'] == adapted and builds[0]['exit_code'] == 2 and
             builds[0]['timeout_seconds'] == 1920 and builds[0]['timed_out'] is False,
             'saved_build_execution_changed')
        index = read(old/'source-tree-index.json')
        need(arc.validate_archive(old/'source-tree.tar', roots=['source']) == index, 'saved_archive_changed')
        arc.validate_archive(old/'source-tree-after.tar', expected=index['entries'], roots=['source'])
        for tree in (ws/'work/repo', ws/'original-source', build/'clean-replay/replay'):
            need(backend.candidate_digest(plain(tree)) == source['tree_sha256'], 'saved_tree_changed')
        def idle():
            probe = Executor().probe()
            need(probe.get('complete') is True and probe.get('processes') == [] and
                 probe.get('containers') == [] and probe.get('vm_uuid') == VM_UUID and
                 probe.get('engine_id') == ENGINE, 'reconciliation_VM_identity_or_idle')
            return probe
        initial = idle()
        output.mkdir(parents=True, exist_ok=False)
        runtime = NativeRuntime(output, token)
        absence = []
        for name in names:
            check = runtime.run(['docker', 'inspect', name], capture_output=True, timeout=20)
            runtime.verify_absence(check, name)
            absence.append(dict(name=name, absent=True))
        image = verify_image(json.loads(runtime.capture(['docker', 'image', 'inspect', IMAGE]))[0])
        current = arc.capture_trees({'source': ws/'work/repo'}, output/'source-tree-current.tar')
        need(current['entries'] == index['entries'], 'saved_tree_metadata_changed')
        final = idle()
        verify_source(manifest, 'original'); verify_backend(config['backend_root'], config['backend_files'])
        need(all(ref(r['path']) == r for r in bound), 'old_evidence_changed_during_reconciliation')
        derived = dict(schema='evident-uhub-postflight-reconciliation-v1', case_id=CASE, role='original',
            status='build_failed', classification=classified, actionable=True, original_receipt=old_ref,
            original_status=receipt['status'], original_finalization_error=receipt['finalization_error'],
            source=source, candidate_hash=source['tree_sha256'], feedback=receipt['feedback'],
            build_exit_code=receipt['build_exit_code'], build_seconds=receipt['build_seconds'],
            log=receipt['log'], launch=receipt['launch'], source_tree_archive=receipt['source_tree_archive'],
            source_tree_index=receipt['source_tree_index'], source_tree_unchanged=True,
            original_evidence=bound, original_intent=claim, initial_probe=initial, final_probe=final,
            containers_absent=absence, image=image, commands=runtime.commands, operator=ref(__file__),
            config_sha256=sha(config_path), source_manifest_sha256=source_sha,
            official_environment=False, validation_scope='controlled_local_riscv64',
            Agent_started=False, model_calls=0, new_builds=0, maximum_attempts=1, reconciled_at=time.time())
        save(output/'receipt.json', derived)
        return derived


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('config'); parser.add_argument('source_manifest')
    parser.add_argument('role', choices=tuple(SOURCES)); parser.add_argument('output')
    args = parser.parse_args()
    result = native_run(args.config, args.source_manifest, args.role, args.output)
    print(json.dumps(dict(status=result['status'], receipt=str(Path(args.output)/'receipt.json'))))
    return 0 if result['status'] in ('success', 'build_failed') else 2


if __name__ == '__main__': raise SystemExit(main())
