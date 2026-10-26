"""Standalone guest worker for frozen, local VM feedback.

No package imports are needed: the host transfers this file and compact request
JSON. External execution is isolated behind Executor; offline tests inject a
synthetic executor and never contact Docker, SSH, an Agent, or a model.
"""
from __future__ import annotations

import argparse
import contextlib
import fnmatch
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import signal
import stat
import subprocess
import sys
import time


CASES = {
    'digest': ('launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f',
               'sha256:5d7c27e0ee1e62d90d88e5170f3fa6e6448ad295ef3b87c9f23a15f6393e2967', 3600),
    'core': ('launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280',
             'sha256:593013328b8b8bfb1a399da4b1b0b68ad979fd289fe3373575cc578e06c9b641', 14400),
    'ectrans': ('launchpad-noble-amd64-arm64-ectrans-50e45e72102d',
              'sha256:593013328b8b8bfb1a399da4b1b0b68ad979fd289fe3373575cc578e06c9b641', 3600),
    'pybigwig': ('launchpad-resolute-arm64-amd64-pybigwig-56ac842288ce',
              'sha256:593013328b8b8bfb1a399da4b1b0b68ad979fd289fe3373575cc578e06c9b641', 3600),
}
DOCKER = ['/usr/bin/docker', '--host', 'unix:///var/run/docker.sock']


class Refused(RuntimeError):
    pass


def need(condition, message):
    if not condition:
        raise Refused(message)


def check_guest_resources(value=None):
    if value is None:
        mem=dict(line.split(':',1) for line in Path('/proc/meminfo').read_text().splitlines())
        value=dict(free_bytes=shutil.disk_usage('/opt/buildbench-results').free,
            mem_available_bytes=int(mem['MemAvailable'].split()[0])*1024,
            observed_at=time.time(),source='guest filesystem and MemAvailable metadata')
    need(value.get('free_bytes',0)>=15*2**30 and value.get('mem_available_bytes',0)>=2*2**30,
        'pilot_guest_resource_insufficient:'+json.dumps(value,sort_keys=True))
    return value


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def normal_path(path):
    path = Path(path)
    need(path.is_absolute() and '..' not in path.parts, 'Absolute path without traversal required')
    for parent in (path, *path.parents):
        try:
            info = parent.lstat()
        except FileNotFoundError:
            continue
        need(not stat.S_ISLNK(info.st_mode) and not (getattr(info, 'st_file_attributes', 0) & 0x400),
             'Symlink or reparse point refused')
    return path


def relative(value):
    need(isinstance(value, str) and value and ':' not in value and '\\' not in value and '\x00' not in value,
         'Invalid relative file path')
    path = PurePosixPath(value)
    need(not path.is_absolute() and all(p not in ('', '.', '..') for p in value.split('/')),
         'Relative traversal refused')
    return value


def inventory(root):
    root = normal_path(root)
    need(root.is_dir(), 'Inventory root missing')
    rows = []
    for path in sorted(root.rglob('*')):
        info = path.lstat()
        need(not stat.S_ISLNK(info.st_mode) and not (getattr(info, 'st_file_attributes', 0) & 0x400),
             'Inventory symlink or reparse point refused')
        if stat.S_ISDIR(info.st_mode):
            continue
        need(stat.S_ISREG(info.st_mode), 'Nonregular inventory member refused')
        rows.append({'path': path.relative_to(root).as_posix(), 'bytes': info.st_size, 'sha256': sha(path)})
    return rows


def modes(root):
    return [{'path': p.relative_to(root).as_posix(), 'mode': stat.S_IMODE(p.stat().st_mode)}
            for p in sorted(Path(root).rglob('*'))]


def receipt_files(job):
    rows = []
    for path in sorted(job.iterdir()):
        # nohup's outer stdout receives the CLI status after receipt fsync. It
        # may be archived after worker exit, but cannot be immutable acceptance
        # evidence. All check/build stdout/stderr are independently frozen.
        if path.name in ('case', 'input', 'receipt.json', 'transport.log'):
            continue
        normal_path(path)
        if path.is_dir():
            rows.extend(dict(r, path=path.name+'/'+r['path']) for r in inventory(path))
        elif path.is_file():
            rows.append({'path': path.name, 'bytes': path.stat().st_size, 'sha256': sha(path)})
        else:
            raise Refused('Nonregular receipt evidence member')
    return rows


def normalized_inventory(rows, key='path'):
    need(isinstance(rows, list) and rows, 'Empty frozen inventory refused')
    result = []
    seen = set()
    for row in rows:
        name = relative(row[key])
        need(name not in seen and isinstance(row['bytes'], int) and row['bytes'] >= 0 and
             re.fullmatch(r'[0-9a-f]{64}', row['sha256']), 'Invalid or duplicate inventory member')
        seen.add(name)
        result.append({'path': name, 'bytes': row['bytes'], 'sha256': row['sha256']})
    return sorted(result, key=lambda r: r['path'])


