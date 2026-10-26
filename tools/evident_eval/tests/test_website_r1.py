import hashlib
import importlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
import zipfile
from unittest.mock import patch


class Inputs(unittest.TestCase):
    def test_website_ZIP_preparation_streams_log_and_retains_complete_member(self):
        from tools.evident_eval import source
        scratch=Path('D:/竞赛/build-bench/tmp/vm-offline-fixtures');scratch.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as root:
            root=Path(root);archive=root/'original.zip';data=b'not a real DSC; extraction is mocked here'
            log=b'prefix\nerror: first meaningful failure\n'+b'x'*9000000+b'\n'
            case=dict(case_id='fixture',release=dict(dataset='dataset'),platform=dict(direction='source-to-target'),
                integrity=dict(source_input_aggregate_sha256='aggregate'),paths=dict(source_input_checksums='checks.json',source_input='input',target_failure_log='logs/failure.log'))
            prefix='dataset/cases/source-to-target/fixture/'
            with zipfile.ZipFile(archive,'w') as bundle:
                bundle.writestr(prefix+'checks.json',json.dumps(dict(aggregate_sha256='aggregate',files=[dict(path='pkg.dsc',bytes=len(data),sha256=hashlib.sha256(data).hexdigest())])))
                bundle.writestr(prefix+'input/pkg.dsc',data);bundle.writestr(prefix+'logs/failure.log',log)
            original_read=zipfile.ZipFile.read
            def bounded_read(bundle,name,*args,**kwargs):
                if name==prefix+'logs/failure.log':raise AssertionError('full log ZipFile.read is forbidden')
                return original_read(bundle,name,*args,**kwargs)
            def extraction(argv,cwd,log_path):
                destination=Path(argv[-1]);destination.mkdir(parents=True);(destination/'file').write_text('unchanged source')
                Path(log_path).write_text('mock extraction, no dpkg-source invoked')
            with patch.object(zipfile.ZipFile,'read',bounded_read),patch.object(source,'command',extraction):
                source.prepare_case(archive,case,root/'workspace',website_r1=True)
            record=json.loads((root/'workspace/input/log-input.json').read_bytes())
            self.assertEqual(record['original']['sha256'],hashlib.sha256(log).hexdigest())
            self.assertEqual(record['original']['archive_member'],prefix+'logs/failure.log')
            self.assertLess((root/'workspace/input/initial-build.log').stat().st_size,262144)
            self.assertFalse((root/'workspace/input/original-initial-build.log').exists())
            with zipfile.ZipFile(archive) as bundle:self.assertEqual(bundle.read(prefix+'logs/failure.log'),log)
    def module(self):return importlib.import_module('tools.evident_eval.website_r1_inputs')
    def test_legal_epoch_aux_names_and_unsafe_paths(self):
        m=self.module()
        for name in ('fenics-dolfinx_1:0.6-4_1:0.6-5.diff.gz','pkg_2:3.dsc','normal.orig.tar.xz'):
            self.assertEqual(m.source_name(name),name)
        for name in ('../x','/tmp/x','a/b','C:bad','a\\b','x\x00y','-arg'):
            with self.subTest(name=name),self.assertRaises(ValueError):m.source_name(name)
    def test_log_excerpt_keeps_first_error_context_tail_and_full_identity(self):
        m=self.module()
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)/'full.log';lines=['normal\n']*8000
            lines[201]='first fatal error: actionable\n';lines[7000]='last error: other\n'
            p.write_text(''.join(lines));dest=Path(root)/'excerpt.log'
            record=m.prepare_log(p,dest,threshold=100,limit=65536)
            text=dest.read_text();self.assertIn('first fatal error',text);self.assertIn('last error',text)
            self.assertEqual(record['original']['sha256'],hashlib.sha256(p.read_bytes()).hexdigest())
            self.assertLess(dest.stat().st_size,65536);self.assertTrue(record['ranges'])
            self.assertEqual(record,m.prepare_log(p,dest,threshold=100,limit=65536))
    def test_no_errors_and_giant_line_are_bounded_and_report_uncertainty(self):
        m=self.module()
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)/'full.log';p.write_bytes(b'x'*2000000+b'\n')
            record=m.prepare_log(p,Path(root)/'excerpt',threshold=100,limit=65536)
            self.assertFalse(record['error_match_found']);self.assertTrue(record['truncated_lines'])
            self.assertLess((Path(root)/'excerpt').stat().st_size,65536)
    def test_POSIX_archive_keeps_legal_colon_names_without_allowing_drive_or_link_escape(self):
        from tools.evident_eval import vm_posix_archive as arc
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'source.tar'
            with tarfile.open(path,'w') as bundle:
                directory=tarfile.TarInfo('repo');directory.type=tarfile.DIRTYPE;bundle.addfile(directory)
                item=tarfile.TarInfo('repo/pkg_1:0.diff');item.size=1;bundle.addfile(item,io.BytesIO(b'x'))
                link=tarfile.TarInfo('repo/link');link.type=tarfile.SYMTYPE;link.linkname='pkg_1:0.diff';bundle.addfile(link)
            self.assertEqual(len(arc.validate_archive(path,roots=['repo'])['entries']),3)
            for value in ('C:/outside','../outside','a/../b'):
                with self.assertRaises(ValueError):arc.name(value)
    def test_website_mode_uses_source_only_vm_admission_and_cannot_select_R2(self):
        m=importlib.import_module('tools.evident_eval.website_r1_vm')
        config=m.disabled_template(['case-%03d'%i for i in range(200)])
        self.assertFalse(config['vm_runner']['paid_enabled']);self.assertEqual(config['external_max_rounds'],1)
        self.assertTrue(all('image_id' not in route and 'case_inventory' not in route for route in config['vm_runner']['routes'].values()))
        with self.assertRaises(ValueError):m.validate_config({**config,'external_max_rounds':3})
    def test_Agent_errors_do_not_become_unchanged_or_source_build_failures(self):
        m=importlib.import_module('tools.evident_eval.website_r1_vm')
        raw=dict(agent_process=dict(exit_code=0,watchdog_timeout=False),result=dict(model_status='completed',stop_reason='model_finish'),
            original_inventory={'a':1},candidate_inventory={'a':1},delivery=dict(status='not_delivered'))
        self.assertEqual(m.delivery_status(raw),'unchanged')
        raw['result']['model_status']='model_error';self.assertEqual(m.delivery_status(raw),'agent_error')
        raw['agent_process']['watchdog_timeout']=True;self.assertEqual(m.delivery_status(raw),'timeout')
        raw['agent_process']['watchdog_timeout']=False;raw['result']['model_status']='completed';raw['candidate_inventory']={'a':2}
        self.assertEqual(m.delivery_status(raw),'delivery_failed')
        raw['delivery']['status']='verified';self.assertEqual(m.delivery_status(raw),'candidate_saved')
    def test_enabled_source_only_mode_requires_all_identities_but_no_local_build_recipe(self):
        import copy
        from tools.evident_eval import vm_bridge as bridge
        m=importlib.import_module('tools.evident_eval.website_r1_vm');ids=['case-%03d'%i for i in range(200)]
        config=m.disabled_template(ids);config['vm_runner']['execution_enabled']=True
        config['vm_runner_sha256']=bridge.request_digest(config['vm_runner'])
        config['provider']=dict(name='deepseek',model='deepseek-flash',protocol='responses',endpoint='https://api.deepseek.com/responses')
        with self.assertRaises(ValueError):m.validate_config(config)
        config['website_r1_frozen_inputs']={cid:dict(source_archive_sha256='a'*64,initial_log_sha256='b'*64,
            ready=False,blocking_reason='isolated test input blocked') for cid in ids}
        self.assertEqual(bridge.validate_config(config),config['vm_runner'])
        for mutate in ('case_id','route','time'):
            bad=copy.deepcopy(config)
            if mutate=='case_id':bad['case_ids'][0]='extra-sample'
            elif mutate=='route':bad['vm_runner']['routes'][ids[0]]['image_id']='arbitrary'
            else:bad['controlled_runtime']['agent_total_seconds']=1201
            with self.subTest(mutate=mutate),self.assertRaises(ValueError):m.validate_config(bad)


