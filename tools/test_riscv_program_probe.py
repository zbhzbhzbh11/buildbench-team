"""Offline program-probe contracts; no compiler, QEMU or VM is executed."""
import importlib.util
import json
import pathlib
import re
import signal
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch


MODULE = pathlib.Path(__file__).with_name('riscv_program_probe.py')
TEMP_ROOT = pathlib.Path('D:/竞赛/build-bench/tmp')
BINFMT_TEXT = ('enabled\ninterpreter /usr/libexec/qemu-binfmt/riscv64-binfmt-P\n'
               'flags: OPF\noffset 0\nmagic 7f454c460201010000000000000000000200f300\n'
               'mask ffffffffffffff00fffffffffffffffffeffffff\n')


def elf(machine=243, interpreter=True):
    ident = b'\x7fELF\x02\x01\x01' + bytes(9)
    name = b'/lib/ld-linux-riscv64-lp64d.so.1\0' if interpreter else b''
    header = struct.pack('<16sHHIQQQIHHHHHH', ident, 3, machine, 1, 0,
                         64 if interpreter else 0, 0, 5, 64, 56,
                         int(interpreter), 0, 0, 0)
    program = struct.pack('<IIQQQQQQ', 3, 4, 120, 0, 0, len(name), len(name), 1)
    return header + (program + name if interpreter else b'')


