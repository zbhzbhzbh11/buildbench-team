"""T4 module contracts. Runtime RO/lease positives run in the pinned container."""
import hashlib
import importlib.util
import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest
import signal
import subprocess
import sys
import threading
import json
import uuid


def prepare_runtime_clones(base,pins):
    """Only disposable, independently hash-checked clones acquire RW aliases."""
    inp=base/'contract-input';compiler=base/'contract-compiler'
    inp.mkdir();compiler.mkdir()
    sources=[(Path(pins['input_root'])/x['path'],inp/x['path'],x['sha256']) for x in pins['input_files']]
    sources += [(Path(x['source']),compiler/Path(p).relative_to('/compiler'),x['sha256'])
                for p,x in pins['compiler_files'].items()]
    for src,dst,digest in sources:
        raw=src.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=digest: raise ValueError('runtime_fixture_pin_mismatch:'+str(src))
        dst.parent.mkdir(parents=True,exist_ok=True);dst.write_bytes(raw)
        dst.chmod(src.stat().st_mode & 0o777)
    return inp,compiler


class SceneFreezeTests(unittest.TestCase):
    def setUp(self):
        name = 'tools.evident_eval.scene_freeze'
        self.assertIsNotNone(importlib.util.find_spec(name), 'T4 freeze interface is missing')
        self.m = __import__(name, fromlist=['WorkspaceView'])
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        self.dest = self.root / 'retained'
        self.identity = {'build_request_id': 'synthetic-request', 'candidate_hash': 'candidate-A'}
        self.failure = {'failure_id': 'failure-1', 'context_id': 'context-1', 'command_ref': 'command-1'}

    def view(self, paths, **kw):
        return self.m.WorkspaceView(
            roots=(self.m.RootMapping('/work', str(self.source)),),
            materials=tuple(self.m.Material(p, 'input') for p in paths),
            destination=str(self.dest), **kw)

    def freeze(self, view, **kw):
        return self.m.freeze_failure_scene(self.identity, self.failure, view,
            deadline=kw.get('deadline', time.monotonic()+20), quota=kw.get('quota', 1048576),
            cancel=kw.get('cancel', lambda: False))

    def test_copy_survives_outer_cleanup_without_claiming_failure_version(self):
        (self.source/'a.o').write_bytes(b'object-A')
        try:
            result = self.freeze(self.view(['/work/a.o']))
        finally:
            shutil.rmtree(self.source)
        self.assertEqual(result['status'], 'retained')
        self.assertTrue(result['snapshot_complete'])
        self.assertFalse(result['replay_context_complete'])
        item = result['materials'][0]
        self.assertEqual(Path(item['fixed_copy']).read_bytes(), b'object-A')
        self.assertEqual(item['input_version_status'], 'unconfirmed')
        self.assertEqual(item['sha256'], hashlib.sha256(b'object-A').hexdigest())
        self.assertFalse(result['cache_eligible'])

    def test_deleted_input_is_explicit_partial_without_fallback(self):
        (self.source/'a').write_text('A')
        result = self.freeze(self.view(['/work/a', '/work/deleted.o']))
        self.assertEqual(result['status'], 'partial')
        self.assertFalse(result['snapshot_complete'])
        self.assertIn('input_disappeared_before_freeze', str(result['missing_materials']))
        self.assertEqual(result['copied_bytes'], 1)

    def test_quota_cancel_and_deadline_leave_no_complete_receipt(self):
        (self.source/'a').write_bytes(b'x'*200000)
        for kw in ({'quota':100}, {'cancel':lambda:True}, {'deadline':time.monotonic()-1}):
            with self.subTest(kw=tuple(kw)):
                r = self.freeze(self.view(['/work/a']), **kw)
                self.assertFalse(r['snapshot_complete'])
                self.assertFalse(r['cache_eligible'])
                self.assertLessEqual(r['copied_bytes'], kw.get('quota', 1048576))
                self.assertTrue(r['termination_reason'])

    def test_shared_budget_accounts_already_retained_diagnostics(self):
        (self.source/'a').write_bytes(b'1234')
        shared = self.m.SceneBudget(limit=8, used=6)
        r = self.freeze(self.view(['/work/a'], budget=shared), quota=8)
        self.assertFalse(r['snapshot_complete'])
        self.assertLessEqual(shared.used, 8)

    def test_shared_quota_also_accounts_receipt_metadata(self):
        (self.source/'a').write_bytes(b'1234')
        budget=self.m.SceneBudget(limit=4)
        r=self.freeze(self.view(['/work/a'],budget=budget),quota=4)
        self.assertFalse(r['snapshot_complete'])
        self.assertFalse(r['cache_eligible'])
        self.assertIn('quota',r['termination_reason'])

    def test_symlink_root_semantics_and_no_host_escape(self):
        (self.source/'a').write_text('A')
        (self.source/'safe').symlink_to('a')
        (self.source/'absolute').symlink_to('/work/a')
        (self.source/'escape').symlink_to('/etc/passwd')
        (self.source/'loop').symlink_to('loop')
        r = self.freeze(self.view(['/work/safe','/work/absolute','/work/escape','/work/loop']))
        self.assertEqual([Path(x['fixed_copy']).read_text() for x in r['materials']], ['A','A'])
        self.assertEqual(len(r['missing_materials']), 2)
        self.assertFalse(r['snapshot_complete'])

    def test_fifo_and_plain_source_dev_are_not_virtual_filesystems(self):
        (self.source/'dev').mkdir()
        (self.source/'dev'/'source.c').write_text('int x;')
        os.mkfifo(self.source/'fifo')
        r = self.freeze(self.view(['/work/dev/source.c','/work/fifo']))
        self.assertEqual(len(r['materials']),1)
        self.assertIn('special_node', str(r['missing_materials']))

    def test_ambiguous_roots_and_parent_traversal_are_rejected(self):
        (self.source/'a').write_text('A')
        view = self.view(['/work/a'])
        view.roots += (self.m.RootMapping('/work', str(self.source)),)
        r = self.freeze(view)
        self.assertFalse(r['snapshot_complete'])
        r = self.freeze(self.view(['/work/../secret']))
        self.assertFalse(r['snapshot_complete'])

    def test_freeze_exception_does_not_override_build_or_cleanup(self):
        seen=[]
        def broken():
            raise OSError('disk failure')
        result=self.m.preserve_outcome(lambda:7, broken, lambda:seen.append('cleanup'))
        self.assertEqual(result['outcome'],7)
        self.assertEqual(seen,['cleanup'])
        self.assertIn('OSError',result['freeze_error'])
        def build_error():
            raise RuntimeError('original build error')
        with self.assertRaisesRegex(RuntimeError,'original build error'):
            self.m.preserve_outcome(build_error, broken, lambda:seen.append('cleanup'))
        self.assertEqual(seen,['cleanup','cleanup'])

    def test_legacy_complete_dictionary_cannot_authorize_replay(self):
        self.assertFalse(self.m.replay_permitted({'schema_version':3,'complete':True,
            'snapshot_complete':True,'replay_context_complete':True}))

    def test_late_cancel_reports_actual_partial_bytes(self):
        (self.source/'large').write_bytes(b'x'*400000)
        calls=[]
        def cancel():
            calls.append(1)
            return len(calls)>=5
        r=self.freeze(self.view(['/work/large']),cancel=cancel)
        self.assertGreater(r['copied_bytes'],0)
        self.assertLess(r['copied_bytes'],400000)
        self.assertFalse(r['snapshot_complete'])
        self.assertFalse(r['cache_eligible'])

    def test_stopped_copy_inventories_partial_blob_and_unattempted_inputs(self):
        (self.source/'large').write_bytes(b'x'*400000)
        (self.source/'later').write_text('later')
        calls=[]
        def cancel():
            calls.append(1)
            return len(calls)>=5
        r=self.freeze(self.view(['/work/large','/work/later']),cancel=cancel)
        self.assertEqual({x['path'] for x in r['missing_materials']},{'/work/large','/work/later'})
        partial=next(x for x in r['missing_materials'] if x['path']=='/work/large')
        self.assertEqual(Path(partial['partial_copy']).stat().st_size,partial['partial_bytes'])
        self.assertEqual(r['status'],'partial')

    def test_real_virtual_and_device_nodes_are_explicit_gaps(self):
        roots=tuple(self.m.RootMapping(p,p) for p in ('/proc','/sys','/dev'))
        materials=tuple(self.m.Material(p,'input') for p in ('/proc/version','/sys/kernel/uevent_seqnum','/dev/null'))
        r=self.freeze(self.m.WorkspaceView(roots,materials,str(self.dest)))
        self.assertFalse(r['snapshot_complete'])
        self.assertEqual(len(r['missing_materials']),3)
        self.assertEqual(r['materials'],[])


