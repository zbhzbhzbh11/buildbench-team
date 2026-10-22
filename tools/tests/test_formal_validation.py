from __future__ import annotations
import importlib.util
import hashlib
import json
import os
import subprocess
import stat
import shutil
import zipfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class FormalValidationTests(unittest.TestCase):
    def test_resource_configuration_matches_actual_docker_command(self):
        m=self.module()
        case={'platform':{'distribution':'ubuntu','series':'focal','target_arch':'amd64'}}
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory)/'source';source.mkdir()
            results=Path(directory)/'results';results.mkdir()
            for cpus,parallel,cpuset in (('2',2,None),('0',2,None),('2',1,'0-1')):
                configuration=m.build_configuration(cpus=cpus,parallel=parallel,cpuset_cpus=cpuset)
                command=m.docker_command(source,results,case,'fixture',configuration=configuration)
                self.assertEqual(command[command.index('--cpus')+1],cpus)
                self.assertIn('DEB_BUILD_OPTIONS=parallel='+str(parallel),command)
                if cpuset:self.assertEqual(command[command.index('--cpuset-cpus')+1],cpuset)
                self.assertNotIn('DEB_BUILD_OPTIONS=parallel=2 dpkg-buildpackage',command[-1])
                self.assertNotEqual(m.tree_digest(configuration),m.tree_digest(m.build_configuration(cpus='1',parallel=parallel,cpuset_cpus=cpuset)))
            bad=dict(configuration,cpus='99')
            with self.assertRaises(ValueError):m.docker_command(source,results,case,'fixture',configuration=bad)

    def test_resource_observer_reads_only_fixed_external_facts(self):
        m=self.module()
        output='__cpu_max__\n200000 100000\n__cpu_stat__\nusage_usec 12\nnr_throttled 4\nthrottled_usec 7\n__cpuset__\n0-7\n__load__\n0.8 1.0 1.2 2/30 40\n'
        with patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,output,'')) as launch:
            facts=m.resource_snapshot('fixture')
        self.assertEqual(facts['cpu_max'],'200000 100000')
        self.assertEqual(facts['cpu_stat']['nr_throttled'],4)
        command=launch.call_args.args[0]
        self.assertEqual(command[:4],['docker','exec','fixture','sh'])
        self.assertNotIn('rundoctests',command[-1])
        self.assertNotIn('signal',command[-1])
        self.assertNotIn('environ',command[-1])
        delta=m.resource_delta(facts,dict(facts,cpu_stat={'nr_throttled':6,'throttled_usec':57,'usage_usec':112}))
        self.assertEqual(delta['nr_throttled'],2)
        self.assertEqual(delta['throttled_usec'],50)

    def test_fractional_cpu_inspection_uses_exact_nanocpus(self):
        for cpus,nanocpus,valid in (('1.001',1001000000,True),('1.003',1003000000,True),
                                   ('2.002',2002000000,True),('1.001',1000999999,False)):
            with self.subTest(cpus=cpus,valid=valid),tempfile.TemporaryDirectory() as directory:
                root=Path(directory)
                module,source,case,output,commands=self.validation_fixture(root)
                meter=module.BuildMeter(root/'meter.json')
                candidate=module.tree_digest({'input/'+p:v for p,v in module.tree_state(source).items()})
                environment={'target_arch':'aarch64'}
                env_hash=hashlib.sha256((json.dumps(environment,ensure_ascii=False,indent=2)+'\n').encode()).hexdigest()
                def command(cmd,**kwargs):
                    result=commands(cmd,**kwargs)
                    if cmd[:2]==['docker','inspect']:
                        facts=json.loads(result.stdout);facts[0]['HostConfig']['NanoCpus']=nanocpus
                        result.stdout=json.dumps(facts)
                    return result
                with patch.object(module.subprocess,'run',side_effect=command):
                    result=module.validate_target(source,case,output,meter,candidate,env_hash,environment=environment,
                        configuration=module.build_configuration(cpus=cpus))
                self.assertEqual(result['status'],'success' if valid else 'environment_error')
                if not valid:self.assertEqual(result['reason'],'ValueError:actual_build_resources_mismatch')

    def test_external_observer_preserves_command_stdout_and_exit(self):
        import io
        m=self.module();stream=io.BytesIO()
        process=unittest.mock.Mock()
        process.poll.side_effect=[None,23]
        def launch(command,**kwargs):
            kwargs['stdout'].write(b'Expected True; actual 2.069\n')
            return process
        with tempfile.TemporaryDirectory() as directory,patch.object(m.subprocess,'Popen',side_effect=launch),patch.object(m,'resource_snapshot',return_value={'cpu_stat':{},'cpu_max':'200000 100000'}),patch.object(m.time,'sleep'):
            result=m.run_observed_command(['docker','run','fixture'],stream,10,'fixture',Path(directory)/'resources.json')
            self.assertEqual(result.returncode,23)
            self.assertEqual(stream.getvalue(),b'Expected True; actual 2.069\n')
            self.assertEqual(json.loads((Path(directory)/'resources.json').read_text())['samples'][0]['cpu_max'],'200000 100000')

    def test_external_observer_records_wall_clock_discontinuity(self):
        import io
        m=self.module();process=unittest.mock.Mock();process.poll.side_effect=[None,None,0]
        with tempfile.TemporaryDirectory() as directory,patch.object(m.subprocess,'Popen',return_value=process),patch.object(m,'resource_snapshot',return_value={'cpu_stat':{}}),patch.object(m.time,'sleep'),patch.object(m.time,'time',side_effect=[100,233]):
            m.run_observed_command(['fixture'],io.BytesIO(),10,'fixture',Path(directory)/'resources.json')
            result=json.loads((Path(directory)/'resources.json').read_text())
            self.assertGreater(result['max_wall_monotonic_step_seconds'],132)
            self.assertEqual(len(result['clock_samples']),2)
    def test_unbuffered_build_and_configuration_are_bound(self):
        m=self.module()
        self.assertIn('PYTHONUNBUFFERED=1',m.BUILD_SCRIPT)
        config=m.build_configuration()
        self.assertEqual(config['build_script_sha256'],hashlib.sha256(m.BUILD_SCRIPT.encode()).hexdigest())
        self.assertEqual(config['environment']['PYTHONUNBUFFERED'],'1')

    def test_unbuffered_child_failure_keeps_expected_actual_and_exit(self):
        import sys
        script="import os; print('Failed example: expected True; actual False'); os._exit(23)"
        captured=[]
        for value in ('0','1'):
            result=subprocess.run([sys.executable,'-c',script],env={**os.environ,'PYTHONUNBUFFERED':value},
                                  stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20)
            self.assertEqual(result.returncode,23)
            captured.append(result.stdout)
        self.assertEqual(captured[0],b'')
        self.assertIn(b'expected True; actual False',captured[1])

    def test_diagnostic_collection_precedes_cleanup_and_cannot_verify_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            m,source,case,output,commands=self.validation_fixture(root,success=False)
            meter=m.BuildMeter(root/'meter.json')
            candidate=m.tree_digest({'input/'+p:v for p,v in m.tree_state(source).items()})
            env={'target_arch':'aarch64'}
            env_hash=hashlib.sha256((json.dumps(env,ensure_ascii=False,indent=2)+'\n').encode()).hexdigest()
            order=[]
            def collect(*args):
                order.append('collect')
                raise OSError('diagnostic collection failed')
            def command(cmd,**kwargs):
                if cmd[:3]==['docker','rm','-f']:order.append('cleanup')
                return commands(cmd,**kwargs)
            with patch.object(m,'capture_test_diagnostics',side_effect=collect),patch.object(m.subprocess,'run',side_effect=command):
                result=m.validate_target(source,case,output,meter,candidate,env_hash,environment=env,diagnostics=True)
            self.assertEqual(order,['collect','cleanup'])
            self.assertEqual(result['exit_code'],1)
            self.assertEqual(result['status'],'build_failed')
            self.assertEqual(result['verification_status'],'unverified')
            self.assertEqual(result['diagnostics']['status'],'collection_failed')
            self.assertEqual(result['build_configuration_sha256'],m.tree_digest(m.build_configuration()))
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.formal_case_validation'), 'host validation backend missing')
        from tools import formal_case_validation
        return formal_case_validation

    def test_build_meter_does_not_reset_and_caps_every_entrypoint(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'build-meter.json'
            meter = module.BuildMeter(path)
            for i in range(9):
                module.BuildMeter(path).reserve('baseline' if i < 2 else 'candidate',str(i))
            with self.assertRaises(ValueError):
                module.BuildMeter(path).reserve('hello','overflow')
            self.assertEqual(meter.summary()['build_calls'],9)

    def test_build_meter_lower_cap_persists_when_reopened_with_default(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'build-meter.json'
            try:
                meter = module.BuildMeter(path, max_build_calls=4)
            except TypeError:
                self.fail('host build meter cannot enforce the four-build experiment cap')
            for i in range(4):
                module.BuildMeter(path).reserve('candidate',str(i))
            with self.assertRaisesRegex(ValueError,'full_build_cap_exhausted'):
                module.BuildMeter(path).reserve('hello','overflow')
            self.assertEqual(meter.summary()['max_build_calls'],4)

    def test_build_meter_tightening_does_not_discard_reserved_attempts(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'build-meter.json'
            for i in range(3):
                module.BuildMeter(path).reserve('baseline',str(i))
            try:
                meter = module.BuildMeter(path, max_build_calls=2)
            except TypeError:
                self.fail('host build meter cannot tighten an existing cap')
            self.assertEqual(meter.summary()['build_calls'],3)
            with self.assertRaisesRegex(ValueError,'full_build_cap_exhausted'):
                meter.reserve('candidate','overflow')

    def test_clean_replay_checks_full_source_and_file_creation(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            before,after,out = root/'before',root/'after',root/'out'
            (before/'input').mkdir(parents=True)
            (after/'input').mkdir(parents=True)
            (before/'input/a.c').write_bytes(b'int value = 1;\n')
            (after/'input/a.c').write_bytes(b'int value = 2;\n')
            (after/'input/b.c').write_bytes(b'int helper;\n')
            result = module.clean_replay(before,after,out)
            self.assertEqual(result['status'],'passed')
            self.assertEqual((out/'replay/input/a.c').read_bytes(),b'int value = 2;\n')
            self.assertEqual((out/'replay/input/b.c').read_bytes(),b'int helper;\n')
            self.assertEqual(result['modified_paths'],['input/a.c','input/b.c'])

    def test_replay_refuses_modification_outside_formal_prefix(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            for name in ('before','after'):
                (root/name/'input').mkdir(parents=True)
                (root/name/'manifest.json').write_bytes(b'original')
            (root/'after/manifest.json').write_bytes(b'tampered')
            with self.assertRaises(ValueError):
                module.clean_replay(root/'before',root/'after',root/'out')

    def test_architecture_profiles_are_target_specific_and_do_not_skip_tests(self):
        module = self.module()
        case={'platform':{'distribution':'ubuntu','series':'mantic','target_arch':'aarch64'}}
        self.assertEqual(module.build_profile(case)['platform'],'linux/arm64')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            command = module.docker_command(root/'source',root/'artifacts',case,'test-container',1800)
            self.assertEqual(command[command.index('--platform')+1],'linux/arm64')
            self.assertEqual(command[command.index('--cpus')+1],'2')
            self.assertEqual(command[command.index('--memory')+1],'4g')
            self.assertEqual(command[-5:-3],['timeout','3630'])
            self.assertEqual(command[-1].count('timeout 1800 sh'),2)
            self.assertEqual(module.build_profile(case)['binary_build'],'all_packages_with_tests')

    def test_build_meter_running_slot_survives_restart_and_is_not_shared(self):
        module=self.module()
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'meter.json'
            meter=module.BuildMeter(path)
            first=meter.reserve('candidate','first')
            second=meter.reserve('candidate','second')
            meter.start(first)
            with self.assertRaises(ValueError):
                module.BuildMeter(path).start(second)
            meter.finish(first,'build_failed')
            module.BuildMeter(path).start(second)
            module.BuildMeter(path).finish(second,'success')
            self.assertEqual(meter.summary()['build_calls'],2)

    def test_replay_preserves_executable_mode_and_refuses_links(self):
        module=self.module()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            before,after=root/'before',root/'after'
            for repo in (before,after):
                (repo/'input').mkdir(parents=True)
                (repo/'input/compat.sh').write_bytes(b'echo compatible\n')
            (after/'input/compat.sh').chmod(0o755)
            # Windows does not expose executable POSIX permission bits.
            if os.name != 'nt':
                result=module.clean_replay(before,after,root/'mode')
                self.assertEqual(stat.S_IMODE((Path(result['replay'])/'input/compat.sh').stat().st_mode),0o755)
            os.link(after/'input/compat.sh',after/'input/hard.sh')
            with self.assertRaises(ValueError):
                module.clean_replay(before,after,root/'links')

    def artifact_fixture(self, root):
        source=root/'source'
        (source/'debian').mkdir(parents=True)
        (source/'debian/control').write_text('Source: example\n\nPackage: example-native\nArchitecture: any\n\nPackage: example-data\nArchitecture: all\n')
        artifacts=root/'artifacts'
        artifacts.mkdir()
        files={'example-native_1.0_arm64.deb':b'!<arch>\nnative payload','example-data_1.0_all.deb':b'!<arch>\ndata payload'}
        for name,data in files.items():
            (artifacts/name).write_bytes(data)
        sums=''.join(' '+hashlib.sha256(data).hexdigest()+' '+str(len(data))+' '+name+'\n' for name,data in files.items())
        legacy=''.join(' '+hashlib.md5(data).hexdigest()+' '+str(len(data))+' misc optional '+name+'\n' for name,data in files.items())
        (artifacts/'example_1.0_arm64.changes').write_text('Source: example\nVersion: 1.0\nArchitecture: arm64 all\nBinary: example-native example-data\nChecksums-Sha256:\n'+sums+'Files:\n'+legacy)
        case={'case_id':'synthetic','platform':{'distribution':'ubuntu','series':'mantic','target_arch':'aarch64'},
              'package':{'name':'example','version':'1.0'}}
        def dpkg(command,**kwargs):
            if '--fsys-tarfile' in command:
                import tarfile
                with tarfile.open(fileobj=kwargs['stdout'],mode='w'):pass
                return subprocess.CompletedProcess(command,0)
            name=Path(command[2]).name
            native='native' in name
            return subprocess.CompletedProcess(command,0,stdout='Package: example-'+('native' if native else 'data')+'\nVersion: 1.0\nArchitecture: '+('arm64' if native else 'all')+'\n',stderr='')
        return source,artifacts,case,dpkg

    def test_artifact_audit_requires_checksum_target_arch_and_all_control_packages(self):
        module=self.module()
        with tempfile.TemporaryDirectory() as directory:
            source,artifacts,case,dpkg=self.artifact_fixture(Path(directory))
            with patch.object(module.subprocess,'run',side_effect=dpkg):
                result=module.audit_artifacts(artifacts,case,source,exit_code=0)
            self.assertEqual(result['status'],'success')
            self.assertEqual(result['binary_packages'],['example-data','example-native'])
            (artifacts/'example-native_1.0_arm64.deb').write_bytes(b'tampered')
            with patch.object(module.subprocess,'run',side_effect=dpkg), self.assertRaises(ValueError):
                module.audit_artifacts(artifacts,case,source,exit_code=0)

    def test_artifact_wrong_arch_missing_package_or_failed_exit_never_succeeds(self):
        module=self.module()
        with tempfile.TemporaryDirectory() as directory:
            source,artifacts,case,dpkg=self.artifact_fixture(Path(directory))
            def wrong_arch(command,**kwargs):
                result=dpkg(command,**kwargs)
                result.stdout=result.stdout.replace('arm64','amd64')
                return result
            with patch.object(module.subprocess,'run',side_effect=wrong_arch),self.assertRaises(ValueError):
                module.audit_artifacts(artifacts,case,source,exit_code=0)
            with self.assertRaises(ValueError):
                module.audit_artifacts(artifacts,case,source,exit_code=1)
            (source/'debian/control').write_text((source/'debian/control').read_text()+'\nPackage: missing\nArchitecture: all\n')
            with patch.object(module.subprocess,'run',side_effect=dpkg),self.assertRaises(ValueError):
                module.audit_artifacts(artifacts,case,source,exit_code=0)

    def test_roundtrip_verifies_every_intended_file_and_preserves_candidate(self):
        module=self.module()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            workspace=root/'workspace'
            source=workspace/'work/repo/input'
            (source/'debian/source').mkdir(parents=True)
            (source/'a.c').write_bytes(b'int patched = 2;\n')
            (source/'debian/source/format').write_text('3.0 (native)\n')
            (workspace/'input/source').mkdir(parents=True)
            def dpkg(command,cwd,**kwargs):
                current=Path(cwd)
                if '-b' in command:
                    (current/'example_1.0.dsc').write_bytes(b'Format: 3.0 (native)\n')
                elif '-x' in command:
                    shutil.copytree(current/'candidate',current/'roundtrip')
                return subprocess.CompletedProcess(command,0,stdout=b'packaging fixture')
            with patch.object(module.subprocess,'run',side_effect=dpkg):
                result=module.source_roundtrip(workspace,root/'audit',['input/a.c'])
            self.assertEqual(result['status'],'repacked')
            self.assertEqual((source/'a.c').read_bytes(),b'int patched = 2;\n')
            self.assertEqual((root/'audit/source-package/example_1.0.dsc').read_bytes(),b'Format: 3.0 (native)\n')

    def test_import_does_not_invoke_subprocess_or_build(self):
        with patch('subprocess.run',side_effect=AssertionError('import must be passive')):
            self.module()

    def test_prepare_checks_source_checksum_before_extract_and_freezes_inputs(self):
        module=self.module()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            case={'case_id':'synthetic','release':{'dataset':'dataset'},'platform':{'direction':'x86_64-to-aarch64'},
                  'paths':{'source_input':'source','source_input_checksums':'checksums.json','target_failure_log':'failure.log'},
                  'integrity':{'source_input_aggregate_sha256':'0'*64}}
            base='dataset/cases/x86_64-to-aarch64/synthetic/'
            data=b'Format: 3.0 (native)\n'
            sums={'case_id':'synthetic','algorithm':'sha256','source_input_dir':'source','aggregate_sha256':'0'*64,
                  'files':[{'path':'example.dsc','bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}]}
            archive=root/'case.zip'
            def make_archive(payload):
                with zipfile.ZipFile(archive,'w') as zipped:
                    zipped.writestr(base+'checksums.json',json.dumps(sums))
                    zipped.writestr(base+'source/example.dsc',payload)
                    zipped.writestr(base+'failure.log','compiler failed\n')
                    zipped.writestr('dataset/unselected/other_1:0-1_1:0-2.diff.gz',b'unrelated epoch filename')
                case['integrity']['archive_sha256']=hashlib.sha256(archive.read_bytes()).hexdigest()
            def extract(command,**kwargs):
                destination=Path(command[-1])
                (destination/'debian').mkdir(parents=True)
                (destination/'a.c').write_bytes(b'int original;\n')
                return subprocess.CompletedProcess(command,0,stdout=b'extracted')
            make_archive(data)
            with patch.object(module.subprocess,'run',side_effect=extract):
                prepared=module.prepare_case(archive,case,root/'workspace')
            self.assertEqual(prepared['status'],'prepared')
            self.assertEqual((root/'workspace/work/repo/input/a.c').read_bytes(),b'int original;\n')
            self.assertFalse(stat.S_IMODE((root/'workspace/input/case.json').stat().st_mode)&0o222)
            trusted=case['integrity'].pop('archive_sha256')
            with patch.object(module.subprocess,'run',side_effect=AssertionError('untrusted ZIP must never extract')),self.assertRaises(ValueError):
                module.prepare_case(archive,case,root/'untrusted-workspace')
            case['integrity']['archive_sha256']=trusted
            make_archive(b'tampered content'*2)
            with patch.object(module.subprocess,'run',side_effect=AssertionError('bad ZIP must never extract')), self.assertRaises(ValueError):
                module.prepare_case(archive,case,root/'bad-workspace')

    def validation_fixture(self,root,success=True,timeout=False):
        module=self.module()
        source,fixture,case,dpkg=self.artifact_fixture(root)
        output=root/'validation'
        def commands(command,**kwargs):
            if command[0]=='dpkg-deb':
                return dpkg(command,**kwargs)
            if command[:2]==['docker','run']:
                if timeout:
                    raise subprocess.TimeoutExpired(command,1)
                destination=output/'artifacts'
                (destination/'phase').write_text('artifacts' if success else 'build')
                if success:
                    for path in fixture.iterdir():
                        shutil.copy2(path,destination/path.name)
                (destination/'target-architecture.txt').write_text('arm64\n')
                for name in ('installed-packages.txt','gcc-version.txt','dpkg-version.txt','kernel-architecture.txt'):
                    (destination/name).write_text('observed toolchain\n')
                for name in ('python-version.txt','dpkg-deb-version.txt'):
                    (destination/name).write_text('observed preflight tool\n')
                (destination/'preflight-status').write_text('passed')
                kwargs['stdout'].write(b'build log fixture\n')
                return subprocess.CompletedProcess(command,0 if success else 1)
            if command[:2]==['docker','inspect']:
                return subprocess.CompletedProcess(command,0,stdout=json.dumps([{'State':{'Status':'exited','ExitCode':0 if success else 1,'OOMKilled':False},'Image':'sha256:'+'a'*64,
                    'HostConfig':{'NanoCpus':2000000000,'CpusetCpus':'','Memory':4294967296,'PidsLimit':1024,'CpuQuota':0,'CpuPeriod':0}}]))
            if command[:3]==['docker','image','inspect']:
                return subprocess.CompletedProcess(command,0,stdout=json.dumps([{'Id':'sha256:'+'a'*64,'Architecture':'arm64','Os':'linux','RepoDigests':['ubuntu@sha256:'+'a'*64]}]))
            if command[:3]==['docker','rm','-f']:
                return subprocess.CompletedProcess(command,0)
            raise AssertionError(command)
        return module,source,case,output,commands

    def test_explicit_target_validation_binds_success_to_artifacts_and_budget(self):
        self.assertTrue(hasattr(self.module(),'validate_target'), 'explicit target build backend missing')
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            module,source,case,output,commands=self.validation_fixture(root)
            meter=module.BuildMeter(root/'meter.json')
            candidate=module.tree_digest({'input/'+name:info for name,info in module.tree_state(source).items()})
            environment={'schema_version':'environment.1','target_arch':'aarch64','ecosystem':'debian'}
            environment_hash=hashlib.sha256((json.dumps(environment,ensure_ascii=False,indent=2)+'\n').encode()).hexdigest()
            with patch.object(module.subprocess,'run',side_effect=commands):
                result=module.validate_target(source,case,output,meter,candidate,environment_hash,environment=environment)
            self.assertEqual(result['status'],'success')
            self.assertEqual(result['verification_status'],'verified')
            self.assertEqual(result['candidate_sha256'],candidate)
            self.assertEqual(result['environment_sha256'],environment_hash)
            self.assertEqual(meter.summary()['build_calls'],1)
            self.assertFalse(meter.summary()['active_or_uncertain'])
            feedback=json.loads((output/'build-feedback.json').read_text(encoding='utf-8'))
            from agent.src.feedback import consume_feedback
            consumed=consume_feedback(feedback,candidate,environment_hash,'arm64',development=True)
            self.assertEqual(consumed['verification_status'],'verified')

    def test_failed_or_timed_out_target_validation_never_verifies(self):
        self.assertTrue(hasattr(self.module(),'validate_target'), 'explicit target build backend missing')
        for timeout in (False,True):
            with self.subTest(timeout=timeout),tempfile.TemporaryDirectory() as directory:
                root=Path(directory)
                module,source,case,output,commands=self.validation_fixture(root,success=False,timeout=timeout)
                meter=module.BuildMeter(root/'meter.json')
                candidate=module.tree_digest({'input/'+name:info for name,info in module.tree_state(source).items()})
                environment={'schema_version':'environment.1','target_arch':'aarch64','ecosystem':'debian'}
                environment_hash=hashlib.sha256((json.dumps(environment,ensure_ascii=False,indent=2)+'\n').encode()).hexdigest()
                with patch.object(module.subprocess,'run',side_effect=commands):
                    result=module.validate_target(source,case,output,meter,candidate,environment_hash,environment=environment)
                self.assertEqual(result['status'],'environment_error' if timeout else 'build_failed')
                self.assertEqual(result['verification_status'],'unverified')
                self.assertEqual(meter.summary()['build_calls'],1)
                if not timeout:
                    self.assertEqual(len(result['validation_environment_sha256']),64)
                feedback=json.loads((output/'build-feedback.json').read_text(encoding='utf-8'))
                from agent.src.feedback import consume_feedback
                consumed=consume_feedback(feedback,candidate,environment_hash,'aarch64',development=True)
                self.assertEqual(consumed['status'],'environment_error' if timeout else 'failed')
                self.assertEqual(consumed['verification_status'],'unverified')

    def test_cancelled_target_validation_saves_unverified_feedback_before_reraising(self):
        from agent.src.feedback import consume_feedback
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            module,source,case,output,commands=self.validation_fixture(root)
            meter=module.BuildMeter(root/'meter.json')
            candidate=module.tree_digest({'input/'+name:info for name,info in module.tree_state(source).items()})
            environment={'schema_version':'environment.1','target_arch':'aarch64','ecosystem':'debian'}
            environment_hash=hashlib.sha256((json.dumps(environment,ensure_ascii=False,indent=2)+'\n').encode()).hexdigest()
            def cancel(command,**kwargs):
                if command[:2]==['docker','run']:
                    raise KeyboardInterrupt()
                return commands(command,**kwargs)
            with patch.object(module.subprocess,'run',side_effect=cancel),self.assertRaises(KeyboardInterrupt):
                module.validate_target(source,case,output,meter,candidate,environment_hash,environment=environment)
            feedback=json.loads((output/'build-feedback.json').read_text(encoding='utf-8'))
            consumed=consume_feedback(feedback,candidate,environment_hash,'arm64',development=True)
            self.assertEqual(consumed['status'],'cancelled')
            self.assertEqual(consumed['verification_status'],'unverified')
            self.assertFalse(meter.summary()['active_or_uncertain'])

    def test_target_image_index_is_inspected_for_the_requested_platform(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            module,source,case,output,commands=self.validation_fixture(root)
            meter=module.BuildMeter(root/'meter.json')
            candidate=module.tree_digest({'input/'+name:info for name,info in module.tree_state(source).items()})
            environment={'schema_version':'environment.1','target_arch':'aarch64','ecosystem':'debian'}
            environment_hash=hashlib.sha256((json.dumps(environment,ensure_ascii=False,indent=2)+'\n').encode()).hexdigest()
            inspected=[]
            def index_commands(command,**kwargs):
                if command[:3]==['docker','image','inspect']:
                    inspected.append(command)
                    if '--platform' not in command:
                        return subprocess.CompletedProcess(command,0,stdout=json.dumps([{'Id':'sha256:'+'a'*64,'Architecture':'','Os':'','RepoDigests':[]}]))
                    self.assertEqual(command[command.index('--platform')+1],'linux/arm64')
                    self.assertEqual(command[-1],'sha256:'+'a'*64)
                    return subprocess.CompletedProcess(command,0,stdout=json.dumps([{'Id':'sha256:'+'b'*64,'Architecture':'arm64','Os':'linux','RepoDigests':['ubuntu@sha256:'+'a'*64]}]))
                return commands(command,**kwargs)
            with patch.object(module.subprocess,'run',side_effect=index_commands):
                result=module.validate_target(source,case,output,meter,candidate,environment_hash,environment=environment)
            self.assertEqual(result['status'],'success')
            self.assertEqual(result['image_sha256'],'sha256:'+'a'*64)
            self.assertEqual(result['image']['Id'],'sha256:'+'b'*64)
            self.assertEqual(result['image_inspection']['platform'],'linux/arm64')
            self.assertEqual(inspected,[['docker','image','inspect','--platform','linux/arm64','sha256:'+'a'*64]])

    def test_wrong_platform_image_configuration_still_rejects_success(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            module,source,case,output,commands=self.validation_fixture(root)
            meter=module.BuildMeter(root/'meter.json')
            candidate=module.tree_digest({'input/'+name:info for name,info in module.tree_state(source).items()})
            environment={'schema_version':'environment.1','target_arch':'aarch64','ecosystem':'debian'}
            environment_hash=hashlib.sha256((json.dumps(environment,ensure_ascii=False,indent=2)+'\n').encode()).hexdigest()
            def wrong_configuration(command,**kwargs):
                if command[:3]==['docker','image','inspect']:
                    return subprocess.CompletedProcess(command,0,stdout=json.dumps([{'Id':'sha256:'+'a'*64,'Architecture':'amd64','Os':'linux'}]))
                return commands(command,**kwargs)
            with patch.object(module.subprocess,'run',side_effect=wrong_configuration):
                result=module.validate_target(source,case,output,meter,candidate,environment_hash,environment=environment)
            self.assertEqual(result['status'],'invalid_artifacts')
            self.assertEqual(result['verification_status'],'unverified')
            self.assertIn('target_image_architecture_mismatch',result['reason'])

    @unittest.skipUnless(os.name=='posix','Behavioral shell-script fixture runs on Linux')
    def test_build_script_checks_dependencies_and_propagates_binary_failure(self):
        module=self.module()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            fake=root/'fake'
            fake.mkdir()
            source=root/'source'
            (source/'debian').mkdir(parents=True)
            (source/'debian/control').write_text('Source: fixture\n')
            results=root/'results'
            results.mkdir()
            apt=root/'apt'
            apt.mkdir()
            for name in ('apt-get','find','mk-build-deps','dpkg-checkbuilddeps','dpkg-query','dpkg-architecture','gcc','dpkg','dpkg-buildpackage'):
                command=fake/name
                suffix='exit 7\n' if name=='dpkg-buildpackage' else 'echo fixture\n'
                command.write_text('#!/bin/sh\nprintf "%s\\n" "'+name+' $* ${DEB_BUILD_OPTIONS-}" >> "$FAKE_LOG"\n'+suffix)
                command.chmod(0o755)
            script=module.BUILD_SCRIPT.replace('/results',str(results)).replace('/source',str(source)).replace('/build',str(root/'build')).replace('/etc/apt',str(apt))
            environment={**os.environ,**module.build_configuration()['environment'],
                'PATH':str(fake)+os.pathsep+os.environ['PATH'],'FAKE_LOG':str(root/'commands.log'),'BB_SERIES':'mantic'}
            proc=subprocess.run(['sh','-c',script],env=environment,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            self.assertEqual(proc.returncode,7,proc.stderr.decode())
            calls=(root/'commands.log').read_text().splitlines()
            self.assertLess(next(i for i,line in enumerate(calls) if line.startswith('mk-build-deps ')),next(i for i,line in enumerate(calls) if line.startswith('dpkg-checkbuilddeps ')))
            self.assertLess(next(i for i,line in enumerate(calls) if line.startswith('dpkg-checkbuilddeps ')),next(i for i,line in enumerate(calls) if line.startswith('dpkg-buildpackage ')))
            self.assertIn('dpkg-buildpackage -b -uc -us parallel=2',calls)

    def test_roundtrip_rejects_changed_unmodified_file(self):
        module=self.module()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            workspace=root/'workspace'
            source=workspace/'work/repo/input'
            (source/'debian/source').mkdir(parents=True)
            (source/'a.c').write_bytes(b'int patched;\n')
            (source/'b.c').write_bytes(b'int must_remain;\n')
            (source/'debian/source/format').write_text('3.0 (native)\n')
            (workspace/'input/source').mkdir(parents=True)
            def dpkg(command,cwd,**kwargs):
                current=Path(cwd)
                if '-b' in command:
                    (current/'example.dsc').write_text('Format: 3.0 (native)\n')
                elif '-x' in command:
                    shutil.copytree(current/'candidate',current/'roundtrip')
                    (current/'roundtrip/b.c').write_bytes(b'lost source\n')
                return subprocess.CompletedProcess(command,0,stdout=b'fixture')
            with patch.object(module.subprocess,'run',side_effect=dpkg),self.assertRaises(ValueError):
                module.source_roundtrip(workspace,root/'audit',['input/a.c'])
            self.assertEqual((source/'b.c').read_bytes(),b'int must_remain;\n')

    def test_target_hash_mismatch_fails_before_reserve_or_launch(self):
        module=self.module()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            source,_,case,_=self.artifact_fixture(root)
            meter=module.BuildMeter(root/'meter.json')
            with patch.object(module.subprocess,'run',side_effect=AssertionError('unbound source must never build')),self.assertRaises(ValueError):
                module.validate_target(source,case,root/'validation',meter,'1'*64,'2'*64)
            self.assertEqual(meter.summary()['build_calls'],0)

    def test_host_replay_rejects_noop_debian_test_override(self):
        module=self.module()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            before,after=root/'before',root/'after'
            original='#!/usr/bin/make -f\n%:\n\tdh $@\n'
            for repo in (before,after):
                (repo/'input/debian').mkdir(parents=True)
                (repo/'input/debian/rules').write_text(original)
            (after/'input/debian/rules').write_text(original+'\noverride_dh_auto_test:\n\t:\n')
            with self.assertRaises(ValueError):
                module.clean_replay(before,after,root/'audit')
            (after/'input/debian/rules').write_text(original+'\noverride_dh_auto_test:\n\tpytest --collect-only\n')
            with self.assertRaises(ValueError):
                module.clean_replay(before,after,root/'collect-audit')

    def feedback_fixture(self,root):
        module=self.module()
        self.assertTrue(hasattr(module,'to_build_feedback'),'unified development feedback converter missing')
        source,artifacts,case,dpkg=self.artifact_fixture(root)
        with patch.object(module.subprocess,'run',side_effect=dpkg):
            audited=module.audit_artifacts(artifacts,case,source,exit_code=0)
        (root/'target-build.log').write_text('compiler output\n'+('completed line\n'*1000),encoding='utf-8')
        validation={'status':'success','verification_status':'verified','candidate_sha256':'1'*64,'environment_sha256':'2'*64,
                    'profile':{'architecture':'arm64','platform':'linux/arm64'},'exit_code':0,'build':audited,
                    'build_log_sha256':hashlib.sha256((root/'target-build.log').read_bytes()).hexdigest()}
        return module,validation

    def test_build_feedback_conversion_matches_development_consumer_and_formal_rejects(self):
        from agent.src.feedback import consume_feedback
        from agent.src.common import AgentError
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            module,validation=self.feedback_fixture(root)
            with patch.object(module.subprocess,'run',side_effect=AssertionError('conversion must never launch a command')):
                feedback=module.to_build_feedback(validation,root)
            self.assertEqual(feedback['schema_version'],'build-feedback.1')
            self.assertEqual(feedback['status'],'succeeded')
            self.assertEqual(feedback['target_arch'],'aarch64')
            self.assertEqual({item['package_architecture'] for item in feedback['artifacts']},{'all','arm64'})
            self.assertTrue(all(item['target_arch']=='aarch64' for item in feedback['artifacts']))
            self.assertLessEqual(len(feedback['log_summary']),4000)
            self.assertEqual(feedback['log_sha256'],validation['build_log_sha256'])
            self.assertTrue(Path(feedback['log_path']).is_absolute())
            self.assertIn('completed line',feedback['log_summary'])
            self.assertEqual(consume_feedback(feedback,'1'*64,'2'*64,'aarch64',development=True)['verification_status'],'verified')
            with self.assertRaises(AgentError):
                consume_feedback(feedback,'1'*64,'2'*64,'aarch64',development=False)
            for candidate,environment,target in [('3'*64,'2'*64,'aarch64'),('1'*64,'3'*64,'aarch64'),('1'*64,'2'*64,'x86_64')]:
                with self.subTest(candidate=candidate,environment=environment,target=target),self.assertRaises(AgentError):
                    consume_feedback(feedback,candidate,environment,target,development=True)
            self.assertFalse((root/'build-feedback.json').exists(),'pure converter must not write an artifact')

    def test_build_feedback_failure_statuses_and_invalid_artifacts_stay_unverified(self):
        from agent.src.feedback import consume_feedback
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            module,validation=self.feedback_fixture(root)
            for status,mapped,exit_code in [('build_failed','failed',1),('environment_error','environment_error',124),
                                            ('cancelled','cancelled',None),('invalid_artifacts','unverified',0),
                                            ('unverified','unverified',None)]:
                with self.subTest(status=status):
                    feedback=module.to_build_feedback({**validation,'status':status,'verification_status':'unverified','exit_code':exit_code},root)
                    consumed=consume_feedback(feedback,'1'*64,'2'*64,'aarch64',development=True)
                    self.assertEqual(consumed['status'],mapped)
                    self.assertEqual(consumed['verification_status'],'unverified')
                    self.assertEqual(consumed['artifacts'],[])
            empty=module.to_build_feedback({**validation,'build':{**validation['build'],'artifacts':[]}},root)
            self.assertEqual(empty['status'],'unverified')
            self.assertEqual(empty['verification_status'],'unverified')
            log=(root/'target-build.log').read_bytes()
            for payload in (None,b'changed log'):
                with self.subTest(log=payload):
                    if payload is None:
                        (root/'target-build.log').unlink()
                    else:
                        (root/'target-build.log').write_bytes(payload)
                    invalid_log=module.to_build_feedback(validation,root)
                    self.assertEqual(invalid_log['status'],'unverified')
                    self.assertEqual(invalid_log['log_sha256'],None)
                    self.assertEqual(consume_feedback(invalid_log,'1'*64,'2'*64,'aarch64',development=True)['verification_status'],'unverified')
            (root/'target-build.log').write_bytes(log)
            (root/'artifacts/example-native_1.0_arm64.deb').write_bytes(b'tampered')
            changed=module.to_build_feedback(validation,root)
            self.assertEqual(changed['verification_status'],'unverified')
            self.assertEqual(changed['artifacts'],[])


if __name__ == '__main__':
    unittest.main()
