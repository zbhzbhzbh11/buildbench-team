"""Real local subprocess coverage; no model or official case execution."""
import dataclasses
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock


class OutcomeContract(unittest.TestCase):
    @staticmethod
    def proc_stat(pid=42, ticks=12345, comm=b'guest (worker)'):
        # Linux fields 3..52; starttime is field 22 (index 19 after comm).
        fields = [b'S', b'1', b'42', b'42'] + [b'0'] * 15
        fields += [str(ticks).encode()] + [b'0'] * 30
        return str(pid).encode() + b' (' + comm + b') ' + b' '.join(fields) + b'\n'

    @staticmethod
    def proc_open(records):
        # Mock only procfs reads; parsing and identity comparisons stay real.
        def opened(path, mode='r', *args, **kwargs):
            if str(path) not in records:
                raise FileNotFoundError(str(path))
            raw = records[str(path)]
            return io.BytesIO(raw) if 'b' in mode else io.StringIO(raw.decode())
        return opened

    def test_fix4_task_leader_identity_is_exact_across_qemu_views(self):
        api = self.api()
        for numeric_ticks in (12346, 12345):
            with self.subTest(numeric_ticks=numeric_ticks):
                records = {'/proc/42/stat': self.proc_stat(ticks=numeric_ticks),
                           '/proc/42/task/42/stat': self.proc_stat()}
                with mock.patch.object(Path, 'open', self.proc_open(records)):
                    self.assertEqual(api.process_identity(42), {'pid': 42, 'start_ticks': 12345,
                        'ppid': 1, 'pgrp': 42, 'session': 42, 'state': 'S'})

    def test_fix4_process_identity_rejects_non_positive_integer_pid(self):
        api = self.api()
        for pid in (True, False, 0, -1, 42.0, '42', '../self', None):
            with self.subTest(pid=pid):
                records = {str(Path('/proc', str(pid), 'stat')): self.proc_stat(),
                           str(Path('/proc', str(pid), 'task', str(pid), 'stat')): self.proc_stat()}
                with mock.patch.object(Path, 'open', self.proc_open(records)):
                    with self.assertRaises(ValueError): api.process_identity(pid)

    def test_fix4_process_identity_rejects_malformed_or_truncated_stat(self):
        api = self.api(); valid = self.proc_stat()
        cases = {
            'wrong_pid': self.proc_stat(pid=43),
            'missing_newline': valid[:-1],
            'truncated_after_identity': valid.rsplit(b') ', 1)[0] + b') ' +
                b' '.join(valid.rsplit(b') ', 1)[1].split()[:20]) + b'\n',
            'bad_state': valid.replace(b') S ', b') ? '),
            'negative_ticks': self.proc_stat(ticks=-1),
            'bad_later_field': valid[:-2] + b'nan\n',
            'bad_delimiter': valid.replace(b'42 (', b'42 [', 1),
            'oversized': self.proc_stat(comm=b'x' * 5000),
        }
        for name, raw in cases.items():
            with self.subTest(name=name):
                records = {'/proc/42/stat': raw, '/proc/42/task/42/stat': raw}
                with mock.patch.object(Path, 'open', self.proc_open(records)):
                    with self.assertRaises(ValueError): api.process_identity(42)

    def test_fix4_missing_task_leader_does_not_fall_back_to_numeric_view(self):
        api = self.api()
        with mock.patch.object(Path, 'open', self.proc_open({'/proc/42/stat': self.proc_stat()})):
            with self.assertRaises(FileNotFoundError): api.process_identity(42)

    def test_fix4_changed_task_start_ticks_cannot_authorize_group_signal(self):
        api = self.api()
        records = {'/proc/42/stat': self.proc_stat(),
                   '/proc/42/task/42/stat': self.proc_stat(ticks=12346)}
        with mock.patch.object(Path, 'open', self.proc_open(records)), \
             mock.patch.object(api.os, 'killpg') as kill:
            self.assertEqual(api.signal_bound_group(42, 12345, 42, 42, signal.SIGTERM),
                             'cleanup_process_binding_changed')
            kill.assert_not_called()

    def raw(self,root):
        return self.api().OutcomeWriter(root/'outcome.json').raw_path

    def test_fix3_initial_execution_alias_must_bind_declared_entry_inode(self):
        api=self.api()
        for mapping in ('direct','interpreter'):
            with self.subTest(mapping=mapping), tempfile.TemporaryDirectory() as temp:
                root=Path(temp)
                for name in ('declared','replacement','mapping'):(root/name).mkdir()
                entry=root/'declared'/'entry';other=root/'replacement'/'other';alias=root/'mapping'/'alias'
                payload=Path('/bin/true').read_bytes() if mapping=='direct' else b'# ordinary data; never executed\n'
                entry.write_bytes(payload);other.write_bytes(payload);alias.symlink_to(entry)
                self.assertNotEqual(entry.stat().st_ino,other.stat().st_ino)
                identity={**self.identity(),'entry_path':str(entry),
                          'entry_sha256':hashlib.sha256(payload).hexdigest()}
                argv=(str(alias),) if mapping=='direct' else (sys.executable,'-B',str(alias))
                observe=api.EntryGuard._observe;changed=[];guards=[]
                def replace_before_observe(guard,path):
                    if path==alias:
                        alias.unlink();alias.symlink_to(other);changed.append(True)
                    return observe(guard,path)
                try:
                    with mock.patch.object(api.EntryGuard,'_observe',replace_before_observe), \
                         mock.patch.object(api.subprocess,'Popen',side_effect=AssertionError('target must not start')) as popen:
                        with self.assertRaisesRegex(ValueError,'entry_execution_mapping_changed'):
                            guards.append(api.EntryGuard(identity,argv,str(root)))
                        popen.assert_not_called()
                    self.assertEqual(changed,[True])
                finally:
                    for guard in guards:guard.close()

    def test_fix3_equivalent_execution_symlink_and_hardlink_controls(self):
        api=self.api()
        for mapping in ('direct','interpreter'):
            for link in ('symlink','hardlink'):
                with self.subTest(mapping=mapping,link=link), tempfile.TemporaryDirectory() as temp:
                    root=Path(temp);entry=root/'entry';alias=root/'alias'
                    payload=Path('/bin/true').read_bytes() if mapping=='direct' else b'# ordinary data; never executed\n'
                    entry.write_bytes(payload)
                    if link=='symlink':alias.symlink_to(entry)
                    else:os.link(entry,alias)
                    identity={**self.identity(),'entry_path':str(entry),
                              'entry_sha256':hashlib.sha256(payload).hexdigest()}
                    argv=(str(alias),) if mapping=='direct' else (sys.executable,'-B',str(alias))
                    with mock.patch.object(api.subprocess,'Popen',side_effect=AssertionError('target must not start')) as popen:
                        guard=api.EntryGuard(identity,argv,str(root))
                        try:self.assertEqual(guard.check()['status'],'valid')
                        finally:guard.close()
                        popen.assert_not_called()

    def test_fix2_symlink_resolution_chain_aba_and_unchanged_controls(self):
        api=self.api()
        for mode in ('relative','nested_relative','nested_absolute','canonical_identity'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                root=Path(temp);real_dir=root/'real';real_dir.mkdir();evil=root/'evil';evil.mkdir()
                marker=root/'executed-new-script';(real_dir/'entry.py').write_text('raise SystemExit(0)')
                malicious='open('+repr(str(marker))+',"w").write("executed");raise SystemExit(7)'
                (evil/'entry.py').write_text(malicious)
                entry=root/'link.py';hop=root/'hop';hop.mkdir();jump=root/'jump';jump.mkdir()
                other=root/'other';other.mkdir()
                if mode=='relative':
                    entry.symlink_to('real/entry.py');(other/'entry.py').write_text(malicious);swap_dir=real_dir
                elif mode=='nested_relative':
                    entry.symlink_to('hop/mid.py');(hop/'mid.py').symlink_to('../real/entry.py')
                    (other/'mid.py').symlink_to('../evil/entry.py');swap_dir=hop
                else:
                    entry.symlink_to(str(hop/'mid.py'));(hop/'mid.py').symlink_to(str(jump/'end.py'))
                    (jump/'end.py').symlink_to(str(real_dir/'entry.py'))
                    (other/'mid.py').symlink_to(str(evil/'entry.py'));swap_dir=hop
                declared=real_dir/'entry.py' if mode=='canonical_identity' else entry
                identity={**self.identity(),'entry_path':str(declared),'entry_sha256':hashlib.sha256(entry.read_bytes()).hexdigest()}
                argv=(sys.executable,'-B',str(entry))
                baseline=api.run_target(api.TargetSpec(identity,argv,str(root),dict(os.environ),time.monotonic()+12),
                                        api.OutcomeWriter(root/'control.json'),lambda:False)
                self.assertEqual(baseline['exit_code'],0)
                helper=root/'build_supervisor.py';saved=root/'saved'
                helper.write_text('import sys,time\nsys.path.insert(0,'+
                    repr(str(Path(__file__).resolve().parents[3]))+')\nfrom pathlib import Path\n'
                    'from tools.evident_eval import build_supervisor as s\nreal=s.subprocess.Popen\n'
                    'def swapped(*a,**kw):\n'
                    ' active=Path('+repr(str(swap_dir))+');other=Path('+repr(str(other))+');saved=Path('+repr(str(saved))+')\n'
                    ' active.rename(saved);other.rename(active)\n'
                    ' try:\n  child=real(*a,**kw);limit=time.monotonic()+5\n'
                    '  while not Path('+repr(str(marker))+').exists() and time.monotonic()<limit:time.sleep(.01)\n'
                    '  return child\n'
                    ' finally:active.rename(other);saved.rename(active)\n'
                    's.subprocess.Popen=swapped\ns.main()\n')
                with mock.patch.object(api,'__file__',str(root/'build_evidence.py')):
                    result=api.run_target(api.TargetSpec(identity,argv,str(root),dict(os.environ),time.monotonic()+12),
                                          api.OutcomeWriter(root/'outcome.json'),lambda:False)
                self.assertTrue(marker.exists(),'fixture must observe the replacement actually executing')
                self.assertFalse(result['result_known'])
                self.assertEqual(entry.read_text(),'raise SystemExit(0)')

    def test_fix2_cancel_at_claim_and_descriptor_send_preserves_control_without_target_start(self):
        api=self.api()
        for trigger in (1,2,3):
            with self.subTest(trigger=trigger), tempfile.TemporaryDirectory() as temp:
                root=Path(temp);marker=root/'should-not-start';calls=[]
                def cancelled():
                    calls.append(len(calls)+1)
                    return len(calls)>=trigger
                result=api.run_target(api.TargetSpec(self.identity(),(sys.executable,'-c',
                    'open('+repr(str(marker))+',"w").write("x")'),str(root),dict(os.environ),time.monotonic()+12),
                    api.OutcomeWriter(root/'outcome.json'),cancelled)
                self.assertFalse(marker.exists());self.assertFalse(result['result_known'])
                self.assertIsNone(result['exit_code']);self.assertEqual(result['control_state'],'cancelled')

    def api(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.build_evidence'),
                             'independent trusted target outcome contract is missing')
        from tools.evident_eval import build_evidence
        return build_evidence

    def identity(self):
        return dict(schema_version=1, case_id='synthetic', build_request_id='request-1',
                    round=1, origin='candidate', candidate_hash='c', environment_id='e',
                    image_digest='fixture', entry_path=str(Path(sys.executable).resolve()),
                    entry_sha256=hashlib.sha256(Path(sys.executable).read_bytes()).hexdigest())

    def run_target(self, root, script, **kw):
        api=self.api()
        return api.run_target(api.TargetSpec(identity=self.identity(),
            argv=(sys.executable, '-B', '-c', script), cwd=str(root), env=dict(os.environ),
            deadline=time.monotonic()+5), api.OutcomeWriter(root/'outcome.json'),
            kw.pop('cancel', lambda: False), **kw)

    def test_B01_real_target_zero_and_seven(self):
        for code in (0, 7):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as temp:
                root=Path(temp); fact=self.run_target(root, 'raise SystemExit('+str(code)+')')
                self.assertEqual(fact['exit_code'],code)
                self.assertTrue(fact['outcome_received_by_host'])
                self.assertTrue(fact['receipt_persisted'])
                stored=self.api().read_target_outcome(root/'outcome.json',self.identity())
                self.assertEqual(stored['exit_code'],fact['exit_code'])
                self.assertEqual(stored['target_start_ticks'],fact['target_start_ticks'])
                self.assertEqual(stored['supervisor_pid'],fact['supervisor_pid'])

    @unittest.skipUnless(os.name=='posix','requires direct POSIX wait signal semantics')
    def test_B02_signal_is_not_shell_exit(self):
        with tempfile.TemporaryDirectory() as temp:
            fact=self.run_target(Path(temp),'import os,signal; os.kill(os.getpid(),signal.SIGTERM)')
            self.assertEqual(fact['terminal_kind'],'signal')
            self.assertEqual(fact['signal'],signal.SIGTERM); self.assertIsNone(fact['exit_code'])

    def test_B11_actual_child_channel_survives_file_write_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); self.raw(root).mkdir(parents=True)
            fact=self.run_target(root,'raise SystemExit(7)')
            self.assertEqual(fact['exit_code'],7);self.assertFalse(fact['receipt_persisted'])
            self.assertTrue(fact['outcome_received_by_host'])

    def test_B07_persisted_reentry_does_not_start_target(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);marker=root/'starts'
            script='from pathlib import Path; p=Path('+repr(str(marker))+'); p.write_text(p.read_text()+"x" if p.exists() else "x")'
            first=self.run_target(root,script); second=self.run_target(root,script)
            self.assertEqual(first['exit_code'],second['exit_code'])
            self.assertEqual(first['resolution_status'],second['resolution_status'])
            self.assertEqual(first['evidence'],second['evidence']);self.assertEqual(marker.read_text(),'x')

    def test_B08_strict_types_do_not_publish_partial_state(self):
        api=self.api()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);fact=self.run_target(root,'raise SystemExit(7)')
            original=self.raw(root).read_bytes()
            for value in ('false',0,{},None):
                bad={**fact,'result_known':value}
                with self.assertRaises(ValueError):api.validate_outcome(bad,self.identity())
                self.assertEqual(self.raw(root).read_bytes(),original)
            with self.assertRaises(ValueError):api.validate_outcome({**fact,'exit_code':True},self.identity())

    def test_B12_B13_conflict_is_order_independent_and_preserves_sources(self):
        api=self.api()
        with tempfile.TemporaryDirectory() as temp:
            fact=self.run_target(Path(temp),'raise SystemExit(0)');other={**fact,'exit_code':7}
            for pair in ((fact,other),(other,fact)):
                resolved=api.resolve_outcomes(pair,self.identity())
                self.assertEqual(resolved['resolution_status'],'outcome_conflict')
                self.assertFalse(resolved['result_known']);self.assertIsNone(resolved['exit_code'])
                self.assertEqual([x['payload']['exit_code'] for x in resolved['evidence']], [x['exit_code'] for x in pair])
            same={**fact,'received_at':999}
            self.assertEqual(api.resolve_outcomes((fact,same),self.identity())['exit_code'],0)
            invalid={**fact,'identity':{**self.identity(),'build_request_id':'wrong'}}
            self.assertEqual(api.resolve_outcomes((invalid,fact),self.identity())['exit_code'],0)

    def test_B09_cancel_is_bounded(self):
        with tempfile.TemporaryDirectory() as temp:
            start=time.monotonic()
            fact=self.run_target(Path(temp),'import time;time.sleep(20)',cancel=lambda: time.monotonic()-start>.3)
            self.assertEqual(fact['control_state'],'cancelled')
            self.assertLess(time.monotonic()-start,4)

    def test_B03_reconciliation_ignores_tracer_failure(self):
        api=self.api()
        @dataclasses.dataclass(frozen=True)
        class Run:
            exit_code: int|None
            infrastructure_error: str|None
            timed_out: bool=False
        with tempfile.TemporaryDirectory() as temp:
            fact=self.run_target(Path(temp),'raise SystemExit(7)')
            result=api.reconcile_build_result(Run(97,None),fact)
            self.assertEqual(result.exit_code,7);self.assertIsNone(result.infrastructure_error)

    def test_writer_rejects_invalid_payload_at_real_publish_boundary(self):
        api=self.api()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);fact=self.run_target(root,'raise SystemExit(7)')
            original=self.raw(root).read_bytes()
            for bad in ({**fact,'result_known':'false'}, {**fact,'exit_code':True},
                        {**fact,'sequence':1}, {**fact,'terminal_kind':'unknown'}):
                try: receipt=api.OutcomeWriter(root/'outcome.json').publish('terminal',bad)
                except ValueError: receipt={'persisted':False}
                self.assertFalse(receipt['persisted'])
                self.assertEqual(self.raw(root).read_bytes(),original)

    def test_publisher_rejects_started_after_terminal_without_new_output(self):
        api=self.api()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);fact=self.run_target(root,'raise SystemExit(7)')
            started={**fact,'publication_kind':'started','sequence':1,'result_known':False,
                     'terminal_kind':'unknown','exit_code':None,'signal':None,
                     'outcome_observed_by_supervisor':False,'observed_by':'supervisor.spawn','target_ended_at':None}
            original=self.raw(root).read_bytes()
            self.assertFalse(api.OutcomeWriter(root/'outcome.json').publish('started',started)['persisted'])
            self.assertEqual(self.raw(root).read_bytes(),original)

    def test_late_file_conflict_is_preserved_on_reentry_without_restart(self):
        api=self.api()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);marker=root/'starts'
            script='from pathlib import Path; p=Path('+repr(str(marker))+'); p.write_text(p.read_text()+"x" if p.exists() else "x")'
            self.run_target(root,script)
            path=self.raw(root);document=json.loads(path.read_text())
            payload=document.get('payload',document);payload['exit_code']=7
            if 'payload' in document:
                document['sha256']=hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':')).encode()).hexdigest()
            path.write_text(json.dumps(document))
            conflict=self.run_target(root,script)
            self.assertEqual(conflict.get('resolution_status'),'outcome_conflict')
            self.assertFalse(conflict['result_known'])
            self.assertEqual({x['payload']['exit_code'] for x in conflict['evidence']},{0,7})
            self.assertEqual(self.run_target(root,script)['resolution_status'],'outcome_conflict')
            self.assertEqual(marker.read_text(),'x')

    def test_cancel_cleans_ignoring_descendant_after_parent_exits(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);pidfile=root/'grandchild'
            script=('import os,signal,time; p=os.fork(); '
                    '\nif p == 0:\n signal.signal(signal.SIGTERM,signal.SIG_IGN); '
                    'open('+repr(str(pidfile))+',"w").write(str(os.getpid())); time.sleep(30)\n'
                    'else:\n time.sleep(.1)\n')
            self.run_target(root,script)
            pid=int(pidfile.read_text())
            try:
                stat=Path('/proc/'+str(pid)+'/stat')
                self.assertTrue(not stat.exists() or stat.read_text().rsplit(')',1)[1].split()[0]=='Z',
                                'live ignored descendant survived completed supervisor')
            finally:
                try:os.kill(pid,signal.SIGKILL)
                except ProcessLookupError:pass

    def test_reconcile_clears_only_proven_tracer_error(self):
        api=self.api()
        @dataclasses.dataclass(frozen=True)
        class Run:
            exit_code: int|None
            infrastructure_error: str|None
            timed_out: bool=False
        with tempfile.TemporaryDirectory() as temp:
            fact=self.run_target(Path(temp),'raise SystemExit(7)')
            traced=api.reconcile_build_result(Run(97,'trace sink failed'),fact,
                                             tracer_error='trace sink failed')
            self.assertEqual(traced.exit_code,7);self.assertIsNone(traced.infrastructure_error)
            genuine=api.reconcile_build_result(Run(97,'docker daemon unavailable'),fact,
                                              tracer_error='trace sink failed')
            self.assertEqual(genuine.infrastructure_error,'docker daemon unavailable')

    def peer(self, root, mode):
        """A real subprocess peer; it launches/waits a real target, never a preset fact."""
        api=self.api(); helper=root/'build_supervisor.py'
        helper.write_text('''import json,os,socket,subprocess,sys,time
sys.path.insert(0, '''+repr(str(Path(__file__).resolve().parents[3]))+''')
from tools.evident_eval.build_evidence import OutcomeChannel,OutcomeWriter,EntryGuard,process_identity
c=OutcomeChannel(socket.socket(fileno=int(sys.argv[1])))
s=c.receive(time.monotonic()+2)
guard=EntryGuard(s['identity'],s['argv'],s['cwd'])
p=subprocess.Popen(s['argv'],cwd=s['cwd'],close_fds=True)
si=process_identity(os.getpid()); ti=process_identity(p.pid)
f=dict(identity=s['identity'],launch_state='started',target_pid=p.pid,target_start_ticks=ti['start_ticks'],
 supervisor_pid=os.getpid(),supervisor_start_ticks=si['start_ticks'],result_known=False,
 terminal_kind='unknown',exit_code=None,signal=None,outcome_observed_by_supervisor=False,
 outcome_received_by_host=False,receipt_persisted=False,control_state='none',
 observed_by='supervisor.spawn',sequence=1,publication_kind='started',
 target_started_at=time.monotonic(),target_ended_at=None,entry_proof=guard.check(),target_wait_seconds=0.0)
c.send(f,time.monotonic()+2); c.receive(time.monotonic()+2)
rc=p.wait(); f.update(result_known=True,terminal_kind='exit',exit_code=rc,
 outcome_observed_by_supervisor=True,observed_by='supervisor.waitpid',sequence=2,publication_kind='terminal',
 target_ended_at=time.monotonic(),entry_proof=guard.check())
mode='''+repr(mode)+'''
if mode in ('conflict_before','conflict_after'):
 other={**f,'exit_code':7 if rc==0 else 0,'receipt_persisted':True}
 if mode.endswith('before'): OutcomeWriter(s['receipt_path']).publish('terminal',other)
 c.send(f,time.monotonic()+2); c.receive(time.monotonic()+2)
 if mode.endswith('after'): OutcomeWriter(s['receipt_path']).publish('terminal',other)
elif mode=='half':
 c.socket.sendall(b'\\x00\\x00\\x00\\x64{'); c.close()
elif mode=='bad_json':
 c.socket.sendall(b'\\x00\\x00\\x00\\x01{'); c.close()
elif mode in ('duplicate','conflicting_terminal','signal_conflict','unknown_after','flood','linger'):
 c.send(f,time.monotonic()+2); c.receive(time.monotonic()+2)
 if mode=='linger':
  open(os.path.join(s['cwd'],'terminal_sent'),'w').write('acknowledged')
  time.sleep(10)
 else:
  for i in range(20 if mode=='flood' else 1):
   other={**f,'observed_at':i}
   if mode=='conflicting_terminal': other['exit_code']=0 if rc else 7
   if mode=='signal_conflict': other.update(terminal_kind='signal',exit_code=None,signal=15)
   if mode=='unknown_after': other.update(result_known=False,terminal_kind='unknown',exit_code=None,
     outcome_observed_by_supervisor=False,observed_by='supervisor.unobserved')
   try: c.send(other,time.monotonic()+2); c.receive(time.monotonic()+2)
   except (OSError,EOFError,TimeoutError): break
elif mode=='oversize':
 c.socket.sendall(b'\\x00\\x00\\x80\\x01'); c.close()
else:
 if mode=='supervisor': f['supervisor_pid']+=1
 if mode=='ticks': f['supervisor_start_ticks']+=1
 if mode=='target': f['target_pid']+=1
 if mode=='sequence': f['sequence']=1
 if mode=='contradiction': f['signal']=15
 c.send(f,time.monotonic()+2)
c.close()
''')
        return mock.patch.object(api,'__file__',str(root/'build_evidence.py'))

    def test_actual_ipc_file_conflicts_both_arrival_orders(self):
        for mode in ('conflict_before','conflict_after'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                root=Path(temp)
                with self.peer(root,mode):result=self.run_target(root,'raise SystemExit(0)')
                self.assertEqual(result.get('resolution_status'),'outcome_conflict')
                self.assertFalse(result['result_known'])
                self.assertEqual({x['payload']['exit_code'] for x in result['evidence']},{0,7})
                self.assertTrue(all(x['sha256'] for x in result['evidence']))
                self.assertEqual(self.run_target(root,'raise SystemExit(99)')['resolution_status'],'outcome_conflict')

    def test_actual_ipc_rejects_forged_bindings_sequence_and_partial_frames(self):
        for mode in ('supervisor','ticks','target','sequence','contradiction','half','bad_json','oversize'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                root=Path(temp);start=time.monotonic()
                with self.peer(root,mode):result=self.run_target(root,'raise SystemExit(7)')
                self.assertFalse(result['result_known'])
                self.assertTrue(result.get('gaps'))
                self.assertLess(time.monotonic()-start,4)
                self.assertFalse(self.run_target(root,'raise SystemExit(99)')['result_known'])

    def test_prelaunch_channel_failure_never_starts_target(self):
        api=self.api()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);marker=root/'starts'
            with mock.patch.object(api.socket,'socketpair',side_effect=OSError('synthetic channel failure')):
                result=self.run_target(root,'open('+repr(str(marker))+',"w").write("x")')
            self.assertFalse(marker.exists());self.assertFalse(result['result_known'])
            self.assertEqual(result['launch_state'],'not_started')
            self.assertTrue(result['gaps'])

    def test_cancel_callback_exception_cleans_live_group_without_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);pidfile=root/'child';starts=root/'starts'
            script=('import os,signal,time; open('+repr(str(starts))+',"w").write("x"); '
                    'p=os.fork();\nif p==0:\n signal.signal(signal.SIGTERM,signal.SIG_IGN); '
                    'open('+repr(str(pidfile))+',"w").write(str(os.getpid())); time.sleep(20)\n'
                    'else:\n time.sleep(20)\n')
            def cancel():
                if pidfile.exists():raise RuntimeError('synthetic cancel failure')
                return False
            result=self.run_target(root,script,cancel=cancel)
            self.assertFalse(result['result_known']);self.assertTrue(result['gaps'])
            pid=int(pidfile.read_text());proc=Path('/proc',str(pid),'stat')
            try:self.assertTrue(not proc.exists() or proc.read_text().rsplit(')',1)[1].split()[0]=='Z')
            finally:
                try:os.kill(pid,signal.SIGKILL)
                except ProcessLookupError:pass
            self.run_target(root,script)
            self.assertEqual(starts.read_text(),'x')

    def test_timeout_is_separate_from_waited_signal(self):
        api=self.api()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);start=time.monotonic()
            result=api.run_target(api.TargetSpec(self.identity(),(sys.executable,'-c','import time;time.sleep(10)'),
                 str(root),dict(os.environ),start+.25),api.OutcomeWriter(root/'outcome.json'),lambda:False)
            self.assertEqual(result['control_state'],'timeout')
            self.assertLess(time.monotonic()-start,2)

    def test_fix1_deadline_consumed_before_descriptor_send_preserves_timeout(self):
        api=self.api();make_pair=api.socket.socketpair
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);marker=root/'should-not-start';identity=self.identity()
            def slow_pair():
                time.sleep(.3)
                return make_pair()
            spec=api.TargetSpec(identity,(sys.executable,'-c','open('+repr(str(marker))+',"w").write("x")'),
                                str(root),dict(os.environ),time.monotonic()+.2)
            with mock.patch.object(api.socket,'socketpair',slow_pair):
                result=api.run_target(spec,api.OutcomeWriter(root/'outcome.json'),lambda:False)
            self.assertFalse(marker.exists());self.assertEqual(result['control_state'],'timeout')

    def test_ack_loss_does_not_erase_received_terminal(self):
        api=self.api();send=api.OutcomeChannel.send
        def lose_ack(channel,value,deadline,cancel=lambda:False):
            if value.get('ack')==2:raise BrokenPipeError('synthetic ack loss')
            return send(channel,value,deadline,cancel)
        with tempfile.TemporaryDirectory() as temp:
            with mock.patch.object(api.OutcomeChannel,'send',lose_ack):
                result=self.run_target(Path(temp),'raise SystemExit(7)')
            self.assertEqual(result['exit_code'],7);self.assertTrue(result['outcome_received_by_host'])

    def test_reentry_conflicting_identity_does_not_rewrite_evidence(self):
        api=self.api()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);self.run_target(root,'raise SystemExit(7)')
            original={str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file()}
            wrong={**self.identity(),'candidate_hash':'other'}
            result=api.run_target(api.TargetSpec(wrong,(sys.executable,'-c','raise SystemExit(99)'),
                  str(root),dict(os.environ),time.monotonic()+2),api.OutcomeWriter(root/'outcome.json'),lambda:False)
            self.assertFalse(result['result_known'])
            self.assertEqual({str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file()},original)

    def test_unknown_reentry_during_run_is_read_only(self):
        api=self.api()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);marker=root/'started';result=[]
            script='import time;open('+repr(str(marker))+',"w").write("x");time.sleep(.5);raise SystemExit(7)'
            worker=threading.Thread(target=lambda:result.append(self.run_target(root,script)))
            worker.start()
            deadline=time.monotonic()+2
            while (not marker.exists() or not (root/'outcome.json').exists()) and time.monotonic()<deadline:time.sleep(.01)
            self.assertTrue(marker.exists())
            host=root/'outcome.json';before=host.read_bytes() if host.exists() else None
            second=self.run_target(root,'raise SystemExit(99)')
            self.assertFalse(second['result_known'])
            self.assertEqual(host.read_bytes() if host.exists() else None,before)
            worker.join(3);self.assertFalse(worker.is_alive());self.assertEqual(result[0]['exit_code'],7)

    def test_real_duplicate_unknown_and_conflicting_terminals(self):
        for mode in ('duplicate','unknown_after','conflicting_terminal','signal_conflict'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                root=Path(temp)
                with self.peer(root,mode):result=self.run_target(root,'raise SystemExit(7)')
                if 'conflict' in mode:
                    self.assertEqual(result['resolution_status'],'outcome_conflict')
                    self.assertFalse(result['result_known']);self.assertEqual(len(result['evidence']),2)
                else:self.assertEqual(result['exit_code'],7)

    def test_real_peer_record_count_is_bounded(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            with self.peer(root,'flood'):result=self.run_target(root,'raise SystemExit(7)')
            self.assertLessEqual(len(result['evidence']),8)
            self.assertTrue(any('record_limit' in x['code'] for x in result['gaps']))

    def test_cancel_after_wait_does_not_change_normal_exit(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);start=time.monotonic()
            with self.peer(root,'linger'):
                result=self.run_target(root,'raise SystemExit(7)',cancel=lambda:(root/'terminal_sent').exists())
            self.assertEqual(result['exit_code'],7);self.assertEqual(result['terminal_kind'],'exit')
            self.assertEqual(result['control_state'],'cancelled')

    def test_corrupt_or_wrong_pid_receipt_cannot_downgrade_valid_ipc(self):
        for mode in ('hash','pid','unknown'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                root=Path(temp);self.run_target(root,'raise SystemExit(7)')
                path=self.raw(root);doc=json.loads(path.read_text());p=doc['payload']
                if mode=='hash':doc['sha256']='wrong'
                else:
                    if mode=='pid':p['supervisor_start_ticks']+=1
                    else:p.update(result_known=False,terminal_kind='unknown',exit_code=None,
                                  outcome_observed_by_supervisor=False,observed_by='supervisor.unobserved')
                    doc['sha256']=hashlib.sha256(json.dumps(p,sort_keys=True,separators=(',',':')).encode()).hexdigest()
                path.write_text(json.dumps(doc))
                result=self.run_target(root,'raise SystemExit(99)')
                self.assertEqual(result['exit_code'],7)
                self.assertEqual(result['resolution_status'],'resolved')

    def test_host_validated_started_is_readable_before_target_ends(self):
        api=self.api()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);result=[]
            worker=threading.Thread(target=lambda:result.append(self.run_target(root,'import time;time.sleep(.7)')))
            before=time.monotonic();worker.start();deadline=before+2
            while not (root/'outcome.json').exists() and time.monotonic()<deadline:time.sleep(.01)
            started=api.read_target_started(root/'outcome.json',self.identity())
            self.assertEqual(started['launch_state'],'started')
            self.assertGreaterEqual(started['target_started_at'],before)
            self.assertIsNone(started['target_ended_at'])
            self.assertEqual(started['target_pid'],json.loads((root/'outcome.json.claim').read_text())['payload']['binding']['target_pid'])
            worker.join(3);self.assertFalse(worker.is_alive())
            self.assertGreaterEqual(result[0]['target_ended_at'],started['target_started_at'])
            self.assertLessEqual(result[0]['target_ended_at'],time.monotonic())

    def test_strict_timestamps_reject_before_publication(self):
        api=self.api()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);fact=self.run_target(root,'raise SystemExit(7)')
            original=self.raw(root).read_bytes()
            for fields in ({'target_started_at':True},{'target_started_at':float('nan')},
                           {'target_ended_at':'1'}, {'target_started_at':999999999,'target_ended_at':1}):
                self.assertFalse(api.OutcomeWriter(root/'outcome.json').publish('terminal',{**fact,**fields})['persisted'])
                self.assertEqual(self.raw(root).read_bytes(),original)

    def test_actual_target_launch_failure_is_not_started_with_persisted_unknown(self):
        api=self.api()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            result=api.run_target(api.TargetSpec(self.identity(),('/does-not-exist-synthetic',),str(root),
                   dict(os.environ),time.monotonic()+2),api.OutcomeWriter(root/'outcome.json'),lambda:False)
            self.assertEqual(result['launch_state'],'not_started');self.assertFalse(result['result_known'])
            self.assertTrue(result['receipt_persisted'])
            self.assertIsNone(result['exit_code'])
            self.assertFalse(self.run_target(root,'raise SystemExit(99)')['result_known'])

    def test_fix1_large_conflict_is_irreversible_after_receipt_restore_or_loss(self):
        api=self.api()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);self.run_target(root,'raise SystemExit(0)')
            path=self.raw(root);original=path.read_bytes();doc=json.loads(original)
            doc['payload'].update(exit_code=7,padding='x'*30000)
            doc['sha256']=hashlib.sha256(json.dumps(doc['payload'],sort_keys=True,separators=(',',':')).encode()).hexdigest()
            path.write_text(json.dumps(doc))
            conflict=self.run_target(root,'raise SystemExit(99)')
            self.assertEqual(conflict['resolution_status'],'outcome_conflict')
            for restore in (True,False,True):
                if restore:path.write_bytes(original)
                else:path.unlink(missing_ok=True)
                again=self.run_target(root,'raise SystemExit(99)')
                self.assertEqual(again['resolution_status'],'outcome_conflict')
                self.assertFalse(again['result_known'])
                self.assertTrue(any(x['payload'].get('padding')=='x'*30000 for x in again['evidence']))
            self.assertLessEqual(sum(p.stat().st_size for p in root.iterdir()
                                if p.name=='outcome.json' or p.name.endswith(('.claim','.blocked'))),32768)

    def direct_supervisor(self,root,script,seconds):
        api=self.api();parent,child=socket.socketpair()
        p=subprocess.Popen([sys.executable,'-B',str(Path(api.__file__).with_name('build_supervisor.py')),
                            str(child.fileno())],pass_fds=(child.fileno(),),cwd=root,start_new_session=True)
        child.close();channel=api.OutcomeChannel(parent)
        channel.send(dict(identity=self.identity(),argv=[sys.executable,'-B','-c',script],cwd=str(root),
                     receipt_path=str(root/'outcome.json'),deadline=time.monotonic()+seconds),time.monotonic()+1)
        started=channel.receive(time.monotonic()+1)
        return p,channel,started

    def test_fix1_receiver_exit_production_supervisor_enforces_deadline_and_cleans_group(self):
        api=self.api()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);pidfile=root/'ignored'
            script=('import os,signal,time; p=os.fork();\nif p==0:\n signal.signal(signal.SIGTERM,signal.SIG_IGN); '
                    'open('+repr(str(pidfile))+',"w").write(str(os.getpid())); time.sleep(30)\n'
                    'else:\n time.sleep(30)\n')
            p,c,started=self.direct_supervisor(root,script,.4);begin=time.monotonic()
            try:
                c.send({'ack':1,'accepted':True},time.monotonic()+.2);c.close()
                try:p.wait(timeout=1.5)
                except subprocess.TimeoutExpired:self.fail('production supervisor survived own deadline/disconnect')
                self.assertLess(time.monotonic()-begin,1.5)
                if pidfile.exists():
                    proc=Path('/proc',pidfile.read_text(),'stat')
                    self.assertTrue(not proc.exists() or proc.read_text().rsplit(')',1)[1].split()[0]=='Z')
            finally:
                c.close();api.cleanup_process_group(p)
                for pid in ([int(pidfile.read_text())] if pidfile.exists() else [])+[started['target_pid']]:
                    try:os.kill(pid,signal.SIGKILL)
                    except ProcessLookupError:pass

    def test_fix1_actual_wait_counter_excludes_started_ack_delay(self):
        api=self.api()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);p,c,started=self.direct_supervisor(root,'raise SystemExit(0)',2)
            try:
                time.sleep(.25);c.send({'ack':1,'accepted':True},time.monotonic()+.2)
                terminal=c.receive(time.monotonic()+1)
                c.send({'ack':2,'accepted':True},time.monotonic()+.2)
                self.assertEqual(terminal['exit_code'],0)
                self.assertLess(terminal['target_wait_seconds'],.1)
                self.assertGreaterEqual(terminal['target_wait_seconds'],0)
            finally:c.close();api.cleanup_process_group(p)

    def test_fix1_entry_replaced_after_host_check_is_never_trusted(self):
        api=self.api()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);entry=root/'entry.py';entry.write_text('raise SystemExit(0)')
            identity={**self.identity(),'entry_path':str(entry),'entry_sha256':hashlib.sha256(entry.read_bytes()).hexdigest()}
            make_socket=api.socket.socketpair
            def replace_entry():
                entry.write_text('raise SystemExit(7)')
                return make_socket()
            with mock.patch.object(api.socket,'socketpair',replace_entry):
                result=api.run_target(api.TargetSpec(identity,(sys.executable,'-B',str(entry)),str(root),
                       dict(os.environ),time.monotonic()+3),api.OutcomeWriter(root/'outcome.json'),lambda:False)
            self.assertFalse(result['result_known'])

    def test_fix1_entry_replaced_at_actual_popen_invalidates_script_and_elf(self):
        api=self.api()
        for kind in ('script','elf','script_rename_aba'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as temp:
                root=Path(temp);entry=root/('entry.py' if kind.startswith('script') else 'entry')
                if kind.startswith('script'):entry.write_text('raise SystemExit(0)')
                else:entry.write_bytes(Path('/bin/true').read_bytes());entry.chmod(0o700)
                identity={**self.identity(),'entry_path':str(entry),'entry_sha256':hashlib.sha256(entry.read_bytes()).hexdigest()}
                argv=(sys.executable,'-B',str(entry)) if kind.startswith('script') else (str(entry),)
                helper=root/'build_supervisor.py'
                helper.write_text('import sys\nsys.path.insert(0,'+repr(str(Path(__file__).resolve().parents[3]))+')\n'
                    'from pathlib import Path\nfrom tools.evident_eval import build_supervisor as s\nreal=s.subprocess.Popen\n'
                    'def swap(*a,**kw):\n p=Path('+repr(str(entry))+')\n'
                    +(' old=p.with_suffix(".saved");p.rename(old);p.write_text("raise SystemExit(7)");p.unlink();old.rename(p)\n'
                      if kind=='script_rename_aba' else ' p.write_text("raise SystemExit(7)")\n' if kind=='script'
                      else ' p.write_bytes(Path("/bin/false").read_bytes())\n')
                    +' return real(*a,**kw)\ns.subprocess.Popen=swap\ns.main()\n')
                with mock.patch.object(api,'__file__',str(root/'build_evidence.py')):
                    result=api.run_target(api.TargetSpec(identity,argv,str(root),dict(os.environ),time.monotonic()+3),
                                          api.OutcomeWriter(root/'outcome.json'),lambda:False)
                self.assertFalse(result['result_known'])

    def test_fix1_cleanup_rejects_actual_pid_with_wrong_start_ticks(self):
        api=self.api();p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(10)'],start_new_session=True)
        try:
            actual=api.process_identity(p.pid)
            errors=api.cleanup_process_group(p,grace=.01,binding={'supervisor_pid':p.pid,
                'supervisor_start_ticks':actual['start_ticks']+1,'supervisor_session':actual.get('session',p.pid),
                'supervisor_process_group':p.pid})
            self.assertIsNone(p.poll(),'cleanup killed a process whose start ticks did not match')
            self.assertTrue(errors)
        finally:
            try:os.killpg(p.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            p.wait()

    def test_fix1_entry_replaced_before_first_watch_never_uses_old_fd_hash(self):
        api=self.api()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);entry=root/'entry.py';entry.write_text('raise SystemExit(0)')
            identity={**self.identity(),'entry_path':str(entry),'entry_sha256':hashlib.sha256(entry.read_bytes()).hexdigest()}
            (root/'build_supervisor.py').write_text('import sys\nsys.path.insert(0,'+
                repr(str(Path(__file__).resolve().parents[3]))+')\nfrom pathlib import Path\n'
                'from tools.evident_eval import build_supervisor as s\nreal=s.EntryGuard._watch\n'
                'def swap(self,*a,**kw):\n'
                ' if not getattr(self,"_did_swap",False):\n'
                '  self._did_swap=True;p=Path('+repr(str(entry))+');p.rename(p.with_suffix(".old"));p.write_text("raise SystemExit(7)")\n'
                ' return real(self,*a,**kw)\ns.EntryGuard._watch=swap\ns.main()\n')
            with mock.patch.object(api,'__file__',str(root/'build_evidence.py')):
                result=api.run_target(api.TargetSpec(identity,(sys.executable,'-B',str(entry)),str(root),dict(os.environ),
                       time.monotonic()+3),api.OutcomeWriter(root/'outcome.json'),lambda:False)
            self.assertFalse(result['result_known'])

    def test_fix1_relevant_mount_mapping_ignores_unrelated_mount_but_rejects_entry_cover(self):
        api=self.api()
        for mode in ('unrelated','covered'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                root=Path(temp);entry=root/'entry.py';entry.write_text('raise SystemExit(0)')
                other=root/'other';other.mkdir();replacement=root/'replacement.py';replacement.write_text('raise SystemExit(7)')
                identity={**self.identity(),'entry_path':str(entry),'entry_sha256':hashlib.sha256(entry.read_bytes()).hexdigest()}
                mount_argv=['mount','-t','tmpfs','tmpfs',str(other)] if mode=='unrelated' else ['mount','--bind',str(replacement),str(entry)]
                (root/'build_supervisor.py').write_text('import ctypes,sys\nsys.path.insert(0,'+
                    repr(str(Path(__file__).resolve().parents[3]))+')\n'
                    'from tools.evident_eval import build_supervisor as s\n'
                    'assert ctypes.CDLL(None,use_errno=True).unshare(0x20000)==0\n'
                    'assert s.subprocess.run(["mount","--make-rprivate","/"],check=False).returncode==0\n'
                    'real=s.subprocess.Popen\ndef mounted(*a,**kw):\n'
                    ' control=real('+repr(mount_argv)+',close_fds=True);assert control.wait(timeout=1)==0\n'
                    ' return real(*a,**kw)\ns.subprocess.Popen=mounted\ns.main()\n')
                with mock.patch.object(api,'__file__',str(root/'build_evidence.py')):
                    result=api.run_target(api.TargetSpec(identity,(sys.executable,'-B',str(entry)),str(root),
                           dict(os.environ),time.monotonic()+3),api.OutcomeWriter(root/'outcome.json'),lambda:False)
                if mode=='unrelated':self.assertEqual(result['exit_code'],0)
                else:self.assertFalse(result['result_known'])

    def test_fix1_normal_raw_budget_exhaustion_preserves_reserved_conflict_raw(self):
        api=self.api()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);self.run_target(root,'raise SystemExit(0)')
            writer=api.OutcomeWriter(root/'outcome.json');store=writer.store
            index=0
            while len(list(store.path.glob('?'*64+'.json'))) < api.MAX_RAW_RECORDS-2:
                data={'index':index,'padding':''}
                data['padding']='x'*(api.MAX_FRAME-len(json.dumps(data,sort_keys=True,separators=(',',':')).encode()))
                store.put(data,'budget-fixture');index+=1
            with self.assertRaises(ValueError):store.put({'another':'record'},'budget-fixture')
            path=writer.raw_path;original=path.read_bytes();doc=json.loads(original)
            doc['payload'].update(exit_code=7,padding='x'*30000)
            doc['sha256']=hashlib.sha256(json.dumps(doc['payload'],sort_keys=True,separators=(',',':')).encode()).hexdigest()
            path.write_text(json.dumps(doc))
            conflict=self.run_target(root,'raise SystemExit(99)')
            self.assertEqual(conflict['resolution_status'],'outcome_conflict')
            path.write_bytes(original)
            again=self.run_target(root,'raise SystemExit(99)')
            self.assertEqual(again['resolution_status'],'outcome_conflict')
            self.assertTrue(any(x['payload'].get('padding')=='x'*30000 for x in again['evidence']))

            self.assertLessEqual(len(list(store.path.glob('?'*64+'.json'))),api.MAX_RAW_RECORDS)
            self.assertLessEqual(sum(p.stat().st_size for p in store.path.iterdir()),api.MAX_CRITICAL_BYTES)

    def test_fix1_host_cleans_target_group_after_actual_supervisor_kill(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);pidfile=root/'ignored';claim=root/'outcome.json.claim'
            script=('import os,signal,time,json; p=os.fork();\nif p==0:\n signal.signal(signal.SIGTERM,signal.SIG_IGN); '
                    'open('+repr(str(pidfile))+',"w").write(str(os.getpid())); time.sleep(20)\n'
                    'else:\n'
                    ' while not os.path.exists('+repr(str(root/'outcome.json'))+'): time.sleep(.01)\n'
                    ' os.kill(os.getppid(),signal.SIGKILL);time.sleep(20)\n')
            try:
                result=self.run_target(root,script)
                self.assertFalse(result['result_known']);self.assertTrue(pidfile.exists())
                pid=int(pidfile.read_text());proc=Path('/proc',str(pid),'stat')
                self.assertTrue(not proc.exists() or proc.read_text().rsplit(')',1)[1].split()[0]=='Z')
            finally:
                if pidfile.exists():
                    try:os.kill(int(pidfile.read_text()),signal.SIGKILL)
                    except ProcessLookupError:pass

    def test_fix1_script_entry_preserves_argv_file_env_cwd_and_closes_result_descriptors(self):
        api=self.api()
        for mode in ('interpreter','shebang'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                root=Path(temp);entry=root/'entry.py';output=root/'seen.json'
                entry.write_text('#!'+sys.executable+'\nimport json,os,sys\n'
                    'fds=[]\nfor n in os.listdir("/proc/self/fd"):\n'
                    ' try:fds.append(os.readlink("/proc/self/fd/"+n))\n except FileNotFoundError:pass\n'
                    'open('+repr(str(output))+',"w").write(json.dumps([sys.argv,__file__,os.getcwd(),os.environ["T1_ENV"],fds]))\n')
                entry.chmod(0o700)
                identity={**self.identity(),'entry_path':str(entry),'entry_sha256':hashlib.sha256(entry.read_bytes()).hexdigest()}
                argv=((sys.executable,'-B',str(entry)) if mode=='interpreter' else (str(entry),))+('a b','--literal')
                result=api.run_target(api.TargetSpec(identity,argv,str(root),{**os.environ,'T1_ENV':'exact-value'},
                          time.monotonic()+3),api.OutcomeWriter(root/'outcome.json'),lambda:False)
                self.assertEqual(result['exit_code'],0)
                seen=json.loads(output.read_text())
                self.assertEqual(seen[:4],[[str(entry),'a b','--literal'],str(entry),str(root),'exact-value'])
                self.assertFalse(any(item.startswith(('socket:','anon_inode:inotify')) for item in seen[4]))

    def test_fix1_marker_and_summary_write_failure_falls_back_to_irreversible_claim(self):
        api=self.api()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);self.run_target(root,'raise SystemExit(0)')
            path=self.raw(root);original=path.read_bytes();doc=json.loads(original)
            doc['payload'].update(exit_code=7,padding='x'*30000)
            doc['sha256']=hashlib.sha256(json.dumps(doc['payload'],sort_keys=True,separators=(',',':')).encode()).hexdigest()
            path.write_text(json.dumps(doc));atomic=api._atomic_json
            def fail_summary_marker(destination,*args,**kwargs):
                if str(destination).endswith(('outcome.json','outcome.json.blocked')):
                    raise OSError('synthetic reserved marker and summary failure')
                return atomic(destination,*args,**kwargs)
            with mock.patch.object(api,'_atomic_json',fail_summary_marker):
                conflict=self.run_target(root,'raise SystemExit(99)')
            self.assertEqual(conflict['resolution_status'],'outcome_conflict')
            self.assertTrue(json.loads((root/'outcome.json.claim').read_text())['payload']['blocked'])
            path.write_bytes(original)
            again=self.run_target(root,'raise SystemExit(99)')
            self.assertEqual(again['resolution_status'],'outcome_conflict')
            self.assertTrue(any(x['payload'].get('padding')=='x'*30000 for x in again['evidence']))


if __name__=='__main__':unittest.main()


