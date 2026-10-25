"""Saved R1 proof admission: real files/archives, zero VM/model/builder calls."""
import copy
import hashlib
import importlib
import importlib.util
import json
from pathlib import Path
import tempfile
import tarfile
import unittest
from tools.evident_eval import vm_bridge as bridge, platform_rounds as platform
from tools.evident_eval.tests.test_vm_posix_archive import tar_fixture,sha


class RecoveryProofTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.vm_posix_recovery'),
            'saved-R1 archive proof admission must precede independent build')
        return importlib.import_module('tools.evident_eval.vm_posix_recovery')

    def fixture(self,root):
        from tools.evident_eval import vm_posix_archive as arc
        rows=[]
        for label,data in [('original',b'original'),('candidate',b'fixed'),('roundtrip',b'fixed')]:
            rows+=[dict(path=label,kind='directory',mode=0o755),dict(path=label+'/code',kind='file',mode=0o755,data=data),
                dict(path=label+'/link',kind='symlink',mode=0o777,link='future')]
        tree=root/'trees.tar';tar_fixture(tree,rows);index=arc.validate_archive(tree,roots=['original','candidate','roundtrip'])
        inventories={label:arc.source_inventory(index,label) for label in ['original','candidate','roundtrip']}
        flat=root/'flat';flat.mkdir();(flat/'a.dsc').write_bytes(b'dsc');(flat/'a.tar').write_bytes(b'source')
        delivery=dict(status='verified',dsc='/native/job/workspace/output/agent-delivery/a.dsc',dsc_sha256=sha(b'dsc'),
            candidate_hash=platform.digest(inventories['candidate']),roundtrip_inventory_sha256=platform.digest(inventories['candidate']),source_files=[dict(name='a.tar',bytes=6,sha256=sha(b'source'))])
        raw=dict(schema='evident-vm-agent-receipt-v1',case_id=bridge.ECTRANS,round=1,request_sha256='1'*64,
            original_inventory=inventories['original'],candidate_inventory=inventories['candidate'],roundtrip_inventory=inventories['roundtrip'],
            delivery=delivery,agent_process=dict(exit_code=0,cleanup_error=None,watchdog_timeout=False))
        raw['result']=dict(model_status='completed',stop_reason='model_finish',agent_delivery=copy.deepcopy(delivery),agent_process=copy.deepcopy(raw['agent_process']))
        receipt=root/'receipt.json';receipt.write_bytes(json.dumps(raw).encode())
        origin=dict(case_id=bridge.ECTRANS,round=1,request_sha256='1'*64,receipt_sha256=sha(receipt.read_bytes()),
            original_hash=platform.digest(inventories['original']),candidate_hash=platform.digest(inventories['candidate']),
            worktree_hash=platform.digest(inventories['candidate']),dsc_sha256=sha(b'dsc'),Agent_ZIP_sha256=bridge.PACKAGE_SHA)
        origin['archive_sha256']='2'*64
        returned=dict(request_sha256='1'*64,receipt=dict(path=str(receipt),sha256=origin['receipt_sha256']),archive=dict(sha256='2'*64))
        proof=dict(schema='evident-posix-saved-R1-audit-v1',case_id=bridge.ECTRANS,round=1,request_sha256='1'*64,
            receipt_sha256=origin['receipt_sha256'],candidate_hash=origin['candidate_hash'],dsc_sha256=origin['dsc_sha256'],
            original_hash=origin['original_hash'],source_tree_archive_sha256=sha(tree.read_bytes()),
            origin_archive_sha256='2'*64,
            source_tree_restore_verified=True,replay=dict(verified=True,net_modified=True),quality=dict(status='clean',net_modified=True),
            model_calls=0,Agent_started=False)
        return origin,returned,proof,tree,index,flat

    def test_exact_saved_candidate_admitted_without_host_source_tree(self):
        m=self.module()
        with tempfile.TemporaryDirectory() as tmp:
            args=self.fixture(Path(tmp));result=m.verify_saved_r1(*args)
            self.assertTrue(result['verified']);self.assertEqual(result['candidate_hash'],args[0]['candidate_hash'])
            self.assertFalse(result['host_source_tree_required'])
            self.assertFalse((Path(tmp)/'original-source').exists())

    def test_wrong_case_round_source_modes_DSC_or_native_proof_is_rejected(self):
        m=self.module()
        with tempfile.TemporaryDirectory() as tmp:
            args=self.fixture(Path(tmp))
            mutations=[lambda a:a[0].update(case_id=bridge.PYBIGWIG),lambda a:a[0].update(round=2),
                lambda a:a[2].update(candidate_hash='0'*64),lambda a:a[2].update(receipt_sha256='0'*64),
                lambda a:a[2].update(source_tree_restore_verified=False),lambda a:a[2].update(model_calls=1),
                lambda a:a[4]['entries'][1].update(mode=0o644)]
            for mutate in mutations:
                bad=copy.deepcopy(args);mutate(bad)
                with self.subTest(mutate=mutate),self.assertRaises(ValueError):m.verify_saved_r1(*bad)
            (args[-1]/'a.tar').write_bytes(b'tamper')
            with self.assertRaises(ValueError):m.verify_saved_r1(*args)

    def test_second_build_intent_for_same_recovery_is_always_refused(self):
        m=self.module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);first=m.claim_build_once(root,'a'*64,'b'*64)
            self.assertEqual(first['candidate_hash'],'b'*64)
            with self.assertRaises(FileExistsError):m.claim_build_once(root,'a'*64,'b'*64)
            self.assertEqual(json.loads((root/'recovered-build-intent.json').read_bytes()),first)

    def test_quilt_auto_patch_metadata_keeps_distinct_worktree_and_delivered_tree_identities(self):
        m=self.module()
        from tools.evident_eval import vm_posix_archive as arc
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);origin,returned,proof,tree,index,flat=self.fixture(root)
            with tarfile.open(tree) as t:
                rows=[]
                for member in t:
                    row=dict(path=member.name,mode=member.mode,kind='directory' if member.isdir() else 'symlink' if member.issym() else 'file')
                    if member.issym():row['link']=member.linkname
                    elif member.isfile():row['data']=t.extractfile(member).read()
                    rows.append(row)
            for label in ['candidate','roundtrip']:
                rows.append(dict(path=label+'/debian/source/format',kind='file',mode=0o644,data=b'3.0 (quilt)\n'))
                rows.append(dict(path=label+'/debian/patches/series',kind='file',mode=0o644,data=b'base\n'+(b'debian-changes-1\n' if label=='roundtrip' else b'')))
            rows.append(dict(path='roundtrip/debian/patches/debian-changes-1',kind='file',mode=0o644,data=b'patch\n'))
            tar_fixture(tree,rows);index=arc.validate_archive(tree,roots=['original','candidate','roundtrip'])
            raw=json.loads(Path(returned['receipt']['path']).read_bytes())
            raw['candidate_inventory']=arc.source_inventory(index,'candidate');raw['roundtrip_inventory']=arc.source_inventory(index,'roundtrip')
            raw['delivery'].update(candidate_hash=platform.digest(raw['candidate_inventory']),
                roundtrip_inventory_sha256=platform.digest(raw['roundtrip_inventory']),identity=dict(Version='1'),
                metadata_changes=['debian/patches/debian-changes-1','debian/patches/series'])
            raw['result']['agent_delivery']=copy.deepcopy(raw['delivery'])
            Path(returned['receipt']['path']).write_bytes(json.dumps(raw).encode())
            origin.update(candidate_hash=raw['delivery']['roundtrip_inventory_sha256'],worktree_hash=raw['delivery']['candidate_hash'],receipt_sha256=sha(Path(returned['receipt']['path']).read_bytes()))
            returned['receipt']['sha256']=origin['receipt_sha256']
            proof.update(candidate_hash=origin['candidate_hash'],receipt_sha256=origin['receipt_sha256'],source_tree_archive_sha256=sha(tree.read_bytes()))
            try:result=m.verify_saved_r1(origin,returned,proof,tree,index,flat)
            except ValueError as error:self.fail('valid quilt export normalization must retain both hashes: '+str(error))
            self.assertTrue(result['verified']);self.assertNotEqual(origin['worktree_hash'],origin['candidate_hash'])

    def test_missing_quality_or_non_finish_Agent_is_never_salvaged(self):
        m=self.module()
        with tempfile.TemporaryDirectory() as tmp:
            args=self.fixture(Path(tmp));base_raw=json.loads(Path(args[1]['receipt']['path']).read_bytes())
            for field,value in [('model_status','error'),('stop_reason','budget_exhausted')]:
                bad=copy.deepcopy(args);raw=copy.deepcopy(base_raw);raw['result'][field]=value
                Path(bad[1]['receipt']['path']).write_bytes(json.dumps(raw).encode());digest=sha(Path(bad[1]['receipt']['path']).read_bytes())
                bad[0]['receipt_sha256']=bad[1]['receipt']['sha256']=bad[2]['receipt_sha256']=digest
                with self.subTest(field=field),self.assertRaises(ValueError):m.verify_saved_r1(*bad)
            Path(args[1]['receipt']['path']).write_bytes(json.dumps(base_raw).encode())
            for status in [None,'unknown']:
                bad=copy.deepcopy(args);bad[2]['quality']=dict(status=status,net_modified=True)
                with self.subTest(status=status),self.assertRaises(ValueError):m.verify_saved_r1(*bad)

    def test_returned_archive_is_bound_to_native_audit(self):
        m=self.module()
        with tempfile.TemporaryDirectory() as tmp:
            args=self.fixture(Path(tmp));args[2]['origin_archive_sha256']='9'*64
            with self.assertRaises(ValueError):m.verify_saved_r1(*args)


if __name__=='__main__':unittest.main()
