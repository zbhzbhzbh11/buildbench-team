import copy
import json
import shutil
from pathlib import Path
import unittest
from unittest.mock import patch

from tools.evident_eval import vm_worker as w,vm_bridge as bridge,case_catalog as c
from tools.evident_eval.tests import test_vm_worker as legacy
from tools.evident_eval.tests.test_vm_worker import inventory,digest


class CatalogWorkerTests(unittest.TestCase):
    def test_both_generic_routes_execute_full_existing_worker_with_only_processes_inert(self):
        for mode,arch,with_case,auxiliary in (('qemu','aarch64',False,False),('native','x86_64',True,False),('qemu','aarch64',True,True)):
            with self.subTest(mode=mode,auxiliary=auxiliary):
                fixture=legacy.VMWorker();fixture.setUp();self.addCleanup(fixture.doCleanups)
                request=copy.deepcopy(fixture.request);route=request['route'];cid='generic-'+mode
                manifest=fixture.original/'case/manifest.json';data=json.loads(manifest.read_text())
                data['case_id']=cid;data['build']['architecture']=arch;manifest.write_text(json.dumps(data))
                cpu=dict(mode=mode,model='max' if mode=='qemu' else None)
                route.update(kind='catalog-case' if with_case else 'catalog-single',jobs=2,
                    image_platform='linux/arm64',
                    inner_timeout_seconds=3600,outer_timeout_seconds=4200,parameters=[],cpu=cpu,
                    target_architecture=arch,expected_artifacts=data['expected_artifacts'],case_inventory=inventory(manifest.parent))
                if mode=='qemu':
                    emulator=fixture.root/'qemu';emulator.write_bytes(b'isolated emulator identity')
                    handler=fixture.root/'handler';handler.write_bytes(b'isolated handler identity')
                    route['qemu_binary']=str(emulator)
                    cpu.update(qemu_sha256=digest(emulator),handler_path=str(handler),handler_sha256=digest(handler))
                else:
                    proof=fixture.root/'proof.json';verifier=fixture.root/'verifier.py';verifier.write_bytes(b'fixture verifier')
                    proof.write_text(json.dumps(dict(status='local_native_x86_probe_qualification_accepted',vm_uuid=bridge.VM_UUID,
                        engine_id=bridge.ENGINE,runtime_id=route['image_id'],boot_id='fixture',verified_file_count=1,official_gate='unmet')))
                    route['native_proof']=dict(path=str(proof),sha256=digest(proof),verifier_path=str(verifier),verifier_sha256=digest(verifier))
                request.update(case_id=cid,catalog_binding=dict(case=dict(dependencies=dict(sha256='c'*64))),
                               catalog_helper_sha256=digest(Path(c.__file__)))
                if auxiliary:
                    (fixture.job/'input/history.diff.gz').write_bytes(b'original auxiliary')
                    for old in (manifest.parent/'input').iterdir():old.unlink()
                    for source in (fixture.job/'input').iterdir():shutil.copyfile(source,manifest.parent/'input'/source.name)
                    route['case_inventory']=inventory(manifest.parent)
                    request['source_files']=[dict(name=r['path'],bytes=r['bytes'],sha256=r['sha256']) for r in w.inventory(fixture.job/'input')]
                    request.update(experiment_kind='environment_runner_acceptance',input_role='original',Agent_executed=False)
                    request['catalog_binding']['case']['original_tree_sha256']=request['candidate_hash']
                fixture.executor.result['case_id']=cid;fixture.executor.diagnostics['case_id']=cid
                image=fixture.executor.image
                def fake_image(image_id,image_tag=None,*,expected_platform=None):
                    self.assertEqual(expected_platform,'linux/arm64')
                    return image(image_id,image_tag)
                fixture.executor.image=fake_image
                environments=[];original=fixture.executor.run
                def external(argv,**kwargs):
                    environments.append(dict(kwargs['env']));return original(argv,**kwargs)
                fixture.executor.run=external
                contract=dict(case_id=cid,image_id=route['image_id'],budget=3600,with_case=with_case,architecture=arch,cpu=cpu)
                # Only native staging path translation is inert. Policy digests
                # and guest allowlists have independent production tests.
                with patch.object(w,'catalog_contract',return_value=contract):
                    receipt=w.execute(request,fixture.job,executor=fixture.executor)
                self.assertEqual(receipt['status'],'passed',receipt.get('error'))
                if auxiliary:self.assertEqual(receipt['original_auxiliary_inputs'][0]['path'],'history.diff.gz')
                self.assertEqual('--case' in fixture.executor.calls[0],with_case)
                self.assertEqual(fixture.executor.budgets[-1],4200)
                self.assertEqual(receipt['execution_environment']['cpu'],cpu)
                self.assertEqual(environments[-1]['DOCKER_DEFAULT_PLATFORM'],'linux/arm64')
                self.assertEqual(fixture.executor.calls[-1][0],'/usr/bin/bash')

    def test_unpinned_helper_is_rejected_before_loading_or_external_process(self):
        with self.assertRaisesRegex(w.Refused,'catalog helper'):
            w.catalog_contract(dict(catalog_helper_sha256='0'*64))

    def test_image_platform_is_checked_independently_from_target_architecture(self):
        executor=w.Executor();raw=json.dumps([dict(Id='sha256:'+'a'*64,Os='linux',Architecture='arm64')])
        with patch.object(executor,'_read',return_value=raw):
            self.assertEqual(executor.image('sha256:'+'a'*64,expected_platform='linux/arm64'),'sha256:'+'a'*64)
            with self.assertRaisesRegex(w.Refused,'platform'):
                executor.image('sha256:'+'a'*64,expected_platform='linux/amd64')


if __name__=='__main__':unittest.main()
