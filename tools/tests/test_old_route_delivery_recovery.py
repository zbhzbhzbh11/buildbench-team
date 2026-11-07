"""Offline real tiny source package recovery; never runs an Agent or compiler."""
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import stat
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from tools import old_route_delivery_recovery as r
from tools.tests.test_old_route_sourcepack import SourcepackTests, NATIVE


@unittest.skipUnless(os.name=='posix' and shutil.which('dpkg-source') and NATIVE.is_file(),
                     'existing Linux source-only fixture required')
class RecoveryTests(unittest.TestCase):
    def setUp(self):
        f=self.f=SourcepackTests();f.setUp();self.addCleanup(f.doCleanups)
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.out=Path(tmp.name)
        self.case=f.root;self.ws=f.workspace
        def save(name,value):
            p=f.root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(r.encoded(value));return r.file_ref(p)
        self.save=save
        z=Path(__file__).resolve().parents[4]/'测试结果/evidence-061-release-20261106/recovery-20261106/my-agent-0.6.1-diag.1.zip'
        if not z.exists():self.skipTest('frozen061 ZIP not present')
        zipref=r.file_ref(z);self.assertEqual(zipref['sha256'],r.AGENT_SHA256)
        for p in (f.root/'seed-package').glob('tiny-sourcepack_1.0-1.*'):
            shutil.copy2(p,self.ws/'input/source'/p.name)
        self.config=dict(experiment_id='fixture',agent_total_seconds=1200,cases=[dict(case_id=f.case['case_id'],original_sha256='a'*64)],
            agent=dict(zip=dict(zipref,version='0.6.1+diag.1',entrypoint=['python','-m','src.release_061']),entrypoint=['python','-m','src.release_061']),
            hosted_rounds=dict(native_module=r.file_ref(NATIVE)))
        config=self.save('config.json',self.config);freeze=self.save('freeze.json',dict(config=self.config,simulation=False))
        self.request=dict(schema='buildbench-validation-stage-request-v1',experiment_id='fixture',freeze_sha256=freeze['sha256'],case_id=f.case['case_id'],
            round=1,stage='agent',original_sha256='a'*64,input_candidate_sha256='a'*64,previous_candidate=None,feedback=None,history=[],agent_total_seconds=1200)
        self.request['task_id']=r.digest(self.request)[:32];self.bind=dict(task_id=self.request['task_id'],request_sha256=r.digest(self.request),case_id=f.case['case_id'])
        group=self.save('group.json',dict(group_id='fixture-group',experiment_id='fixture',config=config,freeze=freeze,agent_zip=zipref,
            authority_id='authority',native_authorization_sha256='b'*64,successor_grant_sha256='c'*64,model={'model':'fixture'}))
        self.worker=dict(pid=999991,proc_start_ticks=1,boot_id='fixture-previous-boot')
        claim=dict(schema='buildbench-old-route-claim-v1',group_id='fixture-group',group_sha256=group['sha256'],worker=self.worker,
            case_id=f.case['case_id'],task_id=self.request['task_id'],request_sha256=r.digest(self.request),stage_request=self.request)
        claim['claim_id']=r.digest(claim);claimref=self.save('claim.json',claim)
        start=self.save('workspace/output/process-start-v2.json',dict(self.bind,pid=999992,proc_start_ticks=1,boot_id='fixture-previous-boot',pgid=999992,sid=999992,
            group_ref=group,claim_ref=claimref,freeze_sha256=freeze['sha256'],agent_zip_sha256=zipref['sha256'],agent_total_seconds=1200))
        cleanup=self.save('workspace/output/process-cleanup-v1.json',dict(self.bind,state='closed',signals=[],group_ref=group,claim_ref=claimref))
        exit=self.save('workspace/output/process-exit.json',dict(self.bind,exit_code=0,timed_out=False,process_start=start,cleanup=cleanup))
        worker=self.save('worker-process.json',dict(self.worker,case_id=f.case['case_id']))
        baseline=json.loads((self.ws/'output/native-baseline.json').read_bytes())
        baseline['immutable_inputs']={str(p.relative_to(self.ws)):f.native._sha(p) for p in (self.ws/'input').rglob('*') if p.is_file()}
        self.save('workspace/output/native-baseline.json',baseline)
        prep=self.save('old-route-preparation.json',dict(schema='buildbench-old-route-preparation-v1',config_sha256=r.digest(self.config),request=self.request,
            case_directory=str(f.root),workspace=str(self.ws),native_module=r.file_ref(NATIVE),agent_zip_sha256=zipref['sha256']))
        tree=f.native.tree_state(f.source);tree_ref=self.save('current-tree.json',tree)
        old=f.root/'export/source-package/repo';old.parent.mkdir(parents=True);shutil.copytree(f.source,old,symlinks=True)
        changed=['input/debian/rules'];agent=self.save('workspace/output/agent-result.json',dict(status='completed',modified_paths=changed))
        report=self.save('workspace/output/runtime-state/run-report.json',dict(case=dict(case_id=f.case['case_id']),termination=dict(kind='model_finished',candidate_has_net_modifications=True),
            candidate=dict(modified_paths=changed,changes=[dict(path=changed[0],after=dict(sha256=tree['debian/rules']['sha256'],mode=tree['debian/rules']['mode']))])))
        execution=self.save('old-route-execution.json',dict(self.bind,schema='buildbench-old-route-execution-v1',status='unknown',kind='unknown',failed_phase='archive',
            actual_Agent_executed=True,group_ref=group,claim_ref=claimref,preparation=prep,process_exit=exit,config_sha256=r.digest(self.config),freeze_sha256=freeze['sha256']))
        snapshot=self.save('native-snapshot.json',dict(authority_id='authority',authorization_sha256='b'*64,owner='runner200',handoff={'successor_authorization_sha256':'c'*64},
            old_route_groups={'fixture-group':dict(group_authorization=group,claims={claim['claim_id']:dict(claim_ref=claimref,claim=claim,status='closed')})},
            runner_intents={'paid':dict(status='settled',old_route_claim=claimref,intent=dict(stage_sha256=r.digest(self.request)))}))
        module=Path(r.__file__).parent/'old_route_sourcepack.py'
        self.manifest=dict(schema=r.MANIFEST_SCHEMA,explicit_human_authorization=True,free_archive_only=True,
            **self.bind,freeze_sha256=freeze['sha256'],group=group,config=config,original_execution=execution,preparation=prep,
            process_start=start,process_exit=exit,process_cleanup=cleanup,worker_process=worker,agent_result=agent,agent_run_report=report,
            claim=claimref,native_snapshot=snapshot,baseline=r.file_ref(self.ws/'output/native-baseline.json'),native_module=r.file_ref(NATIVE),
            sourcepack_module=r.file_ref(module),agent_zip=zipref,case_metadata=r.file_ref(self.ws/'input/case.json'),source_tree=tree_ref,
            original_dsc=r.file_ref(self.ws/'input/source/tiny-sourcepack_1.0-1.dsc'),old_export_repo=str(old),target=str(self.out/'new-derived'))

    def run_recovery(self):
        return r.recover(self.save('manifest.json',self.manifest))

    def test_success_receipt_binds_inputs_and_tar_and_repeat_is_readonly(self):
        first=self.run_recovery();receipt=Path(first['receipt']['path']);before=receipt.read_bytes();time=receipt.stat().st_mtime_ns
        self.assertFalse(first['reused']);self.assertEqual(json.loads(before)['manifest'],r.file_ref(self.case/'manifest.json'))
        value=json.loads(before)
        self.assertEqual(value['original_Agent_tree_sha256'],self.f.native._digest(self.f.native.tree_state(self.f.source)))
        self.assertEqual(value['canonical_metadata_changes'],[])
        self.assertEqual(value['source_tree_sha256'],value['original_Agent_tree_sha256'])
        with patch('subprocess.run',side_effect=AssertionError('repeat must not export or build')):
            second=self.run_recovery()
        self.assertTrue(second['reused']);self.assertEqual(receipt.read_bytes(),before);self.assertEqual(receipt.stat().st_mtime_ns,time)

    def test_active_process_rejected(self):
        with patch.object(r,'process_finished',return_value=False):
            with self.assertRaisesRegex(ValueError,'process'):self.run_recovery()
        self.assertFalse(Path(self.manifest['target']).exists())

    def test_changed_source_rejected_before_export(self):
        self.f.rules.write_text('unexpected mutation')
        with self.assertRaisesRegex(ValueError,'tree'):self.run_recovery()
        self.assertFalse(Path(self.manifest['target']).exists())

    def test_mismatched_case_rejected(self):
        self.manifest['case_id']='other'
        with self.assertRaisesRegex(ValueError,'identity'):self.run_recovery()

    def test_half_target_without_receipt_is_never_rebuilt(self):
        Path(self.manifest['target']).mkdir()
        with patch('subprocess.run',side_effect=AssertionError('half target must not build')):
            with self.assertRaisesRegex(ValueError,'partial'):self.run_recovery()

    def test_unsettled_native_request_rejected(self):
        value=json.loads(Path(self.manifest['native_snapshot']['path']).read_bytes());value['runner_intents']['paid']['status']='unknown'
        self.manifest['native_snapshot']=self.save('native-snapshot.json',value)
        with self.assertRaisesRegex(ValueError,'settled'):self.run_recovery()

    def test_other_case_Agent_report_rejected(self):
        value=json.loads(Path(self.manifest['agent_run_report']['path']).read_bytes());value['case']['case_id']='other'
        self.manifest['agent_run_report']=self.save('workspace/output/runtime-state/run-report.json',value)
        with self.assertRaisesRegex(ValueError,'Agent'):self.run_recovery()
        self.assertFalse(Path(self.manifest['target']).exists())

    def test_repeat_rejects_archive_damage_even_if_files_still_exist(self):
        result=self.run_recovery();receipt=json.loads(Path(result['receipt']['path']).read_bytes())
        Path(receipt['archive']['path']).write_bytes(b'not a tar')
        with self.assertRaisesRegex(ValueError,'artifact|reference|archive'):self.run_recovery()

    def test_tar_root_directory_type_and_mode_are_verified(self):
        source=self.f.source;tree=self.f.native.tree_state(source);mode=stat.S_IMODE(source.stat().st_mode)
        manifest=self.ws/'work/repo/manifest.json'
        for kind in ('wrong_mode','wrong_type'):
            target=self.out/(kind+'.tar')
            with tarfile.open(target,'w',dereference=False) as archive:
                archive.add(manifest,arcname='manifest.json',recursive=False)
                root=archive.gettarinfo(str(source),arcname='input')
                if kind=='wrong_mode':root.mode=mode^0o100
                else:root.type=tarfile.SYMTYPE;root.linkname='input'
                archive.addfile(root)
                for name in tree:archive.add(source/name,arcname='input/'+name,recursive=False)
            with self.assertRaisesRegex(ValueError,'archive_root|archive_non_directory_parent|link'):
                r.check_tar(self.f.native,target,tree,self.f.native._sha(manifest),mode)


if __name__=='__main__':unittest.main()
