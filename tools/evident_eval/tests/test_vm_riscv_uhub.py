"""Offline contracts: no Docker, SSH, package build or model execution."""
import copy
import ast
import hashlib
import importlib
import importlib.util
import json
import inspect
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


class UhubRouteTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.vm_riscv_uhub'),
            'the exact-image uhub route must have its own production entry')
        return importlib.import_module('tools.evident_eval.vm_riscv_uhub')

    def temporary(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        return Path(folder.name)

    def test_image_uses_manifest_identity_not_config_digest(self):
        m=self.module()
        image={'Id':m.IMAGE,'Descriptor':{'digest':m.IMAGE},'Architecture':'riscv64','Os':'linux',
            'RootFS':{'Layers':list(m.DIFF_IDS)},'Config':{'Env':['PATH=/usr/bin:/bin'],
                'Entrypoint':['/bin/sh'],'Cmd':['-c','apt-get install something']}}
        self.assertEqual(m.verify_image(image)['image_id'],m.IMAGE)
        for key,value in [('Id','sha256:64b3fe8d76195c8264255c7f7b2064d669e88f00f5814d7137addc6649054dad'),
                          ('Architecture','amd64')]:
            bad=copy.deepcopy(image);bad[key]=value
            with self.assertRaises(ValueError):m.verify_image(bad)
        for env in ['DEB_BUILD_OPTIONS=nocheck','DEB_BUILD_PROFILES=nocheck','QEMU_CPU=max','LD_PRELOAD=/evil.so']:
            bad=copy.deepcopy(image);bad['Config']['Env'].append(env)
            with self.subTest(env=env),self.assertRaises(ValueError):m.verify_image(bad)

    def test_docker_build_adapter_preserves_recipe_and_fixes_cpu_boundaries(self):
        m=self.module();script='DEB_BUILD_OPTIONS=parallel=2 dpkg-buildpackage -b -uc -us'
        argv=['docker','run','--pull','never','--network','none','--rm','--name','owned',
            '--platform','linux/riscv64','--cpus','2','--memory','4g','--pids-limit','1024',
            '--entrypoint','/usr/bin/env',m.IMAGE,'timeout','1800','sh','-c',script]
        adapted=m.adapt_build_command(argv,'owned','token')
        self.assertEqual(adapted[-1],script)
        self.assertIn('QEMU_CPU=rv64',adapted)
        self.assertIn('DEB_BUILD_PROFILES=',adapted)
        self.assertIn('evident.uhub.owner=token',adapted)
        self.assertEqual(adapted[adapted.index(m.IMAGE)+1:],argv[argv.index(m.IMAGE)+1:])
        for before,after in [('none','host'),('1800','3600'),('owned','foreign'),('linux/riscv64','linux/amd64')]:
            bad=[after if x==before else x for x in argv]
            with self.assertRaises(ValueError):m.adapt_build_command(bad,'owned','token')
        with self.assertRaises(ValueError):m.adapt_build_command(argv[:-1]+[script+' nocheck'],'owned','token')

    def test_source_files_and_dsc_checksums_cannot_be_substituted(self):
        m=self.module();root=self.temporary();archive=root/'uhub.tar.xz';archive.write_bytes(b'fixture')
        checksum=hashlib.sha256(b'fixture').hexdigest();dsc=root/'uhub.dsc'
        dsc.write_text('Source: uhub\nVersion: 0.4.1-3.2build2\nChecksums-Sha256:\n '+checksum+' 7 uhub.tar.xz\n')
        manifest={'schema':'evident-uhub-source-v1','case_id':m.CASE,'role':'candidate','dsc':str(dsc),
                  'tree_sha256':'a'*64,'files':[dict(name=p.name,bytes=p.stat().st_size,sha256=m.sha(p)) for p in [dsc,archive]]}
        self.assertEqual(m.verify_source(manifest,'candidate')['dsc_sha256'],m.sha(dsc))
        archive.write_bytes(b'changed')
        with self.assertRaises(ValueError):m.verify_source(manifest,'candidate')
        with self.assertRaises(ValueError):m.verify_source(manifest,'original')

    def test_clearsigned_original_descriptor_is_parsed_without_changing_frozen_bytes(self):
        m=self.module();root=self.temporary();attachment=root/'uhub.tar.xz';attachment.write_bytes(b'fixture')
        dsc=root/'uhub.dsc';body='Format: 3.0 (quilt)\nSource: uhub\nVersion: 0.4.1-3.2build2\nChecksums-Sha256:\n '+m.sha(attachment)+' 7 uhub.tar.xz\n'
        signed='-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA512\n\n'+body+'-----BEGIN PGP SIGNATURE-----\n\nfixture\n-----END PGP SIGNATURE-----\n'
        dsc.write_text(signed)
        manifest={'schema':'evident-uhub-source-v1','case_id':m.CASE,'role':'original','dsc':str(dsc),
                  'tree_sha256':'a'*64,'files':[dict(name=p.name,bytes=p.stat().st_size,sha256=m.sha(p)) for p in [dsc,attachment]]}
        before=dsc.read_bytes()
        try:verified=m.verify_source(manifest,'original')
        except ValueError as error:self.fail('valid frozen clearsigned DSC must be accepted: '+str(error))
        self.assertEqual(verified['dsc_sha256'],hashlib.sha256(before).hexdigest())
        self.assertEqual(dsc.read_bytes(),before)
        for duplicate in ['Source: other\n','Checksums-Sha256:\n '+m.sha(attachment)+' 7 uhub.tar.xz\n']:
            dsc.write_text(signed.replace('-----BEGIN PGP SIGNATURE-----',duplicate+'-----BEGIN PGP SIGNATURE-----'))
            manifest['files'][0].update(bytes=dsc.stat().st_size,sha256=m.sha(dsc))
            with self.subTest(duplicate=duplicate),self.assertRaises(ValueError):m.verify_source(manifest,'original')

    def test_once_claim_survives_failure_and_blocks_different_output(self):
        m=self.module();root=self.temporary()
        first=m.claim_once(root,'candidate','a'*64,'b'*64,root/'first')
        self.assertEqual(first['role'],'candidate')
        with self.assertRaises(FileExistsError):m.claim_once(root,'candidate','a'*64,'b'*64,root/'other')
        self.assertEqual(m.claim_once(root,'original','a'*64,'c'*64,root/'original')['role'],'original')

    def test_new_candidate_requires_exact_host_frozen_manifest_but_original_stays_pinned(self):
        m=self.module();root=self.temporary();attachment=root/'uhub.tar.xz';attachment.write_bytes(b'new-source')
        dsc=root/'uhub.dsc';dsc.write_text('Source: uhub\nVersion: '+m.VERSION+'\nChecksums-Sha256:\n '+m.sha(attachment)+' 10 uhub.tar.xz\n')
        manifest=dict(schema='evident-uhub-source-v1',case_id=m.CASE,role='candidate',dsc=str(dsc),
            tree_sha256='f'*64,files=[dict(name=p.name,bytes=p.stat().st_size,sha256=m.sha(p)) for p in (dsc,attachment)])
        path=root/'manifest.json';m.save(path,manifest)
        config={'source_manifest_sha256':{'candidate':'a'*64}}
        with self.assertRaisesRegex(ValueError,'source_manifest_changed'):m.verify_frozen_source(config,path,'candidate')
        config['source_manifest_sha256']['candidate']=m.sha(path)
        digest,parsed,source,kind=m.verify_frozen_source(config,path,'candidate')
        self.assertEqual(kind,'host_frozen_candidate');self.assertEqual(digest,m.sha(path))
        self.assertEqual(parsed,manifest);self.assertEqual(source['dsc_sha256'],m.sha(dsc))
        manifest['role']='original';m.save(path,manifest)
        config['source_manifest_sha256']['original']=m.sha(path)
        with self.assertRaisesRegex(ValueError,'historical_source_changed'):m.verify_frozen_source(config,path,'original')
        manifest['role']='candidate';manifest['tree_sha256']='e'*64;m.save(path,manifest)
        with self.assertRaisesRegex(ValueError,'source_manifest_changed'):m.verify_frozen_source(config,path,'candidate')

    def test_historical_original_and_candidate_remain_admissible_when_frozen(self):
        m=self.module();root=self.temporary();path=root/'manifest.json'
        for role,kind in [('original','historical_original'),('candidate','historical_calibration')]:
            m.save(path,dict(role=role))
            config={'source_manifest_sha256':{role:m.sha(path)}}
            source=dict(dsc_sha256=m.SOURCES[role][0],tree_sha256=m.SOURCES[role][1])
            with patch.object(m,'verify_source',return_value=source):
                self.assertEqual(m.verify_frozen_source(config,path,role)[3],kind)

    def test_real_historical_source_bytes_pass_new_frozen_admission(self):
        m=self.module();root=self.temporary()
        staging=Path('D:/竞赛/build-bench/测试结果/riscv-uhub-runner-20261025T133300Z/receipts/uhub-material-staging.json')
        if not staging.exists():self.skipTest('historical source fixtures unavailable')
        rows=m.read(staging)['source']
        for role,kind in [('original','historical_original'),('candidate','historical_calibration')]:
            files=rows[role];dsc=next(r['local_path'] for r in files if r['name'].endswith('.dsc'))
            manifest=dict(schema='evident-uhub-source-v1',case_id=m.CASE,role=role,dsc=dsc,
                tree_sha256=m.SOURCES[role][1],files=[{k:r[k] for k in ('name','bytes','sha256')} for r in files])
            path=root/(role+'.json');m.save(path,manifest)
            config={'source_manifest_sha256':{role:m.sha(path)}}
            self.assertEqual(m.verify_frozen_source(config,path,role)[3],kind)
            self.assertTrue(all(m.sha(r['local_path'])==r['sha256'] for r in files))

    def test_packages_require_exact_bytes_and_all_228_rows(self):
        m=self.module();payload=b'x\t1\triscv64\tinstalled\n'*228
        self.assertEqual(m.verify_packages(payload,hashlib.sha256(payload).hexdigest()),228)
        with self.assertRaises(ValueError):m.verify_packages(payload+b'\n',hashlib.sha256(payload).hexdigest())
        small=b'x\t1\triscv64\tinstalled\n'
        with self.assertRaises(ValueError):m.verify_packages(small,hashlib.sha256(small).hexdigest())

    def test_unknown_phase_failure_is_not_actionable_source_feedback(self):
        m=self.module()
        self.assertEqual(m.classify_result({'status':'build_failed','exit_code':2},'build',"error: expected ')' before CPUINFO")['status'],'build_failed')
        self.assertFalse(m.classify_result({'status':'build_failed','exit_code':2},'build','qemu: uncaught target signal')['actionable'])
        self.assertFalse(m.classify_result({'status':'build_failed','exit_code':2},'dependencies','error: anything')['actionable'])

    def test_frozen_legacy_namespace_does_not_reuse_current_validator(self):
        m=self.module();root=self.temporary();folder=root/'tools/evident_eval';folder.mkdir(parents=True)
        (folder/'__init__.py').write_text('')
        (folder/'validator.py').write_text('MARKER="isolated"\n')
        with patch.object(m,'verify_backend',return_value=[]):
            module=m.load_backend(root,[])
        self.assertEqual(module.MARKER,'isolated')
        self.assertNotEqual(module.__name__,'tools.evident_eval.validator')

    def test_native_entry_refuses_windows_before_external_processes(self):
        m=self.module()
        with patch.object(m.sys,'platform','win32'),patch.object(subprocess,'Popen',side_effect=AssertionError('no process')):
            with self.assertRaises(ValueError):m.native_run('missing','missing','candidate','missing')

    def test_runtime_timeout_kills_entire_owned_process_group_and_records_timeout(self):
        m=self.module();root=self.temporary();runtime=m.NativeRuntime(root,'token')
        class Process:
            pid=123456;returncode=None
            def __enter__(self):return self
            def __exit__(self,*args):return False
            def kill(self):self.returncode=-9
            def poll(self):return self.returncode
            def communicate(self,input=None,timeout=None):
                if self.returncode is None:raise subprocess.TimeoutExpired(['fixture'],timeout)
                return b'',b''
            def wait(self,timeout=None):self.returncode=-9;return -9
        process=Process()
        with patch.object(m.subprocess,'Popen',return_value=process), \
             patch.object(m.os,'killpg',create=True) as killed:
            with self.assertRaises(subprocess.TimeoutExpired):runtime.run(['fixture'],timeout=0.01)
        self.assertIn(unittest.mock.call(123456,9),killed.call_args_list)
        self.assertTrue(json.loads((root/'commands.json').read_text())[-1]['timed_out'])

    def test_runtime_interruption_also_terminates_owned_group(self):
        m=self.module();root=self.temporary();runtime=m.NativeRuntime(root,'token')
        class Process:
            pid=123457;returncode=None
            def __enter__(self):return self
            def __exit__(self,*args):return False
            def kill(self):self.returncode=-9
            def communicate(self,input=None,timeout=None):raise InterruptedError('fixture signal')
            def wait(self,timeout=None):self.returncode=-9;return -9
        with patch.object(m.subprocess,'Popen',return_value=Process()), \
             patch.object(m.os,'killpg',create=True) as killed:
            with self.assertRaises(InterruptedError):runtime.run(['fixture'],timeout=1)
        self.assertIn(unittest.mock.call(123457,9),killed.call_args_list)

    def test_cleanup_accepts_exact_lowercase_absence_only_with_live_expected_engine(self):
        m=self.module();runtime=m.NativeRuntime(self.temporary(),'token');runtime.owned={'owned'}
        def execute(args,**kwargs):
            if args==['docker','inspect','owned']:
                return subprocess.CompletedProcess(args,1,b'[]\n',b'error: no such object: owned\n')
            if args==['docker','info','--format','{{.ID}}']:
                return subprocess.CompletedProcess(args,0,(m.ENGINE+'\n').encode(),b'')
            self.fail('unexpected mutation: '+str(args))
        with patch.object(runtime,'run',side_effect=execute):
            self.assertEqual(runtime.cleanup(),[dict(name='owned',absent=True)])
        for stderr in [b'Cannot connect to daemon',b'error: no such image: owned',
                       b'error: no such object: foreign',b'error: no such object: owned\npermission denied']:
            with patch.object(runtime,'run',return_value=subprocess.CompletedProcess([],1,b'[]\n',stderr)):
                with self.assertRaises(ValueError):runtime.cleanup()
        with patch.object(runtime,'run',side_effect=[subprocess.CompletedProcess([],1,b'[]\n',b'Error: No such container: owned\n'),
                subprocess.CompletedProcess([],0,b'foreign-engine\n',b'')]):
            with self.assertRaises(ValueError):runtime.cleanup()

    def test_reconciliation_accepts_only_completed_original_with_cleanup_only_failure(self):
        m=self.module();source={'dsc_sha256':m.SOURCES['original'][0],
            'tree_sha256':m.SOURCES['original'][1]}
        feedback=dict(status='build_failed',exit_code=2,candidate_hash=source['tree_sha256'],
            image=m.IMAGE,verification_error=None,artifacts=[])
        receipt=dict(schema='evident-uhub-native-receipt-v1',case_id=m.CASE,role='original',
            status='environment_error',finalization_error='ValueError: uhub_container_cleanup_unknown',
            source_tree_unchanged=True,feedback=feedback,build_exit_code=2,phase='build',
            classification=dict(status='build_failed',phase='build',actionable=True),
            candidate_hash=source['tree_sha256'],dsc_sha256=source['dsc_sha256'],source=source,
            Agent_started=False,model_calls=0,maximum_attempts=1,official_environment=False,
            operator={'sha256':'362bda6942d5d694d520eb8c9ef3ade415d3e010c21603fb41f7586c3e8ee3c6'})
        log="error: expected ')' before 'CPUINFO'"
        self.assertEqual(m.verify_original_postflight(receipt,source,log)['status'],'build_failed')
        for key,value in [('role','candidate'),('source_tree_unchanged',False),('error','failure'),
                          ('finalization_error','ValueError: other'),('build_exit_code',0),('model_calls',1)]:
            bad=copy.deepcopy(receipt);bad[key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):m.verify_original_postflight(bad,source,log)
        with self.assertRaises(ValueError):m.verify_original_postflight(receipt,source,'qemu: error: CPUINFO')

    def test_reconciliation_is_native_only_and_contains_no_build_or_cleanup_call(self):
        m=self.module()
        with patch.object(m.sys,'platform','win32'),patch.object(subprocess,'Popen',side_effect=AssertionError('no process')):
            with self.assertRaises(ValueError):m.reconcile_original_postflight('missing','missing','missing','missing')
        calls=[n for n in ast.walk(ast.parse(inspect.getsource(m.reconcile_original_postflight))) if isinstance(n,ast.Call)]
        names={n.func.id if isinstance(n.func,ast.Name) else n.func.attr if isinstance(n.func,ast.Attribute) else '' for n in calls}
        self.assertFalse(names & {'native_run','claim_once','Controller','do_build','cleanup','copytree','unlink','rmtree'})
        direct_runs=[ast.literal_eval(n.args[0]) for n in calls if isinstance(n.func,ast.Attribute) and
            n.func.attr=='run' and isinstance(n.args[0],ast.List) and all(isinstance(x,ast.Constant) for x in n.args[0].elts)]
        self.assertFalse(direct_runs)

    def test_actual_saved_original_forensics_has_admissible_underlying_build_result(self):
        m=self.module();path=Path('D:/竞赛/build-bench/测试结果/riscv-uhub-runner-20261025T133300Z/receipts/uhub-original-failure-forensics.json')
        if not path.exists():self.skipTest('real original-run host forensics not available')
        receipt=json.loads(path.read_text(encoding='utf-8-sig'))['receipt.json']
        self.assertEqual(m.verify_original_postflight(receipt,receipt['source'],
            "/build/repo/src/core/commands.c:395:86: error: expected ')' before 'CPUINFO'")['status'],'build_failed')

    def test_postflight_repair_preserves_all_existing_execution_functions(self):
        m=self.module();path=Path('D:/竞赛/build-bench/测试结果/riscv-uhub-runner-20261025T133300Z/inputs/vm_riscv_uhub-original-362bda69.py')
        if not path.exists():self.skipTest('frozen original operator fixture unavailable')
        self.assertEqual(m.sha(path),'362bda6942d5d694d520eb8c9ef3ade415d3e010c21603fb41f7586c3e8ee3c6')
        old=ast.parse(path.read_text());new=ast.parse(Path(m.__file__).read_text())
        current={n.name:n for n in new.body if isinstance(n,(ast.FunctionDef,ast.ClassDef))}
        for node in old.body:
            if isinstance(node,ast.FunctionDef) and node.name=='native_run':
                old_execution=next(n for n in node.body if isinstance(n,ast.With))
                new_execution=next(n for n in current[node.name].body if isinstance(n,ast.With))
                self.assertEqual(ast.dump(old_execution),ast.dump(new_execution))
            elif isinstance(node,ast.FunctionDef) or isinstance(node,ast.ClassDef) and node.name!='NativeRuntime':
                with self.subTest(name=node.name):self.assertEqual(ast.dump(node),ast.dump(current[node.name]))
            elif isinstance(node,ast.ClassDef) and node.name=='NativeRuntime':
                methods={n.name:n for n in current[node.name].body if isinstance(n,ast.FunctionDef)}
                for method in node.body:
                    if isinstance(method,ast.FunctionDef) and method.name!='cleanup':
                        self.assertEqual(ast.dump(method),ast.dump(methods[method.name]))

    def test_controller_runs_real_frozen_builder_with_only_docker_execution_faked(self):
        m=self.module()
        backend_root=Path('D:/竞赛/build-bench/tmp/evident-riscv5-controlled-host')
        if not backend_root.exists():self.skipTest('historical backend fixture is not available on this host')
        rows=[dict(relative_path=k,sha256=v[0],bytes=v[1]) for k,v in m.BACKEND.items()]
        backend=m.load_backend(backend_root,rows);root=self.temporary();ws=root/'workspace'
        for name in ['original-source','work/repo','output']:(ws/name).mkdir(parents=True)
        for name in ['original-source','work/repo']:(ws/name/'source.c').write_text('int main(void){return 0;}\n')
        case={'case_id':m.CASE,'package':{'name':'uhub','version':m.VERSION},
              'platform':{'target_arch':'riscv64','distribution':'ubuntu','series':'noble'}}
        class Runtime:
            def __init__(self):self.owned=set();self.actual=[]
            def cleanup(self):raise AssertionError('no cleanup expected for normal failed build')
            def run(self,args,**kwargs):
                self.actual.append(args)
                if args[:3]==['docker','image','inspect']:
                    return subprocess.CompletedProcess(args,0,json.dumps([{'Architecture':'riscv64','Id':m.IMAGE}]).encode(),b'')
                if args[:2]==['docker','run']:
                    target=next(x[:-len(':/results')] for x in args if x.endswith(':/results'))
                    (Path(target)/'phase').write_text('build')
                    kwargs['stdout'].write(b"error: expected ')' before CPUINFO\n")
                    return subprocess.CompletedProcess(args,2)
                raise AssertionError('unexpected external command')
        runtime=Runtime();digest=backend.candidate_digest(ws/'work/repo')
        feedback=m.Controller(backend,runtime,root,'fixture').do_build(ws,case,digest)
        self.assertEqual(feedback['status'],'build_failed');self.assertEqual(feedback['exit_code'],2)
        actual=next(x for x in runtime.actual if x[:2]==['docker','run'])
        self.assertIn('QEMU_CPU=rv64',actual);self.assertIn('BB_ALLOW_INSTALL=0',actual)
        self.assertTrue((ws/'output/build-01/clean-replay/replay/source.c').is_file())
        self.assertEqual(backend.candidate_digest(ws/'work/repo'),digest)


if __name__=='__main__':unittest.main()
