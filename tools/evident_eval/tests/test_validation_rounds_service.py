import copy
import pathlib
import tempfile
import unittest
from tools.evident_eval import case_catalog as c
from tools.evident_eval import official_validation as official
from tools.evident_eval import validation_rounds_service as service
from tools.evident_eval.validation_rounds import RoundBatch,SimulatedRuntime
from tools.evident_eval.tests.test_validation_rounds import config
from tools.evident_eval.tests.test_official_validation import SimulatedTransport


class Backend(SimulatedRuntime):
    def validate_local(self,request,directory):return self.perform_validation(request,directory)
    def observe_local(self,request,directory):return self.observe_validation(request,directory)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=pathlib.Path(self.tmp.name)
    def test_disabled_production_rejected_before_backend_or_transport_use(self):
        with self.assertRaisesRegex(ValueError,'authorization|disabled'):service.ServiceRuntime(config(self.root),backend=object())
    def test_missing_new_frozen_backend_rejected_without_old_fallback(self):
        cfg=config(self.root);cfg['execution_enabled']=True
        with self.assertRaises(ValueError):service.ServiceRuntime(cfg,backend=object(),authorization={})
    def test_agent_accounting_dicts_normalized_and_preserved(self):
        cfg=config(self.root);backend=Backend(self.root/'backend')
        runtime=service.ServiceRuntime(cfg,backend=backend,simulation=True)
        request=dict(case_id='case-00',round=1,task_id='stage-agent',experiment_id=cfg['experiment_id'])
        backend.perform_agent=lambda request,directory:dict(state='completed',binding=c.digest(request),task_id=request['task_id'],delivery_status='unchanged',actual_Agent_executed=False,model_request_states=[{'status':'settled','request_id':'fixture'}])
        value=runtime.perform_agent(request,self.root/'stage')
        self.assertEqual(value['model_request_states'],['settled']);self.assertEqual(value['raw_model_request_states'][0]['request_id'],'fixture')
    def test_official_pending_is_observed_without_resubmit(self):
        cfg=config(self.root,mode='official');backend=Backend(self.root/'backend');transport=SimulatedTransport()
        adapter=self.adapter(cfg,transport);runtime=service.ServiceRuntime(cfg,backend=backend,official_adapter=adapter,simulation=True)
        request=self.request(cfg)
        transport.receipt={'task_id':'website-task','status':'queued'}
        result=runtime.perform_validation(request,self.root/'task');self.assertEqual(result['state'],'running')
        transport.receipt={'task_id':'website-task','status':'running'}
        self.assertEqual(runtime.observe_validation(request,self.root/'task')['state'],'running');self.assertEqual(len(transport.calls),1)
    def test_official_terminal_feedback_preserves_real_task_and_proves_stage_binding(self):
        cfg=config(self.root,mode='official');transport=SimulatedTransport();adapter=self.adapter(cfg,transport)
        runtime=service.ServiceRuntime(cfg,backend=Backend(self.root/'backend'),official_adapter=adapter,simulation=True)
        request=self.request(cfg);transport.receipt=self.success(request)
        value=runtime.perform_validation(request,self.root/'task')
        self.assertEqual(value['state'],'completed');self.assertEqual(value['task_id'],'runner-stage')
        self.assertEqual(value['feedback']['task_id'],'website-task');self.assertEqual(value['feedback']['stage_task_id'],'runner-stage')
        binding=value['official_binding'];ref=binding['receipt'];self.assertTrue(pathlib.Path(ref['path']).is_file())
        receipt=c.read(ref['path']);self.assertEqual(receipt['task_id'],'website-task');self.assertEqual(receipt['bundle_sha256'],request['bundle_sha256'])

    def test_core_rejects_a_different_raw_case_status_under_same_official_task(self):
        from tools.evident_eval import case_batch
        from tools.evident_eval.source import save
        cfg=config(self.root,mode='official');transport=SimulatedTransport();adapter=self.adapter(cfg,transport)
        runtime=service.ServiceRuntime(cfg,backend=Backend(self.root/'backend'),official_adapter=adapter,simulation=True)
        batch=RoundBatch.create(self.root/'batch',cfg,simulation=True)
        request=self.request(cfg);transport.receipt=self.success(request)
        result=runtime.perform_validation(request,self.root/'stage')
        binding=result['official_binding'];proof=c.read(binding['receipt']['path'])
        raw=c.read(proof['raw_receipt']['path']);raw['cases'][0]['status']='failed'
        raw_path=self.root/'other-raw.json';save(raw_path,raw)
        proof['raw_receipt']=case_batch.ref(raw_path)
        proof_path=self.root/'other-proof.json';save(proof_path,proof)
        binding['receipt']=case_batch.ref(proof_path)
        with self.assertRaisesRegex(ValueError,'official_case_status'):
            batch.checked_feedback(request,result['feedback'],binding)
    def test_local_backend_interface_runs_without_official_adapter(self):
        cfg=config(self.root,mode='local',goal='local_estimate');backend=Backend(self.root/'backend');runtime=service.ServiceRuntime(cfg,backend=backend,simulation=True)
        batch=RoundBatch.create(self.root/'batch',cfg,simulation=True);batch.run(runtime)
        self.assertEqual(batch.case('case-00')['state'],'passed_local');self.assertEqual(backend.counts['agent'],1)
    def adapter(self,cfg,transport):
        contract=dict(experiment_id=cfg['experiment_id'],suite='fixture',supported_suites=['fixture'],supported_cases=['case-00'],max_bundle_bytes=10000,max_batch_size=2,max_active_tasks=1,active_tasks=0)
        return official.OfficialAdapter(self.root/'official',contract,transport,simulation=True)
    def request(self,cfg):
        path=self.root/'fixture.tar';path.write_bytes(b'fixture-only')
        ref=dict(path=str(path),bytes=path.stat().st_size,sha256=c.sha(path))
        return dict(experiment_id=cfg['experiment_id'],case_id='case-00',round=1,task_id='runner-stage',route='official',candidate_sha256='a'*64,original_sha256='b'*64,bundle_sha256=ref['sha256'],candidate={'tree_sha256':'a'*64,'bundle':ref})
    def success(self,request):
        return {'task_id':'website-task','status':'succeeded','cases':[{'case_id':request['case_id'],'status':'succeeded','artifact_evidence':{'verified':True,'task_id':'website-task','candidate_sha256':request['candidate_sha256']}}]}
    def test_three_case_roundbatch_service_official_composition(self):
        class Website(SimulatedTransport):
            def submit(inner,intent):
                inner.calls.append(intent)
                row=intent['candidates'][0];task='website-'+row['case_id']
                return {'task_id':task,'status':'succeeded','cases':[{'case_id':row['case_id'],'status':'succeeded','artifact_evidence':{'verified':True,'task_id':task,'candidate_sha256':row['candidate_sha256']}}]}
        cfg=config(self.root,n=3,mode='official');backend=Backend(self.root/'backend');transport=Website()
        adapter=self.adapter(cfg,transport);adapter.contract['supported_cases']=[row['case_id'] for row in cfg['cases']]
        runtime=service.ServiceRuntime(cfg,backend=backend,official_adapter=adapter,simulation=True)
        batch=RoundBatch.create(self.root/'batch',cfg,simulation=True);batch.run(runtime)
        self.assertTrue(all(row['state']=='passed_official' for row in batch.export()['cases']))
        self.assertEqual(backend.counts['agent'],3);self.assertEqual(len(transport.calls),3)
        batch=RoundBatch(self.root/'batch');batch.run(runtime)
        self.assertEqual(len(transport.calls),3);self.assertEqual(backend.counts['agent'],3)

    def test_non_simulation_freshly_bound_inert_backend_observation_protocol(self):
        import datetime
        class InertBackend:
            new_frozen_backend=True
            def observe_agent(inner,request,directory):
                return {'state':'completed','task_id':request['task_id'],'binding':c.digest(request),'actual_Agent_executed':False,'delivery_status':'unchanged','model_request_states':[{'status':'settled','request_id':'offline-only'}]}
        cfg=config(self.root);cfg['execution_enabled']=True
        now=datetime.datetime.now(datetime.timezone.utc)
        auth=dict(explicit_human_start=True,scope='validation_rounds',experiment_id=cfg['experiment_id'],config_sha256=c.digest(cfg),issued_at=(now-datetime.timedelta(seconds=10)).isoformat(),expires_at=(now+datetime.timedelta(minutes=1)).isoformat())
        backend=InertBackend();backend.validation_rounds_binding={'experiment_id':cfg['experiment_id'],'config_sha256':c.digest(cfg)}
        runtime=service.ServiceRuntime(cfg,backend=backend,authorization=auth)
        result=runtime.observe_agent({'task_id':'offline-observation'},self.root/'stage')
        self.assertEqual(result['result']['model_request_states'],['settled']);self.assertFalse(result['result']['actual_Agent_executed'])

    def test_crash_after_official_submit_before_return_recovers_without_duplicate(self):
        from unittest.mock import patch
        cfg=config(self.root,mode='official');backend=Backend(self.root/'backend');transport=SimulatedTransport();adapter=self.adapter(cfg,transport)
        runtime=service.ServiceRuntime(cfg,backend=backend,official_adapter=adapter,simulation=True);request=self.request(cfg)
        transport.receipt=self.success(request);original=adapter.submit
        def crash(*args,**kwargs):
            original(*args,**kwargs);raise KeyboardInterrupt('after remote receipt persisted')
        with patch.object(adapter,'submit',side_effect=crash),self.assertRaises(KeyboardInterrupt):runtime.perform_validation(request,self.root/'stage')
        result=runtime.observe_validation(request,self.root/'stage')
        self.assertEqual(result['state'],'completed');self.assertEqual(len(transport.calls),1)

    def test_busy_slot_can_later_submit_once_without_losing_stage(self):
        cfg=config(self.root,mode='official');transport=SimulatedTransport();adapter=self.adapter(cfg,transport)
        adapter.contract['active_tasks']=1
        runtime=service.ServiceRuntime(cfg,backend=Backend(self.root/'backend'),official_adapter=adapter,simulation=True);request=self.request(cfg)
        pending=runtime.perform_validation(request,self.root/'stage');self.assertEqual(pending['state'],'running');self.assertEqual(pending['reason'],'slot_wait')
        adapter.contract['active_tasks']=0;transport.receipt=self.success(request)
        result=runtime.observe_validation(request,self.root/'stage')
        self.assertEqual(result['state'],'completed');self.assertEqual(len(transport.calls),1)
    def test_roundbatch_pending_official_recovers_terminal_without_new_agent(self):
        cfg=config(self.root,mode='official');backend=Backend(self.root/'backend');transport=SimulatedTransport();adapter=self.adapter(cfg,transport)
        runtime=service.ServiceRuntime(cfg,backend=backend,official_adapter=adapter,simulation=True)
        transport.receipt={'task_id':'website-task','status':'queued'}
        batch=RoundBatch.create(self.root/'batch',cfg,simulation=True);batch.run(runtime)
        self.assertEqual(batch.case('case-00')['state'],'waiting');self.assertEqual(backend.counts['agent'],1)
        candidate=transport.calls[0]['candidates'][0]
        transport.receipt={'task_id':'website-task','status':'succeeded','cases':[{'case_id':'case-00','status':'succeeded','artifact_evidence':{'verified':True,'task_id':'website-task','candidate_sha256':candidate['candidate_sha256']}}]}
        batch=RoundBatch(self.root/'batch');batch.run(runtime)
        self.assertEqual(batch.case('case-00')['state'],'passed_official');self.assertEqual(backend.counts['agent'],1);self.assertEqual(len(transport.calls),1)

    def test_per_case_official_repair_has_a_new_attempt_without_a_new_agent(self):
        class Website(SimulatedTransport):
            def submit(inner,intent):
                inner.calls.append(intent)
                row=intent['candidates'][0]
                if len(inner.calls)==1:return {'task_id':'website-original','status':'system_error'}
                return {'task_id':'website-retry','status':'succeeded','cases':[
                    {'case_id':row['case_id'],'status':'succeeded','artifact_evidence':{
                        'verified':True,'task_id':'website-retry','candidate_sha256':row['candidate_sha256']}}]}

        cfg=config(self.root,mode='official');backend=Backend(self.root/'backend');transport=Website()
        runtime=service.ServiceRuntime(cfg,backend=backend,official_adapter=self.adapter(cfg,transport),simulation=True)
        batch=RoundBatch.create(self.root/'batch',cfg,simulation=True);batch.run(runtime)
        failed=batch.case('case-00');self.assertEqual(failed['state'],'blocked')
        prior=failed['rounds'][0];candidate=prior['candidate']['tree_sha256']
        batch.resume_validation('case-00',dict(schema='buildbench-validation-infrastructure-repair-v1',
            experiment_id=cfg['experiment_id'],case_id='case-00',candidate_sha256=candidate,
            feedback_sha256=c.digest(prior['feedback']),route='official',reason='fixture server recovered',
            evidence=['fixture-incident-resolved']))
        batch=RoundBatch(self.root/'batch');batch.run(runtime);batch.run(runtime)
        row=batch.case('case-00');self.assertEqual(row['state'],'passed_official')
        self.assertEqual(backend.counts['agent'],1);self.assertEqual(len(row['rounds']),1)
        self.assertEqual(len(transport.calls),2)
        first,second=transport.calls
        self.assertNotEqual(first['intent_id'],second['intent_id'])
        self.assertNotIn('attempt',first['candidates'][0]);self.assertEqual(second['candidates'][0]['attempt'],2)
        attempts=row['rounds'][0]['validations']
        self.assertEqual([(v['request']['attempt'],v['feedback']['official_task_id']) for v in attempts],
            [(1,'website-original'),(2,'website-retry')])
        self.assertEqual([v['request']['candidate_sha256'] for v in attempts],[candidate,candidate])
        retry=attempts[1];binding=retry['official_binding']
        proof=c.read(binding['receipt']['path']);proof['candidates'][0].pop('attempt')
        unbound=self.root/'receipt-without-attempt.json';service.save(unbound,proof)
        binding={**binding,'receipt':{'path':str(unbound),'bytes':unbound.stat().st_size,'sha256':c.sha(unbound)}}
        with self.assertRaisesRegex(ValueError,'official_candidate_binding_changed'):
            batch.checked_feedback(retry['request'],retry['feedback'],binding)
    def test_direct_backend_agent_observation_uses_core_wrapper(self):
        cfg=config(self.root);backend=Backend(self.root/'backend');runtime=service.ServiceRuntime(cfg,backend=backend,simulation=True)
        request={'task_id':'stage'}
        backend.observe_agent=lambda request,directory:dict(state='completed',task_id='stage',binding=c.digest(request),actual_Agent_executed=False,model_request_states=[])
        value=runtime.observe_agent(request,self.root/'stage')
        self.assertEqual(value['result']['task_id'],'stage')

    def test_official_terminal_without_case_log_still_blocks_in_core(self):
        cfg=config(self.root,mode='official');transport=SimulatedTransport();adapter=self.adapter(cfg,transport)
        runtime=service.ServiceRuntime(cfg,backend=Backend(self.root/'backend'),official_adapter=adapter,simulation=True)
        request=self.request(cfg)
        for status in ('cancelled','timeout','system_error','invalid_worktree'):
            transport.receipt={'task_id':'website-task','status':status}
            result=runtime.perform_validation(request,self.root/'stage')
            self.assertEqual(result['state'],'completed');self.assertEqual(result['feedback']['raw_status'],status)
            self.assertFalse(result['feedback']['actionable'])

    def test_confirmed_worktree_delivery_defect_blocks_without_retry_or_next_round(self):
        cfg=config(self.root,mode='official');backend=Backend(self.root/'backend');transport=SimulatedTransport()
        runtime=service.ServiceRuntime(cfg,backend=backend,official_adapter=self.adapter(cfg,transport),simulation=True)
        transport.receipt={'task_id':'website-task','status':'invalid_worktree','cases':[
            dict(case_id='case-00',status='invalid_worktree',phase='candidate_delivery',log_completeness='public_excerpt',
                evidence_context=dict(excerpt='main.c:4: error: x',reason='simulated explicit candidate delivery diagnostic'),
                structured_evidence=dict(kind='candidate_delivery_failure',source='official',phase='candidate_delivery',location='main.c:4'))]}
        batch=RoundBatch.create(self.root/'batch',cfg,simulation=True);batch.run(runtime)
        row=batch.case('case-00');first=row['rounds'][0];feedback=first['feedback']
        self.assertEqual(row['reason'],'invalid_worktree_candidate_delivery')
        self.assertEqual(feedback['failure_origin'],'candidate_delivery');self.assertFalse(feedback['actionable'])
        with self.assertRaisesRegex(ValueError,'same_candidate_infrastructure_repair_evidence_required'):
            batch.resume_validation('case-00',dict(schema='buildbench-validation-infrastructure-repair-v1',
                experiment_id=cfg['experiment_id'],case_id='case-00',candidate_sha256=first['candidate']['tree_sha256'],
                feedback_sha256=c.digest(feedback),route='official',reason='unrelated infrastructure fix',evidence=['fixture']))
        batch.run(runtime)
        self.assertEqual(backend.counts['agent'],1);self.assertEqual(len(transport.calls),1)

    def test_roundbatch_busy_slot_wait_then_success_without_new_agent(self):
        cfg=config(self.root,mode='official');backend=Backend(self.root/'backend');transport=SimulatedTransport();adapter=self.adapter(cfg,transport);adapter.contract['active_tasks']=1
        runtime=service.ServiceRuntime(cfg,backend=backend,official_adapter=adapter,simulation=True);batch=RoundBatch.create(self.root/'batch',cfg,simulation=True)
        batch.run(runtime);self.assertEqual(batch.case('case-00')['state'],'waiting');self.assertEqual(backend.counts['agent'],1);self.assertEqual(len(transport.calls),0)
        candidate=batch.case('case-00')['rounds'][0]['candidate'];adapter.contract['active_tasks']=0
        transport.receipt={'task_id':'website-task','status':'succeeded','cases':[{'case_id':'case-00','status':'succeeded','artifact_evidence':{'verified':True,'task_id':'website-task','candidate_sha256':candidate['tree_sha256']}}]}
        batch=RoundBatch(self.root/'batch');batch.run(runtime)
        self.assertEqual(batch.case('case-00')['state'],'passed_official');self.assertEqual(backend.counts['agent'],1);self.assertEqual(len(transport.calls),1)
    def test_deep_experiment_paths_archive_full_identities_and_recover(self):
        cfg=config(self.root,mode='official');transport=SimulatedTransport()
        adapter=self.adapter(cfg,transport)
        adapter.root=self.root/('experiment-'+'x'*30)/'official-adapter'
        runtime=service.ServiceRuntime(cfg,backend=Backend(self.root/'backend'),official_adapter=adapter,simulation=True)
        request=self.request(cfg);transport.receipt=self.success(request)
        result=runtime.perform_validation(request,self.root/'stage')
        self.assertEqual(result['state'],'completed')
        intent=result['official_binding']['intent_id']
        self.assertEqual(c.read(adapter.intent_path(intent))['intent_id'],intent)
        self.assertEqual(runtime.observe_validation(request,self.root/'stage')['state'],'completed')
        self.assertEqual(len(transport.calls),1)
    def test_explicit_batch_pending_core_stages_share_one_official_submission(self):
        class Website(SimulatedTransport):
            def submit(inner,intent):
                inner.calls.append(intent);task='shared-website-task'
                inner.receipt={'task_id':task,'status':'succeeded','cases':[{'case_id':row['case_id'],'status':'succeeded','artifact_evidence':{'verified':True,'task_id':task,'candidate_sha256':row['candidate_sha256']}} for row in intent['candidates']]}
                return inner.receipt
        cfg=config(self.root,n=2,mode='official');cfg['official_submission']='operator_batch'
        class SharedBundleBackend(Backend):
            def _record(inner,request,result,kind):
                if kind=='agent':
                    source=self.root/request['case_id'];source.mkdir()
                    dsc=source/'fixture.dsc';dsc.write_bytes(b'fixture only')
                    result['candidate']['delivery']=dict(status='verified',dsc=str(dsc),dsc_sha256=c.sha(dsc),source_files=[])
                return super()._record(request,result,kind)
        backend=SharedBundleBackend(self.root/'backend');transport=Website();adapter=self.adapter(cfg,transport);adapter.contract['supported_cases']=['case-00','case-01']
        runtime=service.ServiceRuntime(cfg,backend=backend,official_adapter=adapter,simulation=True);batch=RoundBatch.create(self.root/'batch',cfg,simulation=True)
        batch.run(runtime)
        group=self.root/'group.zip';batch.make_official_bundle(['case-00','case-01'],group,suite_id='fixture')
        plan=batch.plan_official_group(group)
        requests=[batch.request(batch.case(row['case_id']),'validation',route='official',attempt=1) for row in cfg['cases']]
        directories=[batch.folder(request['case_id'])/'tasks'/request['task_id'] for request in requests]
        self.assertEqual(len(transport.calls),0)
        stop=batch.root/'STOP';stop.write_text('stop')
        with self.assertRaisesRegex(ValueError,'STOP'):
            batch.submit_official_group(runtime,group)
        self.assertEqual(len(transport.calls),0)
        stop.unlink()
        from unittest.mock import patch
        with patch.object(service,'save',side_effect=KeyboardInterrupt('before first member marker')):
            with self.assertRaises(KeyboardInterrupt):batch.submit_official_group(runtime,group)
        batch=RoundBatch(self.root/'batch');batch.run(runtime)
        self.assertEqual(len(transport.calls),0)
        with self.assertRaisesRegex(ValueError,'saved_official_group'):
            batch.make_official_bundle(['case-01'],self.root/'other.zip',suite_id='fixture')
        result=batch.submit_official_group(runtime,group)
        self.assertEqual(result['status'],'succeeded');self.assertEqual(len(transport.calls),1);self.assertEqual(len(transport.calls[0]['candidates']),2)
        self.assertEqual(transport.calls[0]['intent_sha256'],plan['intent_sha256'])
        bindings=[c.read(path/'official-intent-binding.json') for path in directories]
        self.assertEqual(bindings[0]['intent_id'],bindings[1]['intent_id']);self.assertEqual(len(bindings[0]['group_candidates']),2)
        batch=RoundBatch(self.root/'batch');batch.run(runtime)
        self.assertTrue(all(row['state']=='passed_official' for row in batch.export()['cases']));self.assertEqual(len(transport.calls),1);self.assertEqual(backend.counts['agent'],2)

    def test_group_slot_wait_recovery_preserves_full_batch_and_rejects_conflict(self):
        cfg=config(self.root,n=2,mode='official');transport=SimulatedTransport();adapter=self.adapter(cfg,transport);adapter.contract['supported_cases']=['case-00','case-01'];adapter.contract['active_tasks']=1
        runtime=service.ServiceRuntime(cfg,backend=Backend(self.root/'backend'),official_adapter=adapter,simulation=True)
        first=self.request(cfg);second=copy.deepcopy(first);second.update(case_id='case-01',task_id='runner-stage-2',candidate_sha256='d'*64);second['candidate']['tree_sha256']='d'*64
        requests=[first,second];directories=[self.root/'stage-1',self.root/'stage-2']
        self.assertEqual(runtime._submit_batch(requests,directories)['status'],'slot_wait');self.assertEqual(len(transport.calls),0)
        adapter.contract['active_tasks']=0;transport.receipt={'task_id':'shared','status':'queued'}
        self.assertEqual(runtime.observe_validation(first,directories[0])['state'],'running');self.assertEqual(len(transport.calls),1);self.assertEqual(len(transport.calls[0]['candidates']),2)
        runtime.observe_validation(second,directories[1]);self.assertEqual(len(transport.calls),1)
        altered=copy.deepcopy(first);altered['task_id']='wrong-stage'
        with self.assertRaises(ValueError):runtime._submit_batch([altered,second],directories)
        self.assertEqual(len(transport.calls),1)
