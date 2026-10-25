import hashlib, json, os, pathlib, shutil, subprocess, tempfile, unittest
from unittest.mock import patch
from tools.evident_eval.validator import Builder


@unittest.skipUnless(shutil.which('dpkg-deb'),'Debian artifact checks run on Linux')
class Validator(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup)
        self.root=pathlib.Path(self.t.name);self.out=self.root/'out';self.out.mkdir()
        self.ws=self.root/'ws';self.repo=self.ws/'work/repo';(self.repo/'debian').mkdir(parents=True)
        (self.ws/'output').mkdir();self.run=self.root/'run';self.run.mkdir()
        (self.repo/'debian/control').write_text('Source: toy\n\nPackage: toy-bin\nArchitecture: any\n')
        (self.repo/'debian/changelog').write_text('toy (1.0) unstable; urgency=low\n')
        shutil.copytree(self.repo,self.ws/'original-source')
        self.case={'case_id':'fixture','package':{'name':'toy','version':'1.0'},'platform':{'target_arch':'x86_64','series':'jammy'}}
    def artifacts(self,source='toy',version='1.0',arch='amd64',package='toy-bin'):
        tree=self.root/'binary';(tree/'DEBIAN').mkdir(parents=True)
        (tree/'DEBIAN/control').write_text('Package: '+package+'\nSource: '+source+'\nVersion: '+version+
            '\nArchitecture: '+arch+'\nMaintainer: Test <test@example.com>\nDescription: fixture\n')
        deb=self.out/'toy-bin_1.0_amd64.deb'
        subprocess.run(['dpkg-deb','--build',str(tree),str(deb)],check=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        digest=hashlib.sha256(deb.read_bytes()).hexdigest()
        changes=self.out/'toy_1.0_amd64.changes'
        changes.write_text('Format: 1.8\nSource: toy\nBinary: toy-bin\nVersion: 1.0\nArchitecture: '+('all' if arch=='all' else 'amd64')+'\nChecksums-Sha256:\n '+
            digest+' '+str(deb.stat().st_size)+' '+deb.name+'\n')
        return deb,changes
    def verify(self,candidate=None):
        from tools.evident_eval.source import inventory
        candidate=candidate or hashlib.sha256(json.dumps(inventory(self.repo),sort_keys=True).encode()).hexdigest()
        execute=subprocess.run
        def docker(cmd,**kwargs):
            if cmd[:3]==['docker','image','inspect']:
                return subprocess.CompletedProcess(cmd,0,json.dumps([{'Architecture':'amd64','Id':'fixture-image'}]).encode(),b'')
            if cmd[:2]==['docker','run']:
                destination=self.ws/'output/build-01'
                for p in self.out.iterdir():shutil.copy2(p,destination/p.name)
                (destination/'phase').write_text('artifacts')
                return subprocess.CompletedProcess(cmd,0)
            return execute(cmd,**kwargs)
        with patch('tools.evident_eval.validator.subprocess.run',side_effect=docker):
            return Builder(self.ws,self.case,self.run)(candidate)
    def rejected(self,reason):
        result=self.verify()
        self.assertEqual(result['status'],'environment_error',result)
        self.assertIn(reason,result['verification_error'])
    def test_current_source_binary_is_accepted(self):
        self.artifacts();result=self.verify()
        self.assertEqual(result['status'],'success')
        self.assertEqual([x['name'] for x in result['artifacts']],['toy-bin_1.0_amd64.deb'])
    def test_full_source_and_binary_changes_need_a_verified_source_package(self):
        _,changes=self.artifacts()
        payload=self.out/'toy_1.0.tar.xz';payload.write_bytes(b'fixture source bytes')
        checksum=hashlib.sha256(payload.read_bytes()).hexdigest()
        dsc=self.out/'toy_1.0.dsc';dsc.write_text('Source: toy\nVersion: 1.0\nChecksums-Sha256:\n '+checksum+' '+str(payload.stat().st_size)+' '+payload.name+'\n')
        text=changes.read_text().replace('Architecture: amd64','Architecture: source amd64')
        for path in (dsc,payload):text+=' '+hashlib.sha256(path.read_bytes()).hexdigest()+' '+str(path.stat().st_size)+' '+path.name+'\n'
        changes.write_text(text)
        self.assertEqual(self.verify()['status'],'success')
    def test_source_architecture_without_dsc_is_rejected(self):
        _,changes=self.artifacts();changes.write_text(changes.read_text().replace('Architecture: amd64','Architecture: source amd64'))
        self.rejected('source_package_missing')
    def test_stale_binary_source_cannot_pass_with_correct_changes_header(self):
        self.artifacts(source='old-core')
        self.rejected('binary_identity_mismatch')
    def test_wrong_binary_architecture_is_rejected(self):
        self.artifacts(arch='arm64')
        self.rejected('binary_identity_mismatch')
    def test_wrong_binary_version_is_rejected(self):
        self.artifacts(version='0.9')
        self.rejected('binary_identity_mismatch')
    def test_undeclared_binary_package_is_rejected(self):
        self.artifacts(package='unrelated')
        self.rejected('binary_identity_mismatch')
    def test_changes_checksum_does_not_match_artifact(self):
        deb,_=self.artifacts();deb.write_bytes(deb.read_bytes()+b'tampered')
        self.rejected('changes_checksum_mismatch')
    def test_wrong_changes_source_is_rejected(self):
        _,changes=self.artifacts();changes.write_text(changes.read_text().replace('Source: toy','Source: old-core'))
        self.rejected('changes_identity_mismatch')
    def test_architecture_independent_binary_is_accepted(self):
        self.artifacts(arch='all');self.assertEqual(self.verify()['status'],'success')
    def test_automatic_dbgsym_binary_is_accepted(self):
        self.artifacts(package='toy-bin-dbgsym');self.assertEqual(self.verify()['status'],'success')
    def test_wrong_candidate_hash_stops_before_launching_build(self):
        with self.assertRaisesRegex(ValueError,'build_candidate_hash_mismatch'):self.verify('0'*64)
        self.assertFalse((self.ws/'output/build-01/launch.json').exists())

def toy_source(repo,payload):
    (repo/'debian/source').mkdir(parents=True,exist_ok=True)
    (repo/'debian/control').write_text('Source: toy\nSection: misc\nPriority: optional\nMaintainer: Test <test@example.com>\nStandards-Version: 4.5.0\n\nPackage: toy\nArchitecture: any\nDescription: fixture\n')
    (repo/'debian/changelog').write_text('toy (1.0) unstable; urgency=low\n\n  * Test.\n\n -- Test <test@example.com>  Wed, 14 Oct 2026 00:00:00 +0000\n')
    (repo/'debian/source/format').write_text('3.0 (native)\n')
    rules='#!/usr/bin/make -f\n.PHONY: clean build build-arch build-indep binary binary-arch binary-indep\nclean:\n\trm -rf debian/toy debian/files\nbuild build-arch build-indep binary-indep:\n\t:\nbinary: binary-arch\nbinary-arch:\n\tmkdir -p debian/toy/DEBIAN debian/toy/usr/share/toy\n\tcp payload debian/toy/usr/share/toy/payload\n\tdpkg-gencontrol -Pdebian/toy\n\tdpkg-deb --build debian/toy ../toy_1.0_amd64.deb\n\tdpkg-distaddfile toy_1.0_amd64.deb misc optional\n'
    (repo/'debian/rules').write_text(rules);(repo/'debian/rules').chmod(0o755)
    (repo/'payload').write_text(payload)


@unittest.skipUnless(os.environ.get('EVIDENT_TEST_CACHE_IMAGE') and shutil.which('docker'),
                     'optional tiny Docker build; set EVIDENT_TEST_CACHE_IMAGE')
class CachedBuild(unittest.TestCase):
    def test_old_cached_repo_and_artifacts_do_not_replace_current_candidate(self):
        self.check_candidate()
    def test_unprivileged_build_helpers_can_read_candidate_source(self):
        self.check_candidate(unprivileged=True)
    def check_candidate(self,unprivileged=False):
        with tempfile.TemporaryDirectory() as t:
            root=pathlib.Path(t);ws=root/'ws';repo=ws/'work/repo';(repo/'debian/source').mkdir(parents=True)
            toy_source(repo,'current candidate\n');(ws/'output').mkdir()
            if unprivileged:
                rules=repo/'debian/rules'
                rules.write_text(rules.read_text().replace('\n\t:\n','\n\trunuser -u nobody -- cat "$(CURDIR)/payload" >/dev/null\n'))
            shutil.copytree(repo,ws/'original-source');run=root/'run';run.mkdir()
            case={'case_id':'fixture','package':{'name':'toy','version':'1.0'},'platform':{'target_arch':'x86_64','series':'jammy'}}
            from tools.evident_eval.source import inventory
            candidate=hashlib.sha256(json.dumps(inventory(repo),sort_keys=True).encode()).hexdigest()
            execute=subprocess.run
            def no_network(cmd,**kwargs):
                if cmd[:2]==['docker','run']:cmd=cmd[:2]+['--network','none']+cmd[2:]
                return execute(cmd,**kwargs)
            with patch.dict('tools.evident_eval.validator.CACHES',{'toy':os.environ['EVIDENT_TEST_CACHE_IMAGE']}),patch('tools.evident_eval.validator.subprocess.run',side_effect=no_network):
                result=Builder(ws,case,run,timeout=30)(candidate)
            self.assertEqual(result['status'],'success',result)
            self.assertEqual([x['name'] for x in result['artifacts']],['toy_1.0_amd64.deb'])
            unpack=root/'unpack'
            execute(['dpkg-deb','-x',str(ws/'output/build-01/toy_1.0_amd64.deb'),str(unpack)],check=True)
            self.assertEqual((unpack/'usr/share/toy/payload').read_text(),'current candidate\n')
