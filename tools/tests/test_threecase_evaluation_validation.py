"""Host validation contracts. Docker/source packaging are never launched here."""
from __future__ import annotations
import copy
import io
import json
import shutil
import subprocess
import tempfile
import tarfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from tools import formal_case_validation as v
try:
    from tools import threecase_evaluation_validation as host
except ImportError:
    host = None


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))


class ValidationTests(unittest.TestCase):
    def api(self, name):
        self.assertTrue(host is not None and callable(getattr(host, name, None)),
                        'production host validation contract is not implemented: ' + name)
        return getattr(host, name)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='threecase-validation-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.original = self.root / 'original'
        source = self.original / 'work/repo/input'
        (source / 'debian').mkdir(parents=True)
        (source / 'code.c').write_text('int value = 1;\n', encoding='utf-8')
        (source / 'debian/control').write_text('Source: sample\n\nPackage: sample\nArchitecture: any\n', encoding='utf-8')
        (self.original / 'input').mkdir()
        self.environment = {'schema_version':'environment.1','source_arch':'unknown','target_arch':'x86_64',
                            'direction':'unknown->x86_64','ecosystem':'debian','build_system':'unknown',
                            'toolchain_version':'unknown','discovery':{'ecosystem':['debian'],'build_system':[]}}
        write(self.original / 'input/environment.json', self.environment)
        self.case = {'case_id': 'launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0',
                     'release': {'series': 'jammy'}, 'platform': {'direction': 'arm64-amd64', 'target_arch':'amd64', 'series':'jammy','distribution':'ubuntu'},
                     'package': {'name': 'sample', 'version': '1.0-1'}}
        write(self.original/'input/case.json',self.case)
        self.config = v.build_configuration()
        self.profile = v.build_profile(self.case)
        self.image = {'Id': 'sha256:' + 'a'*64, 'Os': 'linux', 'Architecture': 'amd64',
                      'RepoDigests': ['ubuntu@sha256:' + 'b'*64]}
        self.row = {'case_id': self.case['case_id'], 'metadata': self.case, 'environment': self.environment,
                    'prepared': {'repo': str(source.parent), 'workspace': str(self.original)},
                    'candidate_sha256': v.tree_digest(v.tree_state(source.parent)),
                    'environment_sha256': v.file_digest(self.original / 'input/environment.json'),
                    'build_profile': self.profile, 'image': 'ubuntu:22.04', 'arch': 'amd64',
                    'local_image_id': self.image['Id']}
        self.baseline = self.root / 'baseline'
        self.baseline.mkdir()
        self.toolchain_bytes = {name: (name + '\n').encode() for name in
                                ('installed-packages.txt','gcc-version.txt','dpkg-version.txt','kernel-architecture.txt')}
        self.artifacts(self.baseline / 'artifacts')
        self.resources = {'NanoCpus': 2000000000, 'CpuQuota': 0, 'CpuPeriod': 0,
                          'CpusetCpus': '', 'Memory': 4294967296, 'PidsLimit': 1024}
        self.clock(self.baseline / 'docker-clock.json')
        write(self.baseline / 'resources.json', {'clock_samples': [{'wall_clock': 100.0, 'monotonic': 10.0},
                                                                 {'wall_clock': 101.0, 'monotonic': 11.0}]})
        log = 'dpkg-gensymbols: error: some symbols or patterns disappeared in the symbols file: see diff output below\n'
        log += 'debian/libbpp-raa4.symbols.amd64\n#MISSING:\ndh_makeshlibs: error: failing due to earlier errors\ndpkg-buildpackage: error: debian/rules binary subprocess returned exit status 2\n'
        (self.baseline / 'target-build.log').write_text(log, encoding='utf-8')
        result = {'schema_version': 'formal-target-validation.1', 'case_id': self.case['case_id'],
                  'attempt_id': 'old2', 'candidate_sha256': self.row['candidate_sha256'],
                  'source_dir': str(source), 'source_tree_sha256': v.tree_digest(v.tree_state(source)),
                  'environment_sha256': self.row['environment_sha256'], 'profile': self.profile,
                  'build_configuration': self.config, 'build_configuration_sha256': v.tree_digest(self.config),
                  'status': 'build_failed', 'phase': 'build', 'cleanup_confirmed': True, 'exit_code': 2,
                  'actual_resources': self.resources, 'image': self.image, 'image_sha256': 'sha256:'+'b'*64,
                  'image_inspection': {'command': ['docker','image','inspect','--platform','linux/amd64','sha256:'+'b'*64],
                                       'platform':'linux/amd64','reference':'sha256:'+'b'*64},
                  'toolchain': {name: v.file_digest(self.baseline/'artifacts'/name) for name in self.toolchain_bytes},
                  'elapsed_seconds': 151.211, 'timeout_seconds': 1800}
        result['container']='bb-original-fixture'
        result['command']=v.docker_command(source,self.baseline/'artifacts',self.case,result['container'],1800,configuration=self.config)
        result['validation_environment_sha256'] = v.tree_digest({'profile': self.profile, 'image': self.image,
                                                                'toolchain': result['toolchain'], 'build_configuration': self.config})
        result['resource_observation_sha256'] = v.file_digest(self.baseline/'resources.json')
        result['build_log_sha256'] = v.file_digest(self.baseline/'target-build.log')
        write(self.baseline / 'validation.json', result)
        self.control = {'result': result, 'output': str(self.baseline), 'failure_reproduced': True,
                        'clock_window_passed': True, 'prior_original_targets_passed': True,
                        'signature': {'matched': True}, 'result_sha256': v.file_digest(self.baseline/'validation.json'),
                        'build_log_sha256': result['build_log_sha256'],
                        'resources_sha256': result['resource_observation_sha256']}
        self.modified = self.root / 'modified'
        shutil.copytree(self.original, self.modified)
        self.meter = v.BuildMeter(self.root / 'meter.json', max_build_calls=6)
        fixed_ids = ['launchpad-focal-arm64-amd64-cysignals-efa90da21cf9',self.case['case_id'],
                     'launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f']
        for i in range(3):
            attempt = self.meter.reserve('baseline', json.dumps({'case_id':fixed_ids[i]}))
            self.meter.start(attempt); self.meter.finish(attempt, 'build_failed')

    def artifacts(self, output):
        output.mkdir(parents=True, exist_ok=True)
        for name, raw in self.toolchain_bytes.items(): (output/name).write_bytes(raw)
        (output/'target-architecture.txt').write_text('amd64\n', encoding='utf-8')

    def clock(self, path, jump=0):
        write(path, {'passed': True, 'samples': [{'wall': 100.0,'mono':10.0}, {'wall':101.0+jump,'mono':11.0}]})

    @contextmanager
    def host_clock(self, path):
        try: yield
        finally: self.clock(Path(path))

    @contextmanager
    def docker_clock(self, output):
        try: yield
        finally: self.clock(Path(output)/'docker-clock.json')

    def candidate(self, **kwargs):
        return self.api('validate_candidate')(self.original, self.modified, self.row, self.control,
                                              self.config, self.root/'candidate', self.meter,
                                              self.host_clock, self.docker_clock, **kwargs)

    def test_original_accepts_actual_reproduced_material(self):
        result = self.api('check_original_material')(self.control, self.row, self.config)
        self.assertTrue(result['passed'])

    def test_original_rejects_receipt_flag_without_real_matching_json(self):
        write(self.baseline/'validation.json', {'status':'build_failed'})
        with self.assertRaises(ValueError): self.api('check_original_material')(self.control,self.row,self.config)

    def test_original_rejects_modified_source_even_if_control_unchanged(self):
        (self.original/'work/repo/input/code.c').write_text('changed\n', encoding='utf-8')
        with self.assertRaises(ValueError): self.api('check_original_material')(self.control,self.row,self.config)

    def test_original_rejects_changed_toolchain_bytes(self):
        (self.baseline/'artifacts/gcc-version.txt').write_bytes(b'drift\n')
        with self.assertRaises(ValueError): self.api('check_original_material')(self.control,self.row,self.config)

    def test_original_rejects_actual_clock_jump_even_if_saved_passed(self):
        self.clock(self.baseline/'docker-clock.json', jump=.101)
        with self.assertRaises(ValueError): self.api('check_original_material')(self.control,self.row,self.config)

    def test_original_rejects_resource_or_profile_drift(self):
        control = copy.deepcopy(self.control); control['result']['actual_resources']['Memory'] = 123
        write(self.baseline/'validation.json',control['result']);control['result_sha256']=v.file_digest(self.baseline/'validation.json')
        with self.assertRaises(ValueError): self.api('check_original_material')(control,self.row,self.config)

    def test_formal_workspace_generated_environment_needs_no_invented_environment_file(self):
        (self.original/'input/environment.json').unlink()
        try:
            result=self.api('check_original_material')(self.control,self.row,self.config)
        except ValueError as exc:
            self.fail('real formal workspace has generated environment, not environment.json: '+str(exc))
        self.assertTrue(result['passed'])

    def test_original_command_source_mount_cannot_be_rebound(self):
        control=copy.deepcopy(self.control)
        control['result']['command']=['docker','run','-v','/unrelated:/source:ro']
        write(self.baseline/'validation.json',control['result'])
        control['result_sha256']=v.file_digest(self.baseline/'validation.json')
        with self.assertRaises(ValueError):self.api('check_original_material')(control,self.row,self.config)

    def test_no_candidate_uses_zero_full_builds_and_cannot_repeat(self):
        result = self.candidate()
        self.assertEqual(result['outcome'], 'no_candidate')
        self.assertEqual(self.meter.summary()['build_calls'], 3)
        with self.assertRaises(ValueError): self.candidate()

    def add_root_orig_archive(self):
        # dpkg-source extraction leaves a root orig archive outside the editable
        # input tree, just like all three retained production workspaces.
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode='w:gz') as tar:
            raw = b'int value = 1;\n'
            member = tarfile.TarInfo('sample-1.0/code.c'); member.size = len(raw)
            tar.addfile(member, io.BytesIO(raw))
        name = 'sample_1.0.orig.tar.gz'
        for workspace in (self.original, self.modified):
            (workspace/'work/repo'/name).write_bytes(archive.getvalue())
            source = workspace/'input/source'; source.mkdir()
            (source/name).write_bytes(archive.getvalue())
        expected = v.tree_digest({'input/'+name:info for name,info in
                                 v.tree_state(self.original/'work/repo/input').items()})
        self.assertEqual(self.row['candidate_sha256'], expected)
        self.assertNotEqual(v.tree_digest(v.tree_state(self.original/'work/repo')), expected)
        return name

    def test_real_root_orig_layout_no_candidate_is_closed_without_build(self):
        name = self.add_root_orig_archive()
        result = self.candidate()
        self.assertEqual(result['outcome'], 'no_candidate')
        self.assertEqual(result['modified_paths'], [])
        self.assertEqual(self.meter.summary()['build_calls'], 3)
        self.assertEqual((self.original/'work/repo'/name).read_bytes(),
                         (self.modified/'work/repo'/name).read_bytes())

    def test_real_root_orig_layout_candidate_passes_only_source_hash_to_target(self):
        name = self.add_root_orig_archive()
        result = self.candidate_build('success', enforce_target_input_contract=True)
        self.assertTrue(result['candidate_verified'])
        replay = Path(result['replay']['replay'])
        expected = v.tree_digest({'input/'+name:info for name,info in v.tree_state(replay/'input').items()})
        self.assertEqual(result['target']['candidate_sha256'], expected)
        self.assertNotEqual(result['replay']['candidate_tree_sha256'], expected)
        self.assertEqual((replay/name).read_bytes(), (self.original/'work/repo'/name).read_bytes())
        self.assertEqual(result['modified_paths'], ['input/code.c'])
        self.assertEqual(self.meter.summary()['build_calls'], 4)

    def test_root_archive_modification_remains_invalid_patch_and_uses_zero_builds(self):
        name = self.add_root_orig_archive()
        (self.modified/'work/repo'/name).write_bytes(b'changed archive')
        result = self.candidate()
        self.assertEqual(result['outcome'], 'invalid_patch')
        self.assertEqual(result['modified_paths'], [name])
        self.assertEqual(self.meter.summary()['build_calls'], 3)

    def test_protected_or_test_bypass_is_rejected_without_target_build(self):
        (self.modified/'work/repo/input/code.c').write_text('exit 0\n', encoding='utf-8')
        result = self.candidate()
        self.assertEqual(result['outcome'], 'invalid_patch')
        self.assertEqual(self.meter.summary()['build_calls'], 3)

    def test_replay_is_real_and_roundtrip_failure_uses_zero_builds(self):
        (self.modified/'work/repo/input/code.c').write_text('int value = 2;\n', encoding='utf-8')
        with patch.object(v, 'source_roundtrip', side_effect=ValueError('source_repack_failed')):
            result = self.candidate()
        self.assertEqual(result['outcome'], 'invalid_source_package')
        self.assertEqual((self.root/'candidate/replay-audit/replay/input/code.c').read_text(), 'int value = 2;\n')
        self.assertEqual(self.meter.summary()['build_calls'], 3)

    def test_candidate_build_failed_is_ordinary_closed_case_not_retry(self):
        self.candidate_build('build_failed')

    def test_candidate_verified_remains_separate_from_model_status(self):
        result = self.candidate_build('success')
        self.assertTrue(result['candidate_verified'])
        self.assertNotIn('model_terminal', result)
        self.assertEqual(self.meter.summary()['build_calls'], 4)

    def test_meter_wrong_original_prefix_cannot_be_used_for_candidates(self):
        state=json.loads(self.meter.path.read_text())
        state['attempts'][0]['identity']=json.dumps({'case_id':'unrelated-case'})
        write(self.meter.path,state)
        with self.assertRaises(ValueError):self.candidate()

    def test_non_repacked_roundtrip_cannot_consume_candidate_build(self):
        (self.modified/'work/repo/input/code.c').write_text('int value = 2;\n',encoding='utf-8')
        with patch.object(v,'source_roundtrip',return_value={'status':'not_run'}), \
             patch.object(host,'current_image',side_effect=AssertionError('unpackaged_source_must_not_reach_target')):
            result=self.candidate()
        self.assertEqual(result['outcome'],'invalid_source_package')
        self.assertEqual(self.meter.summary()['build_calls'],3)

    def candidate_build(self, status, *, mutate_target=None, clock_jump=0, enforce_target_input_contract=False):
        (self.modified/'work/repo/input/code.c').write_text('int value = 2;\n', encoding='utf-8')
        actual_validate_target = v.validate_target
        def target(source, case, output, meter, candidate_sha256, environment_sha256, **kw):
            if enforce_target_input_contract:
                class InputChecksPassed(RuntimeError): pass
                # Exercise Validator's real source/hash/config input checks, but
                # stop before Docker command creation or build-meter reserve.
                with patch.object(v, 'docker_command', side_effect=InputChecksPassed):
                    with self.assertRaises(InputChecksPassed):
                        actual_validate_target(source, case, Path(output).with_name('target-input-contract'),
                            meter, candidate_sha256, environment_sha256, **kw)
            output=Path(output);output.mkdir(parents=True)
            attempt=meter.reserve(kw['kind'], json.dumps({'case_id':case['case_id']}));meter.start(attempt)
            self.artifacts(output/'artifacts');write(output/'resources.json',json.loads((self.baseline/'resources.json').read_text()))
            result=copy.deepcopy(self.control['result'])
            result.update(status=status,exit_code=0 if status=='success' else 2,phase='artifacts' if status=='success' else 'build',
                          candidate_sha256=candidate_sha256,environment_sha256=environment_sha256,
                          verification_status='verified' if status=='success' else 'unverified', attempt_id=attempt)
            result['source_dir']=str(source);result['source_tree_sha256']=v.tree_digest(v.tree_state(source))
            result['command']=v.docker_command(source,output/'artifacts',case,result['container'],1800,configuration=self.config)
            (output/'target-build.log').write_text('target done\n',encoding='utf-8')
            result['build_log_sha256']=v.file_digest(output/'target-build.log')
            if status=='success':
                raw=b'!<arch>\n'+b'x'*40;(output/'artifacts/sample_1.0-1_amd64.deb').write_bytes(raw)
                result['build']={'status':'success','exit_code':0,'target_arch':'amd64', 'artifacts':[
                    {'name':'sample_1.0-1_amd64.deb','sha256':v.digest(raw),'bytes':len(raw),'architecture':'amd64','package':'sample'}]}
            if mutate_target:mutate_target(result,output)
            write(output/'validation.json',result);meter.finish(attempt,status)
            return result
        real_process=subprocess.run
        def process(command, **kwargs):
            if command[:3]==['docker','image','inspect']:
                return subprocess.CompletedProcess(command,0,json.dumps([self.image]),'')
            return real_process(command, **kwargs)
        @contextmanager
        def clock_observer(path):
            try:yield
            finally:self.clock(Path(path),jump=clock_jump)
        saved_clock=self.host_clock
        self.host_clock=clock_observer
        self.addCleanup(setattr,self,'host_clock',saved_clock)
        with patch.object(v,'source_roundtrip',return_value={'status':'repacked'}), patch.object(v,'validate_target',side_effect=target), \
                patch.object(host.subprocess,'run',side_effect=process) if host is not None else contextmanager(lambda: (yield))():
            result=self.candidate()
        self.assertEqual(result['target']['status'], status)
        self.assertEqual(self.meter.summary()['build_calls'],4)
        return result

    def test_candidate_clock_jump_is_hard_stop_after_one_counted_build(self):
        self.api('validate_candidate')
        with self.assertRaises(host.ClockGateError):self.candidate_build('build_failed',clock_jump=.101)
        self.assertEqual(self.meter.summary()['build_calls'],4)
        self.assertEqual(json.loads((self.root/'candidate/result.json').read_text())['outcome'],'hard_stop')

    def test_candidate_environment_drift_is_hard_stop_even_if_build_failed(self):
        self.api('validate_candidate')
        with self.assertRaises(host.ValidationHardStop):
            self.candidate_build('build_failed',mutate_target=lambda result,_:result.update(validation_environment_sha256='0'*64))
        self.assertEqual(self.meter.summary()['build_calls'],4)

    def test_candidate_missing_binary_cannot_be_verified_by_success_receipt(self):
        result=self.candidate_build('success',mutate_target=lambda _,output:(output/'artifacts/sample_1.0-1_amd64.deb').unlink())
        self.assertFalse(result['candidate_verified'])
        self.assertEqual(result['artifact_feedback']['status'],'unverified')

    def test_candidate_target_hash_rebound_is_hard_stop(self):
        self.api('validate_candidate')
        with self.assertRaises(host.ValidationHardStop):
            self.candidate_build('success',mutate_target=lambda result,_:result.update(candidate_sha256='0'*64))

    def test_candidate_previous_attempt_for_same_case_cannot_consume_second_build(self):
        attempt=self.meter.reserve('candidate',json.dumps({'case_id':self.case['case_id']}))
        self.meter.start(attempt);self.meter.finish(attempt,'build_failed')
        with self.assertRaises(ValueError):self.candidate()
        self.assertEqual(self.meter.summary()['build_calls'],4)

    def test_source_deletion_is_invalid_patch_and_uses_zero_builds(self):
        (self.modified/'work/repo/input/code.c').unlink()
        self.assertEqual(self.candidate()['outcome'],'invalid_patch')
        self.assertEqual(self.meter.summary()['build_calls'],3)

    def test_probe_launch_is_durable_before_observation_and_skips_target_build(self):
        self.api('probe_dependencies')
        output=self.root/'deps'; observed=[]
        @contextmanager
        def observe(path):
            launch=json.loads((Path(path)/'launch.json').read_text())
            observed.append(launch)
            try:yield
            finally:self.clock(Path(path)/'docker-clock.json')
        def launch(command,stream,timeout,container,evidence):
            self.assertNotIn('dpkg-buildpackage', command[-1])
            self.artifacts(output/'artifacts');write(Path(evidence),json.loads((self.baseline/'resources.json').read_text()))
            stream.write(b'dependencies only\n');return subprocess.CompletedProcess(command,0)
        def process(command,**kwargs):
            if command[:3]==['docker','image','inspect']:return subprocess.CompletedProcess(command,0,json.dumps([self.image]),'')
            if command[:2]==['docker','inspect']:return subprocess.CompletedProcess(command,0,json.dumps([{'HostConfig':self.resources,
                'Image':self.image['Id'],'State':{'ExitCode':0,'Status':'exited'}}]),'')
            if command[:3]==['docker','rm','-f']:return subprocess.CompletedProcess(command,0,'','')
            raise AssertionError('unexpected external command: '+repr(command))
        with patch.object(v,'run_observed_command',side_effect=launch), patch.object(host.subprocess,'run',side_effect=process):
            result=host.probe_dependencies(self.row,self.control,self.config,output,self.host_clock,observe)
        self.assertTrue(result['passed']);self.assertEqual(result['target_full_builds'],0)
        self.assertEqual(len(observed),1);self.assertEqual(self.meter.summary()['build_calls'],3)
        with self.assertRaises(ValueError):host.probe_dependencies(self.row,self.control,self.config,output,self.host_clock,observe)


if __name__ == '__main__': unittest.main()
