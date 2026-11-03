"""Offline runtime admission: no credentials, VM, model or Case build."""
import copy
import datetime as dt
import importlib
import importlib.util
import hashlib
import json
from pathlib import Path
import tarfile
import tempfile
import unittest


def request():
    return dict(experiment_id='new-experiment', freeze_sha256='f'*64, task_id='case-r1',
        case_id='toy', round=1, original_sha256='a'*64, input_candidate_sha256='a'*64,
        previous_candidate=None, feedback=None, history=[], agent_total_seconds=1200)


def module(test):
    test.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.validation_rounds_vm'),
                         'new rounds need a separate runtime admission bridge')
    return importlib.import_module('tools.evident_eval.validation_rounds_vm')


class VMAdmission(unittest.TestCase):
    def production_fixture(self,root):
        """Non-sensitive authorization fixture; its driver only writes JSON."""
        vm=module(self)
        from tools.evident_eval.tests.test_validation_rounds import config
        from tools.evident_eval import case_catalog as c,case_batch as batch
        from tools.evident_eval.source import save
        cfg=config(root,mode='local',goal='local_estimate');cfg['execution_enabled']=True
        package=root/'fixture-only.zip';package.write_bytes(b'inert fixture, never executed')
        cfg['agent']=dict(source_commit='1'*40,zip=batch.ref(package))
        cfg['model']=dict(name='fixture',model='frozen-model',protocol='fixture',endpoint='https://invalid.example')
        cfg['budget']=dict(scope='validation_rounds',experiment_id=cfg['experiment_id'],limit_cny=1)
        cfg['model_time_gate']=dict(timezone='Asia/Shanghai',case_margin_seconds=120,
            calendar=dict(source_url='fixture-calendar',ordinary_weekday_ranges=[['2026-11-03','2026-11-03']]))
        directory=root/'run';directory.mkdir();save(directory/'freeze.json',dict(schema='buildbench-validation-rounds-freeze-v1',config=cfg,simulation=False))
        admission=dict(schema='buildbench-validation-frozen-backend-v1',experiment_id=cfg['experiment_id'],
            config_sha256=c.digest(cfg),freeze_sha256=c.sha(directory/'freeze.json'),agent_zip_sha256=c.sha(package),
            agent_source_commit=cfg['agent']['source_commit'],model_sha256=c.digest(cfg['model']),
            budget_sha256=c.digest(cfg['budget']),budget_scope='validation_rounds',
            originals={item['case_id']:item['original_sha256'] for item in cfg['cases']},
            allowed_operations=['agent','local','observe_agent','observe_local'])
        authorization=dict(explicit_human_start=True,scope='validation_rounds',experiment_id=cfg['experiment_id'],
            config_sha256=c.digest(cfg),issued_at='2026-11-03T00:00:00Z',expires_at='2026-11-03T16:00:00Z',
            budget_cny=1,freeze_sha256=admission['freeze_sha256'],agent_zip_sha256=admission['agent_zip_sha256'],
            agent_source_commit=admission['agent_source_commit'],model_sha256=admission['model_sha256'],
            budget_sha256=admission['budget_sha256'],budget_scope='validation_rounds',allowed_operations=admission['allowed_operations'])
        class Driver:
            validation_rounds_admission=copy.deepcopy(admission)
            def admit_agent(self,config,cid):return dict(allowed=True,reason='controlled inert fixture')
            def perform_agent(self,r,d):
                d.mkdir(exist_ok=True);save(d/'controlled-call.json',r)
                return dict(state='completed',task_id=r['task_id'],binding=c.digest(r),delivery_status='delivery_failed',
                    actual_Agent_executed=False,model_request_states=[])
            def observe_agent(self,r,d):
                return dict(state='completed',result=dict(state='completed',task_id=r['task_id'],binding=c.digest(r),
                    delivery_status='delivery_failed',actual_Agent_executed=False,model_request_states=[]))
        driver=Driver();backend=vm.FrozenBackend(driver,None,admission)
        r=request();r.update(experiment_id=cfg['experiment_id'],case_id='case-00',
            original_sha256=cfg['cases'][0]['original_sha256'],input_candidate_sha256=cfg['cases'][0]['original_sha256'],
            freeze_sha256=admission['freeze_sha256'])
        runtime=vm.Runtime(directory,cfg,authorization=authorization,backend=backend,
                           clock=lambda:dt.datetime(2026,11,3,0,0,tzinfo=dt.timezone.utc))
        return runtime,r,driver

    def test_fresh_production_boundary_delegates_to_bound_inert_driver(self):
        with tempfile.TemporaryDirectory() as root:
            root=Path(root);runtime,r,driver=self.production_fixture(root)
            self.assertTrue(runtime.new_frozen_backend)
            self.assertTrue(runtime.admit_agent(runtime.config,r['case_id'])['allowed'])
            result=runtime.perform_agent(r,root/'attempt')
            self.assertEqual(result['delivery_status'],'delivery_failed')
            self.assertEqual(json.loads((root/'attempt/controlled-call.json').read_text()),r)

    def test_old_authorization_and_wrong_backend_identity_refuse_before_driver(self):
        for mutation in ('old_scope','model','package','budget','case','operation','legacy_driver','freeze','budget_refused'):
            with self.subTest(mutation=mutation),tempfile.TemporaryDirectory() as root:
                root=Path(root);runtime,r,driver=self.production_fixture(root)
                if mutation=='old_scope':runtime.authorization['scope']='R1_model_requests'
                elif mutation=='model':runtime.authorization['model_sha256']='e'*64
                elif mutation=='package':runtime.authorization['agent_zip_sha256']='e'*64
                elif mutation=='budget':runtime.authorization['budget_scope']='old-experiment'
                elif mutation=='case':driver.validation_rounds_admission['originals']['case-00']='e'*64
                elif mutation=='operation':runtime.authorization['allowed_operations']=['observe_agent']
                elif mutation=='legacy_driver':driver.validation_rounds_admission=None
                elif mutation=='freeze':(runtime.directory/'freeze.json').write_text('{}')
                else:driver.admit_agent=lambda cfg,cid:dict(allowed=False,reason='budget_insufficient')
                with self.assertRaises(ValueError):runtime.perform_agent(r,root/'attempt')
                self.assertFalse((root/'attempt').exists())

    def test_readonly_binding_allows_observation_during_peak_after_auth_expiry(self):
        with tempfile.TemporaryDirectory() as root:
            root=Path(root);runtime,r,driver=self.production_fixture(root)
            runtime.clock=lambda:dt.datetime(2026,11,4,2,0,tzinfo=dt.timezone.utc)
            self.assertEqual(runtime.observe_agent(r,root/'attempt')['state'],'completed')
            with self.assertRaises(ValueError):runtime.perform_agent(r,root/'attempt')
            self.assertFalse((root/'attempt').exists())

    def test_peak_blocks_fresh_agent_without_blocking_same_task_observation(self):
        with tempfile.TemporaryDirectory() as root:
            root=Path(root);runtime,r,driver=self.production_fixture(root)
            runtime.clock=lambda:dt.datetime(2026,11,3,2,0,tzinfo=dt.timezone.utc)
            with self.assertRaisesRegex(ValueError,'offpeak'):runtime.perform_agent(r,root/'attempt')
            self.assertEqual(runtime.observe_agent(r,root/'attempt')['state'],'completed')
            self.assertFalse((root/'attempt').exists())

    def test_bound_local_validator_runs_without_model_peak_gate_and_keeps_feedback(self):
        vm=module(self)
        from tools.evident_eval import validation_feedback as feedback,case_catalog as c,case_batch as batch
        from tools.evident_eval.source import save
        with tempfile.TemporaryDirectory() as root:
            root=Path(root);runtime,r,driver=self.production_fixture(root)
            runtime.clock=lambda:dt.datetime(2026,11,3,2,0,tzinfo=dt.timezone.utc)
            class Local:
                validation_rounds_admission=runtime.backend.admission
                def validate_local(self,req,directory):
                    directory.mkdir();log=directory/'build.log';log.write_text('toy.cc:1: error: value not declared')
                    raw=dict(raw_status='build_failed',category='source_failure',phase='compile',
                        log={**batch.ref(log),'completeness':'full_public'},
                        evidence_context=dict(excerpt='toy.cc:1: error: value not declared',reason='verified native receipt diagnostic'),
                        structured_evidence=dict(kind='compiler_diagnostic',source='local',phase='compile',location='toy.cc:1'))
                    result=dict(state='completed',task_id=req['task_id'],binding=c.digest(req),feedback=feedback.normalize_feedback(req,raw))
                    save(directory/'controlled-local.json',result);return result
                def observe_local(self,req,directory):
                    return dict(state='completed',result=c.read(directory/'controlled-local.json'))
            runtime.backend.local_validator=Local()
            validation={key:r[key] for key in ('experiment_id','freeze_sha256','case_id','round','original_sha256','task_id')}
            validation.update(route='local',candidate_sha256='b'*64)
            result=runtime.perform_validation(validation,root/'local')
            self.assertTrue(result['feedback']['actionable'])
            observed=runtime.observe_validation(validation,root/'local')
            self.assertTrue(observed['result']['feedback']['actionable'])
            self.assertEqual(result['feedback']['log']['completeness'],'full_public')

    def test_core_protocol_runs_all_modes_through_explicit_inert_boundary(self):
        vm=module(self)
        from tools.evident_eval import validation_rounds as rounds
        from tools.evident_eval.tests.test_validation_rounds import config
        for mode,goal,expected in [('local','local_estimate','passed_local'),
                                   ('official','official_confirmed','passed_official'),
                                   ('auto','official_confirmed','passed_official')]:
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as root:
                root=Path(root);cfg=config(root,mode=mode,goal=goal)
                batch=rounds.RoundBatch.create(root/'batch',cfg,simulation=True)
                service=rounds.SimulatedRuntime(root/'service',outcomes={'local':['source_failure','passed'],
                                                                       'official':['source_failure','passed']})
                runtime=vm.Runtime(root/'batch',batch.config,backend=service,simulation=True)
                batch.run(runtime)
                self.assertEqual(batch.case('case-00')['state'],expected)
                self.assertLessEqual(service.counts['agent'],3)
                before=copy.deepcopy(service.counts)
                rounds.RoundBatch(root/'batch').run(runtime)
                self.assertEqual(service.counts,before)

    def test_production_admission_is_explicitly_blocked_and_preserves_stop(self):
        vm=module(self)
        with tempfile.TemporaryDirectory() as root:
            root=Path(root);runtime=vm.Runtime(root,dict(execution_enabled=False),authorization={'old':'not reused'})
            self.assertEqual(runtime.admit_agent(runtime.config,'toy')['reason'],'execution_disabled')
            (root/'STOP').write_text('keep')
            self.assertEqual(runtime.admit_agent(runtime.config,'toy')['reason'],'STOP_preserved')
            self.assertEqual((root/'STOP').read_text(),'keep')

    def test_new_mode_admits_real_posix_archive_view_without_windows_source_tree(self):
        vm=module(self)
        from tools.evident_eval import vm_posix_rounds as posix,vm_bridge,vm_link,vm_authority
        from tools.evident_eval.tests.test_vm_posix_rounds import returned_round
        from tools.evident_eval.tests.test_vm_posix_archive import tar_fixture
        from tools.evident_eval.source import save,sha
        from tools.evident_eval import platform_rounds as platform
        with tempfile.TemporaryDirectory() as root:
            root=Path(root);config,native,returned,row,raw=returned_round(root/'fixture')
            core=request();core['case_id']=row['case_id']
            config.update(experiment_mode='validation_rounds',external_max_rounds=3,execution_enabled=False,max_build_attempts=0,
                validation_rounds_binding=dict(experiment_id=core['experiment_id'],freeze_sha256=core['freeze_sha256'],
                    original_sha256s={cid:'a'*64 for cid in config['case_ids']}))
            config['vm_runner'].update(execution_enabled=False,paid_enabled=False)
            for route in config['vm_runner']['routes'].values():route['source_return_mode']='posix_archive_v1'
            config['vm_runner_sha256']=vm_bridge.request_digest(config['vm_runner'])
            native['config_binding_sha256']=vm_authority.bound_config_sha256(config)
            native['broker']['binding']['config_sha256']=native['config_binding_sha256']
            native=vm.bind_guest_request(core,native)
            raw.update(config_binding_sha256=native['config_binding_sha256'],binding=copy.deepcopy(native['broker']['binding']),
                       request_sha256=vm_link.digest(native))
            archive=Path(returned['archive']['path']);members=[]
            with tarfile.open(archive) as source:
                for member in source:
                    if member.name=='receipt.json':continue
                    item=dict(path=member.name,mode=member.mode,kind='symlink' if member.issym() else 'file')
                    if member.issym():item['link']=member.linkname
                    else:item['data']=source.extractfile(member).read()
                    members.append(item)
            for item in members:
                if item['path'] in ('workspace/input/case.json','workspace/input/external-history.json'):
                    value=json.loads(item['data'])
                    external=value['external_round'] if 'external_round' in value else value
                    external.update(feedback_source='validation_rounds',validation_rounds_input_sha256=platform.digest(core))
                    item['data']=json.dumps(value).encode()
            members.append(dict(path='workspace/input/validation-rounds-history.json',mode=0o644,kind='file',data=json.dumps(core).encode()))
            raw['files']=[]
            for item in members:
                ref={k:v for k,v in item.items() if k not in ('kind','data')}
                if item['kind']=='file':ref.update(bytes=len(item['data']),sha256=hashlib.sha256(item['data']).hexdigest())
                raw['files'].append(ref)
            receipt=json.dumps(raw).encode();tar_fixture(archive,[dict(path='receipt.json',mode=0o600,kind='file',data=receipt)]+members)
            receipt_path=Path(returned['receipt']['path']);receipt_path.write_bytes(receipt)
            returned['archive'].update(bytes=archive.stat().st_size,sha256=sha(archive))
            returned['receipt'].update(bytes=receipt_path.stat().st_size,sha256=sha(receipt_path))
            returned['request_sha256']=vm_link.digest(native)
            audit=Path(returned['native_audit']['directory']);proof=platform.read(audit/'audit-proof.json')
            proof.update(request_sha256=vm_link.digest(native),receipt_sha256=sha(receipt_path),origin_archive_sha256=sha(archive))
            save(audit/'audit-proof.json',proof)
            for ref in returned['native_audit']['files']:
                path=audit/ref['relative'];ref.update(bytes=path.stat().st_size,sha256=sha(path))
            posix.finalize_round(row,returned,native,[],config)
            self.assertEqual(posix.verified_delivery(row,config)['roundtrip_inventory_sha256'],row['delivery']['roundtrip_inventory_sha256'])
            self.assertFalse((Path(row['workspace'])/'original-source').exists())
            self.assertFalse((Path(row['workspace'])/'work/repo').exists())
            self.assertTrue((Path(row['workspace'])/'input/validation-rounds-history.json').is_file())
            (Path(row['workspace'])/'input/validation-rounds-history.json').write_text('{}')
            with self.assertRaisesRegex(ValueError,'metadata_changed'):posix.verified_delivery(row,config)

    def test_disabled_execution_refuses_before_external_boundary(self):
        vm=module(self)
        class Forbidden:
            def perform_agent(self,*args): raise AssertionError('must not execute')
        runtime=vm.Runtime(dict(execution_enabled=False),backend=Forbidden())
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(ValueError,'execution_disabled'):
                runtime.perform_agent(request(),Path(root)/'attempt')
            self.assertFalse((Path(root)/'attempt').exists())

    def test_r2_rejects_other_candidate_old_feedback_and_missing_history(self):
        vm=module(self);r=request()
        candidate=dict(tree_sha256='b'*64)
        feedback=dict(case_id='toy',round=1,candidate_sha256='b'*64,original_sha256='a'*64)
        r.update(round=2,input_candidate_sha256='b'*64,previous_candidate=candidate,
                 feedback=feedback,history=[dict(case_id='toy',round=1,original_sha256='a'*64,
                                                 candidate=candidate,feedback=feedback)])
        vm.validate_agent_request(r)
        for mutation in ('input','feedback','history','original'):
            wrong=copy.deepcopy(r)
            if mutation=='input':wrong['input_candidate_sha256']='c'*64
            if mutation=='feedback':wrong['feedback']['candidate_sha256']='c'*64
            if mutation=='history':wrong['history']=[]
            if mutation=='original':wrong['history'][0]['original_sha256']='c'*64
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):vm.validate_agent_request(wrong)

    def test_fourth_round_never_reaches_backend(self):
        vm=module(self);r=request();r['round']=4
        with self.assertRaisesRegex(ValueError,'round'):
            vm.validate_agent_request(r)

    def test_unknown_receipt_is_observed_without_automatic_replay(self):
        vm=module(self)
        class Inert:
            simulation=True
            def observe_agent(self,r,d):return dict(state='unknown',task_id=r['task_id'])
        runtime=vm.Runtime(dict(execution_enabled=False),backend=Inert(),simulation=True)
        with tempfile.TemporaryDirectory() as root:
            result=runtime.observe_agent(request(),Path(root))
            self.assertEqual(result['state'],'unknown')

    def test_unsettled_request_blocks_candidate_admission(self):
        vm=module(self)
        class Inert:
            simulation=True
            def perform_agent(self,r,d):
                from tools.evident_eval.case_catalog import digest
                return dict(state='completed',task_id=r['task_id'],delivery_status='candidate_saved',
                    actual_Agent_executed=True,model_request_states=[dict(status='unknown')],
                    binding=digest(r),candidate=dict(tree_sha256='b'*64))
        runtime=vm.Runtime(dict(execution_enabled=False),backend=Inert(),simulation=True)
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(ValueError,'unsettled'):
                runtime.perform_agent(request(),Path(root))

    def test_simulation_rejects_unmarked_live_capable_backend(self):
        vm=module(self)
        class Unmarked:
            def perform_agent(self,*args):raise AssertionError('real boundary forbidden')
        runtime=vm.Runtime({},backend=Unmarked(),simulation=True)
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(ValueError,'inert_backend'):
                runtime.perform_agent(request(),Path(root))

    def test_guest_request_remaps_all_feedback_but_preserves_candidate_baseline(self):
        vm=module(self);r=request();candidate=dict(tree_sha256='b'*64)
        feedback=dict(case_id='toy',round=1,candidate_sha256='b'*64,original_sha256='a'*64,
                      log=dict(path='D:/original.log',completeness='public_excerpt'))
        r.update(round=2,input_candidate_sha256='b'*64,previous_candidate=candidate,feedback=feedback,
                 history=[dict(case_id='toy',round=1,original_sha256='a'*64,candidate=candidate,feedback=feedback)])
        mapped=copy.deepcopy(feedback);mapped['log']['path']='/session/jobs/one/workspace/output/validation-feedback.log'
        native=dict(case_id='toy',round=2,previous=dict(rows=[dict(validation=mapped)],workspace='/session/jobs/one/workspace'))
        bridged=vm.bind_guest_request(r,native)
        self.assertEqual(bridged['validation_rounds_request']['feedback']['log']['path'],mapped['log']['path'])
        self.assertEqual(bridged['validation_rounds_request']['history'][0]['feedback'],mapped)
        self.assertEqual(bridged['validation_rounds_request']['previous_candidate'],candidate)
        self.assertEqual(r['feedback']['log']['path'],'D:/original.log')


if __name__=='__main__':unittest.main()
