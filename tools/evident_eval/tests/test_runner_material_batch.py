import copy
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

from tools.evident_eval import runner_material_batch as m,case_catalog as c,case_batch as b
from tools.evident_eval.tests.test_case_catalog import fixture,file_ref


class MaterialBatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        catalog,_=fixture(self.root/'materials',3);rows=[]
        for item in catalog['cases']:
            cid=item['case_id'];directory=self.root/cid
            source=file_ref(directory/'input/source.orig.tar.xz',b'original archive')
            dsc=file_ref(directory/'input/source.dsc',('Format: 3.0 (quilt)\nChecksums-Sha256:\n '+source['sha256']+' '+str(source['bytes'])+' source.orig.tar.xz\n').encode())
            archive=directory/'original.tar'
            with tarfile.open(archive,'w') as tar:
                for ref in (dsc,source):tar.add(ref['path'],arcname='input/'+Path(ref['path']).name)
            metadata=file_ref(directory/'public-case.json',c.encoded(dict(case_id=cid,platform=dict(target_arch=item['build']['architecture']))))
            rows.append(dict(schema='buildbench.runner-material-case.v1',schema_version='1.0.0',case_id=cid,
                selected_material_variant='official-offline-development-v1',case_directory=str(directory),
                target_architecture=item['build']['architecture'],
                source=dict(original_source_archive=b.ref(archive),case_input_files=[dsc,source],public_case_metadata=metadata),
                configuration=dict(manifest=item['manifest'],build=c.read(item['manifest']['path'])['build'],
                    dependency_files=[],dependency_lock=item['dependencies']),
                expected_artifacts=dict(patterns=item['build']['expected_artifacts'])))
        self.value=dict(schema='buildbench.runner-material-batch.v1',schema_version='1.0.0',release_id='batch-v3',
            publication_state='final',case_count=3,case_ids=[r['case_id'] for r in rows],cases=rows)
        self.path=self.root/'catalog.json';self.write()

    def write(self):
        self.path.write_bytes(c.encoded(self.value))
        ref=b.ref(self.path)
        self.adopted=dict(payload=dict(preferred_runner_release=dict(release_id='batch-v3',artifact=ref),
            published_final_versions=[dict(release_id='batch-v3',status='final',artifact=ref)]),version='materials-v1')

    def tearDown(self):self.tmp.cleanup()

    def test_known_final_material_batch_checks_exact_sources_and_manifest(self):
        result=m.load_batch(self.adopted,self.root)
        self.assertEqual(len(result['cases']),3)
        self.assertEqual(result['adopted_release'],'batch-v3')
        self.assertFalse(result['execution_started'])

    def test_unknown_working_or_manifest_conflict_is_rejected(self):
        for key,value in (('schema','unknown'),('publication_state','working')):
            original=self.value[key];self.value[key]=value;self.write()
            with self.subTest(key=key),self.assertRaises(ValueError):m.load_batch(self.adopted,self.root)
            self.value[key]=original
        self.value['cases'][0]['configuration']['build']['timeout_seconds']=999;self.write()
        with self.assertRaisesRegex(ValueError,'manifest_contract'):m.load_batch(self.adopted,self.root)

    def test_dependency_or_archive_identity_drift_does_not_admit(self):
        item=self.value['cases'][0]['source']['case_input_files'][0]
        Path(item['path']).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'identity_mismatch'):m.load_batch(self.adopted,self.root)


if __name__=='__main__':unittest.main()
