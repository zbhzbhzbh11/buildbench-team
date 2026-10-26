"""Synthetic transport tests. No Agent, network, Docker or real Case build."""
import copy
import importlib
import importlib.util
import io
import json
import hashlib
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
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root = pathlib.Path(tmp); (root/'a.dsc').write_bytes(b'dsc')
            (root/'a.tar').write_bytes(b'source')
            delivery = {'dsc':str(root/'a.dsc'), 'dsc_sha256':sha(root/'a.dsc'),
                'source_files':[{'name':'a.tar', 'bytes':6, 'sha256':sha(root/'a.tar')}]}
            self.assertEqual([x['name'] for x in b.delivery_files(delivery)], ['a.dsc','a.tar'])
            (root/'a.tar').write_bytes(b'old')
            with self.assertRaisesRegex(ValueError, 'attachment'): b.delivery_files(delivery)

    def test_receipt_rejects_stale_round_image_logs_exit_and_artifact(self):
        b = self.bridge()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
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
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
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
                    if (out/'request.json').read_bytes() != b.request_bytes(request):
                        raise AssertionError('prelaunch request must equal raw guest request bytes')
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
            # A later catalog freeze may consume exactly this old build as
            # feedback, while retaining its original request and environment.
            request=__import__('json').loads(pathlib.Path(result['vm_request_evidence']['path']).read_text(encoding='utf-8'))
            fields=('case_id','round','candidate_hash','dsc_sha256','vm_runner_sha256','route',
                    'serial_root','expected_vm_uuid','expected_engine_id')
            contract=dict(request_sha256=result['vm_request_evidence']['sha256'],**{k:request[k] for k in fields})
            changed['vm_resume']=dict(manifest_schema='buildbench-catalog-resume-manifest-v1',
                feedback_contracts={b.DIGEST+':1':contract})
            b.validate_feedback(result,row,changed)
            for key in ('request_sha256','candidate_hash','vm_runner_sha256'):
                wrong=copy.deepcopy(changed);wrong['vm_resume']['feedback_contracts'][b.DIGEST+':1'][key]='0'*64
                with self.subTest(key=key),self.assertRaisesRegex(ValueError,'historical.*contract'):
                    b.validate_feedback(result,row,wrong)
            wrong=copy.deepcopy(changed);wrong['vm_resume']['feedback_contracts']={b.DIGEST+':2':contract}
            with self.assertRaisesRegex(ValueError,'freeze|intent'):b.validate_feedback(result,row,wrong)
            intent=__import__('json').loads((final/'output/vm-intent.json').read_text(encoding='utf-8'))
            intent['round']=2; save(final/'output/vm-intent.json',intent)
            with self.assertRaisesRegex(ValueError,'freeze|intent'): b.validate_feedback(result,row,config)

    def collect_fixture(self, root):
        b = self.bridge(); out = root/'download'; out.mkdir()
        request = {'schema': 'evident-vm-request-v1', 'attempt_id': 'a'*32,
                   'case_id': b.DIGEST, 'round': 1, 'candidate_hash': 'c'*64,
                   'public_label': '原始 fixture'}
        remote = '/synthetic-old-job'
        guest = {'request.json': b.request_bytes(request), 'build.log': b'complete fixture build log\n'}
        raw = {'schema': 'evident-vm-receipt-v1', 'request_sha256': b.request_digest(request),
               **{key: request[key] for key in ('attempt_id', 'case_id', 'round', 'candidate_hash')},
               'files': [{'path': name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
                         for name, data in guest.items()]}
        class FakeSFTP:
            def __init__(self):
                self.reads = []
            def open(self, path, mode):
                if mode != 'rb':
                    raise AssertionError('fixture transport must be read-only')
                self.reads.append(path)
                return io.BytesIO(guest[path[len(remote)+1:]])
        return b, b.SshTransport({}), out, request, remote, guest, raw, FakeSFTP()

    def test_collect_preserves_only_exact_legacy_prelaunch_request_and_installs_verified_guest_bytes(self):
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            b, transport, out, request, remote, guest, raw, sftp = self.collect_fixture(pathlib.Path(tmp))
            # Match a recovery read from the sorted compact vm-intent: the old
            # pretty copy's original object key order is independently retained.
            expected = json.loads(b.request_bytes(request))
            save(out/'request.json', request)
            old_bytes = (out/'request.json').read_bytes()
            legacy_sha = hashlib.sha256(old_bytes).hexdigest()
            transport._collect(sftp, remote, raw, out, request=expected)
            self.assertEqual((out/'request.json').read_bytes(), guest['request.json'])
            preserved = out/'host-request.json'
            self.assertEqual(preserved.read_bytes(), old_bytes)
            audits = list(out.glob('request-audit.json'))
            self.assertEqual(len(audits), 1)
            audit = json.loads(audits[0].read_text(encoding='utf-8'))
            self.assertEqual(audit['prelaunch_sha256'], legacy_sha)
            self.assertEqual(audit['request_sha256'], raw['request_sha256'])
            self.assertEqual(audit['state'], 'preserved')
            self.assertFalse(audit['model_replay'])
            self.assertEqual((out/'build.log').read_bytes(), guest['build.log'])
            transport._collect(sftp, remote, raw, out, request=expected)
            self.assertEqual(len(list(out.glob('request-audit.json'))), 1)

    def test_collect_refuses_semantic_drift_alternate_format_wrong_receipt_and_wrong_guest_bytes(self):
        for kind in ('semantic-drift', 'boolean-drift', 'alternate-format', 'wrong-receipt', 'wrong-guest', 'other-file'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
                b, transport, out, request, remote, guest, raw, sftp = self.collect_fixture(pathlib.Path(tmp))
                save(out/'request.json', request)
                if kind == 'semantic-drift':
                    changed = dict(request, round=2); save(out/'request.json', changed)
                elif kind == 'boolean-drift':
                    save(out/'request.json', dict(request, round=True))
                elif kind == 'alternate-format':
                    (out/'request.json').write_text(json.dumps(request, ensure_ascii=False, indent=4)+'\n', encoding='utf-8')
                elif kind == 'wrong-receipt':
                    raw['request_sha256'] = '0'*64
                elif kind == 'wrong-guest':
                    guest['request.json'] = b'wrong raw guest bytes'
                else:
                    (out/'build.log').write_bytes(b'modified old evidence')
                original = (out/'request.json').read_bytes()
                with self.assertRaises(ValueError):
                    transport._collect(sftp, remote, raw, out, request=request)
                self.assertEqual((out/'request.json').read_bytes(), original)
                self.assertFalse((out/'host-request.json').exists())

    def test_collect_refuses_symlink_request_without_moving_target(self):
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root = pathlib.Path(tmp)
            b, transport, out, request, remote, guest, raw, sftp = self.collect_fixture(root)
            target = root/'original-target.json'; save(target, request); original = target.read_bytes()
            try:
                (out/'request.json').symlink_to(target)
            except OSError:
                # Native Windows commonly denies symlink creation. Exercise the
                # same filesystem result through an explicit inert boundary.
                save(out/'request.json', request)
                original_is_symlink = pathlib.Path.is_symlink
                def observed_symlink(path):
                    return path == out/'request.json' or original_is_symlink(path)
                with patch.object(pathlib.Path, 'is_symlink', observed_symlink), self.assertRaises(ValueError):
                    transport._collect(sftp, remote, raw, out, request=request)
                self.assertEqual((out/'request.json').read_bytes(), original)
            else:
                with self.assertRaises(ValueError):
                    transport._collect(sftp, remote, raw, out, request=request)
                self.assertTrue((out/'request.json').is_symlink())
            self.assertEqual(target.read_bytes(), original)

    def test_collect_never_overwrites_a_prior_preservation_sibling(self):
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            b, transport, out, request, remote, guest, raw, sftp = self.collect_fixture(pathlib.Path(tmp))
            save(out/'request.json', request); original = (out/'request.json').read_bytes()
            original_sha = hashlib.sha256(original).hexdigest()
            prior = out/'host-request.json'; prior.write_bytes(b'prior audit artifact')
            with self.assertRaises(ValueError):
                transport._collect(sftp, remote, raw, out, request=request)
            self.assertEqual((out/'request.json').read_bytes(), original)
            self.assertEqual(prior.read_bytes(), b'prior audit artifact')
            self.assertFalse((out/'request-audit.json').exists())

    def test_prelaunch_preservation_fits_existing_windows_download_path(self):
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            base=pathlib.Path(tmp)
            container=base/('x'*(227-len(str(base))-len('/download')-1)); container.mkdir()
            b,transport,out,request,remote,guest,raw,sftp=self.collect_fixture(container)
            self.assertEqual(len(str(out)),227)
            save(out/'request.json',request)
            transport._collect(sftp,remote,raw,out,request=request)
            self.assertTrue(all(len(str(path))<260 for path in out.iterdir()))


if __name__ == '__main__': unittest.main()