def write_json(path, value, *, exclusive=True):
    with Path(path).open('x' if exclusive else 'w', encoding='utf-8', newline='\n') as target:
        json.dump(value, target, ensure_ascii=False, sort_keys=True, indent=2)
        target.write('\n')
        target.flush()
        os.fsync(target.fileno())


def process_token(pid):
    text = (Path('/proc')/str(pid)/'stat').read_text()
    return text[text.rfind(')') + 2:].split()[19]


class Executor:
    """Finite commands, explicit Docker socket, no shell interpolation or retry."""
    def _read(self, argv):
        result = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=30, check=True)
        return result.stdout.decode('utf-8')

    def process_inventory(self, proc_root=None, *, pid=None):
        """Exclude only a proven sudo launcher of this very probe process.

        Sudo retains the child's entire command line while waiting. Matching a
        worker argument alone therefore counts our own launcher as a workload.
        PPID links, start tokens, executable and the complete command are all
        required; other workers and even identical sibling sudo remain visible.
        """
        proc_root = Path('/proc') if proc_root is None else Path(proc_root)
        pid = os.getpid() if pid is None else pid

        def snapshot(item):
            before = (item/'stat').read_text()
            fields = before[before.rfind(')')+2:].split()
            need(len(fields) >= 20 and fields[1].isdecimal() and fields[19].isdecimal(),
                 'Incomplete process identity')
            value = {'pid': int(item.name), 'ppid': int(fields[1]), 'start_token': fields[19],
                     'exe': os.readlink(item/'exe'),
                     'argv': [os.fsdecode(x) for x in (item/'cmdline').read_bytes().split(b'\0') if x]}
            after = (item/'stat').read_text()
            current = after[after.rfind(')')+2:].split()
            need(len(current) >= 20 and current[1] == fields[1] and current[19] == fields[19],
                 'Process identity changed during probe')
            return value

        rows = {}
        for item in proc_root.iterdir():
            if not item.name.isdecimal():
                continue
            try:
                rows[int(item.name)] = snapshot(item)
            except (FileNotFoundError, ProcessLookupError):
                continue
        need(pid in rows, 'Current probe process identity unavailable')
        own = rows[pid]; child = own; launchers = set()
        while child['ppid'] in rows:
            parent = rows[child['ppid']]
            if (parent['pid'] in launchers or parent['pid'] == pid
                    or parent['exe'] != '/usr/bin/sudo'
                    or parent['argv'] != ['/usr/bin/sudo', '-n', *own['argv']]
                    or int(parent['start_token']) > int(child['start_token'])):
                break
            # Re-read the linked identities before granting the narrow exclusion.
            try:
                stable = snapshot(proc_root/str(parent['pid'])) == parent
                stable = stable and snapshot(proc_root/str(child['pid'])) == child
            except (FileNotFoundError, ProcessLookupError):
                stable = False
            if not stable:
                break
            launchers.add(parent['pid']); child = parent
        processes = []
        for row in rows.values():
            if row['pid'] == pid or row['pid'] in launchers:
                continue
            names = {Path(arg).name for arg in row['argv']}
            if ('qemu-aarch64' in row['exe'] or names.intersection({
                    'run.sh', 'build-case-docker', 'run-native-amd64-composite-build-v1.sh',
                    'vm_worker.py', 'worker.py', 'vm_agent.py', 'tools.evident_eval.controlled_runtime',
                    'execute-composite-x86-historical-candidate-v1.sh'})):
                processes.append({key: row[key] for key in ('pid', 'start_token', 'exe', 'argv')})
        return processes

    def probe(self):
        need(sys.platform.startswith('linux'), 'Guest execution requires Linux')
        processes = self.process_inventory()
        ids = self._read(DOCKER + ['ps', '-aq', '--no-trunc']).split()
        containers = json.loads(self._read(DOCKER + ['inspect', *ids])) if ids else []
        active = [c for c in containers if c['State'].get('Running') or c['State'].get('Paused') or
                  c['State'].get('Status') in ('created', 'restarting', 'removing')]
        engine = json.loads(self._read(DOCKER + ['info', '--format', '{{json .}}']))
        return {'vm_uuid': Path('/sys/class/dmi/id/product_uuid').read_text().strip().lower(),
                'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                'engine_id': engine['ID'], 'processes': processes, 'containers': active,
                'container_inventory': [{'id': c['Id'], 'state': c['State'],
                    'labels': c.get('Config', {}).get('Labels', {})} for c in containers], 'complete': True}

    def image(self, image_id, image_tag=None, *, expected_platform=None):
        inspected = json.loads(self._read(DOCKER + ['image', 'inspect', image_id]))
        need(len(inspected) == 1 and inspected[0]['Id'] == image_id, 'Image ID mismatch')
        if expected_platform is not None:
            need(inspected[0].get('Os')+'/'+inspected[0].get('Architecture')==expected_platform,'Image platform mismatch')
        if image_tag:
            tagged = json.loads(self._read(DOCKER + ['image', 'inspect', image_tag]))
            need(len(tagged) == 1 and tagged[0]['Id'] == image_id, 'Runtime tag resolves to another image')
        return inspected[0]['Id']

    def process_state(self, pid):
        try:
            return process_token(pid)
        except (FileNotFoundError, ProcessLookupError):
            return None

    def run(self, argv, *, cwd, env, timeout, stdout, stderr, pass_fds):
        # The worker retains both locks and the child inherits them. Disconnect
        # does not release exclusion; abnormal worker death leaves active.json.
        with stdout.open('xb') as out, stderr.open('xb') as err:
            process = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                       stdout=out, stderr=err, pass_fds=pass_fds,
                                       start_new_session=True)
            try:
                return process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=15)
                return 124


