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
            # A selected unchanged Agent needs its own exact line reader to see
            # the complete original, including lines beyond the legacy excerpt.
            with patch.object(zipfile.ZipFile,'read',bounded_read),patch.object(source,'command',extraction):
                source.prepare_case(archive,case,root/'raw-workspace',website_r1=True,
                                    max_initial_log_bytes=128*1024*1024)
            actual=root/'raw-workspace/input/initial-build.log'
            raw_record=json.loads((root/'raw-workspace/input/log-input.json').read_bytes())
            self.assertEqual(actual.read_bytes(),log)
            self.assertFalse(raw_record['excerpted'])
            self.assertEqual(raw_record['Agent_input']['sha256'],raw_record['original']['sha256'])
            with patch.object(source,'command') as command:
                with self.assertRaisesRegex(ValueError,'original_log_exceeds_selected_Agent_limit'):
                    source.prepare_case(archive,case,root/'blocked-workspace',website_r1=True,
                                        max_initial_log_bytes=1024)
                command.assert_not_called()
            self.assertFalse((root/'blocked-workspace/input/initial-build.log').exists())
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
    def test_first_explicit_error_survives_earlier_weak_signals_and_frozen_first_five_selection(self):
        m=self.module()
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)/'full.log';lines=['normal\n']*2000
            for i in range(8):lines[100+i*10]='warning: failed to verify signature\n'
            lines[501]='source.cc:19: error: FIRST EXPLICIT ERROR\n'
            for i in range(100):lines[900+i*10]='later.cc: error: later failure\n'
            p.write_text(''.join(lines));dest=Path(root)/'excerpt.log';record=m.prepare_log(p,dest,threshold=100)
            text=dest.read_text();self.assertIn('FIRST EXPLICIT ERROR',text)
            matches=[line for line in text.splitlines() if m.ERROR.search(line.encode())]
            self.assertTrue(any('FIRST EXPLICIT ERROR' in line for line in matches[:5]))
            self.assertEqual(record['first_explicit_error_original_line'],502)
    def test_first_test_Failure_is_visible_in_the_actual_frozen_ZIP_log_utility(self):
        import ast
        import pathlib
        from tools.evident_eval.vm_freeze import PACKAGE
        # Load only the existing pure input utility, never the Agent controller.
        with zipfile.ZipFile(PACKAGE) as bundle:module=ast.parse(bundle.read('src/debian_tools.py'))
        function=next(node for node in module.body if isinstance(node,ast.FunctionDef) and node.name=='log_excerpt')
        namespace=dict(pathlib=pathlib,re=__import__('re'),digest=lambda raw:hashlib.sha256(raw).hexdigest())
        exec(compile(ast.Module(body=[function],type_ignores=[]),'frozen-ZIP:log_excerpt','exec'),namespace)
        m=self.module()
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)/'full.log';lines=['normal\n']*2000
            lines[501]='unit_test/test.cc:19: Failure FIRST TEST FAILURE\n'
            for i in range(100):lines[900+i*10]='later.cc: error: later failure\n'
            p.write_text(''.join(lines));dest=Path(root)/'excerpt.log';m.prepare_log(p,dest,threshold=100)
            self.assertIn('Failure FIRST TEST FAILURE',namespace['log_excerpt'](dest)['excerpt'])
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
    def test_completed_subset_can_be_packed_while_other_R1_cases_are_unstarted(self):
        from types import SimpleNamespace
        m=importlib.import_module('tools.evident_eval.website_r1')
        with tempfile.TemporaryDirectory() as root:
            root=Path(root);dsc=root/'fixture.dsc';dsc.write_bytes(b'ISOLATED PACKAGING FIXTURE')
            attachment=root/'fixture.orig.tar.xz';attachment.write_bytes(b'ISOLATED ATTACHMENT')
            ref=lambda p:dict(path=str(p),sha256=hashlib.sha256(p.read_bytes()).hexdigest())
            audit=dict(status='verified',source_origin='agent_budget_delivery',dsc=str(dsc),
                dsc_sha256=ref(dsc)['sha256'],source_files=[dict(name=attachment.name,bytes=attachment.stat().st_size,sha256=ref(attachment)['sha256'])])
            candidate=dict(origin='this_R1',net_modified=True,case_id='fixture-a',delivery=audit)
            manifest=root/'manifest.json';m.save(manifest,dict(candidate=candidate))
            receipt=root/'receipt.json';m.save(receipt,dict(candidate=candidate))
            states={'fixture-a':dict(delivery_status='candidate_saved',candidate_archive=ref(manifest),receipt=ref(receipt)),
                'fixture-b':dict(delivery_status='not_started')}
            batch=SimpleNamespace(freeze=dict(simulation=False,case_ids=list(states)),state=states.__getitem__)
            result=m.make_website_bundle(batch,['fixture-a'],root/'isolated-fixture.zip',suite_id='isolated-fixture')
            self.assertEqual(result['case_ids'],['fixture-a'])
            with zipfile.ZipFile(result['path']) as bundle:
                self.assertEqual(json.loads(bundle.read('manifest.json'))['cases'],[dict(case_id='fixture-a',worktree='cases/fixture-a/worktree')])
                self.assertEqual(bundle.read('cases/fixture-a/worktree/input/'+attachment.name),attachment.read_bytes())
            with self.assertRaises(ValueError):m.make_website_bundle(batch,['fixture-b'],root/'forbidden.zip',suite_id='isolated-fixture')
            self.assertFalse((root/'forbidden.zip').exists())
            for status in ('submitted','submission_pending','submission_unknown'):
                states['fixture-a']['website_status']=status
                with self.subTest(status=status),self.assertRaisesRegex(ValueError,'submission_requires_reconciliation'):
                    m.make_website_bundle(batch,['fixture-a'],root/(status+'.zip'),suite_id='isolated-fixture')
                self.assertFalse((root/(status+'.zip')).exists())
            states['fixture-a']['website_status']='not_submitted'
            receipt.write_bytes(receipt.read_bytes()+b' ')
            with self.assertRaisesRegex(ValueError,'R1_saved_receipt_changed'):
                m.make_website_bundle(batch,['fixture-a'],root/'tampered.zip',suite_id='isolated-fixture')
            self.assertFalse((root/'tampered.zip').exists())
    def test_recovery_connection_failure_preserves_intent_and_pauses_other_cases(self):
        m=importlib.import_module('tools.evident_eval.website_r1')
        with tempfile.TemporaryDirectory() as root:
            batch=m.R1Batch.create(Path(root)/'batch',['a','b'],simulation=True)
            runtime=m.SimulatedRuntime(Path(root)/'external')
            def interrupt(request,directory):raise KeyboardInterrupt('saved intent before outside runtime')
            with patch.object(runtime,'perform',side_effect=interrupt),self.assertRaises(KeyboardInterrupt):batch.run(runtime)
            intent=(batch.path('a')/'intent.json').read_bytes()
            with patch.object(runtime,'observe',side_effect=TimeoutError('isolated SSH observation failure')):batch.run(runtime)
            self.assertEqual(runtime.calls,[]);self.assertEqual(batch.state('a')['delivery_status'],'unknown')
            self.assertEqual((batch.path('a')/'intent.json').read_bytes(),intent)
            self.assertEqual(batch.state('b')['delivery_status'],'not_started')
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
    def test_saved_unknown_pauses_batch_and_is_not_replayed(self):
        m=importlib.import_module('tools.evident_eval.website_r1')
        with tempfile.TemporaryDirectory() as root:
            batch=m.R1Batch.create(Path(root)/'batch',['a','b'],simulation=True)
            runtime=m.SimulatedRuntime(Path(root)/'external');real=runtime.perform
            def unavailable(request,directory):
                if request['case_id']=='a':runtime.calls.append('a');raise TimeoutError('unknown request state')
                return real(request,directory)
            runtime.perform=unavailable;batch.run(runtime);batch.run(runtime)
            self.assertEqual(runtime.calls,['a']);self.assertEqual(batch.state('a')['delivery_status'],'unknown')
            self.assertEqual(batch.state('b')['delivery_status'],'not_started')
            self.assertFalse((batch.path('b')/'intent.json').exists())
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