class SerialR1(unittest.TestCase):
    def test_price_expiry_blocks_new_Agent_but_does_not_gate_recovery_constructor(self):
        from unittest.mock import Mock
        m=importlib.import_module('tools.evident_eval.website_r1_vm')
        config=dict(website_execution_directory='fixture-only',website_r1_frozen_inputs={'a':dict(ready=True)})
        driver=Mock();driver.config=config
        with patch.object(m,'Driver',return_value=driver),patch.object(m.ex.platform,'require_price_window',side_effect=ValueError('expired')) as gate:
            runtime=m.Runtime('fixture-only',config);gate.assert_not_called()
            request=dict(task_id='fixture-task',case_id='a',round=1)
            result=runtime.perform(request,None)
            self.assertEqual(result['delivery_status'],'input_blocked');self.assertFalse(result['actual_Agent_executed'])
            driver.launch.assert_not_called()
    def test_owned_STOP_prevents_new_simulated_or_real_stage(self):
        m=importlib.import_module('tools.evident_eval.website_r1')
        with tempfile.TemporaryDirectory() as root:
            batch=m.R1Batch.create(Path(root)/'batch',['a'],simulation=True);(batch.root/'STOP').write_text('hold')
            runtime=m.SimulatedRuntime(Path(root)/'external');batch.run(runtime)
            self.assertEqual(runtime.calls,[]);self.assertEqual(batch.state('a')['delivery_status'],'not_started')
    def test_temporary_unknown_reservation_survives_runtime_reopen(self):
        m=importlib.import_module('tools.evident_eval.website_r1')
        with tempfile.TemporaryDirectory() as root:
            runtime=m.SimulatedRuntime(Path(root));path=Path(root)/'temporary-ledger.json'
            value=json.loads(path.read_bytes());value['records'].append(dict(id='unknown',status='unknown'))
            m.save(path,value);before=path.read_bytes();m.SimulatedRuntime(Path(root))
            self.assertEqual(path.read_bytes(),before)
    def test_simulation_cannot_be_packed_as_real_website_candidate(self):
        m=importlib.import_module('tools.evident_eval.website_r1')
        with tempfile.TemporaryDirectory() as root:
            batch=m.R1Batch.create(Path(root)/'batch',['a'],simulation=True)
            batch.run(m.SimulatedRuntime(Path(root)/'external'))
            with self.assertRaises(ValueError):m.make_website_bundle(batch,['a'],Path(root)/'upload.zip',suite_id='fixture')
            self.assertFalse((Path(root)/'upload.zip').exists())
    def test_completed_candidate_archive_has_live_relative_manifest_and_resume_after_archive(self):
        m=importlib.import_module('tools.evident_eval.website_r1')
        with tempfile.TemporaryDirectory() as root:
            batch=m.R1Batch.create(Path(root)/'batch',['a'],simulation=True)
            runtime=m.SimulatedRuntime(Path(root)/'external');real=m.save
            def crash(path,value):
                if value.get('delivery_status')=='candidate_saved':raise KeyboardInterrupt('archive completed before state save')
                return real(path,value)
            with patch.object(m,'save',side_effect=crash),self.assertRaises(KeyboardInterrupt):batch.run(runtime)
            batch.run(runtime);self.assertEqual(len(runtime.calls),1)
            archive=batch.path('a')/'archive';manifest=json.loads((archive/'manifest.json').read_bytes())
            for item in manifest['files']:
                self.assertEqual(hashlib.sha256((archive/item['relative']).read_bytes()).hexdigest(),item['sha256'])
    def test_saved_unknown_is_paused_but_other_cases_continue(self):
        m=importlib.import_module('tools.evident_eval.website_r1')
        with tempfile.TemporaryDirectory() as root:
            batch=m.R1Batch.create(Path(root)/'batch',['a','b'],simulation=True)
            runtime=m.SimulatedRuntime(Path(root)/'external');real=runtime.perform
            def unavailable(request,directory):
                if request['case_id']=='a':runtime.calls.append('a');raise TimeoutError('unknown request state')
                return real(request,directory)
            runtime.perform=unavailable;batch.run(runtime);batch.run(runtime)
            self.assertEqual(runtime.calls,['a','b']);self.assertEqual(batch.state('a')['delivery_status'],'unknown')
            self.assertEqual(batch.state('b')['delivery_status'],'candidate_saved')
    def test_archive_failure_pauses_only_case_and_does_not_relaunch(self):
        m=importlib.import_module('tools.evident_eval.website_r1')
        with tempfile.TemporaryDirectory() as root:
            batch=m.R1Batch.create(Path(root)/'batch',['a','b'],simulation=True)
            runtime=m.SimulatedRuntime(Path(root)/'external');real=m.shutil.copyfile
            def fail(source,target):
                if target.parent.parent==batch.path('a'):raise OSError('temporary disk fault')
                return real(source,target)
            with patch.object(m.shutil,'copyfile',side_effect=fail):batch.run(runtime)
            self.assertEqual(batch.state('b')['delivery_status'],'candidate_saved')
            batch.run(runtime);self.assertEqual(runtime.calls,['a','b']);self.assertEqual(batch.state('a')['delivery_status'],'candidate_saved')
    def test_disabled_draft_cannot_start_or_create_ledger(self):
        m=importlib.import_module('tools.evident_eval.website_r1')
        with tempfile.TemporaryDirectory() as root:
            draft=dict(schema=m.SCHEMA,mode='website_r1',execution_enabled=False,case_ids=['a'],max_rounds=1)
            with self.assertRaisesRegex(ValueError,'not_authorized'):m.require_start(draft,None)
            self.assertEqual(list(Path(root).iterdir()),[])
    def test_one_round_no_build_and_unknown_does_not_relaunch(self):
        m=importlib.import_module('tools.evident_eval.website_r1')
        with tempfile.TemporaryDirectory() as root:
            batch=m.R1Batch.create(Path(root)/'batch',['a','b'],simulation=True)
            runtime=m.SimulatedRuntime(Path(root)/'external',{'a':'unchanged','b':'timeout'})
            batch.run(runtime);batch.run(runtime)
            out=batch.export();self.assertEqual(len(runtime.calls),2)
            self.assertEqual([x['delivery_status'] for x in out['cases']],['unchanged','timeout'])
            self.assertTrue(all(x['local_result']=='not_run' and x['website_status']=='not_submitted' for x in out['cases']))
            self.assertFalse(out['actual_Agent_executed']);self.assertEqual(out['experiment_kind'],'simulation')


if __name__=='__main__':unittest.main()
