import copy
from pathlib import Path
import tempfile
import unittest

from tools.evident_eval import case_catalog as c, vm_bridge as bridge, vm_worker as worker
from tools.evident_eval import vm_experiment as experiment
from tools.evident_eval.tests.test_case_catalog import fixture


def qualify(row):
    build=row['build']
    build['vm_route']=dict(kind='catalog-single' if build['type']=='vm-script-single-v1' else 'catalog-case',
        root='/opt/buildbench-local/qualified',case_relative='cases/'+row['case_id'],
        script='/opt/buildbench-local/qualified/run.sh',script_sha256=build['script']['sha256'],
        image_id=build['image_id'],image_platform=build['image_platform'],image_tag=None,jobs=build['jobs'],
        inner_timeout_seconds=build['timeout_seconds'],official_timeout_seconds=build['timeout_seconds'],
        outer_timeout_seconds=build['outer_timeout_seconds'],
        global_lock=bridge.GLOBAL_LOCK,frozen_files=[dict(path='run.sh',bytes=1,sha256='a'*64)],
        case_inventory=[dict(path='manifest.json',bytes=1,sha256='b'*64)],
        target_architecture=build['architecture'],cpu=copy.deepcopy(build['cpu']),
        parameters=build['parameters'],expected_artifacts=build['expected_artifacts'],
        source_return_mode='posix_archive_v1')
    if build['cpu']['mode']=='qemu':
        build['vm_route']['qemu_binary']='/usr/bin/qemu-aarch64-static'
        build['cpu'].update(handler_path='/proc/sys/fs/binfmt_misc/qemu-aarch64',handler_sha256='c'*64)
        build['vm_route']['cpu']=copy.deepcopy(build['cpu'])
    else:
        build['vm_route']['native_proof']=dict(status='local_native_x86_probe_qualification_accepted',
            vm_uuid=bridge.VM_UUID,engine_id=bridge.ENGINE,runtime_id=build['image_id'],boot_id='fixture',
            path=bridge.BASE+'/proof.json',sha256='c'*64,verifier_path=bridge.BASE+'/verifier.py',
            verifier_sha256='d'*64)
    return build['vm_route']


class GenericRouteTests(unittest.TestCase):
    def test_new_case_ids_do_not_make_windows_output_paths_long_or_collide(self):
        with tempfile.TemporaryDirectory() as tmp:
            obj=experiment.Experiment.__new__(experiment.Experiment);obj.run_dir=Path(tmp)
            obj.config={'vm_case_catalog':{}}
            cid='launchpad-fixture-'+('long-package-name-'*6)+'123456789abc'
            first=obj.paths(cid,1)[0];second=obj.paths(cid+'-other',1)[0]
            self.assertNotIn(cid,str(first))
            self.assertLess(len(first.parent.name),24)
            self.assertNotEqual(first.parent,second.parent)
            obj.config={}
            self.assertEqual(obj.paths(bridge.CORE,1)[0].parent.name,'core')

    def test_two_route_types_bind_new_case_without_a_per_case_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            catalog,policy=fixture(Path(tmp),2)
            for row in catalog['cases']:
                route=qualify(row);policy['case_bindings'][row['case_id']]=c.digest(row)
                binding=dict(schema='buildbench-vm-catalog-binding-v1',case=row,policy=policy)
                request=dict(case_id=row['case_id'],route=route,catalog_binding=binding,
                             catalog_binding_sha256=c.digest(binding))
                result=c.vm_contract(request)
                self.assertEqual(result['case_id'],row['case_id'])
                self.assertEqual(result['with_case'],row['build']['type']=='vm-script-case-v1')

    def test_unqualified_image_script_and_case_cannot_bypass_legacy_whitelist(self):
        with tempfile.TemporaryDirectory() as tmp:
            catalog,policy=fixture(Path(tmp))
            row=catalog['cases'][0];route=qualify(row);policy['case_bindings'][row['case_id']]=c.digest(row)
            binding=dict(schema='buildbench-vm-catalog-binding-v1',case=row,policy=policy)
            request=dict(case_id=row['case_id'],route=route,catalog_binding=binding,catalog_binding_sha256=c.digest(binding))
            for key,value in (('image_id','sha256:'+'c'*64),('script_sha256','c'*64),('jobs',9)):
                changed=copy.deepcopy(request);changed['route'][key]=value
                with self.assertRaises(ValueError):c.vm_contract(changed)
            changed=copy.deepcopy(request);changed['catalog_binding']['policy']['case_bindings']={}
            changed['catalog_binding_sha256']=c.digest(changed['catalog_binding'])
            with self.assertRaisesRegex(ValueError,'policy_case_binding'):c.vm_contract(changed)
            with self.assertRaisesRegex(ValueError,'not_qualified'):
                bridge.verify_receipt(dict(case_id='unqualified',route={}),{},tmp)

    def test_legacy_templates_still_require_the_exact_original_pairs(self):
        self.assertEqual(bridge.template_config()['case_ids'],[bridge.DIGEST,bridge.CORE])
        with self.assertRaises(ValueError):bridge.template_config_for(['new-unqualified-case'])


if __name__=='__main__':unittest.main()
