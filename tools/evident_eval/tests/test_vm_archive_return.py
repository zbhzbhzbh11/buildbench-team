"""Archive-only VMLink transport boundary; real tar/files, no SSH/model calls."""
import contextlib
import copy
import io
import json
from pathlib import Path
import tempfile
import tarfile
import unittest
from unittest.mock import patch
from tools.evident_eval import vm_link as link
from tools.evident_eval.tests.test_vm_posix_archive import tar_fixture,sha


class SFTP:
    def __init__(self,path):self.path=path
    def get_channel(self):return self
    def settimeout(self,value):pass
    def open(self,path,mode):
        if path!='/native/archive.tar' or mode!='rb':raise AssertionError('unexpected remote write/path')
        return self.path.open('rb')


class Client:
    def __init__(self,path):self.path=path
    @contextlib.contextmanager
    def open_sftp(self):yield SFTP(self.path)


class ArchiveReturnTests(unittest.TestCase):
    def fixture(self,root):
        request=dict(attempt_id='a'*32,case_id='case',round=1,config_sha256='f'*64,
            config_binding_sha256='b'*64,broker=dict(binding=dict(session_id='c'*32)))
        raw=dict(schema='evident-vm-agent-receipt-v1',
            **{k:request[k] for k in ('attempt_id','case_id','round','config_sha256','config_binding_sha256')},
            binding=request['broker']['binding'],request_sha256=link.digest(request),
            vm_uuid=link.VM_UUID,engine_id=link.ENGINE,agent_process=dict(exit_code=0,cleanup_error=None),
            final_probe=dict(complete=True,processes=[],containers=[]),files=[
                dict(path='workspace/source/run',bytes=3,sha256=sha(b'run'),mode=0o755),
                dict(path='workspace/source/link',link='missing',mode=0o777)])
        rb=(json.dumps(raw)+'\n').encode();path=root/'native.tar'
        tar_fixture(path,[dict(path='receipt.json',kind='file',mode=0o600,data=rb),
            dict(path='workspace/source/run',kind='file',mode=0o755,data=b'run'),
            dict(path='workspace/source/link',kind='symlink',mode=0o777,link='missing')])
        meta=dict(path='/native/archive.tar',bytes=path.stat().st_size,sha256=sha(path.read_bytes()),
            receipt_sha256=sha(rb),receipt_mode=0o600)
        obj=link.VMLink({},'/opt/buildbench-results/runner-vm-v1/sessions/fixture');obj.client=Client(path)
        return obj,request,raw,meta

    def test_archive_only_returns_verified_tar_and_manifest_when_Windows_symlinks_forbidden(self):
        self.assertTrue(hasattr(link.VMLink,'fetch_archive'),'explicit archive-only transport must exist')
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);obj,request,raw,meta=self.fixture(root)
            with patch.object(obj,'receipt',return_value=raw),patch.object(obj,'_export_job_archive',return_value=meta), \
                 patch.object(Path,'symlink_to',side_effect=OSError(1314,'no symlink privilege')):
                value=obj.fetch_job(obj.root+'/jobs/'+request['attempt_id'],root/'download',request,archive_only=True)
            self.assertFalse(value['source_tree_materialized'])
            self.assertEqual(sha(Path(value['archive']['path']).read_bytes()),meta['sha256'])
            self.assertTrue(Path(value['receipt']['path']).is_file())
            self.assertFalse((root/'download/workspace').exists())
            self.assertEqual(json.loads(Path(value['receipt']['path']).read_bytes()),raw)

    def test_wrong_receipt_export_hash_never_produces_a_verified_index(self):
        self.assertTrue(hasattr(link.VMLink,'fetch_archive'))
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);obj,request,raw,meta=self.fixture(root);meta['receipt_sha256']='0'*64
            with patch.object(obj,'receipt',return_value=raw),patch.object(obj,'_export_job_archive',return_value=meta):
                with self.assertRaises(ValueError):obj.fetch_archive(obj.root+'/jobs/'+request['attempt_id'],root/'download',request)
            self.assertFalse((root/'download/archive-view').exists())
            self.assertFalse((root/'download/workspace').exists())

    def test_saved_archive_export_never_creates_or_rewrites_old_cache(self):
        import hashlib,sys,contextlib
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);job=root/'session/jobs/old';job.mkdir(parents=True)
            (job/'data').write_bytes(b'a')
            raw=dict(files=[dict(path='data',bytes=1,sha256=sha(b'a'),mode=0o644)])
            (job/'receipt.json').write_bytes(json.dumps(raw).encode())
            obj=object.__new__(link.VMLink);obj.root=str(root/'session')
            def local(code,*args,**kwargs):
                out=io.StringIO()
                with patch.object(sys,'argv',['fixture',*map(str,args)]),contextlib.redirect_stdout(out):exec(compile(code,'readonly-export','exec'),{})
                return out.getvalue().encode()
            obj.python=local
            for cached in [False,True]:
                archive=job/'host-evidence-export.tar'
                if cached:archive.write_bytes(b'bad cache, preserve exactly')
                before={p.name:sha(p.read_bytes()) for p in job.iterdir()}
                try:obj._export_job_archive(job,raw,read_only=True)
                except (ValueError,AssertionError,tarfile.TarError,FileNotFoundError):pass
                except TypeError as error:self.fail('readonly cache export must be supported: '+str(error))
                else:self.fail('missing/corrupt saved archive must stop, not create a new old-job export')
                self.assertEqual({p.name:sha(p.read_bytes()) for p in job.iterdir()},before)