class ProbeTests(unittest.TestCase):
    def module(self):
        self.assertTrue(MODULE.is_file(), 'program-only RISC-V probe is missing')
        spec = importlib.util.spec_from_file_location('riscv_program_probe', MODULE)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_finite_plan_pins_cpu_abi_dynamic_prefix_and_deadlines(self):
        mod = self.module()
        plan = mod.command_plan(pathlib.Path('/probe'), cpu='rv64', march='rv64gc', mabi='lp64d')
        self.assertEqual(plan['scope'], 'program-only')
        compiles = [row for row in plan['commands'] if row['kind'] == 'compile']
        self.assertEqual(len(compiles), 2)
        for row in compiles:
            self.assertIn('-march=rv64gc', row['argv'])
            self.assertIn('-mabi=lp64d', row['argv'])
            self.assertEqual(row['timeout_seconds'], 60)
        for row in plan['commands']:
            self.assertEqual(row['attempts'], 1)
            self.assertNotIn('apt', row['argv'])
            self.assertNotIn('update-binfmts', row['argv'])
            if row['kind'] == 'run':
                self.assertEqual(row['timeout_seconds'], 30)
                self.assertEqual(row['argv'][1:6], ['-strace', '-cpu', 'rv64', '-L', '/usr/riscv64-linux-gnu'])
        self.assertEqual(plan['compile_jobs'], 1)

    def test_missing_or_different_cpu_abi_contract_is_refused(self):
        mod = self.module()
        for values in ({}, {'cpu':'max','march':'rv64gc','mabi':'lp64d'},
                       {'cpu':'rv64','march':'rv64gcv','mabi':'lp64d'},
                       {'cpu':'rv64','march':'rv64gc','mabi':'lp64'}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                mod.command_plan(pathlib.Path('/probe'), **values)

    def test_explicit_qemu_uses_available_static_binary(self):
        mod = self.module()
        plan = mod.command_plan(pathlib.Path('/probe'), cpu='rv64', march='rv64gc', mabi='lp64d')
        self.assertEqual([row['argv'][0] for row in plan['commands'] if row['kind'] == 'run'],
                         ['/usr/bin/qemu-riscv64-static'] * 2)

    def test_real_generated_C_formats_decode_to_JSON_lines(self):
        mod = self.module()
        formats = re.findall(r'printf\("((?:\\.|[^"\\])*)"', mod.PROGRAM_C)
        self.assertGreaterEqual(len(formats), 5)
        for source in formats:
            decoded = json.loads('"'+source+'"')
            self.assertTrue(decoded.endswith('\n'))
            value = re.sub(r'%l[du]', '321', decoded).replace('%d', '38').replace('%s', 'true')
            self.assertIsInstance(json.loads(value), dict)

    def test_dynamic_loader_is_real_RISC_V_ELF_under_exact_prefix(self):
        mod = self.module()
        self.assertTrue(hasattr(mod, 'loader_identity'), 'dynamic loader validation is missing')
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as tmp:
            prefix = pathlib.Path(tmp); loader = prefix/'lib/ld-linux-riscv64-lp64d.so.1'
            loader.parent.mkdir(); loader.write_bytes(elf(interpreter=False))
            ref = mod.loader_identity(prefix)
            self.assertEqual(ref['elf']['machine'], 243)
            self.assertEqual(ref['path'], str(loader))
            loader.write_bytes(elf(183, interpreter=False))
            with self.assertRaises(ValueError): mod.loader_identity(prefix)

    def test_pid_observer_ignores_empty_partial_and_invalid_records(self):
        mod = self.module()
        self.assertTrue(hasattr(mod, 'pid_records'), 'bounded complete PID reader is missing')
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as tmp:
            root = pathlib.Path(tmp)
            for value in ('', '32', '3x\n', '-3\n', '0\n', '321\n444\n'):
                (root/'basic.pid').write_bytes(value.encode())
                self.assertEqual(mod.pid_records(root), [])
            (root/'basic.pid').write_bytes(b'321\n')
            self.assertEqual(mod.pid_records(root), [('basic.pid',321)])

    def test_elf_check_refuses_other_architecture_and_missing_interpreter(self):
        mod = self.module()
        good = mod.elf_identity(elf(), require_interpreter=True)
        self.assertEqual(good['machine'], 243)
        self.assertEqual(good['interpreter'], '/lib/ld-linux-riscv64-lp64d.so.1')
        for raw in (elf(62), elf(183), elf(interpreter=False), b'not an ELF'):
            with self.subTest(raw=raw[:20]), self.assertRaises(ValueError):
                mod.elf_identity(raw, require_interpreter=True)

    def test_existing_outside_and_symlink_parent_outputs_are_refused(self):
        mod = self.module()
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as tmp:
            root = pathlib.Path(tmp)/'session'; root.mkdir()
            existing = root/'existing'; existing.mkdir()
            for out in (existing, root, root.parent/'outside'):
                with self.subTest(out=out), self.assertRaises(ValueError):
                    mod.new_output(out, session_root=root)
            with patch.object(pathlib.Path, 'is_symlink', lambda p: p == root):
                with self.assertRaises(ValueError): mod.new_output(root/'new', session_root=root)

    def test_binfmt_missing_or_disabled_is_not_registered(self):
        mod = self.module()
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as tmp:
            path = pathlib.Path(tmp)/'binfmt'
            self.assertFalse(mod.binfmt_status(path)['qualified'])
            path.write_text('disabled\ninterpreter /usr/bin/qemu-riscv64\nflags: POCF\n')
            self.assertFalse(mod.binfmt_status(path)['qualified'])
            path.write_text(BINFMT_TEXT)
            self.assertTrue(mod.binfmt_status(path)['qualified'])
            for value in (BINFMT_TEXT.replace('OPF','POCF'),
                          BINFMT_TEXT.replace('/usr/libexec/qemu-binfmt/riscv64-binfmt-P','/tmp/other'),
                          BINFMT_TEXT.replace('offset 0\n',''),
                          BINFMT_TEXT.replace('f300','b700')):
                path.write_text(value)
                self.assertFalse(mod.binfmt_status(path)['qualified'])

    def fake_popen(self, calls):
        class Process:
            pid = 321
            returncode = 0
            def __init__(self, argv, **kwargs):
                calls.append((argv, kwargs))
                out = pathlib.Path(kwargs['cwd'])
                if '-o' in argv:
                    target = pathlib.Path(argv[argv.index('-o')+1])
                    target.write_bytes(elf(interpreter=target.name == 'probe'))
                if '--basic' in argv:
                    (out/'basic.pid').write_bytes(b'321\n')
                    self.stdout = b'{"event":"basic_complete","ok":true,"hwcap_raw":17}\n'
                elif '--fork-exec' in argv:
                    for name, pid in (('exec-parent.pid',321),('exec-child.pid',322),('exec-after.pid',322)):
                        (out/name).write_bytes((str(pid)+'\n').encode())
                    self.stdout = b'{"event":"fork_exec_complete","ok":true}\n'
                else: self.stdout = b'RISCV attributes\n'
            def communicate(self, timeout=None):
                return self.stdout, b'qemu: Unsupported syscall 435\n'
        return Process

    def test_missing_binfmt_runs_only_explicit_qemu_and_records_exec_gap(self):
        mod = self.module(); calls = []
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as tmp:
            root = pathlib.Path(tmp)/'session'; root.mkdir()
            prefix = root/'sysroot'; (prefix/'lib').mkdir(parents=True)
            (prefix/'lib/ld-linux-riscv64-lp64d.so.1').write_bytes(elf(interpreter=False))
            mod.DYNAMIC_PREFIX = str(prefix)
            with patch.object(mod.subprocess, 'Popen', self.fake_popen(calls)), \
                 patch.object(mod.sys, 'platform', 'linux'), \
                 patch.object(mod, 'proc_exe', lambda pid: {'pid':pid,'exe':'/usr/bin/qemu-riscv64'}):
                receipt = mod.native(root/'new', cpu='rv64', march='rv64gc', mabi='lp64d',
                                     session_root=root, binfmt_path=root/'missing')
            self.assertEqual(receipt['scope'], 'program-only')
            self.assertEqual(receipt['exec_layer']['status'], 'not_run')
            self.assertIn('binfmt', receipt['exec_layer']['reason'])
            self.assertEqual(receipt['basic_layer']['status'], 'passed')
            self.assertTrue(receipt['enosys_observations'])
            self.assertFalse(any('--fork-exec' in args for args, _ in calls))
            self.assertTrue((root/'new/receipt.json').is_file())
            self.assertIn('__thread', (root/'new/probe_library.c').read_text())

    def test_registered_binfmt_exec_layer_records_actual_proc_exe(self):
        mod = self.module(); calls = []
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as tmp:
            root = pathlib.Path(tmp)/'session'; root.mkdir()
            prefix = root/'sysroot'; (prefix/'lib').mkdir(parents=True)
            (prefix/'lib/ld-linux-riscv64-lp64d.so.1').write_bytes(elf(interpreter=False))
            mod.DYNAMIC_PREFIX = str(prefix)
            registered = root/'binfmt'
            registered.write_text(BINFMT_TEXT)
            with patch.object(mod.subprocess, 'Popen', self.fake_popen(calls)), \
                 patch.object(mod.sys, 'platform', 'linux'), \
                 patch.object(mod, 'proc_exe', lambda pid: {'pid':pid,'exe':'/usr/bin/qemu-riscv64'}):
                receipt = mod.native(root/'new', cpu='rv64', march='rv64gc', mabi='lp64d',
                                     session_root=root, binfmt_path=registered)
            self.assertEqual(receipt['exec_layer']['status'], 'passed')
            self.assertTrue(any(row.get('pid') == 322 and row.get('exe') for row in receipt['proc_exe']))
            self.assertEqual(len([args for args, _ in calls if '--fork-exec' in args]), 1)

    def test_command_timeout_has_one_attempt_and_preserves_output(self):
        mod = self.module(); calls = []
        class Process:
            pid = 321
            returncode = None
            def __init__(self, *args, **kwargs): calls.append(args)
            def communicate(self, timeout=None):
                if self.returncode is None: raise subprocess.TimeoutExpired('fake', timeout, output=b'partial')
                return b'partial', b'ENOSYS observed'
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as tmp:
            path = pathlib.Path(tmp)
            def stop(proc): proc.returncode = -9
            with patch.object(mod.subprocess, 'Popen', Process), patch.object(mod, 'stop_process', stop), \
                 patch.object(mod.time, 'monotonic', side_effect=[0, 2]):
                row = mod.run_command({'name':'fake','argv':['fake'],'timeout_seconds':1}, path, {})
            self.assertTrue(row['timed_out']); self.assertEqual(len(calls), 1)
            self.assertEqual((path/'fake.stdout.log').read_bytes(), b'partial')
            self.assertEqual((path/'fake.stderr.log').read_bytes(), b'ENOSYS observed')

    def test_observer_exception_cleans_process_group_and_preserves_logs(self):
        mod = self.module(); stopped = []
        class Process:
            pid = 321
            returncode = 0
            def __init__(self, *args, **kwargs): pass
            def communicate(self, timeout=None): return b'raw stdout', b'raw stderr'
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as tmp:
            path = pathlib.Path(tmp)
            def observer(_pid): raise ValueError('partial PID fixture')
            with patch.object(mod.subprocess, 'Popen', Process), \
                 patch.object(mod, 'stop_process', lambda proc: stopped.append(proc.pid) or {'group_after':'absent'}):
                try:
                    row = mod.run_command({'name':'observe','argv':['fake'],'timeout_seconds':30}, path, {}, observer)
                except ValueError:
                    self.fail('observer exception escaped without process cleanup or logs')
            self.assertEqual(stopped, [321])
            self.assertIn('ValueError', row['error'])
            self.assertEqual((path/'observe.stdout.log').read_bytes(), b'raw stdout')

    def test_parent_exit_does_not_skip_live_process_group_kill(self):
        mod = self.module(); signals = []; alive = [True]
        class Process:
            pid = 321
            returncode = 0
            def wait(self, timeout=None): return 0
        def killpg(pid, sig):
            signals.append(sig)
            if sig == getattr(signal, 'SIGKILL',9): alive[0] = False
            if sig == 0 and not alive[0]: raise ProcessLookupError()
        with patch.object(mod.os, 'killpg', killpg, create=True), \
             patch.object(mod.signal, 'SIGKILL', getattr(signal, 'SIGKILL',9), create=True):
            result = mod.stop_process(Process())
        self.assertIn(getattr(signal, 'SIGKILL',9), signals)
        self.assertEqual(result['group_after'], 'absent')


if __name__ == '__main__': unittest.main()