@contextlib.contextmanager
def held_lock(path):
    path = normal_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        need(stat.S_ISREG(os.fstat(fd).st_mode), 'Nonregular lock refused')
        if os.name == 'nt':
            import msvcrt
            if not os.fstat(fd).st_size:
                os.write(fd, b'0')
            os.lseek(fd, 0, 0)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


def frozen_files(root, expected):
    rows = normalized_inventory(expected)
    for row in rows:
        path = normal_path(root/row['path'])
        need(path.is_file() and path.stat().st_size == row['bytes'] and sha(path) == row['sha256'],
             'Frozen root member changed: ' + row['path'])
    return rows


def probe_idle(executor, request):
    probe = probe_request(request, executor=executor)
    need(probe.get('processes') == [] and probe.get('containers') == [],
         'A real process or container still owns the environment')
    return probe


def probe_request(request, *, executor=None):
    """Read-only recovery audit; report busy processes rather than hiding them."""
    probe = (executor or Executor()).probe()
    need(probe.get('vm_uuid') == request['expected_vm_uuid'] and
         probe.get('engine_id') == request['expected_engine_id'], 'VM or Engine identity mismatch')
    need(isinstance(probe.get('processes'), list) and isinstance(probe.get('containers'), list),
         'Incomplete real process/container probe')
    probe['complete'] = True
    return probe


def dsc_checksums(path):
    text = path.read_text(encoding='utf-8').replace('\r\n', '\n')
    if text.startswith('-----BEGIN PGP SIGNED MESSAGE-----\n'):
        need('\n\n' in text, 'Malformed clearsigned DSC')
        text = text.split('\n\n', 1)[1].split('-----BEGIN PGP SIGNATURE-----', 1)[0]
        text = '\n'.join(line[2:] if line.startswith('- ') else line for line in text.splitlines())
    declared = []
    active = False
    for line in text.splitlines():
        if line == 'Checksums-Sha256:':
            need(not active and not declared, 'Duplicate DSC SHA256 section')
            active = True
            continue
        if active and line[:1] in (' ', '\t'):
            match = re.fullmatch(r'\s+([0-9a-f]{64})\s+(\d+)\s+(\S+)', line)
            need(match is not None, 'Malformed DSC attachment checksum')
            declared.append({'path': relative(match[3]), 'bytes': int(match[2]), 'sha256': match[1]})
        elif active:
            active = False
    return declared


def verify_dsc(path, source_rows):
    declared=dsc_checksums(path)
    expected = [r for r in source_rows if r['path'] != path.name]
    need(expected and normalized_inventory(declared) == expected, 'DSC declared attachments differ from complete upload')


def verify_original_dsc(path,source_rows,original_rows):
    """Keep every fixed original input, including published auxiliary deltas.

    Agent deliveries retain verify_dsc's exact attachment set. This separate
    path is permitted only after the complete original input matches its freeze.
    """
    need(source_rows==normalized_inventory(original_rows),'Source set differs from frozen original input')
    declared=normalized_inventory(dsc_checksums(path))
    names={path.name,*[row['path'] for row in declared]}
    canonical=[row for row in source_rows if row['path'] in names]
    verify_dsc(path,canonical)
    return [row for row in source_rows if row['path'] not in names]