class RawLinkTargetTests(unittest.TestCase):
    """Run the actual guest export script; virtualize only the OS link on Windows."""
    def export(self,expected,actual,*,is_link=True):
        import os,sys
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);job=root/'session/jobs/fixture';job.mkdir(parents=True)
            name='workspace/source/link';p=job/name;p.parent.mkdir(parents=True)
            p.write_bytes(b'OS-link fixture; not a real source file')
            raw=dict(files=[dict(path=name,link=expected,mode=0o777)])
            receipt=json.dumps(raw).encode();(job/'receipt.json').write_bytes(receipt)
            archive=job/'host-evidence-export.tar'
            tar_fixture(archive,[dict(path='receipt.json',kind='file',mode=0o600,data=receipt),
                dict(path=name,kind='symlink',mode=0o777,link=expected)])
            before=archive.read_bytes();original_link=Path.is_symlink;original_readlink=os.readlink
            obj=object.__new__(link.VMLink);obj.root=str(root/'session')
            def local(code,*args,**kwargs):
                out=io.StringIO()
                with patch.object(sys,'argv',['fixture',*map(str,args)]),contextlib.redirect_stdout(out):
                    exec(compile(code,'actual-guest-export','exec'),{})
                return out.getvalue().encode()
            obj.python=local
            with patch.object(Path,'is_symlink',lambda q:is_link if q==p else original_link(q)), \
                 patch.object(os,'readlink',lambda q,*a,**kw:actual if Path(q)==p else original_readlink(q,*a,**kw)):
                try:
                    result=obj._export_job_archive(str(job),raw,read_only=True)
                    self.assertEqual(result['sha256'],sha(before))
                finally:
                    self.assertEqual(archive.read_bytes(),before)
                    self.assertEqual((job/'receipt.json').read_bytes(),receipt)

    def test_raw_target_spellings_survive_saved_archive_validation(self):
        for target in ('../../shew/','../../','./directory/','dir//nested/','missing'):
            with self.subTest(target=target):self.export(target,target)

    def test_even_equivalent_but_changed_raw_target_is_rejected_with_path(self):
        with self.assertRaisesRegex(ValueError,'VM_export_link_target_changed:workspace/source/link'):
            self.export('../../shew/','../../shew')

    def test_regular_file_cannot_replace_recorded_symlink(self):
        with self.assertRaisesRegex(ValueError,'VM_export_link_type_changed:workspace/source/link'):
            self.export('../../shew/','../../shew/',is_link=False)


if __name__=='__main__':unittest.main()
