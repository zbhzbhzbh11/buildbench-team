"""Read-only continuation admission. All files and identities are synthetic."""
import copy
import importlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.evident_eval import vm_bridge as bridge,platform_rounds as p,vm_resume
from tools.evident_eval.source import save,sha


class CatalogResumeTests(unittest.TestCase):
    def test_restored_source_cannot_relabel_model_config_package_or_session(self):
        m=importlib.import_module('tools.evident_eval.vm_catalog_resume')
        config=dict(provider={'model':'deepseek-flash'},package_sha256=bridge.PACKAGE_SHA,
            vm_session_root=bridge.REMOTE+'/sessions/old')
        request=dict(config_sha256='a'*64,config_binding_sha256=vm_resume.authority.bound_config_sha256(config),
            agent_package={'sha256':bridge.PACKAGE_SHA},attempt_id='b'*32)
        job=config['vm_session_root']+'/jobs/'+request['attempt_id']
        original=dict(vm_job=job,vm_guest_workspace=job+'/workspace',vm_agent_evidence={'sha256':'c'*64})
        returned={'receipt':{'sha256':'c'*64}};raw={'workspace':job+'/workspace'}
        m.require_restored_source_identity(request,raw,original,returned,config,'a'*64)
        for key,value in [('provider',{'model':'other'}),('package_sha256','d'*64),('vm_session_root',bridge.REMOTE+'/sessions/forged')]:
            wrong=copy.deepcopy(config);wrong[key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):
                m.require_restored_source_identity(request,raw,original,returned,wrong,'a'*64)
        with self.assertRaises(ValueError):m.require_restored_source_identity(request,raw,original,returned,config,'f'*64)

    def test_restored_feedback_cannot_substitute_request_receipt_candidate_or_round(self):
        m=importlib.import_module('tools.evident_eval.vm_catalog_resume')
        admission=dict(case_id=bridge.ECTRANS,round=1,candidate_hash='a'*64,dsc_sha256='b'*64)
        actual=dict(candidate_hash='a'*64,vm_request_evidence={'sha256':'c'*64},
            vm_receipt_evidence={'sha256':'d'*64},agent_exit_evidence={'sha256':'e'*64})
        feedback=dict(actual,case_id=bridge.ECTRANS,round=1,dsc_sha256='b'*64)
        row=dict(case_id=bridge.ECTRANS,round=1,delivery={'dsc_sha256':'b'*64},validation=feedback)
        m.require_restored_feedback_identity(row,actual,admission)
        for key in ('vm_request_evidence','vm_receipt_evidence','agent_exit_evidence','candidate_hash','dsc_sha256','case_id','round'):
            wrong=copy.deepcopy(row)
            wrong['validation'][key]=({'sha256':'f'*64} if key.endswith('evidence') else 2 if key=='round' else 'f'*64)
            with self.subTest(key=key),self.assertRaises(ValueError):m.require_restored_feedback_identity(wrong,actual,admission)

    def fixture(self,root):
        old=root/'old';old.mkdir();cid=bridge.ECTRANS
        cfg=dict(frozen=True,mode='development',agent_source_commit='42b3326893e0652e641293b78d571880548af097',
            package_sha256=bridge.PACKAGE_SHA,provider={'name':'deepseek','model':'deepseek-flash','protocol':'responses','endpoint':'https://api.deepseek.com/responses'},
            source_archive_sha256='a'*64,external_max_rounds=3,case_ids=[cid],vm_original_trees={cid:'b'*64},
            vm_session_root=bridge.REMOTE+'/sessions/old',ledger_path=str(vm_resume.authority.CANONICAL_LEDGER),
            controlled_runtime={'agent_total_seconds':1200,'delivery_policy':'after_delivery'})
        row=dict(case_id=cid,round=1,status='delivered',original_hash='b'*64,
            vm_guest_workspace=cfg['vm_session_root']+'/jobs/'+'c'*32+'/workspace',
            validation={'status':'build_failed','phase':'build','actionable':True},posix_archive={'fixture':True})
        request={k:v for k,v in dict(case_id=cid,round=1,candidate_hash='c'*64,dsc_sha256='d'*64,
            vm_runner_sha256='e'*64,route={'fixture':'original'},serial_root='serial',expected_vm_uuid=bridge.VM_UUID,
            expected_engine_id=bridge.ENGINE).items()}
        save(old/'request.json',request)
        row['validation']['vm_request_evidence']=dict(path=str(old/'request.json'),sha256=sha(old/'request.json'))
        save(old/'run-config.json',cfg);save(old/'freeze.json',cfg)
        save(old/'local-rounds.json',dict(cases={cid:[row]}))
        new=copy.deepcopy(cfg);new['vm_session_root']=bridge.REMOTE+'/sessions/new';new['vm_case_catalog']={'schema':'buildbench-vm-catalog-freeze-v1'}
        return old,new,cid,row

    def test_explicit_manifest_consumes_old_round_and_refuses_missing_or_changed_history(self):
        m=importlib.import_module('tools.evident_eval.vm_catalog_resume')
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);old,new,cid,row=self.fixture(root)
            with patch.object(m,'verify_source_row',return_value=True):
                manifest=m.build_manifest(old,[cid]);path=root/'resume.json';save(path,manifest)
                binding=vm_resume.binding(path,new_config=new);new['vm_resume']=binding
                self.assertEqual(binding['rounds_consumed'],{cid:1})
                self.assertEqual(binding['manifest_schema'],m.SCHEMA)
                imported={**row,'imported_agent_from':binding}
                self.assertEqual(vm_resume.authorized_source(new,imported),manifest['source_session_root'])
                from tools.evident_eval.vm_experiment import require_consumed_rounds
                require_consumed_rounds(new,dict(cases={cid:[imported]}))
                with self.assertRaisesRegex(ValueError,'inherited_round_missing'):
                    require_consumed_rounds(new,dict(cases={cid:[]}))
                wrong=copy.deepcopy(imported);wrong['round']=2
                with self.assertRaises(ValueError):vm_resume.authorized_source(new,wrong)
                save(old/'local-rounds.json',dict(cases={cid:[]}))
                with self.assertRaises(ValueError):vm_resume.validate_manifest(path,sha(path),new)

    def test_continuation_cannot_change_Agent_model_source_or_reset_three_round_limit(self):
        m=importlib.import_module('tools.evident_eval.vm_catalog_resume')
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);old,new,cid,row=self.fixture(root)
            with patch.object(m,'verify_source_row',return_value=True):
                path=root/'resume.json';save(path,m.build_manifest(old,[cid]))
                for key,value in [('package_sha256','d'*64),('provider',{'model':'other'}),('source_archive_sha256','e'*64),('external_max_rounds',4)]:
                    wrong=copy.deepcopy(new);wrong[key]=value
                    with self.subTest(key=key),self.assertRaises(ValueError):vm_resume.binding(path,new_config=wrong)

    def test_running_and_unchanged_history_cannot_trigger_new_paid_round(self):
        m=importlib.import_module('tools.evident_eval.vm_catalog_resume')
        for state in ['running','unchanged','delivery_failed']:
            with self.subTest(state=state),tempfile.TemporaryDirectory() as tmp:
                old,new,cid,row=self.fixture(Path(tmp));row['status']=state
                save(old/'local-rounds.json',dict(cases={cid:[row]}))
                with self.assertRaises(ValueError):m.build_manifest(old,[cid])

    def test_transitive_continuation_keeps_actual_original_session_and_consumed_round(self):
        m=importlib.import_module('tools.evident_eval.vm_catalog_resume')
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);old,new,cid,row=self.fixture(root)
            with patch.object(m,'verify_source_row',return_value=True):
                first=root/'first.json';save(first,m.build_manifest(old,[cid]))
                new['vm_resume']=vm_resume.binding(first,new_config=new)
                inherited={**row,'imported_agent_from':new['vm_resume']}
                middle=root/'middle';middle.mkdir()
                save(middle/'run-config.json',new);save(middle/'freeze.json',new)
                save(middle/'local-rounds.json',dict(cases={cid:[inherited]}))
                last=copy.deepcopy(new);last.pop('vm_resume');last['vm_session_root']=bridge.REMOTE+'/sessions/third'
                second=root/'second.json';save(second,m.build_manifest(middle,[cid]))
                last['vm_resume']=vm_resume.binding(second,new_config=last)
                newest={**inherited,'imported_agent_from':last['vm_resume']}
                self.assertEqual(vm_resume.authorized_source(last,newest),row['vm_guest_workspace'].split('/jobs/')[0])
                self.assertEqual(last['vm_resume']['rounds_consumed'],{cid:1})


if __name__=='__main__':unittest.main()
