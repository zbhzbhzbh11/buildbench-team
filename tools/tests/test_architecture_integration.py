import importlib.util
import io
import os
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


def load(name):
    p=Path(__file__).resolve().parents[1]/(name+'.py')
    spec=importlib.util.spec_from_file_location('host_'+name,p);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m


class ArchitectureIntegrationTests(unittest.TestCase):
    def test_riscv_profile_and_long_build_timeout_are_supported(self):
        m=load('formal_case_validation');case={'platform':{'distribution':'ubuntu','series':'noble','source_arch':'aarch64','target_arch':'riscv64','direction':'aarch64-to-riscv64'}}
        self.assertEqual(m.build_profile(case)['platform'],'linux/riscv64')
        command=m.docker_command(Path('/source'),Path('/results'),case,'fixture',timeout=7200)
        self.assertIn('timeout 7200 sh',command[-1])

    def test_pinned_offline_profile_enforces_architecture_release_and_no_install(self):
        m=load('build_environment');case={'platform':{'distribution':'ubuntu','series':'noble','source_arch':'amd64','target_arch':'riscv64'}}
        value={'image':'sha256:'+'a'*64,'architecture':'riscv64','distribution':'ubuntu','release':'24.04','series':'noble'}
        self.assertEqual(m.BuildEnvironment.from_dict(value,case).platform,'linux/riscv64')
        for changes in ({'image':'ubuntu:24.04'},{'architecture':'arm64'},{'release':'22.04'},{'network':'host'}):
            with self.assertRaises(ValueError):m.BuildEnvironment.from_dict({**value,**changes},case)
        formal=load('formal_case_validation')
        command=formal.docker_command(Path('/source'),Path('/results'),case,'fixture',build_environment=value)
        self.assertEqual(command[command.index('--network')+1],'none')
        self.assertNotIn('apt-get',command[-1]);self.assertIn('dpkg-checkbuilddeps',command[-1])
        capped=formal.docker_command(Path('/source'),Path('/results'),case,'fixture',timeout=7200,
                                    build_environment={**value,'timeout_seconds':300})
        self.assertIn('timeout 300 sh',capped[-1])

    def test_prepared_distribution_and_release_fail_independently(self):
        m=load('formal_case_validation')
        case={'platform':{'distribution':'ubuntu','series':'noble','target_arch':'arm64'}}
        value={'image':'sha256:'+'a'*64,'architecture':'arm64','distribution':'ubuntu','release':'24.04','series':'noble'}
        script=m.docker_command(Path('/source'),Path('/results'),case,'fixture',build_environment=value)[-1]
        prepare=next(t for t in shlex.split(script) if t.startswith('set -eu') and 'BB_EXPECTED_DISTRIBUTION' in t)
        guards=[line for line in prepare.splitlines() if line.startswith('test "$ID"') or line.startswith('test "$VERSION_ID"')]
        self.assertEqual(len(guards),2,'Both identity checks must fail independently under set -e')
        if shutil.which('sh'):
            for distro,release,expected in [('debian','24.04',1),('ubuntu','22.04',1),('ubuntu','24.04',0)]:
                env={**os.environ,'ID':distro,'VERSION_ID':release,'BB_EXPECTED_DISTRIBUTION':'ubuntu','BB_EXPECTED_RELEASE':'24.04'}
                proc=subprocess.run(['sh','-c','set -eu\n'+'\n'.join(guards)+'\nprintf reached'],env=env,capture_output=True)
                self.assertEqual(proc.returncode,expected)
                self.assertEqual(proc.stdout,b'reached' if expected==0 else b'')

    def test_conflicting_direction_is_rejected(self):
        m=load('formal_case_validation')
        with self.assertRaises(ValueError):m.build_profile({'platform':{'distribution':'ubuntu','series':'noble','source_arch':'amd64','target_arch':'riscv64','direction':'riscv64-to-amd64'}})

    def test_riscv_failed_build_can_be_exported_as_bound_feedback(self):
        m=load('formal_case_validation')
        with tempfile.TemporaryDirectory() as directory:
            out=Path(directory);(out/'target-build.log').write_bytes(b'a.c:1: error: unsupported instruction\n')
            feedback=m.to_build_feedback({'status':'build_failed','exit_code':2,'profile':{'architecture':'riscv64'},
                'candidate_sha256':'a'*64,'environment_sha256':'b'*64},out)
        self.assertEqual(feedback['target_arch'],'riscv64');self.assertEqual(feedback['status'],'failed')

    def test_source_roundtrip_accepts_only_observed_group_write_normalization(self):
        m=load('formal_case_validation');before={'sha256':'a'*64,'mode':0o755}
        self.assertTrue(m.source_roundtrip_equivalent(before,{'sha256':'a'*64,'mode':0o775}))
        self.assertFalse(m.source_roundtrip_equivalent(before,{'sha256':'a'*64,'mode':0o644}))
        self.assertFalse(m.source_roundtrip_equivalent(before,{'sha256':'b'*64,'mode':0o775}))
        self.assertFalse(m.source_roundtrip_equivalent(None,{'sha256':'a'*64,'mode':0o775}))

    def header(self,machine):
        b=bytearray(64);b[:7]=b'\x7fELF\x02\x01\x01';b[18:20]=machine.to_bytes(2,'little');return bytes(b)

    def test_elf_checks_real_machine_and_rejects_architecture_all(self):
        m=load('elf')
        self.assertEqual(m.inspect_elf_header(self.header(243),'riscv64')['machine'],243)
        with self.assertRaises(ValueError):m.inspect_elf_header(self.header(183),'riscv64')
        with self.assertRaises(ValueError):m.inspect_elf_header(self.header(243),'riscv64','all')
        self.assertIsNone(m.inspect_elf_header(b'text','riscv64'))

    def test_deb_payload_is_streamed_without_extracting_links(self):
        m=load('elf');payload=io.BytesIO()
        with tarfile.open(fileobj=payload,mode='w') as tar:
            b=self.header(243);info=tarfile.TarInfo('./usr/lib/libx.so');info.size=len(b);tar.addfile(info,io.BytesIO(b))
            link=tarfile.TarInfo('./usr/lib/link');link.type=tarfile.SYMTYPE;link.linkname='/outside';tar.addfile(link)
        def command(args,**kwargs):kwargs['stdout'].write(payload.getvalue())
        with patch.object(m.subprocess,'run',side_effect=command):
            rows=m.inspect_deb_payload(Path('fixture.deb'),'riscv64','riscv64')
        self.assertEqual(rows[0]['machine'],243);self.assertEqual(len(rows),1)


if __name__=='__main__':unittest.main()
