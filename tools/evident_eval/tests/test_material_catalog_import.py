import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

from tools.evident_eval import material_catalog_import as m
from tools.evident_eval.tests.test_case_catalog import file_ref


def material_fixture(root):
    cid='launchpad-fixture-amd64-arm64-toy-123456789abc'
    package=b'source bytes'
    package_sha=hashlib.sha256(package).hexdigest()
    dsc=('Source: toy\nChecksums-Sha256:\n '+package_sha+' 12 toy.tar.xz\n').encode()
    archive=root/'source.tar'
    with tarfile.open(archive,'w') as target:
        for name,data in [('toy.dsc',dsc),('toy.tar.xz',package)]:
            info=tarfile.TarInfo('input/'+name);info.size=len(data);target.addfile(info,io.BytesIO(data))
    source=dict(path=str(archive.resolve()),bytes=archive.stat().st_size,sha256=hashlib.sha256(archive.read_bytes()).hexdigest())
    metadata=file_ref(root/'case.json',json.dumps(dict(case_id=cid,platform=dict(target_arch='aarch64'))).encode())
    inventory=file_ref(root/'dependency-inventory.json',json.dumps(dict(case_id=cid,count=1,files=[
        dict(filename='missing.deb',absolute_path=None,sha256='b'*64,bytes=123)])).encode())
    row=dict(case_id=cid,schema='buildbench.material-case.v1',schema_version='1.0.0',target_architecture='aarch64',
        material_status='official_exact_complete',case_directory=str(root.resolve()),
        source=dict(original_source_archive=source,public_case_metadata=metadata,files=[
            dict(filename=name,tar_member='input/'+name,bytes=len(data),sha256=hashlib.sha256(data).hexdigest(),
                 official_sha256=hashlib.sha256(data).hexdigest()) for name,data in [('toy.dsc',dsc),('toy.tar.xz',package)]]),
        dependency_lock=dict(inventory=inventory),runner_handoff=dict(material_variants=[],automatic_execution_authorized_by_catalog=False))
    return dict(schema='buildbench.material-case-catalog.v1',schema_version='1.0.0',publication_state='final',
        summary=dict(case_count=1),cases=[row])


class MaterialImportTests(unittest.TestCase):
    def test_complete_label_does_not_hide_missing_dependencies_or_grant_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);catalog=material_fixture(root);path=root/'catalog.json';path.write_text(json.dumps(catalog))
            before=path.read_bytes();result=m.inspect_materials(path,root)
            row=result['cases'][0]
            self.assertEqual(row['status'],'blocked_materials')
            self.assertEqual(row['missing_dependencies'],1)
            self.assertFalse(row['runner_execution_admitted'])
            self.assertEqual(path.read_bytes(),before)

    def test_working_catalog_is_not_a_frozen_final_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);catalog=material_fixture(root);catalog['publication_state']='working'
            path=root/'catalog.json';path.write_text(json.dumps(catalog))
            result=m.inspect_materials(path,root)
            self.assertEqual(result['status'],'awaiting_final_catalog')
            self.assertEqual(result['files_hashed'],0)

    def test_bad_source_identity_and_outside_paths_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);catalog=material_fixture(root);catalog['cases'][0]['source']['original_source_archive']['sha256']='f'*64
            path=root/'catalog.json';path.write_text(json.dumps(catalog))
            result=m.inspect_materials(path,root)
            self.assertEqual(result['cases'][0]['status'],'identity_unverified')
            self.assertFalse(result['cases'][0]['runner_execution_admitted'])


if __name__=='__main__':unittest.main()