def recover_request(request, job_dir, *, executor=None, request_bytes=None):
    """Explicit terminal-only claim recovery. Never starts or repeats a build.

    A crash without a real terminal receipt remains blocked. A lock alone is
    never evidence of idleness. The old PID/start token, all real relevant
    processes, every active container, and the exact receipt are audited.
    """
    executor = executor or Executor()
    job = normal_path(job_dir)
    raw = request_bytes if request_bytes is not None else json.dumps(
        request, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    need(json.loads(raw) == request, 'Recovery request bytes mismatch')
    request_sha = hashlib.sha256(raw).hexdigest()
    serial = normal_path(request['serial_root'])
    need(serial.is_dir(), 'No existing serial claim to recover')
    with held_lock(serial/'.worker.lock'), held_lock(request['route']['global_lock']):
        claim_path = normal_path(serial/'active.json')
        need(claim_path.is_file(), 'No persistent active claim')
        claim = json.loads(claim_path.read_text())
        need(claim.get('state') in ('running', 'completed') and claim.get('job_dir') == str(job) and
             claim.get('request_sha256') == request_sha, 'Recovery claim/request mismatch')
        for key in ('attempt_id', 'case_id', 'candidate_hash'):
            need(claim.get(key) == request.get(key), 'Recovery claim identity mismatch')
        receipt_path = normal_path(job/'receipt.json')
        need(receipt_path.is_file(), 'No terminal receipt; explicit external investigation required')
        receipt = json.loads(receipt_path.read_text())
        need(receipt.get('schema') == 'evident-vm-receipt-v1' and receipt.get('request_sha256') == request_sha,
             'Recovery terminal receipt request mismatch')
        for key in ('attempt_id', 'case_id', 'round', 'candidate_hash', 'dsc_sha256', 'source_files'):
            need(receipt.get(key) == request.get(key), 'Recovery terminal receipt identity mismatch')
        need(type(receipt.get('check_returncode')) is int and type(receipt.get('returncode')) is int and
             receipt.get('ended_at') is not None, 'No real terminal command result; claim remains blocked')
        need(receipt.get('vm_uuid') == claim.get('vm_uuid') == request['expected_vm_uuid'] and
             receipt.get('engine_id') == claim.get('engine_id') == request['expected_engine_id'],
             'Recovery VM/Engine identity mismatch')
        need(type(claim.get('pid')) is int and claim['pid'] > 0 and
             isinstance(claim.get('process_start_token'), str) and claim['process_start_token'],
             'Claim lacks original process identity')
        current_token = executor.process_state(claim['pid'])
        need(current_token != claim['process_start_token'], 'Original worker process is still alive')
        probe = probe_idle(executor, request)
        if claim['state'] == 'completed':
            need(claim.get('receipt_sha256') == sha(receipt_path),
                 'Completed claim receipt changed; recovery refused')
            return claim
        audit = {'schema': 'evident-vm-claim-recovery-v1', 'attempt_id': request['attempt_id'],
                 'request_sha256': request_sha, 'receipt_sha256': sha(receipt_path),
                 'old_pid': claim['pid'], 'old_start_token': claim['process_start_token'],
                 'current_start_token': current_token, 'final_probe': probe,
                 'no_build_or_Agent_executed': True, 'recovered_at': time.time()}
        audit_path = job/'claim-recovery.json'
        write_json(audit_path, audit)
        claim.update(state='completed', status=receipt['status'], ended_at=time.time(),
                     receipt_sha256=audit['receipt_sha256'], recovery_sha256=sha(audit_path))
        replacement = serial/('active-recovered-'+request['attempt_id']+'.json')
        write_json(replacement, claim)
        os.replace(replacement, claim_path)
        return claim


def combined_log(job, label, validator_log=None):
    target = job/(label+'.log')
    with target.open('xb') as out:
        for suffix in ('stdout.log', 'stderr.log'):
            source = job/(label+'.'+suffix)
            if source.exists():
                out.write(('=== '+source.name+' ===\n').encode())
                with source.open('rb') as stream:
                    shutil.copyfileobj(stream, out)
        if validator_log is not None and validator_log.is_file():
            out.write(b'=== validator build.log ===\n')
            with validator_log.open('rb') as stream:
                shutil.copyfileobj(stream, out)


def catalog_contract(request):
    import importlib.util
    helper=normal_path(Path(__file__).with_name('case_catalog.py'))
    need(sha(helper)==request.get('catalog_helper_sha256'),'Frozen catalog helper identity mismatch')
    spec=importlib.util.spec_from_file_location('bb_case_catalog',helper)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module.vm_contract(request)


def revalidation_allowed(request, past):
    """Explicit free re-acceptance never erases the earlier failed attempt."""
    try:
        authorization=request.get('revalidation',{})
        if (not request.get('catalog_binding') or authorization.get('infrastructure_restored') is not True
                or past.get('state')!='completed' or past.get('attempt_id')==request.get('attempt_id')
                or past.get('case_id')!=request.get('case_id')
                or past.get('candidate_hash')!=request.get('candidate_hash')):return False
        entry=dict(attempt_id=past['attempt_id'],receipt_sha256=past['receipt_sha256'])
        if entry not in authorization.get('previous_attempts',[]):return False
        receipt_path=normal_path(Path(past['job_dir'])/'receipt.json')
        if sha(receipt_path)!=entry['receipt_sha256']:return False
        receipt=json.loads(receipt_path.read_text(encoding='utf-8'))
        if (receipt.get('schema')!='evident-vm-receipt-v1' or
                any(receipt.get(key)!=past.get(key) for key in ('attempt_id','case_id','candidate_hash'))
                or receipt.get('status') not in ('environment_failure','unknown_failure','timed_out')):return False
        probe=receipt.get('final_probe',{})
        return probe.get('complete') is True and probe.get('processes')==[] and probe.get('containers')==[]
    except (ValueError,KeyError,TypeError,OSError):return False


def verify_catalog_emulator(cpu,route):
    # A native target can still run the ARM64 tool image through QEMU.
    value=cpu if cpu['mode']=='qemu' else cpu.get('tool_emulator')
    if value is None:return
    emulator=normal_path(route['qemu_binary'] if cpu['mode']=='qemu' else value['binary'])
    need(sha(emulator)==value['qemu_sha256'],'Frozen QEMU identity mismatch')
    handler=normal_path(value['handler_path'])
    need(sha(handler)==value['handler_sha256'],'Frozen binfmt identity mismatch')
    if value.get('interpreter_path'):
        lines=[line.split(' ',1)[1] for line in handler.read_text().splitlines() if line.startswith('interpreter ')]
        need(len(lines)==1 and Path(lines[0]).resolve(strict=True)==emulator.resolve(strict=True)
            and str(emulator.resolve(strict=True))==value['interpreter_path'],
            'Frozen binfmt interpreter identity mismatch')


def execute(request, job_dir, *, executor=None, request_bytes=None):
    """Produce one receipt. Any uncertainty remains non-actionable and claimed."""
    executor = executor or Executor()
    job = normal_path(job_dir)
    receipt = {'schema': 'evident-vm-receipt-v1', 'source': 'local',
               'feedback_source': 'local_development', 'status': 'environment_failure',
               'phase': 'unknown', 'actionable': False, 'log_complete': False,
               'check_returncode': None, 'returncode': None, 'check_exit_code': None,
               'build_exit_code': None, 'immutable_case_verified': False,
               'input_verified': False, 'files': [], 'artifacts': [],
               'final_probe': {'complete': False}, 'started_at': time.time()}
    for key in ('attempt_id', 'case_id', 'round', 'candidate_hash', 'dsc_sha256', 'source_files'):
        receipt[key] = request.get(key)
    locks = contextlib.ExitStack()
    claim_path = None
    active = None
    can_complete = False
    try:
        need(job.is_dir() and not (job/'receipt.json').exists(), 'Fresh job required')
        need(request.get('schema') == 'evident-vm-request-v1' and
             re.fullmatch(r'[0-9a-f]{32}', request['attempt_id']) and request['round'] in (1, 2, 3) and
             re.fullmatch(r'[0-9a-f]{64}', request['candidate_hash']) and
             re.fullmatch(r'[0-9a-f]{64}', request['dsc_sha256']), 'Invalid request identity')
        raw = request_bytes if request_bytes is not None else json.dumps(
            request, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
        need(json.loads(raw) == request, 'Request bytes differ from parsed request')
        receipt['request_sha256'] = hashlib.sha256(raw).hexdigest()
        (job/'request-frozen.json').write_bytes(raw)
        route = request['route']
        catalog = None
        if 'catalog_binding' in request:
            # The only added module is shipped beside this pinned worker by the
            # authenticated host, never discovered from a Case/source tree.
            catalog=catalog_contract(request)
            receipt['catalog_helper_sha256']=request['catalog_helper_sha256']
            case_id,image_id,budget=catalog['case_id'],catalog['image_id'],catalog['budget']
        else:
            need(route['kind'] in CASES, 'Unsupported route')
            case_id, image_id, budget = CASES[route['kind']]
        need(request['case_id'] == case_id and route['image_id'] == image_id, 'Wrong case/image route')
        root = normal_path(route['root'])
        original = normal_path(root/relative(route['case_relative']))
        script = normal_path(route['script'])
        need(script.is_file() and sha(script) == route['script_sha256'], 'Reviewed script changed')
        if catalog:
            verify_catalog_emulator(catalog['cpu'],route)
            receipt['execution_environment']=dict(image_id=image_id,image_platform=route['image_platform'],route=route['kind'],
                cpu=catalog['cpu'],parameters=route['parameters'],jobs=route['jobs'],
                timeout_seconds=budget,script_sha256=route['script_sha256'],
                dependency_identity=request['catalog_binding']['case']['dependencies']['sha256'],
                candidate_hash=request['candidate_hash'])
        elif route['kind'] in ('digest','ectrans'):
            need(script == root/'run.sh', 'Digest must use its ROOT/run.sh')
        else:
            need(script.name == 'run-native-amd64-composite-build-v1.sh', 'Wrong Core adapter')
        frozen = frozen_files(root, route['frozen_files'])
        expected = normalized_inventory(route['case_inventory'])
        need(any(r['path'] == 'manifest.json' for r in expected), 'Manifest missing from frozen inventory')
        before = inventory(original)
        before_modes = modes(original)
        need(before == expected, 'Original Case identity mismatch')
        manifest = json.loads((original/'manifest.json').read_text(encoding='utf-8'))
        need(manifest['case_id'] == case_id and manifest['build']['jobs'] == (route['jobs'] if catalog else 2) and
             manifest['build']['timeout_seconds'] == budget and
             manifest['build']['architecture'] == (catalog['architecture'] if catalog else
                 'aarch64' if route['kind'] in ('digest','ectrans') else 'x86_64'),
             'Frozen Case architecture/budget/config changed')
        if catalog:need(manifest['expected_artifacts']==route['expected_artifacts'],'Frozen artifact contract mismatch')
        source_rows = normalized_inventory(request['source_files'], key='name')
        need(all('/' not in r['path'] for r in source_rows), 'Source inputs must be flat filenames')
        need(inventory(job/'input') == source_rows, 'Candidate attachment inventory mismatch')
        dscs = [r for r in source_rows if r['path'].endswith('.dsc')]
        need(len(dscs) == 1 and dscs[0]['sha256'] == request['dsc_sha256'], 'DSC identity mismatch')
        need(manifest['build']['recipe'] == 'input/'+dscs[0]['path'], 'DSC name differs from frozen recipe')
        original_acceptance=(catalog and request.get('experiment_kind')=='environment_runner_acceptance'
            and request.get('input_role')=='original' and request.get('Agent_executed') is False)
        if original_acceptance:
            need(request['candidate_hash']==request['catalog_binding']['case']['original_tree_sha256'],
                'Original acceptance candidate identity changed')
            receipt['original_auxiliary_inputs']=verify_original_dsc(job/'input'/dscs[0]['path'],source_rows,inventory(original/'input'))
        else:verify_dsc(job/'input'/dscs[0]['path'], source_rows)
        need(not (job/'case').exists() and not (job/'output').exists(), 'Same-name old result refused')
        serial = normal_path(request['serial_root'])
        serial.mkdir(parents=True, exist_ok=True)
        locks.enter_context(held_lock(serial/'.worker.lock'))
        global_fd = locks.enter_context(held_lock(route['global_lock']))
        first = probe_idle(executor, request)
        if route['kind'] in ('ectrans','pybigwig'):
            receipt['guest_resources']=check_guest_resources()
        receipt.update(vm_uuid=first['vm_uuid'], engine_id=first['engine_id'],
                       boot_id=first.get('boot_id'), image_id=image_id, script_sha256=sha(script),
                       route=route['kind'], global_lock=route['global_lock'])
        image_options=dict(expected_platform=route['image_platform']) if catalog else {}
        need(executor.image(image_id, route.get('image_tag'),**image_options) == image_id, 'Image or tag mismatch')
        native_route=route['kind'] in ('core','pybigwig') or (catalog and catalog['cpu']['mode']=='native')
        if native_route:
            proof = route['native_proof']
            proof_path = normal_path(proof['path'])
            need(sha(proof_path) == proof['sha256'], 'Native proof changed')
            data = json.loads(proof_path.read_text())
            need(data['status'] == 'local_native_x86_probe_qualification_accepted' and
                 data['vm_uuid'] == first['vm_uuid'] and data['engine_id'] == first['engine_id'] and
                 data['runtime_id'] == image_id and data['boot_id'] == first['boot_id'] and
                 ((catalog and data.get('verified_file_count',0)>0) or data['verified_file_count'] == 304)
                 and data['official_gate'] == 'unmet',
                 'Native proof environment mismatch')
            verifier = normal_path(proof['verifier_path'])
            need(sha(verifier) == proof['verifier_sha256'], 'Native verifier changed')
            receipt['native_proof_sha256'] = proof['sha256']
        claim_path = normal_path(serial/'active.json')
        if claim_path.exists():
            previous = json.loads(claim_path.read_text())
            need(previous.get('state') == 'completed', 'Unresolved persistent claim requires explicit audit')
            prior_receipt = normal_path(Path(previous['job_dir'])/'receipt.json')
            need(prior_receipt.is_file() and sha(prior_receipt) == previous.get('receipt_sha256'),
                 'Completed claim has missing or changed receipt evidence')
            need(previous.get('attempt_id') != request['attempt_id'] and
                 (previous.get('candidate_hash') != request['candidate_hash']
                  or (catalog and previous.get('case_id')!=case_id) or revalidation_allowed(request,previous)),
                 'Duplicate candidate/attempt refused')
            history = serial/'completed'
            history.mkdir(exist_ok=True)
            target = history/(previous['attempt_id']+'.json')
            need(not target.exists(), 'Duplicate completed attempt')
            claim_path.rename(target)
        for history in (serial/'completed').glob('*.json'):
            past = json.loads(history.read_text())
            need(past.get('attempt_id') != request['attempt_id'] and
                 (past.get('candidate_hash') != request['candidate_hash']
                  or (catalog and past.get('case_id')!=case_id) or revalidation_allowed(request,past)),
                 'Duplicate historical candidate/attempt')
        active = {'state': 'running', 'attempt_id': request['attempt_id'],
                  'candidate_hash': request['candidate_hash'], 'case_id': case_id,
                  'job_dir': str(job), 'pid': os.getpid(), 'started_at': time.time(),
                  'process_start_token': process_token(os.getpid()) if sys.platform.startswith('linux') else str(time.time_ns()),
                  'vm_uuid': first['vm_uuid'], 'engine_id': first['engine_id'],
                  'request_sha256': receipt['request_sha256']}
        write_json(claim_path, active)
        shutil.copytree(original, job/'case', copy_function=shutil.copy2)
        need(inventory(job/'case') == before and modes(job/'case') == before_modes,
             'Full independent Case copy differs in content or modes')
        shutil.rmtree(job/'case/input')
        shutil.copytree(job/'input', job/'case/input', copy_function=shutil.copy2)
        copy_before = inventory(job/'case')
        copy_modes = modes(job/'case')
        write_json(job/'original-before.json', before)
        write_json(job/'case-before.json', copy_before)
        write_json(job/'original-modes-before.json', before_modes)
        write_json(job/'case-modes-before.json', copy_modes)
        receipt['input_verified'] = True
        env = {k: v for k, v in os.environ.items() if k not in (
            'LD_LIBRARY_PATH', 'LD_PRELOAD', 'LD_AUDIT', 'LD_ORIGIN_PATH', 'QEMU_CPU',
            'DOCKER_HOST', 'DOCKER_CONTEXT', 'BUILD_CASE_RUNTIME_IMAGE')}
        env.update(DOCKER_HOST='unix:///var/run/docker.sock', DOCKER_DEFAULT_PLATFORM='linux/arm64',
                   BB_SERIAL_LOCK_FD=str(global_fd))
        if catalog:
            env['DOCKER_DEFAULT_PLATFORM']=route['image_platform']
            if catalog['cpu']['mode']=='qemu':env['QEMU_CPU']=catalog['cpu']['model']
        prefix = ['/usr/bin/bash', str(script)] + (route['parameters'] if catalog else [])
        if (catalog and catalog['with_case']) or route['kind'] in ('core','ectrans','pybigwig'):
            prefix += ['--case', case_id]
        check = prefix + ['--input', str(job/'case'), '--check']
        receipt['check_argv'] = check
        code = executor.run(check, cwd=root, env=env, timeout=300,
                            stdout=job/'check.stdout.log', stderr=job/'check.stderr.log', pass_fds=(global_fd,))
        receipt.update(check_returncode=code, check_exit_code=code, check_log='check.log', phase='check')
        need(all((job/('check.'+suffix)).is_file() for suffix in ('stdout.log', 'stderr.log')),
             'Incomplete captured check stdout/stderr')
        combined_log(job, 'check')
        if code == 0:
            build = prefix + ['--input', str(job/'case'), '--output', str(job/'output')]
            receipt['build_argv'] = build
            code = executor.run(build, cwd=root, env=env, timeout=route['outer_timeout_seconds'] if catalog else budget + 600,
                                stdout=job/'build.stdout.log', stderr=job/'build.stderr.log', pass_fds=(global_fd,))
            receipt.update(returncode=code, build_exit_code=code, log='build.log')
            need(all((job/('build.'+suffix)).is_file() for suffix in ('stdout.log', 'stderr.log')) and
                 (job/'output/build.log').is_file() and (job/'output/build.log').stat().st_size > 0,
                 'Missing real nonempty validator log or captured build stdout/stderr')
            combined_log(job, 'build', job/'output/build.log')
            result_path = job/'output/build-result.json'
            raw_result = json.loads(result_path.read_text()) if result_path.is_file() else {}
            receipt['validator_result'] = raw_result
            receipt['validator_status'] = raw_result.get('status')
            diagnostics_path = job/'output/build-diagnostics.json'
            diagnostics = json.loads(diagnostics_path.read_text()) if diagnostics_path.is_file() else {}
            receipt['validator_diagnostics'] = diagnostics
            execution = diagnostics.get('execution', {})
            receipt['validator_stage'] = execution.get('stage')
            need(raw_result.get('case_id') == case_id and diagnostics.get('case_id') == case_id,
                 'Validator result/diagnostics Case identity mismatch')
            need(raw_result.get('build_exit_code') == code or (code == 124 or raw_result.get('timed_out')),
                 'Validator and real process exit codes disagree')
            for artifact in raw_result.get('artifacts', []):
                path = normal_path(job/'output'/relative(artifact['path']))
                need(path.is_file() and path.stat().st_size == artifact['size_bytes'] and
                     sha(path) == artifact['sha256'], 'Validator artifact bytes differ from raw result')
            if code == 124 or raw_result.get('timed_out'):
                receipt['status'] = 'timed_out'
            elif code == 0 and raw_result.get('status') == 'succeeded' and raw_result.get('artifact_validation_passed') is True:
                output_rows = inventory(job/'output')
                patterns = manifest['expected_artifacts']
                need(all(any(fnmatch.fnmatch(Path(r['path']).name, pat) for r in output_rows)
                         for values in patterns.values() for pat in values), 'Required artifact missing')
                receipt.update(status='passed', phase='build', actionable=True)
            elif (code != 0 and execution.get('launched') is True and
                  execution.get('reached_real_build') is True and execution.get('stage') == 'package_build' and
                  diagnostics.get('dependency_preflight', {}).get('passed') is True):
                log = (job/'build.log').read_text(encoding='utf-8', errors='replace')
                environment = re.search(r'QEMU internal|qemu:.*(?:segmentation|uncaught)|No space left|out of memory|timed out|Temporary failure resolving|Could not resolve', log, re.I)
                source = re.search(r'fatal error:|dpkg-gensymbols: error:|undefined reference to|error:.*(?:not declared|no matching|cannot convert)', log)
                if not source and route['kind']=='ectrans':
                    source=re.search(r'CMake Error[\s\S]{0,2000}includes non-existent path[\s\S]{0,1000}INTERFACE_INCLUDE_DIRECTORIES',log)
                if not source and route['kind']=='pybigwig':
                    source=re.search(r'relocation R_X86_64_[A-Z0-9]+[\s\S]{0,600}(?:recompile with -fPIC|can not be used when making a shared object)',log)
                if not source and route['kind'] in ('ectrans','pybigwig'):
                    source=re.search(r'AssertionError:|FAILED \((?:failures|errors)=\d+|^FAIL: [A-Za-z0-9_./-]+|dh_(?:missing|install): error:.*(?:missing files|Cannot find|not found)|dpkg-(?:gencontrol|shlibdeps): error:',log,re.M)
                if source and not environment:
                    receipt.update(status='source_failure', phase='build', actionable=True)
                else:
                    receipt.update(status='environment_failure' if environment else 'unknown_failure', phase='unknown')
                    if route['kind'] in ('ectrans','pybigwig'):
                        receipt['failure_attribution']='environment' if environment else 'unclassified'
            else:
                receipt.update(status='unknown_failure', phase='unknown')
                if route['kind'] in ('ectrans','pybigwig'):
                    receipt['failure_attribution']='unclassified'
        else:
            receipt['status'] = 'timed_out' if code == 124 else 'environment_failure'
            receipt.update(returncode=code, log='check.log')
        after = inventory(original)
        copy_after = inventory(job/'case')
        write_json(job/'original-after.json', after)
        write_json(job/'case-after.json', copy_after)
        after_modes = modes(original)
        copy_after_modes = modes(job/'case')
        write_json(job/'original-modes-after.json', after_modes)
        write_json(job/'case-modes-after.json', copy_after_modes)
        need(after == before and copy_after == copy_before and after_modes == before_modes and
             copy_after_modes == copy_modes, 'Original or immutable copied Case mutated')
        frozen_files(root, frozen)
        need(sha(script) == route['script_sha256'] and inventory(job/'input') == source_rows,
             'Script or candidate changed during validation')
        need(executor.image(image_id, route.get('image_tag'),**image_options) == image_id, 'Final image changed')
        if native_route:
            need(sha(proof_path) == proof['sha256'] and sha(verifier) == proof['verifier_sha256'],
                 'Native proof or verifier changed during execution')
        if catalog:verify_catalog_emulator(catalog['cpu'],route)
        if catalog:need(sha(Path(__file__).with_name('case_catalog.py'))==request['catalog_helper_sha256'],
                        'Catalog helper changed during execution')
        receipt['immutable_case_verified'] = True
        receipt['final_probe'] = probe_idle(executor, request)
        receipt['log_complete'] = 'log' in receipt and 'check_log' in receipt
        receipt['artifacts'] = ([dict(r, path='output/'+r['path']) for r in inventory(job/'output')]
                                if (job/'output').is_dir() else [])
        # A deadline may leave descendants outside the process group. Preserve
        # its active claim even if the final immediate probe looks empty.
        can_complete = receipt['status'] != 'timed_out'
    except Exception as error:
        receipt.update(status='environment_failure', phase='unknown', actionable=False,
                       error=str(error), error_type=type(error).__name__)
    finally:
        receipt['ended_at'] = time.time()
        try:
            receipt['files'] = receipt_files(job)
            write_json(job/'receipt.json', receipt)
            if can_complete:
                active.update(state='completed', ended_at=time.time(), status=receipt['status'],
                              receipt_sha256=sha(job/'receipt.json'))
                replacement = claim_path.with_name('active-completed-'+request['attempt_id']+'.json')
                write_json(replacement, active)
                os.replace(replacement, claim_path)
        finally:
            locks.close()
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--probe', dest='probe_request')
    parser.add_argument('--recover', dest='recover_request')
    parser.add_argument('request', nargs='?')
    parser.add_argument('job_dir', nargs='?')
    args = parser.parse_args(argv)
    if args.recover_request:
        need(args.probe_request is None and args.request is None and args.job_dir is None,
             'Recovery accepts only its existing request file')
        path = normal_path(args.recover_request)
        raw = path.read_bytes()
        claim = recover_request(json.loads(raw), path.parent, request_bytes=raw)
        print(json.dumps({'state': claim['state'], 'attempt_id': claim['attempt_id']}))
        return 0
    if args.probe_request:
        need(args.request is None and args.job_dir is None, 'Probe accepts only its request file')
        request = json.loads(normal_path(args.probe_request).read_bytes())
        print(json.dumps(probe_request(request), sort_keys=True))
        return 0
    need(args.request is not None and args.job_dir is not None, 'Request and job directory required')
    if hasattr(signal, 'SIGHUP'):
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
    raw = normal_path(args.request).read_bytes()
    result = execute(json.loads(raw), args.job_dir, request_bytes=raw)
    print(json.dumps({'status': result['status'], 'receipt': str(Path(args.job_dir)/'receipt.json')}))
    return 0 if result['status'] in ('passed', 'source_failure') else 2


if __name__ == '__main__':
    raise SystemExit(main())
