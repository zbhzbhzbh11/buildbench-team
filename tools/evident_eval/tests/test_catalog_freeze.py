import copy
import json
from pathlib import Path
import tempfile
import unittest

from tools.evident_eval import case_batch as b,case_catalog as c,case_batch_vm as vm,local_rounds as local
from tools.evident_eval.tests.test_case_catalog import fixture,file_ref
from tools.evident_eval.tests.test_catalog_vm_routes import qualify


class CatalogFreezeTests(unittest.TestCase):
    def test_new_catalog_template_uses_explicit_cases_routes_and_preserves_paid_gates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);catalog,policy=fixture(root/'materials',2)
            inventory={'code':{'sha256':'a'*64,'executable':True}}
            for row in catalog['cases']:
                # The frozen Agent input, delivery and POSIX return all use
                # local.digest. A compact configuration digest is a different ID.
                row['original_tree_sha256']=local.digest(inventory);qualify(row)
                policy['case_bindings'][row['case_id']]=c.digest(row)
            batch=b.Batch.create(root/'batch',catalog,policy)
            manifest=file_ref(root/'cases.json',c.encoded(dict(cases=[dict(case_id=row['case_id']) for row in catalog['cases']])))
            proof=file_ref(root/'proof.json',c.encoded(dict(schema='buildbench-original-source-proof-v1',
                Agent_started=False,model_calls=0,Case_builds=0,cases=[dict(case_id=row['case_id'],
                    original_tree_hash=row['original_tree_sha256'],source_inventory=inventory,
                    source_only_extracted=True,original_package_built=False) for row in catalog['cases']])))
            value=vm.execution_template(batch.run_dir,manifest['path'],catalog['cases'][0]['source']['path'],proof['path'])
            self.assertEqual(value['case_ids'],['fixture-000','fixture-001'])
            self.assertFalse(value['vm_runner']['execution_enabled'])
            self.assertFalse(value['vm_runner']['paid_enabled'])
            self.assertEqual(value['package_sha256'],'bc95ed4118513c4415fcbcc05d9e74934ba68dee5f04da151dfbf80f78a22769')
            self.assertEqual(value['batch_binding']['freeze_sha256'],batch.freeze_sha256)
            self.assertNotIn('vm_authority',value)
            c.validate_vm_config(value)
            changed=copy.deepcopy(value);changed['vm_runner']['routes']['fixture-000']['image_id']='sha256:'+'f'*64
            with self.assertRaises(ValueError):c.validate_vm_config(changed)


if __name__=='__main__':unittest.main()
