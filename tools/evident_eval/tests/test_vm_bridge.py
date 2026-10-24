"""Synthetic transport tests. No Agent, network, Docker or real Case build."""
import copy
import importlib
import importlib.util
import pathlib
import tempfile
import unittest
from unittest.mock import patch

from tools.evident_eval.source import save, sha


class VMBridgeTests(unittest.TestCase):
    def bridge(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.vm_bridge'),
                             'new VM route must have its own strict local adapter')
        return importlib.import_module('tools.evident_eval.vm_bridge')

    def test_routes_fail_closed_until_full_material_freeze(self):
        b = self.bridge()
        with self.assertRaisesRegex(ValueError, 'freeze'):
            b.validate_config({'vm_runner': {'schema': 'evident-vm-runner-v1'}})

    def test_wrong_image_factory_and_extra_case_cannot_pass_freeze(self):
        b = self.bridge()
        config = b.template_config()
        for mutate in (
                lambda c: c['vm_runner']['routes'][b.DIGEST].update(image_id=b.CORE_IMAGE),
                lambda c: c['controlled_runtime'].update(feedback_factory='untrusted:factory'),
                lambda c: c.update(case_ids=[b.CORE, b.DIGEST, 'extra'])):
            changed = copy.deepcopy(config); mutate(changed)
            with self.assertRaises(ValueError): b.validate_config(changed)

    def test_attachment_set_and_content_bound_before_transfer(self):
        b = self.bridge()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); (root/'a.dsc').write_bytes(b'dsc')
            (root/'a.tar').write_bytes(b'source')
            delivery = {'dsc':str(root/'a.dsc'), 'dsc_sha256':sha(root/'a.dsc'),
                'source_files':[{'name':'a.tar', 'bytes':6, 'sha256':sha(root/'a.tar')}]}
            self.assertEqual([x['name'] for x in b.delivery_files(delivery)], ['a.dsc','a.tar'])
            (root/'a.tar').write_bytes(b'old')
            with self.assertRaisesRegex(ValueError, 'attachment'): b.delivery_files(delivery)

    def test_receipt_rejects_stale_round_image_logs_exit_and_artifact(self):
        b = self.bridge()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); (root/'build.log').write_bytes(b'complete log\n')
            (root/'check.log').write_bytes(b'check\n')
            (root/'pkg.deb').write_bytes(b'artifact')
            files = [{'path':p.name,'bytes':p.stat().st_size,'sha256':sha(p)} for p in root.iterdir()]
            request = {'attempt_id':'a'*32,'case_id':b.DIGEST,'round':1,'candidate_hash':'c'*64,
                'dsc_sha256':'d'*64,'source_files':[{'name':'x.dsc','bytes':3,'sha256':'d'*64}],
                'expected_vm_uuid':b.VM_UUID,'expected_engine_id':b.ENGINE,
                'route':{'image_id':b.DIGEST_IMAGE,'script_sha256':b.DIGEST_SCRIPT_SHA}}
            value = {'schema':'evident-vm-receipt-v1', 'feedback_source':'local_development',
                **{k:request[k] for k in ('attempt_id','case_id','round','candidate_hash','dsc_sha256','source_files')},
                'request_sha256':b.request_digest(request), 'vm_uuid':b.VM_UUID,'engine_id':b.ENGINE,
                'image_id':b.DIGEST_IMAGE,'script_sha256':b.DIGEST_SCRIPT_SHA,
                'status':'success','phase':'build','returncode':0,'check_returncode':0,
                'log_complete':True,'log':'build.log','check_log':'check.log','files':files,
                'artifacts':[{'path':'pkg.deb','bytes':8,'sha256':sha(root/'pkg.deb')}],
                'immutable_case_verified':True,'input_verified':True,
                'final_probe':{'processes':[],'containers':[],'complete':True}}
            self.assertEqual(b.verify_receipt(request,value,root)['status'],'success')
            for field,wrong in [('round',2),('image_id',b.CORE_IMAGE),('returncode',1),
                                ('log_complete',False),('feedback_source','official'),
                                ('source_files',[]),('immutable_case_verified',False)]:
                bad=copy.deepcopy(value); bad[field]=wrong
                with self.subTest(field=field),self.assertRaises(ValueError):
                    b.verify_receipt(request,bad,root)
            (root/'pkg.deb').write_bytes(b'old')
            with self.assertRaises(ValueError): b.verify_receipt(request,value,root)

    def test_environment_and_unknown_timeout_never_actionable(self):
        b = self.bridge()
        self.assertEqual(b.classify({'status':'failed','phase':'unknown','returncode':1}),
                         ('environment_error','unknown',False))
        self.assertEqual(b.classify({'status':'timeout','phase':'build','returncode':124}),
                         ('timeout','build',False))
        self.assertEqual(b.classify({'status':'build_failed','phase':'build','returncode':1}),
                         ('build_failed','build',True))

    def test_paths_cannot_escape_download_directory(self):
        b=self.bridge()
        for name in ('../old.log','/tmp/old.log','C:/old.log','a\\old.log',''):
            with self.subTest(name=name),self.assertRaises(ValueError): b.safe_relative(name)

    def test_completed_transport_releases_claim_only_through_live_identity_probe(self):
        b=self.bridge()
        from tools.evident_eval.vm_authority import HostProbe
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp); final=root/'agent/independent-final-workspace'
            (final/'input').mkdir(parents=True); (final/'output').mkdir()
            save(final.parent/'agent-process-receipt.json',{'exit_code':0})
            source=root/'source'; source.mkdir(); (source/'x.dsc').write_bytes(b'dsc'); (source/'x.tar').write_bytes(b'tar')
            save(final/'input/delivered-source.json',{'dsc':str(source/'x.dsc'),'dsc_sha256':sha(source/'x.dsc'),
                'roundtrip_inventory_sha256':'c'*64,'source_files':[{'name':'x.tar','bytes':3,'sha256':sha(source/'x.tar')}]})
            save(final/'input/case.json',{'external_round':{'number':1}})
            audit=pathlib.Path(__file__).resolve().parents[3]/'docs/evident-buildbench/vm-route-audit.json'
            vm=__import__('json').loads(audit.read_text(encoding='utf-8'))['route_config']
            vm['execution_enabled']=True
            class Transport:
                def __init__(self,vm): pass
                def execute(self,request,files,out):
                    (out/'build.log').write_bytes(b'full build log'); (out/'check.log').write_bytes(b'full check log')
                    (out/'pkg.deb').write_bytes(b'package')
                    rows=[{'path':n,'bytes':(out/n).stat().st_size,'sha256':sha(out/n)} for n in ('build.log','check.log','pkg.deb')]
                    raw={k:request[k] for k in ('attempt_id','case_id','round','candidate_hash','dsc_sha256','source_files')}
                    raw.update(schema='evident-vm-receipt-v1',feedback_source='local_development',
                        request_sha256=b.request_digest(request),vm_uuid=b.VM_UUID,engine_id=b.ENGINE,
                        image_id=b.DIGEST_IMAGE,script_sha256=b.DIGEST_SCRIPT_SHA,status='passed',phase='build',
                        returncode=0,check_returncode=0,log_complete=True,log='build.log',check_log='check.log',
                        files=rows,artifacts=[rows[-1]],immutable_case_verified=True,input_verified=True,
                        final_probe={'processes':[],'containers':[],'complete':True})
                    save(out/'receipt.json',raw); return raw
                def probe(self,request):
                    identity={k:request[k] for k in ('attempt_id','case_id','round','candidate_hash')}
                    return HostProbe(identity=identity,processes=(),containers=(),complete=True)
                def recover(self,request,out):
                    return __import__('json').loads((out/'receipt.json').read_text(encoding='utf-8'))
                def recover_guest(self,request):
                    return {'state':'completed','attempt_id':request['attempt_id']}
            with patch.object(b,'SshTransport',Transport),patch.object(b,'HOST_SERIAL',root/'serial'):
                result=b.VMBridge(final,{'case_id':b.DIGEST},vm)('c'*64)
            self.assertEqual(result['status'],'success')
            self.assertTrue(result['log_complete'])
            book=__import__('json').loads((root/'serial.json').read_text(encoding='utf-8'))
            self.assertIsNone(book['active']); self.assertEqual(len(book['completed']),1)
            row={'case_id':b.DIGEST,'round':1,'workspace':str(final.parent),
                 'delivery':__import__('json').loads((final/'input/delivered-source.json').read_text(encoding='utf-8'))}
            config=b.template_config()
            config['vm_runner']=vm
            config['vm_runner_sha256']=b.request_digest(config['vm_runner'])
            b.validate_feedback(result,row,config)
            with patch.object(b,'SshTransport',Transport),patch.object(b,'HOST_SERIAL',root/'serial'):
                recovered=b.recover_from_run(final,{'case_id':b.DIGEST},None,config)
            self.assertEqual(recovered,result)
            changed=copy.deepcopy(config)
            changed['vm_runner']['routes'][b.DIGEST]['case_inventory'][0]['sha256']='0'*64
            changed['vm_runner_sha256']=b.request_digest(changed['vm_runner'])
            with self.assertRaisesRegex(ValueError,'freeze|intent'):
                b.validate_feedback(result,row,changed)
            intent=__import__('json').loads((final/'output/vm-intent.json').read_text(encoding='utf-8'))
            intent['round']=2; save(final/'output/vm-intent.json',intent)
            with self.assertRaisesRegex(ValueError,'freeze|intent'): b.validate_feedback(result,row,config)


if __name__ == '__main__': unittest.main()
