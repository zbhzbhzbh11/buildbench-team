import copy
import hashlib
import pathlib
import tempfile
import unittest
import subprocess
import shutil
import os

from tools.evident_eval.locked_builder import verify_dsc, cache_key, verify_materials, check_archives, verify_runtime_code, dependency_directory, execution_manifest


class Locked(unittest.TestCase):
    def test_tree_identity_rejects_external_links_and_keeps_internal_links(self):
        from tools.evident_eval.locked_builder import tree_manifest
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);(root/'target').write_text('content');(root/'link').symlink_to('target')
            manifest=tree_manifest(root)
            self.assertTrue(any(x.get('target')=='target' for x in manifest['entries']))
            (root/'link').unlink();(root/'link').symlink_to('../escape')
            with self.assertRaisesRegex(ValueError,'external_source_link'):tree_manifest(root)

    @unittest.skipUnless(shutil.which('dpkg-source'),'real Debian source roundtrip')
    def test_source_pin_and_missing_dependency_stop_before_any_builder_launch(self):
        from test_validator import toy_source
        from tools.evident_eval.locked_builder import build_source,runtime_code_identity
        from tools.evident_eval.source import sha
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);repo=root/'toy';repo.mkdir();toy_source(repo,'micro')
            subprocess.run(['dpkg-source','-b','toy'],cwd=root,check=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
            dsc=root/'toy_1.0.dsc'
            contract={'case_id':'toy','package':{'name':'toy','version':'1.0'},'dependencies':[],'coverage':'local_smoke','target_arch':'arm64','contract_sha256':'a'*64,'build':{}}
            execution={'source_sha256':'0'*64,'runtime_code':runtime_code_identity()}
            receipt=build_source(dsc,contract,root/'pin',source_origin='original_fallback',execution=execution)
            self.assertEqual(receipt['source_origin'],'original_fallback')
            self.assertIn('source_attestation_mismatch',receipt['blockers'])
            self.assertNotIn('command',receipt)
            execution['source_sha256']=sha(dsc)
            contract['dependencies']=[{'package':'missing','version':'1','arch':'arm64','filename':'missing.deb','sha256':'f'*64}]
            receipt=build_source(dsc,contract,root/'missing',source_origin='candidate',execution=execution)
            self.assertTrue(any('dependency_unavailable' in b for b in receipt['blockers']))
            self.assertNotIn('command',receipt)
            self.assertFalse((root/'missing/build.log').exists())

    @unittest.skipUnless(shutil.which('dpkg-source') and os.environ.get('EVIDENT_TEST_CACHE_IMAGE'),'real immutable Docker image architecture check')
    def test_wrong_image_architecture_is_rejected_without_building(self):
        import json
        from test_validator import toy_source
        from tools.evident_eval.locked_builder import build_source,runtime_code_identity
        from tools.evident_eval.source import sha
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);repo=root/'toy';repo.mkdir();toy_source(repo,'micro')
            subprocess.run(['dpkg-source','-b','toy'],cwd=root,check=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
            dsc=root/'toy_1.0.dsc';image=json.loads(subprocess.check_output(['docker','image','inspect',os.environ['EVIDENT_TEST_CACHE_IMAGE']]))[0]
            wrong='arm64' if image['Architecture']=='amd64' else 'amd64'
            contract={'case_id':'toy','package':{'name':'toy','version':'1.0'},'dependencies':[],'coverage':'local_smoke','target_arch':wrong,'contract_sha256':'a'*64,'build':{}}
            execution={'source_sha256':sha(dsc),'runtime_code':runtime_code_identity(),'image_id':image['Id']}
            receipt=build_source(dsc,contract,root/'wrong',source_origin='candidate',execution=execution)
            self.assertIn('target_architecture_mismatch',receipt['blockers'])
            self.assertNotIn('command',receipt)

    def test_effective_timeout_is_explicit_derived_manifest_only(self):
        original={'build':{'timeout_seconds':3600,'jobs':2}}
        derived=execution_manifest(original,{'build':{'effective_timeout_seconds':14400,'jobs':2}})
        self.assertEqual(derived['build']['timeout_seconds'],14400)
        self.assertEqual(original['build']['timeout_seconds'],3600)
        self.assertEqual(derived['build']['jobs'],2)

    def test_dependency_paths_follow_declared_layout_and_cannot_escape(self):
        contract={'build':{'dependency_dirs':['dependencies/ubuntu-plucky-all','dependencies/ubuntu-plucky-arm64']}}
        self.assertEqual(str(dependency_directory(contract,'arm64')), 'dependencies/ubuntu-plucky-arm64')
        contract['build']['dependency_dirs']=['../escape-arm64']
        with self.assertRaisesRegex(ValueError,'unsafe_dependency'): dependency_directory(contract,'arm64')

    def test_changed_executed_module_invalidates_run_lock(self):
        from tools.evident_eval.locked_builder import runtime_code_identity
        lock=runtime_code_identity()
        self.assertEqual(verify_runtime_code(lock),lock)
        lock[0]['sha256']='0'*64
        with self.assertRaisesRegex(ValueError,'runtime_code_changed'): verify_runtime_code(lock)
        with self.assertRaisesRegex(ValueError,'runtime_code_changed'): verify_runtime_code([])

    def test_detached_orig_signature_is_verified_but_not_opened_as_tar(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);dsc=self.source(root)
            (root/'toy_1.tar.gz').rename(root/'toy_1.tar.gz.asc')
            dsc.write_text(dsc.read_text().replace('toy_1.tar.gz','toy_1.tar.gz.asc'))
            check_archives(dsc)

    def test_clearsigned_dsc_is_parsed_without_treating_signature_as_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            dsc = self.source(pathlib.Path(directory))
            dsc.write_text('-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA512\n\n'+dsc.read_text()+'\n-----BEGIN PGP SIGNATURE-----\nignored\n-----END PGP SIGNATURE-----\n')
            self.assertEqual(verify_dsc(dsc)['identity']['Source'], 'toy')

    def source(self, root):
        payload = root/'toy_1.tar.gz'; payload.write_bytes(b'not unpacked before validation')
        digest = hashlib.sha256(payload.read_bytes()).hexdigest()
        dsc = root/'toy_1.dsc'
        dsc.write_text('Source: toy\nVersion: 1\nChecksums-Sha256:\n '+digest+' '+str(payload.stat().st_size)+' '+payload.name+'\n')
        return dsc

    def test_changed_source_and_unsafe_reference_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory); dsc = self.source(root)
            self.assertEqual(verify_dsc(dsc)['identity'], {'Source': 'toy', 'Version': '1'})
            (root/'toy_1.tar.gz').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'checksum'): verify_dsc(dsc)
            dsc.write_text(dsc.read_text().replace('toy_1.tar.gz','../escape'))
            with self.assertRaisesRegex(ValueError, 'unsafe'): verify_dsc(dsc)

    def test_wrong_deb_bytes_rejected_even_if_metadata_claims_match(self):
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory)/'gcc.deb'; path.write_bytes(b'wrong')
            dep = {'package': 'gcc', 'version': '4:13', 'arch': 'amd64', 'sha256': 'b'*64}
            with self.assertRaisesRegex(ValueError, 'dependency_checksum'):
                verify_materials({'dependencies': [dep]}, {'b'*64: str(path)})
            with self.assertRaisesRegex(ValueError, 'dependency_unavailable'):
                verify_materials({'dependencies': [dep]}, {})

    def test_contract_options_backend_runtime_and_source_invalidate_cache(self):
        args = {'source': 'a'*64, 'contract': 'b'*64, 'dependencies': [], 'backend': 'c'*64,
                'architecture': 'arm64', 'options': ['parallel=2'], 'execution': 'qemu', 'resources': {'memory': 4}}
        original = cache_key(**args)
        for key, replacement in [('source','d'*64), ('contract','e'*64), ('dependencies',['f'*64]),
                                 ('backend','g'*64), ('architecture','amd64'), ('execution','native'),
                                 ('options',[]), ('resources',{'memory':8})]:
            changed = copy.deepcopy(args); changed[key] = replacement
            self.assertNotEqual(cache_key(**changed), original)
