"""Bounded, standalone RISC-V program checks. Never a Case/Agent validator.

The caller owns global locking, VM identity, resources and D-backed storage proof.
This tool never installs software or changes binfmt registration.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import struct
import subprocess
import sys
import time


SESSION_ROOT = Path('/opt/buildbench-results/runner-vm-v1/sessions/riscv-route-20261025T124300Z')
COMPILER = '/usr/bin/riscv64-linux-gnu-gcc'
READELF = '/usr/bin/riscv64-linux-gnu-readelf'
QEMU = '/usr/bin/qemu-riscv64-static'
DYNAMIC_PREFIX = '/usr/riscv64-linux-gnu'
INTERPRETER = '/lib/ld-linux-riscv64-lp64d.so.1'
BINFMT = Path('/proc/sys/fs/binfmt_misc/qemu-riscv64')
BINFMT_INTERPRETER = '/usr/libexec/qemu-binfmt/riscv64-binfmt-P'
BINFMT_MAGIC = '7f454c460201010000000000000000000200f300'
BINFMT_MASK = 'ffffffffffffff00fffffffffffffffffeffffff'

LIBRARY_C = r'''__thread double probe_state = 1.25;
double probe_tls(double value) { probe_state += value; return probe_state; }
'''

PROGRAM_C = r'''#define _GNU_SOURCE
#include <errno.h>
#include <math.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/auxv.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

extern double probe_tls(double);
static void pid_file(const char *name) {
    FILE *f = fopen(name, "wx");
    if (!f) { perror("pid_file"); exit(10); }
    fprintf(f, "%ld\n", (long)getpid());
    if (fclose(f)) exit(11);
}
static void *thread_main(void *result) {
    *(double *)result = probe_tls(4.0);
    return NULL;
}
static void syscall_observation(void) {
#ifdef SYS_clone3
    errno = 0;
    long result = syscall(SYS_clone3, NULL, 0);
    int observed = errno;
    printf("{\"event\":\"syscall_observation\",\"name\":\"clone3\",\"returncode\":%ld,\"errno\":%d,\"enosys\":%s}\n",
           result, observed, observed == ENOSYS ? "true" : "false");
#else
    puts("{\"event\":\"syscall_observation\",\"name\":\"clone3\",\"status\":\"not_declared_by_headers\"}");
#endif
}
int main(int argc, char **argv) {
    setvbuf(stdout, NULL, _IOLBF, 0);
    if (argc != 2) return 12;
    if (!strcmp(argv[1], "--child")) {
        pid_file("exec-after.pid");
        printf("{\"event\":\"exec_child\",\"pid\":%ld,\"ppid\":%ld}\n", (long)getpid(), (long)getppid());
        sleep(2);
        return fabs(probe_tls(2.5) - 3.75) < 1e-12 ? 0 : 13;
    }
    if (!strcmp(argv[1], "--fork-exec")) {
        pid_file("exec-parent.pid");
        pid_t child = fork();
        if (child < 0) { perror("fork"); return 14; }
        if (!child) {
            pid_file("exec-child.pid");
            execl(argv[0], argv[0], "--child", (char *)NULL);
            perror("exec");
            _exit(15);
        }
        int status = 0;
        if (waitpid(child, &status, 0) != child) { perror("waitpid"); return 16; }
        int ok = WIFEXITED(status) && WEXITSTATUS(status) == 0;
        printf("{\"event\":\"fork_exec_complete\",\"pid\":%ld,\"child_pid\":%ld,\"ok\":%s}\n",
               (long)getpid(), (long)child, ok ? "true" : "false");
        return ok ? 0 : 17;
    }
    if (strcmp(argv[1], "--basic")) return 18;
    pid_file("basic.pid");
    printf("{\"event\":\"basic_started\",\"pid\":%ld,\"ppid\":%ld}\n", (long)getpid(), (long)getppid());
    sleep(2);
    double first = probe_tls(2.5), threaded = 0;
    pthread_t thread;
    int created = pthread_create(&thread, NULL, thread_main, &threaded);
    if (created) { errno = created; perror("pthread_create"); return 19; }
    int joined = pthread_join(thread, NULL);
    if (joined) { errno = joined; perror("pthread_join"); return 20; }
    double after = probe_tls(0);
    int ok = fabs(first - 3.75) < 1e-12 && fabs(threaded - 5.25) < 1e-12 && fabs(after - first) < 1e-12;
    syscall_observation();
    printf("{\"event\":\"basic_complete\",\"shared_library\":true,\"tls\":%s,\"floating_point\":%s,\"threads\":true,\"hwcap_raw\":%lu,\"ok\":%s}\n",
           ok ? "true" : "false", ok ? "true" : "false", getauxval(AT_HWCAP), ok ? "true" : "false");
    return ok ? 0 : 21;
}
'''


def save(path, value):
    with Path(path).open('w', encoding='utf-8', newline='\n') as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2)
        stream.write('\n'); stream.flush(); os.fsync(stream.fileno())


def file_ref(path):
    path = Path(path)
    return {'path': str(path), 'bytes': path.stat().st_size,
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def new_output(output, *, session_root=SESSION_ROOT):
    output = Path(output); root = Path(session_root)
    if (not root.is_dir() or not output.is_absolute() or '..' in output.parts or output == root
            or not output.is_relative_to(root)):
        raise ValueError('fresh_output_under_fixed_session_required')
    for path in (output, *output.parents):
        if path.is_symlink() or (path.exists() and getattr(path.lstat(), 'st_file_attributes', 0) & 0x400):
            raise ValueError('output_symlink_or_reparse_refused')
    if output.exists(): raise ValueError('preserve_existing_output')
    output.mkdir(parents=True, exist_ok=False)
    return output


def command_plan(output, *, cpu=None, march=None, mabi=None):
    if (cpu, march, mabi) != ('rv64', 'rv64gc', 'lp64d'):
        raise ValueError('explicit_rv64_rv64gc_lp64d_contract_required')
    output = Path(output)
    common = [COMPILER, '-std=c11', '-O0', '-g', '-Wall', '-Wextra', '-Werror',
              '-march=rv64gc', '-mabi=lp64d', '-pthread']
    commands = [
        ('library-compile', 'compile', common + ['-fPIC', '-shared', str(output/'probe_library.c'), '-o', str(output/'libprobe.so')]),
        ('program-compile', 'compile', common + [str(output/'probe.c'), '-L'+str(output), '-Wl,-rpath,$ORIGIN', '-lprobe', '-lm', '-o', str(output/'probe')]),
        ('library-readelf', 'inspect', [READELF, '-h', '-l', '-A', str(output/'libprobe.so')]),
        ('program-readelf', 'inspect', [READELF, '-h', '-l', '-A', str(output/'probe')]),
        ('basic', 'run', [QEMU, '-strace', '-cpu', cpu, '-L', DYNAMIC_PREFIX, str(output/'probe'), '--basic']),
        ('fork-exec', 'run', [QEMU, '-strace', '-cpu', cpu, '-L', DYNAMIC_PREFIX, str(output/'probe'), '--fork-exec']),
    ]
    return {'scope':'program-only', 'cpu':cpu, 'march':march, 'mabi':mabi,
            'compile_jobs':1, 'dynamic_prefix':DYNAMIC_PREFIX,
            'commands':[{'name':name, 'kind':kind, 'argv':argv, 'attempts':1,
                         'timeout_seconds':30 if kind == 'run' else 60} for name, kind, argv in commands]}


def elf_identity(raw, *, require_interpreter=False):
    if len(raw) < 64 or raw[:7] != b'\x7fELF\x02\x01\x01':
        raise ValueError('ELF64_little_endian_required')
    fields = struct.unpack_from('<16sHHIQQQIHHHHHH', raw)
    if fields[2] != 243 or fields[1] not in (2, 3) or fields[7] & 6 != 4:
        raise ValueError('RISC_V_double_float_ELF_required')
    phoff, phsize, count = fields[5], fields[9], fields[10]
    if count > 128 or (count and (phsize != 56 or phoff + phsize*count > len(raw))):
        raise ValueError('invalid_ELF_program_headers')
    interpreter = None
    for index in range(count):
        ptype, _, offset, _, _, size, _, _ = struct.unpack_from('<IIQQQQQQ', raw, phoff + phsize*index)
        if ptype == 3:
            if interpreter is not None or size < 2 or offset + size > len(raw):
                raise ValueError('invalid_ELF_interpreter')
            value = raw[offset:offset+size]
            if value[-1:] != b'\0': raise ValueError('unterminated_ELF_interpreter')
            interpreter = value[:-1].decode('ascii')
    if require_interpreter and interpreter != INTERPRETER:
        raise ValueError('lp64d_dynamic_interpreter_required')
    return {'machine':fields[2], 'class':64, 'endian':'little', 'flags':fields[7], 'interpreter':interpreter}


def loader_identity(prefix=None):
    path = Path(DYNAMIC_PREFIX if prefix is None else prefix)/INTERPRETER.lstrip('/')
    if not path.is_file(): raise ValueError('RISC_V_dynamic_loader_missing')
    return {**file_ref(path), 'resolved_path':str(path.resolve()), 'elf':elf_identity(path.read_bytes())}


def binfmt_status(path=BINFMT):
    try: raw = Path(path).read_text(encoding='utf-8')
    except FileNotFoundError: return {'path':str(path), 'qualified':False, 'reason':'binfmt_not_registered'}
    except OSError as error: return {'path':str(path), 'qualified':False, 'reason':'binfmt_unreadable', 'error':str(error)}
    rows = raw.splitlines(); fields = dict(row.split(' ', 1) for row in rows if ' ' in row)
    magic, mask = fields.get('magic', ''), fields.get('mask', '')
    qualified = (rows[:1] == ['enabled'] and sorted(fields.get('flags:', '')) == sorted('OPF')
                 and magic == BINFMT_MAGIC and mask == BINFMT_MASK and fields.get('offset') == '0'
                 and fields.get('interpreter') == BINFMT_INTERPRETER
                 and len(rows) == len(fields)+1)
    return {'path':str(path), 'raw':raw, 'qualified':qualified,
            'reason':None if qualified else 'binfmt_not_registered_or_unqualified'}


def proc_exe(pid):
    try:
        path = Path('/proc')/str(pid)
        before = (path/'stat').read_text(); token = before[before.rfind(')')+2:].split()[19]
        exe = os.readlink(path/'exe')
        after = (path/'stat').read_text(); token_after = after[after.rfind(')')+2:].split()[19]
        if token != token_after: raise ValueError('process_identity_changed')
        return {'pid':pid, 'exe':exe, 'start_token':token}
    except (OSError, ValueError, IndexError) as error:
        return {'pid':pid, 'error':type(error).__name__}


def group_state(pgid):
    try: os.killpg(pgid, 0)
    except ProcessLookupError: return 'absent'
    except PermissionError: return 'unobservable'
    return 'present'


def stop_process(proc):
    result = {'pgid':proc.pid, 'group_before':group_state(proc.pid), 'term_sent':False, 'kill_sent':False}
    try: os.killpg(proc.pid, signal.SIGTERM); result['term_sent'] = True
    except ProcessLookupError: pass
    try: proc.wait(timeout=2)
    except subprocess.TimeoutExpired: pass
    result['group_after_term'] = group_state(proc.pid)
    # A reaped parent does not imply its forked children left the process group.
    if result['group_after_term'] == 'present':
        try: os.killpg(proc.pid, signal.SIGKILL); result['kill_sent'] = True
        except ProcessLookupError: pass
        try: proc.wait(timeout=2)
        except subprocess.TimeoutExpired: result['parent_wait_timed_out'] = True
    deadline = time.monotonic()+2
    result['group_after'] = group_state(proc.pid)
    while result['group_after'] == 'present' and time.monotonic() < deadline:
        time.sleep(0.02); result['group_after'] = group_state(proc.pid)
    result['parent_returncode'] = proc.returncode
    return result


def run_command(command, output, env, observer=None):
    output = Path(output); name = command['name']; out = err = b''; timed_out = False
    error = None; code = None; proc = None; cleanup = None
    try:
        proc = subprocess.Popen(command['argv'], cwd=str(output), env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        end = time.monotonic() + command['timeout_seconds']
        while True:
            if observer: observer(proc.pid)
            remaining = end - time.monotonic()
            if remaining <= 0:
                timed_out = True; cleanup = stop_process(proc)
                out, err = proc.communicate(timeout=3); break
            try:
                out, err = proc.communicate(timeout=min(0.1, remaining)); break
            except subprocess.TimeoutExpired as pending:
                out, err = pending.output or b'', pending.stderr or b''
        code = proc.returncode
    except BaseException as failure:
        error = type(failure).__name__ + ': ' + str(failure)
        if proc is not None:
            try: cleanup = stop_process(proc)
            except BaseException as cleanup_failure:
                cleanup = {'group_after':'unobservable', 'error':str(cleanup_failure)}
            try:
                final_out, final_err = proc.communicate(timeout=3)
                out, err = final_out or out, final_err or err
            except subprocess.TimeoutExpired as pending:
                out, err = pending.output or out, pending.stderr or err
    finally:
        (output/(name+'.stdout.log')).write_bytes(out)
        (output/(name+'.stderr.log')).write_bytes(err)
    if cleanup and cleanup.get('group_after') != 'absent':
        error = (error+'; ' if error else '')+'process_group_cleanup_unconfirmed'
    return {'name':name, 'argv':command['argv'], 'attempts':1, 'timeout_seconds':command['timeout_seconds'],
            'timed_out':timed_out, 'returncode':code, 'error':error, 'cleanup':cleanup,
            'stdout':file_ref(output/(name+'.stdout.log')), 'stderr':file_ref(output/(name+'.stderr.log'))}


def events(path):
    result = []
    for line in Path(path).read_text(encoding='utf-8', errors='replace').splitlines():
        try: value = json.loads(line)
        except ValueError: continue
        if isinstance(value, dict): result.append(value)
    return result


def pid_records(output):
    result = []
    for name in ('basic.pid', 'exec-parent.pid', 'exec-child.pid', 'exec-after.pid'):
        path = Path(output)/name
        if path.is_symlink(): continue
        try:
            with path.open('rb') as stream: raw = stream.read(33)
        except OSError: continue
        if re.fullmatch(rb'[1-9][0-9]{0,9}\n', raw):
            pid = int(raw)
            if pid <= 2147483647: result.append((name, pid))
    return result


def native(output, *, cpu=None, march=None, mabi=None, session_root=SESSION_ROOT, binfmt_path=BINFMT):
    if not sys.platform.startswith('linux'): raise ValueError('native_controller_requires_Linux')
    plan = command_plan(output, cpu=cpu, march=march, mabi=mabi)
    output = new_output(output, session_root=session_root)
    (output/'probe_library.c').write_text(LIBRARY_C, encoding='utf-8')
    (output/'probe.c').write_text(PROGRAM_C, encoding='utf-8')
    save(output/'plan.json', plan)
    receipt = {'schema':'riscv-program-probe-v1', 'scope':'program-only', 'status':'running',
               'official_environment':False, 'case_validation':False, 'agent_executed':False,
               'contract':plan, 'source_files':[file_ref(output/'probe.c'), file_ref(output/'probe_library.c')],
               'plan_evidence':file_ref(output/'plan.json'),
               'd_backing_verified_by_probe':False, 'external_gate':'root controller owns D backing/global lock/resources',
               'commands':[], 'proc_exe':[], 'enosys_observations':[],
               'basic_layer':{'status':'not_run'}, 'exec_layer':{'status':'not_run'},
               'isa_scope':'HWCAP raw value and readelf -A only; not a complete ISA enumeration'}
    registered = binfmt_status(binfmt_path); receipt['binfmt'] = registered
    env = {'PATH':'/usr/bin:/bin', 'LANG':'C', 'LC_ALL':'C',
           'QEMU_CPU':cpu, 'QEMU_LD_PREFIX':DYNAMIC_PREFIX}
    receipt['environment'] = env; seen = set()

    def observe(controller_pid):
        for role, pid in [('controller-child', controller_pid), *pid_records(output)]:
            key = (role, pid)
            if key not in seen:
                value = proc_exe(pid)
                receipt['proc_exe'].append({'role':role, **value})
                if value.get('exe'): seen.add(key)

    save(output/'receipt.json', receipt)
    try:
        for command in plan['commands']:
            if command['name'] == 'fork-exec' and not registered['qualified']:
                receipt['exec_layer'] = {'status':'not_run', 'reason':registered['reason']}; continue
            if command['name'] == 'library-readelf':
                receipt['elf'] = {'library':elf_identity((output/'libprobe.so').read_bytes()),
                                  'program':elf_identity((output/'probe').read_bytes(), require_interpreter=True)}
                receipt['dynamic_loader'] = loader_identity()
                receipt['artifact_files'] = [file_ref(output/'libprobe.so'), file_ref(output/'probe')]
            row = run_command(command, output, env, observe if command['kind'] == 'run' else None)
            receipt['commands'].append(row)
            if row['error'] or row['timed_out'] or row['returncode'] != 0:
                receipt['status'] = 'failed'; receipt['failed_command'] = command['name']; break
            if command['kind'] == 'run':
                observed = events(row['stdout']['path']); row['events'] = observed
                stderr = Path(row['stderr']['path']).read_text(encoding='utf-8', errors='replace')
                receipt['enosys_observations'].extend({'command':command['name'], 'line':line} for line in stderr.splitlines()
                    if 'ENOSYS' in line or 'Unsupported syscall' in line or 'Function not implemented' in line or 'errno=38' in line)
                receipt['enosys_observations'].extend({'command':command['name'], 'event':event} for event in observed if event.get('enosys'))
                expected = 'basic_complete' if command['name'] == 'basic' else 'fork_exec_complete'
                if not any(event.get('event') == expected and event.get('ok') is True for event in observed):
                    raise ValueError('program_completion_evidence_missing')
                role = 'basic.pid' if command['name'] == 'basic' else 'exec-after.pid'
                if not any(item.get('role') == role and item.get('exe') for item in receipt['proc_exe']):
                    raise ValueError('actual_proc_exe_observation_missing')
                key = 'basic_layer' if command['name'] == 'basic' else 'exec_layer'
                receipt[key] = {'status':'passed', 'events':observed}
            save(output/'receipt.json', receipt)
        else:
            receipt['status'] = 'passed' if registered['qualified'] else 'partial_explicit_qemu_only'
    except (OSError, ValueError) as failure:
        receipt['status'] = 'refused'; receipt['error'] = type(failure).__name__ + ': ' + str(failure)
    save(output/'receipt.json', receipt)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['native'])
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--cpu', required=True)
    parser.add_argument('--march', required=True)
    parser.add_argument('--mabi', required=True)
    args = parser.parse_args()
    value = native(args.output, cpu=args.cpu, march=args.march, mabi=args.mabi)
    print(json.dumps({'scope':value['scope'], 'status':value['status'], 'receipt':str(args.output/'receipt.json')}))
    return 0 if value['status'] in ('passed', 'partial_explicit_qemu_only') else 1


if __name__ == '__main__': raise SystemExit(main())
