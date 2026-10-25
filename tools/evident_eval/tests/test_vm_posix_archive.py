"""No Windows links/WSL/Docker: real tar payloads and strict archive contracts."""
import copy
import hashlib
import importlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch


def sha(data):return hashlib.sha256(data).hexdigest()


def tar_fixture(path,rows):
    with tarfile.open(path,'w') as target:
        for row in rows:
            m=tarfile.TarInfo(row['path']);m.mode=row['mode'];m.uid=row.get('uid',0);m.gid=row.get('gid',0)
            kind=row['kind']
            if kind=='directory':m.type=tarfile.DIRTYPE
            elif kind=='symlink':m.type=tarfile.SYMTYPE;m.linkname=row['link']
            elif kind=='hardlink':m.type=tarfile.LNKTYPE;m.linkname=row['link']
            elif kind=='fifo':m.type=tarfile.FIFOTYPE
            elif kind=='device':m.type=tarfile.CHRTYPE
            else:m.size=len(row['data'])
            target.addfile(m,io.BytesIO(row['data']) if kind=='file' else None)


def ordinary_rows():
    return [dict(path='tree',kind='directory',mode=0o750),
        dict(path='tree/empty',kind='directory',mode=0o700),
        dict(path='tree/src',kind='directory',mode=0o755),
        dict(path='tree/src/transi.h',kind='file',mode=0o644,data=b'header\n'),
        dict(path='tree/run',kind='file',mode=0o755,data=b'#!/bin/sh\nexit 0\n'),
        dict(path='tree/src/include',kind='directory',mode=0o755),
        dict(path='tree/src/include/ectrans',kind='directory',mode=0o755),
        dict(path='tree/src/include/ectrans/transi.h',kind='symlink',mode=0o777,link='../../transi.h'),
        dict(path='tree/future',kind='symlink',mode=0o777,link='generated/not-yet.h'),
        dict(path='tree/chain',kind='symlink',mode=0o777,link='src/include/ectrans/transi.h'),
        dict(path='tree/directory-link',kind='symlink',mode=0o777,link='src'),
        dict(path='tree/cycle-a',kind='symlink',mode=0o777,link='cycle-b'),
        dict(path='tree/cycle-b',kind='symlink',mode=0o777,link='cycle-a')]


class ArchiveTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.vm_posix_archive'),
            'archive-only return must preserve link semantics without Windows symlink privilege')
        return importlib.import_module('tools.evident_eval.vm_posix_archive')

    def temp(self):
        obj=tempfile.TemporaryDirectory();self.addCleanup(obj.cleanup);return Path(obj.name)

    def test_index_preserves_files_modes_directories_and_literal_links_without_materializing(self):
        m=self.module();root=self.temp();archive=root/'source.tar';tar_fixture(archive,ordinary_rows())
        with patch.object(Path,'symlink_to',side_effect=OSError(1314,'Windows symlink privilege')):
            result=m.validate_archive(archive,roots=['tree'])
            proof=m.store_archive_view(archive,root/'view',roots=['tree'])
        rows={x['path']:x for x in result['entries']}
        self.assertEqual(rows['tree/run']['sha256'],sha(b'#!/bin/sh\nexit 0\n'))
        self.assertEqual(rows['tree/run']['mode'],0o755)
        self.assertEqual(rows['tree/empty']['kind'],'directory');self.assertEqual(rows['tree/empty']['mode'],0o700)
        self.assertEqual(rows['tree/future']['link'],'generated/not-yet.h')
        self.assertEqual(rows['tree/chain']['link'],'src/include/ectrans/transi.h')
        self.assertEqual(rows['tree/src/include/ectrans/transi.h']['link'],'../../transi.h')
        self.assertEqual(rows['tree/cycle-a']['link'],'cycle-b')
        self.assertFalse((root/'view/tree').exists());self.assertTrue(Path(proof['index_path']).is_file())
        self.assertEqual(sha(archive.read_bytes()),proof['archive_sha256'])

    def test_refuses_escape_duplicate_special_parent_and_cross_source_root_before_derived_writes(self):
        m=self.module();root=self.temp()
        bads=[
            [dict(path='../escape',kind='file',mode=0o644,data=b'x')],
            [dict(path='/absolute',kind='file',mode=0o644,data=b'x')],
            [dict(path='C:/windows',kind='file',mode=0o644,data=b'x')],
            [dict(path='tree/a',kind='symlink',mode=0o777,link='/etc/passwd')],
            [dict(path='tree/a',kind='symlink',mode=0o777,link='../../escape')],
            [dict(path='tree/a',kind='symlink',mode=0o777,link='../other'),dict(path='other',kind='file',mode=0o644,data=b'x')],
            [dict(path='tree/a',kind='symlink',mode=0o777,link='b'),dict(path='tree/b',kind='symlink',mode=0o777,link='../../escape')],
            [dict(path='tree/a',kind='symlink',mode=0o777,link='x'),dict(path='tree/a/pwn',kind='file',mode=0o644,data=b'x')],
            [dict(path='tree/a',kind='file',mode=0o644,data=b'x'),dict(path='tree/a',kind='file',mode=0o644,data=b'y')],
            [dict(path='tree/a',kind='file',mode=0o644,data=b'x'),dict(path='tree/a',kind='directory',mode=0o755)],
            [dict(path='tree/a',kind='hardlink',mode=0o644,link='tree/b')],
            [dict(path='tree/a',kind='fifo',mode=0o644)],
            [dict(path='tree/a',kind='device',mode=0o644)]]
        for n,rows in enumerate(bads):
            with self.subTest(n=n):
                archive=root/('bad%d.tar'%n);tar_fixture(archive,rows);dest=root/('view%d'%n)
                with self.assertRaises(ValueError):m.store_archive_view(archive,dest,roots=['tree'])
                self.assertFalse(dest.exists())

    def test_manifest_requires_exact_bytes_size_mode_type_links_and_member_set(self):
        m=self.module();root=self.temp();archive=root/'good.tar';tar_fixture(archive,ordinary_rows())
        expected=m.validate_archive(archive,roots=['tree'])['entries']
        mutations=[lambda rows:rows[3].update(sha256='0'*64),lambda rows:rows[3].update(bytes=1),
            lambda rows:rows[4].update(mode=0o644),lambda rows:rows[7].update(link='wrong'),
            lambda rows:rows.pop(),lambda rows:rows.append(dict(path='tree/unlisted',kind='file',mode=0o644,bytes=1,sha256='1'*64))]
        for mutate in mutations:
            bad=copy.deepcopy(expected);mutate(bad)
            with self.subTest(mutate=mutate),self.assertRaises(ValueError):m.validate_archive(archive,expected=bad,roots=['tree'])

    def test_old_receipt_archive_requires_raw_receipt_hash_and_all_file_modes(self):
        m=self.module();root=self.temp();raw=dict(schema='evident-vm-agent-receipt-v1',files=[
            dict(path='workspace/source/a',bytes=1,sha256=sha(b'a'),mode=0o755),
            dict(path='workspace/source/link',link='missing',mode=0o777)])
        rb=(json.dumps(raw,sort_keys=True)+'\n').encode()
        rows=[dict(path='receipt.json',kind='file',mode=0o600,data=rb),
            dict(path='workspace/source/a',kind='file',mode=0o755,data=b'a'),
            dict(path='workspace/source/link',kind='symlink',mode=0o777,link='missing')]
        archive=root/'raw.tar';tar_fixture(archive,rows)
        result=m.validate_receipt_archive(archive,raw,receipt_sha256=sha(rb),receipt_mode=0o600)
        self.assertEqual(len(result['entries']),3)
        with self.assertRaises(ValueError):m.validate_receipt_archive(archive,raw,receipt_sha256='0'*64)
        wrong=copy.deepcopy(raw);wrong['files'][0]['mode']=0o644
        with self.assertRaises(ValueError):m.validate_receipt_archive(archive,wrong,receipt_sha256=sha(rb))

    def test_archive_read_access_time_change_is_not_a_content_mutation(self):
        m=self.module();root=self.temp();archive=root/'tree.tar';tar_fixture(archive,ordinary_rows())
        before=archive.stat();real_open=tarfile.open
        def accessed(*args,**kwargs):
            result=real_open(*args,**kwargs)
            os.utime(archive,ns=(before.st_atime_ns+10**9,before.st_mtime_ns))
            return result
        with patch.object(tarfile,'open',side_effect=accessed):
            try:index=m.validate_archive(archive,roots=['tree'])
            except ValueError as error:self.fail('own read changed access time, not archive content: '+str(error))
        self.assertEqual(index['archive_sha256'],sha(archive.read_bytes()))

    def test_repeated_completed_link_expansion_does_not_hide_trailing_escape(self):
        m=self.module();root=self.temp();archive=root/'repeat.tar'
        rows=[dict(path='tree',kind='directory',mode=0o755),
            dict(path='tree/b',kind='symlink',mode=0o777,link='.'),
            dict(path='tree/entry',kind='symlink',mode=0o777,link='b/b/../outside')]
        tar_fixture(archive,rows)
        with self.assertRaises(ValueError):m.store_archive_view(archive,root/'view',roots=['tree'])
        self.assertFalse((root/'view').exists())

    @unittest.skipIf(os.name=='nt','physical POSIX restore is run on Linux VM, never Windows')
    def test_native_restore_preserves_exec_empty_dirs_dangling_links_and_chains(self):
        m=self.module();root=self.temp();archive=root/'tree.tar';tar_fixture(archive,ordinary_rows())
        m.restore_archive(archive,root/'restored',roots=['tree'])
        tree=root/'restored/tree'
        self.assertTrue((tree/'future').is_symlink());self.assertFalse((tree/'future').exists())
        self.assertEqual(os.readlink(tree/'chain'),'src/include/ectrans/transi.h')
        self.assertEqual((tree/'chain').read_bytes(),b'header\n')
        self.assertTrue((tree/'directory-link').is_dir())
        self.assertEqual((tree/'run').stat().st_mode&0o777,0o755)
        self.assertEqual((tree/'empty').stat().st_mode&0o777,0o700)
        self.assertEqual(os.readlink(tree/'cycle-a'),'cycle-b')

    @unittest.skipIf(os.name=='nt','native capture runs in the Linux VM')
    def test_native_capture_and_restore_keep_real_tree_metadata_and_bytes(self):
        m=self.module();root=self.temp();source=root/'native';(source/'empty').mkdir(parents=True)
        (source/'empty').chmod(0o700);(source/'script').write_bytes(b'#!/bin/sh\nexit 0\n');(source/'script').chmod(0o751)
        (source/'header').write_bytes(b'header\n');os.symlink('missing',source/'dangling')
        os.symlink('header',source/'link');os.symlink('link',source/'chain');os.symlink('empty',source/'dirlink')
        index=m.capture_trees({'tree':source},root/'captured.tar')
        m.restore_archive(root/'captured.tar',root/'restored',expected=index['entries'],roots=['tree'])
        new=root/'restored/tree'
        self.assertEqual((new/'script').stat().st_mode&0o777,0o751)
        self.assertEqual((new/'empty').stat().st_mode&0o777,0o700)
        self.assertEqual(os.readlink(new/'dangling'),'missing');self.assertFalse((new/'dangling').exists())
        self.assertEqual(os.readlink(new/'chain'),'link');self.assertEqual((new/'chain').read_bytes(),b'header\n')
        self.assertEqual(m.source_inventory(index,'tree')['script'],dict(sha256=sha(b'#!/bin/sh\nexit 0\n'),executable=True))


if __name__=='__main__':unittest.main()
