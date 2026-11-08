"""Temporary archive metadata fixtures; no Agent/model/target build."""
import base64,hashlib,importlib.util,io,os,tarfile,tempfile,unittest
from pathlib import Path
from tools import old_route_worker as worker
from tools.evident_eval import case_batch as b
try:
    from tools import old_route_preparation_overlay as overlay
except ImportError:overlay=None
NATIVE=Path('/mnt/d/竞赛/build-bench/测试结果/generic059-pre-evidence-controller-baseline-20261103/operator_runtime/generic_hosted/native.py')

class PreparationOverlayTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(overlay,'missing explicit input overlay')
        if not NATIVE.is_file():self.skipTest('reviewed archived native unavailable')
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        spec=importlib.util.spec_from_file_location('_native_overlay_fixture',NATIVE)
        self.native=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.native)
    def archive(self,rows):
        path=self.root/'source.tar'
        with tarfile.open(path,'w') as tar:
            for row in rows:
                member=tarfile.TarInfo(row['path']);member.mode=row.get('mode',0o755);member.uid=row.get('uid',0);member.gid=row.get('gid',0);member.mtime=row.get('mtime',1)
                kind=row.get('kind','directory');member.type={'directory':tarfile.DIRTYPE,'file':tarfile.REGTYPE,'symlink':tarfile.SYMTYPE,'hardlink':tarfile.LNKTYPE}[kind]
                member.linkname=row.get('link','');data=row.get('data',b'');member.size=len(data) if kind=='file' else 0
                tar.addfile(member,io.BytesIO(data) if kind=='file' else None)
        return path
    def test_duplicate_directory_inventory_preserves_last_metadata_and_original_bytes(self):
        path=self.archive([dict(path='pkg'),dict(path='pkg/a',kind='file',data=b'hello'),dict(path='pkg',mode=0o700,uid=1000,gid=1000,mtime=2)])
        raw=path.read_bytes()
        with self.assertRaisesRegex(ValueError,'duplicate'):self.native.inspect_tar(path)
        overlay.install(self.native);rows=self.native.inspect_tar(path)
        self.assertEqual(rows[0]['mode'],0o700);self.assertEqual(rows[0]['uid'],1000)
        self.assertEqual(len(rows[0]['duplicate_entries']),1);self.assertEqual(path.read_bytes(),raw)
    def test_conflicting_files_types_hardlinks_and_traversal_remain_refused(self):
        overlay.install(self.native)
        groups=[[dict(path='pkg/a',kind='file',data=b'a'),dict(path='pkg/a',kind='file',data=b'b')],
            [dict(path='pkg'),dict(path='pkg',kind='symlink',link='elsewhere')],
            [dict(path='pkg/a',kind='hardlink',link='pkg/b')],[dict(path='../out')],
            [dict(path='pkg/a',kind='symlink',link='../../escape')]]
        for rows in groups:
            with self.subTest(rows=rows):
                path=self.archive(rows)
                with self.assertRaises(ValueError):self.native.inspect_tar(path)
    def test_identical_file_duplicate_and_explicit_export_strictness_are_retained(self):
        path=self.archive([dict(path='pkg/a',kind='file',data=b'a'),dict(path='pkg/a',kind='file',data=b'a',mtime=2)])
        overlay.install(self.native);self.assertEqual(len(self.native.inspect_tar(path)),1)
        with self.assertRaisesRegex(ValueError,'duplicate'):self.native.inspect_tar(path,allow_identical_duplicates=False)
    def test_signed_orig_retains_full_dsc_relationship_and_rejects_tampering(self):
        archive=self.archive([dict(path='pkg')]);orig=self.root/'demo_1.orig.tar.gz';archive.rename(orig)
        signature=orig.with_name(orig.name+'.asc');signature.write_bytes(b'-----BEGIN PGP SIGNATURE-----\n\n'+base64.b64encode(b'\xc2\x03\x04\x00\x01')+b'\n-----END PGP SIGNATURE-----\n')
        dsc=self.root/'demo_1-1.dsc';dsc.write_text('Source: demo\nVersion: 1-1\nChecksums-Sha256:\n'+''.join(' '+hashlib.sha256(p.read_bytes()).hexdigest()+' '+str(p.stat().st_size)+' '+p.name+'\n' for p in (orig,signature)))
        with self.assertRaises(tarfile.ReadError):self.native._dsc(self.root,{'package':{'name':'demo','version':'1-1'}})
        overlay.install(self.native);_,parts=self.native._dsc(self.root,{'package':{'name':'demo','version':'1-1'}})
        self.assertEqual([p['name'] for p in parts],[orig.name,signature.name]);signature.write_bytes(b'bad')
        with self.assertRaisesRegex(ValueError,'checksum'):self.native._dsc(self.root,{'package':{'name':'demo','version':'1-1'}})
    def test_worker_optional_overlay_hash_binding_and_old_default(self):
        self.assertTrue(callable(getattr(worker,'configure_preparation_overlay',None)))
        self.addCleanup(worker.configure_preparation_overlay,None)
        cfg=dict(agent=dict(zip={'sha256':worker.AGENT_SHA256},entrypoint=worker.ENTRYPOINT),hosted_rounds=dict(native_module=b.ref(NATIVE)),allowed_roots=[str(self.root),str(NATIVE.parent),str(Path(overlay.__file__).parent)])
        worker.configure_preparation_overlay(None);old=worker._native(cfg)
        self.assertFalse(hasattr(old,'_old_route_preparation_overlay'))
        binding=b.ref(Path(overlay.__file__));worker.configure_preparation_overlay(binding);new=worker._native(cfg)
        self.assertEqual(new._old_route_preparation_overlay,binding);self.assertFalse(hasattr(old,'_old_route_preparation_overlay'))
        bad=dict(binding,sha256='0'*64);worker.configure_preparation_overlay(bad)
        with self.assertRaises(ValueError):worker._native(cfg)
    def test_fresh_overlay_exports_original_gitattributes_and_rules_mode(self):
        from tools.tests import test_old_route_sourcepack as fixtures
        if not os.name=='posix':self.skipTest('native Linux source-only fixture')
        fixture=fixtures.SourcepackTests('test_preserves_original_metadata_rules_mode_and_complete_roundtrip')
        fixture.setUp();self.addCleanup(fixture.doCleanups)
        before=fixture.native.tree_state(fixture.source);overlay.install(fixture.native)
        try:result=fixture.native.export_candidate(fixture.workspace,fixture.root/'overlay-export',fixture.case)
        except ValueError as error:self.fail('fresh overlay lost sourcepack preservation: '+str(error))
        restored=fixture.root/'overlay-export/source-package/roundtrip'
        self.assertEqual(fixture.native.tree_state(restored),before)
        self.assertEqual((restored/'debian/.gitattributes').read_bytes(),fixtures.ATTRIBUTES)
        self.assertEqual((restored/'debian/rules').stat().st_mode&0o777,0o755)
        self.assertEqual(result['target_builds'],0)
    def test_sourcepack_companion_is_exactly_hash_bound(self):
        path=self.root/'old_route_preparation_overlay.py';path.write_bytes(Path(overlay.__file__).read_bytes())
        (self.root/'old_route_sourcepack.py').write_text('raise AssertionError("unreviewed companion")')
        spec=importlib.util.spec_from_file_location('_bad_overlay_companion',path);bad=importlib.util.module_from_spec(spec);spec.loader.exec_module(bad)
        with self.assertRaisesRegex(ValueError,'sourcepack_companion'):bad.install(self.native)

if __name__=='__main__':unittest.main()