class GuardRuntimeTests(unittest.TestCase):
    def setUp(self):
        name='tools.evident_eval.version_proof'
        self.assertIsNotNone(importlib.util.find_spec(name),'T4 multi-input proof interface is missing')
        self.v=__import__(name,fromlist=['VersionGuard'])
        self.m=__import__('tools.evident_eval.scene_freeze',fromlist=['WorkspaceView'])
        self.assertTrue(Path('/t4-alias').is_dir(),'actual RO fixture runtime is required, never skip')
        self.name='case-'+os.urandom(8).hex()
        self.alias=Path('/t4-alias')/self.name
        self.alias.mkdir()
        self.addCleanup(shutil.rmtree,self.alias,True)
        self.ro=Path('/t4-inputs')/self.name
        (self.alias/'a.o').write_bytes(b'AAA')
        (self.alias/'args.rsp').write_text(str(self.ro/'a.o'))
        self.materials=(self.m.Material(str(self.ro/'a.o'),'object'),
                        self.m.Material(str(self.ro/'args.rsp'),'response'))
        self.roots=(self.m.RootMapping('/t4-inputs','/t4-inputs'),)
        self.deadline=time.monotonic()+20
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def guard(self, **kw):
        return self.v.VersionGuard(self.materials,self.roots,command_ref='command-1',
            deadline=self.deadline,quota=1048576,cancel=lambda:False,
            response_relations={str(self.ro/'args.rsp'):[str(self.ro/'a.o')]},**kw)

    def freeze(self,g):
        return self.m.freeze_failure_scene({'build_request_id':'synthetic'},
            {'failure_id':'failure-1','context_id':'context-1','command_ref':'command-1'},
            self.m.WorkspaceView(self.roots,self.materials,self.temp.name,guard=g),
            deadline=self.deadline,quota=1048576,cancel=lambda:False)

    def ready(self):
        g=self.guard()
        self.addCleanup(g.close)
        g.mark_started('command-1')
        g.mark_failure('failure-1')
        return g

    def test_real_readonly_mapping_and_live_lease_confirm_each_input(self):
        old=signal.getsignal(signal.SIGIO)
        g=self.ready()
        r=self.freeze(g)
        self.assertTrue(r['snapshot_complete'],r)
        self.assertEqual([x['input_version_status'] for x in r['materials']],['confirmed','confirmed'],r)
        self.assertTrue(all(x['proof_refs'] and x['failure_event_ref']=='failure-1' for x in r['materials']))
        self.assertFalse(r['replay_context_complete'])
        g.close()
        self.assertEqual(signal.getsignal(signal.SIGIO),old)

    def test_real_alias_writer_breaks_all_leases_without_waiting_for_copy(self):
        g=self.ready()
        started=time.monotonic()
        p=subprocess.run([sys.executable,'-c','import pathlib,sys;pathlib.Path(sys.argv[1]).write_bytes(b"BBB")',
                          str(self.alias/'a.o')],timeout=4)
        self.assertEqual(p.returncode,0)
        self.assertLess(time.monotonic()-started,4)
        r=self.freeze(g)
        self.assertTrue(r['snapshot_complete'],r)
        self.assertFalse(r['cache_eligible'])
        self.assertTrue(all(x['input_version_status']!='confirmed' for x in r['materials']))

    def test_path_replace_delete_recreate_aba_and_response_change_are_sticky(self):
        for mode in ('replace','recreate','aba','response'):
            with self.subTest(mode=mode):
                g=self.ready()
                target=self.alias/('args.rsp' if mode=='response' else 'a.o')
                old=target.read_bytes()
                if mode in ('replace','response'):
                    other=target.with_suffix('.new');other.write_bytes(b'BBB');other.replace(target)
                elif mode=='recreate':
                    target.unlink();target.write_bytes(old)
                else:
                    backup=target.with_suffix('.backup');target.rename(backup)
                    target.write_bytes(b'BBB');target.unlink();backup.rename(target)
                r=self.freeze(g)
                self.assertTrue(r['snapshot_complete'],r)
                self.assertFalse(r['cache_eligible'])
                self.assertTrue(all(x['input_version_status']!='confirmed' for x in r['materials']),r)
                g.close()
                target.write_bytes(old)

    def test_existing_writer_and_mmap_refuse_acquisition(self):
        for kind in ('writer','mmap'):
            code='import sys,mmap;f=open(sys.argv[1],"r+b");'+('m=mmap.mmap(f.fileno(),0);' if kind=='mmap' else '')+'print("ready",flush=True);sys.stdin.readline()'
            p=subprocess.Popen([sys.executable,'-c',code,str(self.alias/'a.o')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
            try:
                self.assertEqual(p.stdout.readline().strip(),'ready')
                old=signal.getsignal(signal.SIGIO)
                with self.assertRaises((OSError,ValueError)): self.guard()
                self.assertEqual(signal.getsignal(signal.SIGIO),old)
            finally:
                p.communicate('\n',timeout=4)

    def test_nested_thread_and_foreign_handler_ownership(self):
        g=self.ready()
        with self.assertRaises(ValueError): self.guard()
        results=[]
        def attempt():
            try: self.guard()
            except Exception as e: results.append(type(e).__name__)
        thread=threading.Thread(target=attempt);thread.start();thread.join()
        self.assertEqual(results,['ValueError'])
        foreign=lambda signum,frame:None
        old=signal.signal(signal.SIGIO,foreign)
        try:
            r=self.freeze(g)
            self.assertFalse(r['cache_eligible'])
            self.assertTrue(all(x['input_version_status']!='confirmed' for x in r['materials']))
            g.close()
            self.assertIs(signal.getsignal(signal.SIGIO),foreign)
        finally:
            signal.signal(signal.SIGIO,signal.SIG_DFL)

    def test_no_start_or_missing_failure_cannot_retroactively_confirm(self):
        g=self.guard()
        self.addCleanup(g.close)
        r=self.freeze(g)
        self.assertTrue(all(x['input_version_status']=='unconfirmed' for x in r['materials']))
        with self.assertRaises(ValueError): g.mark_failure('failure-1')

    def test_writable_runtime_root_is_not_eligible(self):
        roots=(self.m.RootMapping('/t4-alias','/t4-alias'),)
        with self.assertRaisesRegex(ValueError,'readonly'):
            self.v.VersionGuard((self.m.Material(str(self.alias/'a.o'),'object'),),roots,
                command_ref='c',deadline=self.deadline,quota=1048576,cancel=lambda:False)

    def test_lost_notification_fd_is_not_confirmed(self):
        g=self.ready()
        os.close(g.notify)
        g.notify=-1
        r=self.freeze(g)
        self.assertTrue(r['snapshot_complete'],r)
        self.assertTrue(all(x['input_version_status']!='confirmed' for x in r['materials']))

    def test_basic_or_caller_context_cannot_mint_replay_permission(self):
        g=self.ready()
        class CallerContext:
            def validate_scene(self,receipt): return []
            def as_record(self): return {'complete':True,'source':'basic-descendant'}
        r=self.m.freeze_failure_scene({'build_request_id':'synth'},
            {'failure_id':'failure-1','context_id':'context-1','command_ref':'command-1'},
            self.m.WorkspaceView(self.roots,self.materials,self.temp.name,guard=g,launch=CallerContext()),
            deadline=self.deadline,quota=1048576,cancel=lambda:False)
        self.assertFalse(r['replay_context_complete'])
        self.assertFalse(self.m.replay_permitted(r))

    def test_real_notification_overflow_or_bounded_drain_never_confirms(self):
        g=self.ready()
        limit=int(Path('/proc/sys/fs/inotify/max_queued_events').read_text())
        self.assertLessEqual(limit,65536,'runtime overflow fixture must remain bounded')
        for n in range(limit//2+2):
            path=self.alias/'unrelated'
            path.touch();path.unlink()
        r=self.freeze(g)
        self.assertTrue(r['snapshot_complete'],r)
        self.assertTrue(all(x['input_version_status']!='confirmed' for x in r['materials']),r)

    def test_full_symlink_hop_aba_invalidates_shared_resolution_primitive(self):
        (self.alias/'hop1').symlink_to('hop2')
        (self.alias/'hop2').symlink_to('a.o')
        self.materials=(self.m.Material(str(self.ro/'hop1'),'object'),)
        g=self.v.VersionGuard(self.materials,self.roots,command_ref='command-1',
            deadline=self.deadline,quota=1048576,cancel=lambda:False)
        self.addCleanup(g.close)
        g.mark_started('command-1');g.mark_failure('failure-1')
        (self.alias/'hop2').rename(self.alias/'saved')
        (self.alias/'hop2').symlink_to('args.rsp')
        (self.alias/'hop2').unlink();(self.alias/'saved').rename(self.alias/'hop2')
        r=self.freeze(g)
        self.assertFalse(r['cache_eligible'])
        self.assertTrue(all(x['input_version_status']!='confirmed' for x in r['materials']))

    def test_required_absence_creation_and_removal_is_observed(self):
        g=self.guard()
        self.addCleanup(g.close)
        self.assertTrue(hasattr(g,'require_absent'),'missing bounded absence observation')
        g.require_absent(str(self.ro/'optional-loader-config'))
        g.mark_started('command-1');g.mark_failure('failure-1')
        (self.alias/'optional-loader-config').write_text('injected')
        (self.alias/'optional-loader-config').unlink()
        r=self.freeze(g)
        self.assertTrue(r['snapshot_complete'],r)
        self.assertTrue(all(x['input_version_status']!='confirmed' for x in r['materials']))

    def test_inplace_write_then_restore_bytes_and_mtime_stays_unconfirmed(self):
        g=self.ready()
        code='import pathlib,os,sys;p=pathlib.Path(sys.argv[1]);s=p.stat();a=p.read_bytes();p.write_bytes(b"BBB");p.write_bytes(a);os.utime(p,ns=(s.st_atime_ns,s.st_mtime_ns))'
        p=subprocess.run([sys.executable,'-c',code,str(self.alias/'a.o')],timeout=4)
        self.assertEqual(p.returncode,0)
        r=self.freeze(g)
        self.assertTrue(r['snapshot_complete'],r)
        self.assertEqual(r['materials'][0]['sha256'],hashlib.sha256(b'AAA').hexdigest())
        self.assertNotEqual(r['materials'][0]['input_version_status'],'confirmed')

    def test_deleted_guarded_input_preserves_available_failure_provenance(self):
        g=self.ready()
        (self.alias/'a.o').unlink()
        r=self.freeze(g)
        self.assertFalse(r['snapshot_complete'])
        missing=next(x for x in r['missing_materials'] if x['path']==str(self.ro/'a.o'))
        self.assertEqual(missing.get('initial_version_proof',{}).get('initial_sha256'),hashlib.sha256(b'AAA').hexdigest())
        self.assertEqual(missing['initial_version_proof']['failure_event_ref'],'failure-1')


class DirectContractTests(unittest.TestCase):
    def test_direct_context_requires_pinned_registered_runtime_contract(self):
        from tools.evident_eval import version_proof as v
        self.assertTrue(hasattr(v,'load_trusted_contracts'),'missing pinned contract registry')
        with self.assertRaises(ValueError):
            v.run_guarded_direct({}, None, failure_ref='f',deadline=time.monotonic()+1,cancel=lambda:False)
        pin=Path(__file__).parent/'fixtures'/'scene_version_pins.json'
        with self.assertRaises(ValueError):
            v.load_trusted_contracts(pin,'0'*64)
        registry=v.load_trusted_contracts(pin,hashlib.sha256(pin.read_bytes()).hexdigest())
        with self.assertRaises(KeyError): registry.select('arbitrary-build')


class DirectRuntimeTests(unittest.TestCase):
    def contract_setup(self,mode):
        from tools.evident_eval import version_proof as v
        from tools.evident_eval import scene_freeze as m
        pin=Path(__file__).parent/'fixtures'/'scene_version_pins.json'
        contract=v.load_trusted_contracts(pin,hashlib.sha256(pin.read_bytes()).hexdigest()).select(mode)
        materials=tuple(m.Material(p,r['role']) for p,r in contract.required.items())
        roots=(m.RootMapping('/input','/input'),)
        if mode=='link-rsp': roots+=(m.RootMapping('/compiler','/compiler'),)
        return v,m,contract,materials,roots

    def test_required_flags_cannot_downgrade_guard_launch(self):
        v,m,contract,materials,roots=self.contract_setup('static-crash')
        for flag in (False,0,'false',None):
            with self.subTest(flag=repr(flag)):
                deadline=time.monotonic()+30
                changed=tuple(m.Material(x.path,x.role,flag) for x in materials)
                with self.assertRaisesRegex(ValueError,'required'):
                    with v.VersionGuard(changed,roots,command_ref='required-flag',deadline=deadline,
                        quota=16*1024**2,cancel=lambda:False) as guard:
                        v.run_guarded_direct(contract,guard,failure_ref='f',deadline=deadline,cancel=lambda:False)

    def test_real_launch_aba_optional_freeze_retains_without_replay(self):
        v,m,contract,materials,roots=self.contract_setup('static-crash')
        deadline=time.monotonic()+30
        with v.VersionGuard(materials,roots,command_ref='aba-optional',deadline=deadline,
            quota=16*1024**2,cancel=lambda:False) as guard:
            launch=v.run_guarded_direct(contract,guard,failure_ref='aba-failure',deadline=deadline,cancel=lambda:False)
            self.assertEqual(launch.returncode,-11)
            source=Path('/input-alias/crash.c');backup=source.with_suffix('.saved')
            before=hashlib.sha256(source.read_bytes()).hexdigest()
            # Rename avoids blocking on our lease; restored inode AND bytes do not erase inotify history.
            source.rename(backup)
            try: source.write_bytes(b'changed source, never executed\n')
            finally:
                source.unlink();backup.rename(source)
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(),before)
            self.assertNotEqual(guard.check()['status'],'valid')
            for flag in (False,0,'false',None):
                with self.subTest(flag=repr(flag)),tempfile.TemporaryDirectory() as temp:
                    changed=tuple(m.Material(x.path,x.role,flag) for x in materials)
                    receipt=m.freeze_failure_scene({'build_request_id':'synth'},
                        dict(failure_id='aba-failure',context_id=launch.context_id,command_ref='aba-optional'),
                        m.WorkspaceView(roots,changed,temp,guard=guard,launch=launch),
                        deadline=deadline,quota=16*1024**2,cancel=lambda:False)
                    self.assertTrue(receipt['snapshot_complete'],receipt)
                    self.assertEqual(receipt['status'],'retained')
                    self.assertTrue(all(x['input_version_status']!='confirmed' for x in receipt['materials']))
                    self.assertFalse(receipt['replay_context_complete'],receipt)
                    self.assertFalse(receipt['cache_eligible'])
                    self.assertFalse(m.replay_permitted(receipt))
                    self.assertFalse(m.replay_permitted(receipt,contract=contract))
                    # Even a consumer presented with self-declared completeness
                    # must independently require the pinned contract's versions.
                    receipt['replay_context_complete']=receipt['cache_eligible']=True
                    receipt['missing_context']=[]
                    self.assertFalse(m.replay_permitted(receipt,contract=contract))

    def test_freeze_contract_rejects_changed_roles_and_optional_required(self):
        v,m,contract,materials,roots=self.contract_setup('static-crash')
        deadline=time.monotonic()+30
        with v.VersionGuard(materials,roots,command_ref='freeze-flags',deadline=deadline,
            quota=16*1024**2,cancel=lambda:False) as guard:
            launch=v.run_guarded_direct(contract,guard,failure_ref='f',deadline=deadline,cancel=lambda:False)
            for flag,role in [(False,None),(0,None),('false',None),(None,None),(True,'data')]:
                with self.subTest(flag=repr(flag),role=role),tempfile.TemporaryDirectory() as temp:
                    changed=tuple(m.Material(x.path,role or x.role,flag) for x in materials)
                    receipt=m.freeze_failure_scene({},dict(failure_id='f',context_id=launch.context_id,command_ref='freeze-flags'),
                        m.WorkspaceView(roots,changed,temp,guard=guard,launch=launch),
                        deadline=deadline,quota=16*1024**2,cancel=lambda:False)
                    self.assertTrue(receipt['snapshot_complete'],receipt)
                    self.assertFalse(receipt['replay_context_complete'],receipt)
                    self.assertFalse(receipt['cache_eligible'])

    def test_prior_library_candidate_alias_creation_and_aba_invalidate(self):
        v,m,contract,materials,roots=self.contract_setup('link-rsp')
        candidate=Path('/compiler/lib/x86_64-linux-gnu/libctf.so.0')
        alias=Path('/compiler-alias/lib/x86_64-linux-gnu/libctf.so.0')
        original=Path('/compiler/usr/lib/x86_64-linux-gnu/libctf.so.0')
        for restore in (False,True):
            with self.subTest(restore=restore):
                self.assertFalse(candidate.exists())
                deadline=time.monotonic()+30
                with v.VersionGuard(materials,roots,command_ref='absence-alias',deadline=deadline,
                    quota=16*1024**2,cancel=lambda:False,response_relations=contract.response_relations) as guard:
                    v._validate_contract(contract,guard)
                    guard.mark_started('absence-alias')  # no executable is launched in this resolution-only negative
                    try:
                        alias.write_bytes(b'not an ELF; resolution-only fixture, never executed\n')
                        self.assertEqual(next(p for p in (candidate,original) if p.exists()),candidate)
                        if restore: alias.unlink()
                        self.assertNotEqual(guard.check()['status'],'valid')
                        self.assertIn(str(candidate),guard.absences)
                        guard.mark_failure('absence-failure')
                        with tempfile.TemporaryDirectory() as temp:
                            receipt=m.freeze_failure_scene({},dict(failure_id='absence-failure',command_ref='absence-alias'),
                                m.WorkspaceView(roots,materials,temp,guard=guard),deadline=deadline,
                                quota=16*1024**2,cancel=lambda:False)
                            self.assertTrue(receipt['snapshot_complete'],receipt)
                            self.assertTrue(all(x['input_version_status']!='confirmed' for x in receipt['materials']))
                            self.assertFalse(receipt['replay_context_complete'])
                            self.assertFalse(receipt['cache_eligible'])
                    finally: alias.unlink(missing_ok=True)

    def test_prior_library_absence_budget_refuses_before_launch(self):
        v,m,contract,materials,roots=self.contract_setup('link-rsp')
        deadline=time.monotonic()+30
        with v.VersionGuard(materials,roots,command_ref='absence-budget',deadline=deadline,
            quota=16*1024**2,cancel=lambda:False,response_relations=contract.response_relations) as guard:
            for index in range(15): guard.require_absent('/t4-inputs/missing-library-'+str(index))
            with self.assertRaisesRegex(ValueError,'absence'):
                v._validate_contract(contract,guard)
            self.assertIsNone(guard.started)

    def test_hidden_system_preload_file_refuses_link_contract(self):
        from tools.evident_eval import version_proof as v
        from tools.evident_eval import scene_freeze as m
        pin=Path(__file__).parent/'fixtures'/'scene_version_pins.json'
        registry=v.load_trusted_contracts(pin,hashlib.sha256(pin.read_bytes()).hexdigest())
        contract=registry.select('link-rsp')
        materials=tuple(m.Material(p,r['role']) for p,r in contract.required.items())
        deadline=time.monotonic()+30
        with v.VersionGuard(materials,(m.RootMapping('/input','/input'),m.RootMapping('/compiler','/compiler')),
            command_ref='hidden-preload',deadline=deadline,quota=16*1024**2,cancel=lambda:False,
            response_relations=contract.response_relations) as guard:
            preload=Path('/etc/ld.so.preload')
            self.assertFalse(preload.exists(),'disposable container must initially have no preload file')
            try:
                preload.write_text('')
                with self.assertRaisesRegex(ValueError,'preload|absence'):
                    v.run_guarded_direct(contract,guard,failure_ref='f',deadline=deadline,cancel=lambda:False)
            finally:
                preload.unlink()

    def test_actual_static_crash_and_link_failures_have_separate_context_proof(self):
        from tools.evident_eval import version_proof as v
        from tools.evident_eval import scene_freeze as m
        self.assertTrue(hasattr(v,'run_guarded_direct'),'missing controlled direct launcher')
        pin=Path(__file__).parent/'fixtures'/'scene_version_pins.json'
        registry=v.load_trusted_contracts(pin,hashlib.sha256(pin.read_bytes()).hexdigest())
        for mode,code in [('static-crash',-11),('link-rsp',1)]:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                contract=registry.select(mode)
                materials=tuple(m.Material(p,r['role']) for p,r in contract.required.items())
                roots=(m.RootMapping('/input','/input'),)
                if mode=='link-rsp': roots+=(m.RootMapping('/compiler','/compiler'),)
                deadline=time.monotonic()+30
                with v.VersionGuard(materials,roots,command_ref=mode,deadline=deadline,quota=16*1024**2,
                       cancel=lambda:False,response_relations=contract.response_relations) as guard:
                    launch=v.run_guarded_direct(contract,guard,failure_ref='failure-'+mode,deadline=deadline,cancel=lambda:False)
                    self.assertEqual(launch.returncode,code)
                    receipt=m.freeze_failure_scene({'build_request_id':'synth'},
                        dict(failure_id='failure-'+mode,context_id=launch.context_id,command_ref=mode),
                        m.WorkspaceView(roots,materials,temp,guard=guard,launch=launch),
                        deadline=deadline,quota=16*1024**2,cancel=lambda:False)
                    self.assertTrue(receipt['snapshot_complete'],receipt)
                    self.assertTrue(receipt['replay_context_complete'],receipt)
                    self.assertFalse(m.replay_permitted(receipt))
                    self.assertFalse(m.replay_permitted(receipt,contract={}))
                    self.assertTrue(m.replay_permitted(receipt,contract=contract))
                    self.assertFalse(m.replay_permitted(dict(receipt,schema_version=3),contract=contract))
                    for flag in (False,0,'false',None):
                        with self.subTest(consumer_required=repr(flag)):
                            changed=json.loads(json.dumps(receipt))
                            changed['materials'][0]['required']=flag
                            self.assertFalse(m.replay_permitted(changed,contract=contract))
                    changed=json.loads(json.dumps(receipt))
                    changed['materials'][0]['role']='data'
                    self.assertFalse(m.replay_permitted(changed,contract=contract))
                    self.assertEqual(set(x['path'] for x in receipt['materials']),set(contract.required))


class RuntimeSuiteBridge(unittest.TestCase):
    def test_pinned_runtime_suite(self):
        """Native discovery runs the real RO/lease suite, never an unavailable skip."""
        root=Path(__file__).resolve().parents[3]
        fixture=root/'tools/evident_eval/tests/fixtures/scene_version_pins.json'
        pins=json.loads(fixture.read_text())
        files=['tools/evident_eval/build_evidence.py','tools/evident_eval/version_proof.py',
               'tools/evident_eval/scene_freeze.py','tools/evident_eval/tests/test_scene_freeze_lifecycle.py',
               'tools/evident_eval/tests/fixtures/scene_version_pins.json']
        before={n:hashlib.sha256((root/n).read_bytes()).hexdigest() for n in files}
        name='evident-t4-suite-'+uuid.uuid4().hex[:12]
        host='unix:///run/buildbench-official10/docker.sock'
        with tempfile.TemporaryDirectory(prefix='evident-t4-suite-') as temp:
            base=Path(temp);(base/'inputs').mkdir();(base/'output').mkdir()
            inp,compiler=prepare_runtime_clones(base,pins)
            cmd=['docker','-H',host,'run','--rm','--name',name,'--pull=never','--network','none',
                '--platform','linux/arm64','--privileged','--cpus','2','--memory','1g',
                '--env','EVIDENT_T4_RUNTIME=1','--mount',f'type=bind,src={root},dst=/code,readonly',
                '--mount',f'type=bind,src={base}/inputs,dst=/t4-inputs,readonly',
                '--mount',f'type=bind,src={base}/inputs,dst=/t4-alias',
                '--mount',f'type=bind,src={inp},dst=/input,readonly',
                '--mount',f'type=bind,src={inp},dst=/input-alias',
                '--mount',f'type=bind,src={compiler},dst=/compiler,readonly',
                '--mount',f'type=bind,src={compiler},dst=/compiler-alias',
                '--mount',f'type=bind,src={base}/output,dst=/output',
                '--workdir','/code','--entrypoint','/usr/bin/python3',
                'sha256:593013328b8b8bfb1a399da4b1b0b68ad979fd289fe3373575cc578e06c9b641',
                '-B','-m','unittest','tools.evident_eval.tests.test_scene_freeze_lifecycle','-v']
            try:
                p=subprocess.run(cmd,capture_output=True,text=True,timeout=180)
            finally:
                cleanup=subprocess.run(['docker','-H',host,'rm','-f',name],capture_output=True,text=True,timeout=15)
            after={n:hashlib.sha256((root/n).read_bytes()).hexdigest() for n in files}
            log=p.stdout+'\n'+p.stderr
            print('\nT4 actual runtime child assertions:\n'+log,file=sys.stderr)
            if os.environ.get('EVIDENT_ACCEPTANCE_DIR'):
                out=Path(os.environ['EVIDENT_ACCEPTANCE_DIR']);out.mkdir(parents=True,exist_ok=True)
                (out/(name+'.log')).write_text(log)
                (out/(name+'.json')).write_text(json.dumps(dict(command=cmd,returncode=p.returncode,
                    source_before=before,source_after=after,cleanup_returncode=cleanup.returncode),indent=2))
            self.assertEqual(p.returncode,0,log)
            self.assertEqual(before,after)
            self.assertIn('Ran ',log)
            self.assertNotIn('skipped=',log)


def load_tests(loader,standard_tests,pattern):
    if os.environ.get('EVIDENT_T4_RUNTIME')=='1':
        classes=(SceneFreezeTests,DirectContractTests,GuardRuntimeTests,DirectRuntimeTests)
    else:
        classes=(SceneFreezeTests,DirectContractTests,RuntimeSuiteBridge)
    return unittest.TestSuite(loader.loadTestsFromTestCase(cls) for cls in classes)


if __name__ == '__main__':
    unittest.main()
