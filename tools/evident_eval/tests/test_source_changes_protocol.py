import hashlib
import json
import pathlib
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from tools.evident_eval.locked_builder import verify_dsc
from tools.evident_eval.validator import verify_artifacts


@unittest.skipUnless(shutil.which('dpkg-source') and shutil.which('dpkg-deb'),'real Debian source-package protocol')
class SourceChangesProtocol(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory();self.addCleanup(self.temporary.cleanup)
        self.root=pathlib.Path(self.temporary.name);self.out=self.root/'artifacts';self.out.mkdir()
        self.original=self.make_source(self.root/'original','unchanged\n')
        self.repo=self.root/'submitted'
        subprocess.run(['dpkg-source','--no-check','-x',str(self.original),str(self.repo)],check=True,capture_output=True)
        package=self.root/'binary';(package/'DEBIAN').mkdir(parents=True)
        (package/'DEBIAN/control').write_text('Package: toy-bin\nSource: toy\nVersion: 1.0-1\nArchitecture: amd64\nMaintainer: Test <test@example.invalid>\nDescription: fixture\n')
        self.binary=self.out/'toy-bin_1.0-1_amd64.deb'
        subprocess.run(['dpkg-deb','--build',str(package),str(self.binary)],check=True,capture_output=True)
        self.case={'package':{'name':'toy','version':'1.0-1'}}
        self.copy_source(self.original)

    def make_source(self,folder,payload):
        repo=folder/'tree';(repo/'debian/source').mkdir(parents=True)
        (repo/'payload').write_text(payload)
        (repo/'debian/source/format').write_text('3.0 (quilt)\n')
        (repo/'debian/control').write_text('Source: toy\nSection: misc\nPriority: optional\nMaintainer: Test <test@example.invalid>\nStandards-Version: 4.6.2\n\nPackage: toy-bin\nArchitecture: any\nDescription: fixture\n')
        (repo/'debian/changelog').write_text('toy (1.0-1) unstable; urgency=low\n\n  * Fixture.\n\n -- Test <test@example.invalid>  Fri, 16 Oct 2026 00:00:00 +0000\n')
        (repo/'debian/rules').write_text('#!/usr/bin/make -f\n%:\n\t:\n');(repo/'debian/rules').chmod(0o755)
        with tarfile.open(folder/'toy_1.0.orig.tar.gz','w:gz') as archive:archive.add(repo/'payload',arcname='toy-1.0/payload')
        subprocess.run(['dpkg-source','-b',str(repo)],cwd=folder,check=True,capture_output=True)
        return folder/'toy_1.0-1.dsc'

    def copy_source(self,dsc):
        source=verify_dsc(dsc)
        for path in [dsc,*[dsc.parent/item['name'] for item in source['source_files']]]:shutil.copy2(path,self.out/path.name)
        self.changes()

    def changes(self,omit_debian=False):
        names=[self.binary.name,'toy_1.0-1.dsc']
        if not omit_debian:names.append('toy_1.0-1.debian.tar.xz')
        text='Format: 1.8\nSource: toy\nBinary: toy-bin\nVersion: 1.0-1\nArchitecture: source amd64\nChecksums-Sha256:\n'
        for name in names:
            path=self.out/name;text+=' '+hashlib.sha256(path.read_bytes()).hexdigest()+' '+str(path.stat().st_size)+' '+name+'\n'
        (self.out/'toy_1.0-1_amd64.changes').write_text(text)

    def test_unchanged_orig_may_be_omitted_from_changes_with_full_tree_proof(self):
        audit=self.root/'source-evidence.json'
        artifacts=verify_artifacts(self.out,self.case,'amd64',self.repo,source_evidence_path=audit)
        self.assertEqual([item['name'] for item in artifacts],[self.binary.name])
        proof=json.loads(audit.read_text());self.assertTrue(proof['same_full_tree'])
        self.assertEqual(proof['dsc_only_attachments'],['toy_1.0.orig.tar.gz'])

    def test_matching_dsc_checksums_do_not_justify_a_different_source_tree(self):
        alternative=self.make_source(self.root/'different','changed\n');self.copy_source(alternative)
        with self.assertRaisesRegex(ValueError,'source_package_tree_mismatch'):
            verify_artifacts(self.out,self.case,'amd64',self.repo)

    def test_non_orig_source_attachment_must_still_be_listed_in_changes(self):
        self.changes(omit_debian=True)
        with self.assertRaisesRegex(ValueError,'source_package_changes_mismatch'):
            verify_artifacts(self.out,self.case,'amd64',self.repo)

    def test_missing_orig_bytes_are_not_accepted_via_the_changes_exception(self):
        (self.out/'toy_1.0.orig.tar.gz').unlink()
        with self.assertRaisesRegex(ValueError,'source_checksum_mismatch'):
            verify_artifacts(self.out,self.case,'amd64',self.repo)

    def test_source_format_cannot_change_while_package_identity_stays_the_same(self):
        dsc=self.out/'toy_1.0-1.dsc';dsc.write_text(dsc.read_text().replace('Format: 3.0 (quilt)','Format: 3.0 (native)'));self.changes()
        with self.assertRaisesRegex(ValueError,'source_package_format_mismatch'):
            verify_artifacts(self.out,self.case,'amd64',self.repo)
