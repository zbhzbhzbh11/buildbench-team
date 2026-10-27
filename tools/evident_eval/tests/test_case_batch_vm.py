import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import json
import hashlib
from types import SimpleNamespace

from tools.evident_eval import case_batch_vm as adapter,case_catalog as c,case_batch as b
from tools.evident_eval import local_rounds as local,vm_posix_rounds as posix
from tools.evident_eval.tests.test_vm_posix_rounds import returned_round,actual_driver,InertBuildTransport
from tools.evident_eval.tests.test_vm_posix_rounds import FlatClient
from tools.evident_eval import vm_link as link
from tools.evident_eval import vm_bridge as bridge
from tools.evident_eval.source import save


class VMAdapterTests(unittest.TestCase):
    def test_nonterminal_recovery_records_bound_live_process_and_ledger_without_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime=adapter.VMRuntime(tmp,tmp)
            runtime.driver=SimpleNamespace(config=dict(vm_runner=dict(expected_vm_uuid=bridge.VM_UUID,expected_engine_id=bridge.ENGINE)))
            runtime._ledger=lambda row:[dict(request_id='1',status='unknown',reservation_cny='0.2')]
            request=dict(attempt_id='1'*32,runner_root='/staged/runner',case_id='case-a')
            observed=dict(schema='buildbench-VM-stage-observation-v1',state='running',request_sha256=c.digest(request),
                attempt_id='1'*32,vm_uuid=bridge.VM_UUID,engine_id=bridge.ENGINE,
                processes=[dict(pid=123,start_token='native-token')],containers=[],reason='matching_supervisor_alive')
            link=SimpleNamespace(python=lambda *args,**kwargs:c.encoded(observed))
            result=runtime.pending_agent(link,request,{'job':'/session/job'},dict(case_id='case-a',round=1),{'task_id':'task-a'})
            self.assertEqual(result['state'],'running')
            self.assertEqual(result['ledger_requests'][0]['status'],'unknown')
            self.assertEqual(result['processes'][0]['start_token'],'native-token')
            observed['request_sha256']='f'*64
            with self.assertRaisesRegex(ValueError,'observation_binding'):runtime.pending_agent(
                link,request,{'job':'/session/job'},dict(case_id='case-a',round=1),{'task_id':'task-a'})

    def test_recovery_ledger_checks_exact_session_and_preserves_unknown_reservations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);runtime=adapter.VMRuntime(root,root)
            session='1'*32;ticket=hashlib.sha256((session+':1').encode()).hexdigest()[:32]
            binding=dict(session_id=session,case_id='case-a',round=1,package_sha256='b'*64,config_sha256='c'*64)
            request=dict(broker=dict(binding=binding))
            request_path=root/'request.json';save(request_path,request)
            intent=dict(request=dict(path=str(request_path),sha256=c.sha(request_path)),expires_at='future')
            save(root/'intent.json',intent)
            ledger=root/'ledger.json';save(ledger,dict(schema='evident.budget.v1',limit_cny=200,records=[
                dict(id=ticket,stage='case-a',reservation_cny=0.2,status='unsettled')]))
            config=dict(ledger_path=str(ledger),code_commit='a'*40,provider={'name':'offline'},pricing={},
                        max_output_tokens=10,vm_authority=dict(refreeze_sha256='d'*64))
            journal=dict(schema='evident-vm-broker-journal-v1',binding=dict(binding=binding,
                runner_git_sha=config['code_commit'],candidate_hash='e'*64,provider=config['provider'],pricing={},
                max_output_tokens=10,expires_at='future',refreeze_sha256='d'*64),requests={
                '1':dict(request_id='1',ticket=ticket,stage='case-a',status='sending',amount_cny='0.2')})
            save(root/'broker-journal.json',journal)
            runtime.driver=SimpleNamespace(config=config,paths=lambda cid,n:(root,root/'intent.json',root/'download'))
            row=dict(case_id='case-a',round=1,round_start_hash='e'*64)
            before=ledger.read_bytes();records=runtime._ledger(row)
            self.assertEqual(records[0]['status'],'unknown')
            self.assertEqual(records[0]['reservation_cny'],0.2)
            self.assertEqual(ledger.read_bytes(),before)
            journal['binding']['binding']['round']=2;save(root/'broker-journal.json',journal)
            with self.assertRaisesRegex(ValueError,'journal_binding'):runtime._ledger(row)

    def test_batch_acceptance_attempt_uses_real_bridge_and_bound_feedback_consumers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);config,agent_request,returned,row,raw=returned_round(root/'fixture')
            obj=actual_driver(root/'compatibility',config)
            obj.cases={bridge.ECTRANS:dict(case_id=bridge.ECTRANS)}
            obj.finalize(row,Path(row['workspace']),raw,returned,[],request=agent_request)
            runtime=adapter.VMRuntime(root/'compatibility',root/'batch');runtime.driver=obj
            runtime._ledger=lambda row:[]  # Only the external finance boundary is inert.
            class Build(InertBuildTransport):
                def execute(self,request,files,out):
                    receipt=super().execute(request,files,out)
                    receipt.update(failure_code='compile_error',validator_diagnostics=dict(
                        execution=dict(stage='package_build',launched=True,reached_real_build=True),
                        dependency_preflight=dict(passed=True)))
                    save(out/'receipt.json',receipt);return receipt
            request=dict(task_id='8'*32,case_id=bridge.ECTRANS,round=1,stage='build',attempt=1,
                input_candidate_sha256=row['delivery']['roundtrip_inventory_sha256'],environment={'fixture':True})
            with patch.object(bridge,'SshTransport',Build),patch.object(bridge,'HOST_SERIAL',root/'shared-serial'), \
                 patch.object(obj,'public_admission'), \
                 patch('tools.evident_eval.vm_resources.host_check'),patch('tools.evident_eval.vm_resources.host_snapshot',return_value={}):
                result=runtime.perform(request,root/'task')
            self.assertEqual(result['state'],'completed')
            new_row=obj.book()['cases'][bridge.ECTRANS][0]
            self.assertEqual(new_row['validation']['candidate_hash'],row['delivery']['roundtrip_inventory_sha256'])
            self.assertEqual(new_row['build_diagnosis']['category'],'source_failure')
            self.assertEqual(local.next_round([new_row]),2)
            self.assertTrue(Path(returned['archive']['path']).is_file())
            self.assertTrue(Path(row['workspace']).is_dir())

    def test_recovery_reuses_terminal_archive_and_native_audit_without_launching_agent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);config,request,returned,row,raw=returned_round(root/'fixture')
            obj=link.VMLink({},link.REMOTE+'/sessions/fixture')
            job=obj.root+'/jobs/'+request['attempt_id'];audit=obj.root+'/audits/new-'+request['attempt_id']
            folder=Path(returned['native_audit']['directory'])
            exported=dict(files=[dict(item,path=audit+'/'+item['relative']) for item in returned['native_audit']['files']])
            maps={'/saved/raw.tar':Path(returned['archive']['path'])}
            maps.update({item['path']:folder/item['relative'] for item in exported['files']})
            obj.client=FlatClient(maps)
            request_ref=__import__('tools.evident_eval.tests.test_case_catalog',fromlist=['file_ref']).file_ref(root/'request.json',c.encoded(request))
            intent=dict(schema='evident-vm-agent-intent-v1',job=job,request=request_ref,
                identity=dict(attempt_id=request['attempt_id'],case_id=request['case_id'],round=1,candidate_hash=link.digest(request)))
            def external(code,*args,**kwargs):
                if 'snapshot_round' in code:return json.dumps(exported).encode()
                return json.dumps(dict(request_sha256=link.digest(request),attempt_id=request['attempt_id'])).encode()
            obj.python=external
            meta=dict(path='/saved/raw.tar',bytes=returned['archive']['bytes'],sha256=returned['archive']['sha256'],
                      receipt_sha256=returned['receipt']['sha256'],receipt_mode=0o600)
            with patch.object(obj,'receipt',return_value=raw),patch.object(obj,'_export_job_archive',return_value=meta), \
                 patch.object(obj,'start_agent',side_effect=AssertionError('no Agent on recovery')):
                result=obj.fetch_recovered_archive(job,root/'recovered',request,intent=intent)
                self.assertFalse(result['source_tree_materialized'])
                self.assertEqual(result['request_sha256'],link.digest(request))
                changed={**intent,'job':job+'-other'}
                with self.assertRaisesRegex(ValueError,'intent'):
                    obj.fetch_recovered_archive(job,root/'invalid',request,intent=changed)

    def test_real_archive_admission_becomes_bound_batch_candidate_without_windows_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);config,request,returned,row,raw=returned_round(root/'fixture')
            posix.finalize_round(row,returned,request,[],config)
            candidate=adapter.candidate_from_row(row,config,root/'proof')
            self.assertEqual(candidate['tree_sha256'],row['delivery']['roundtrip_inventory_sha256'])
            self.assertEqual(candidate['original_tree_sha256'],row['original_hash'])
            self.assertTrue(candidate['replay_verified'])
            self.assertEqual(c.read(candidate['admission']['path'])['schema'],b.ADMISSION)
            self.assertTrue(Path(candidate['source_archive']['path']).is_file())
            self.assertFalse((Path(row['workspace'])/'work/repo').exists())

    def test_new_diagnostics_drive_round_decision_without_rewriting_raw_feedback(self):
        base=dict(round=1,status='delivered',validation=dict(status='build_failed',actionable=True))
        before=copy.deepcopy(base['validation'])
        for category,want in (('source_failure',2),('environment_blocked',None),('undetermined',None),('passed',None)):
            row={**base,'build_diagnosis':dict(schema='buildbench-build-diagnosis-v1',category=category,
                                             trusted_feedback=category=='source_failure')}
            self.assertEqual(local.next_round([row]),want)
            self.assertEqual(row['validation'],before)

    def test_adapter_rejects_historical_unbound_freeze_before_any_external_operation(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime=adapter.VMRuntime(tmp,tmp)
            with self.assertRaisesRegex(ValueError,'new_batch_bound_experiment'):
                runtime.admit(dict(catalog={'cases':[]}))


if __name__=='__main__':unittest.main()
