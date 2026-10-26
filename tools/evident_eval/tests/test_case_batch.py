import copy
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from tools.evident_eval import case_batch as b, case_catalog as c
from tools.evident_eval.tests.test_case_catalog import fixture,file_ref


class SimulatedRuntime:
    """Only the external Agent/build boundary is replaced. State and files are real."""
    def __init__(self,root):
        self.root=root;self.calls=[];self.results={};self.outcomes={};self.agent_outcomes={}
        self.unknown=set();self.running=set();self.crash_after=None

    def admit(self,freeze):pass

    def observe(self,request,directory):
        tid=request['task_id']
        if tid in self.unknown:return dict(state='unknown',task_id=tid,reason='process_or_request_unknown')
        if tid in self.running:return dict(state='running',task_id=tid,processes=[{'pid':101,'start_token':'bound'}])
        if tid in self.results:return copy.deepcopy(self.results[tid])
        return dict(state='not_started',task_id=tid,verified_not_started=True,processes=[],ledger_requests=[])

    def perform(self,request,directory):
        tid=request['task_id'];self.calls.append((request['case_id'],request['round'],request['stage'],request.get('attempt')))
        stage=request['stage'];cid=request['case_id'];number=request['round']
        base=self.root/tid;base.mkdir(parents=True,exist_ok=True)
        result=dict(schema=b.RECEIPT,task_id=tid,binding=c.digest(request),state='completed',
            processes=[],ledger_requests=[],stage=stage,exit_code=0)
        if stage=='agent':
            option=self.agent_outcomes.get((cid,number),'candidate')
            if option=='error':result.update(agent_status='agent_error',exit_code=1)
            else:
                tree=('%064x'%number) if option!='duplicate' else '%064x'%1
                modified=[] if option=='unchanged' else ['debian/rules']
                dsc=file_ref(base/'package.dsc',('DSC '+tree).encode())
                attachment=file_ref(base/'package.tar.xz',('SOURCE '+tree).encode())
                archive=base/'source-trees.tar'
                with tarfile.open(archive,'w') as target:
                    directory_info=tarfile.TarInfo('repo');directory_info.type=tarfile.DIRTYPE;directory_info.mode=0o755;target.addfile(directory_info)
                    info=tarfile.TarInfo('repo/rules');info.mode=0o755;info.size=1;target.addfile(info,io.BytesIO(b'x'))
                    link=tarfile.TarInfo('repo/link');link.type=tarfile.SYMTYPE;link.linkname='rules';link.mode=0o777;target.addfile(link)
                candidate=dict(case_id=cid,round=number,original_tree_sha256=request['original_tree_sha256'],
                    tree_sha256=request['original_tree_sha256'] if not modified else tree,
                    modified_paths=modified,net_modified=bool(modified),replay_verified=True,policy_status='clean',
                    dsc=dsc,source_files=[attachment],source_archive=dict(path=str(archive.resolve()),
                        bytes=archive.stat().st_size,sha256=c.sha(archive)))
                admission=file_ref(base/'admission.json',c.encoded(dict(schema=b.ADMISSION,candidate=candidate)))
                result.update(agent_status='completed',candidate={**candidate,'admission':admission})
        else:
            outcome=self.outcomes.get((cid,number,request['attempt']),'passed')
            log=file_ref(base/'build.log',b'complete isolated build log')
            raw=file_ref(base/'raw.json',c.encoded(dict(status=outcome,returncode=0 if outcome=='passed' else 2)))
            facts=dict(status='success' if outcome=='passed' else 'build_failed',returncode=0 if outcome=='passed' else 2,
                phase='package_build',launched=True,reached_real_build=True,dependency_preflight_passed=True,
                receipt_complete=True,log_complete=True,identity_matches=True,artifacts_verified=outcome=='passed',
                necessary_checks_passed=outcome=='passed',evidence=[raw,log],log='complete isolated build log')
            if outcome=='source_failure':facts['failure_code']='compile_error'
            if outcome=='environment_blocked':facts['failure_code']='qemu_internal_crash'
            if outcome=='timeout':facts.update(status='timeout',returncode=124)
            if outcome=='runner_blocked':facts['failure_code']='receipt_missing'
            result.update(facts=facts,raw_receipt=raw,log=log,environment=copy.deepcopy(request['environment']),
                artifacts=[file_ref(base/'fixture_1.deb',b'package')] if outcome=='passed' else [])
        self.results[tid]=copy.deepcopy(result)
        if self.crash_after==stage:
            self.crash_after=None;raise KeyboardInterrupt('simulated external stage completed before host save')
        return result


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.catalog,self.policy=fixture(self.root/'materials',2)
        # Runtime evidence is confined to the same isolated root.
        self.policy['allowed_roots']=[str(self.root.resolve())]
        self.run=self.root/'run';self.batch=b.Batch.create(self.run,self.catalog,self.policy)
        self.runtime=SimulatedRuntime(self.root/'external')

    def tearDown(self):self.tmp.cleanup()

    def test_200_mock_cases_serial_management_is_not_environment_validation(self):
        catalog,policy=fixture(self.root/'twohundred',200)
        policy['allowed_roots']=[str(self.root.resolve())]
        batch=b.Batch.create(self.root/'run200',catalog,policy)
        batch.run(self.runtime)
        exported=batch.export()
        self.assertEqual(len(exported['cases']),200)
        self.assertEqual(len(self.runtime.calls),400)
        self.assertEqual({r['state'] for r in exported['cases']},{'passed'})
        self.assertEqual(exported['schema'],'buildbench-runner-export-v1')
        self.assertNotIn('score',exported)

    def test_one_blocked_case_does_not_stop_the_other(self):
        self.runtime.outcomes[('fixture-000',1,1)]='environment_blocked'
        self.batch.run(self.runtime)
        states={row['case_id']:row['state'] for row in self.batch.export()['cases']}
        self.assertEqual(states,{'fixture-000':'environment_blocked','fixture-001':'passed'})
        self.assertEqual([r for r in self.runtime.calls if r[0]=='fixture-000'],
                         [('fixture-000',1,'agent',None),('fixture-000',1,'build',1)])

    def test_completed_stage_not_repeated_after_host_crash(self):
        for stage in ('agent','build'):
            with self.subTest(stage=stage):
                run=self.root/('crash-'+stage);batch=b.Batch.create(run,self.catalog,self.policy)
                runtime=SimulatedRuntime(self.root/('remote-'+stage));runtime.crash_after=stage
                with self.assertRaises(KeyboardInterrupt):batch.run(runtime)
                b.Batch(run).run(runtime)
                self.assertEqual(len(runtime.calls),4)
                self.assertTrue(all(row['state']=='passed' for row in b.Batch(run).export()['cases']))

    def test_before_build_and_during_archive_interruptions_resume_without_agent_replay(self):
        original=b.Batch.archive_candidate
        counter=[0]
        def crash(instance,*args,**kwargs):
            counter[0]+=1
            if counter[0]==1:raise KeyboardInterrupt('archive interrupted')
            return original(instance,*args,**kwargs)
        with patch.object(b.Batch,'archive_candidate',crash):
            with self.assertRaises(KeyboardInterrupt):self.batch.run(self.runtime)
        b.Batch(self.run).run(self.runtime)
        self.assertEqual(len(self.runtime.calls),4)

    def test_unknown_or_running_external_stage_is_not_restarted(self):
        self.runtime.crash_after='agent'
        with self.assertRaises(KeyboardInterrupt):self.batch.run(self.runtime)
        tid=next(iter(self.runtime.results));saved=self.runtime.results.pop(tid)
        for target,state in ((self.runtime.unknown,'undetermined'),(self.runtime.running,'running')):
            target.add(tid);b.Batch(self.run).run(self.runtime)
            self.assertEqual(b.Batch(self.run).case('fixture-000')['state'],state)
            target.remove(tid)
        self.assertEqual(sum(call[0]=='fixture-000' for call in self.runtime.calls),1)
        self.runtime.results[tid]=saved;b.Batch(self.run).run(self.runtime)
        self.assertEqual(b.Batch(self.run).case('fixture-000')['state'],'passed')

    def test_three_source_failures_exhaust_rounds_and_select_last_legal(self):
        for number in (1,2,3):self.runtime.outcomes[('fixture-000',number,1)]='source_failure'
        self.batch.run(self.runtime)
        row=self.batch.case('fixture-000')
        self.assertEqual(row['state'],'rounds_exhausted')
        self.assertEqual(len(row['rounds']),3)
        chosen=self.batch.select_final()['candidates']['fixture-000']
        self.assertEqual(chosen['round'],3)
        self.assertEqual(chosen['reason'],'last_legal_candidate')

    def test_duplicate_and_unchanged_do_not_build(self):
        self.runtime.outcomes[('fixture-000',1,1)]='source_failure'
        self.runtime.agent_outcomes[('fixture-000',2)]='duplicate'
        self.runtime.agent_outcomes[('fixture-001',1)]='unchanged'
        self.batch.run(self.runtime)
        self.assertEqual(self.batch.case('fixture-000')['state'],'duplicate')
        self.assertEqual(self.batch.case('fixture-001')['state'],'unchanged')
        self.assertEqual(sum(call[2]=='build' for call in self.runtime.calls),1)

    def test_repair_revalidates_same_candidate_with_new_build_number(self):
        self.runtime.outcomes[('fixture-000',1,1)]='environment_blocked'
        self.batch.run(self.runtime)
        before=self.batch.case('fixture-000')
        repair=file_ref(self.root/'repair.json',c.encoded(dict(schema=b.REPAIR,
            freeze_sha256=self.batch.freeze_sha256,case_id='fixture-000',
            candidate_sha256=before['rounds'][0]['candidate']['tree_sha256'],
            expected_environment=before['rounds'][0]['builds'][0]['request']['environment'],
            infrastructure_restored=True,reason='restored exact frozen runtime; isolated fixture')))
        self.batch.retry_build('fixture-000',repair)
        self.batch.run(self.runtime)
        after=self.batch.case('fixture-000')
        self.assertEqual(after['state'],'passed');self.assertEqual(len(after['rounds']),1)
        self.assertEqual(len(after['rounds'][0]['builds']),2)
        self.assertEqual(sum(call[:3]==('fixture-000',1,'agent') for call in self.runtime.calls),1)

    def test_catalog_change_cannot_replace_frozen_experiment(self):
        self.catalog['cases'][0]['build']['jobs']=99
        self.batch.run(self.runtime)
        self.assertEqual(b.Batch(self.run).freeze['catalog']['cases'][0]['build']['jobs'],2)
        with self.assertRaises(FileExistsError):b.Batch.create(self.run,self.catalog,self.policy)

    def test_candidate_or_receipt_identity_mismatch_stops_only_affected_case(self):
        original=self.runtime.perform
        def changed(request,directory):
            result=original(request,directory)
            if request['case_id']=='fixture-000':result['binding']='f'*64
            return result
        self.runtime.perform=changed
        self.batch.run(self.runtime)
        self.assertEqual(self.batch.case('fixture-000')['state'],'runner_blocked')
        self.assertEqual(self.batch.case('fixture-001')['state'],'passed')

    def test_final_selection_rechecks_flat_source_identity(self):
        self.batch.run(self.runtime)
        row=self.batch.case('fixture-000');candidate=row['rounds'][0]['candidate']
        Path(candidate['dsc']['path']).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'identity'):self.batch.select_final()

    def test_unknown_reservations_remain_visible_and_block_new_round(self):
        original=self.runtime.perform
        def held(request,directory):
            result=original(request,directory)
            if request['case_id']=='fixture-000':result['ledger_requests']=[dict(request_id='unknown-paid',status='unknown',reserved_cny='0.2')]
            return result
        self.runtime.perform=held
        self.batch.run(self.runtime)
        row=self.batch.case('fixture-000')
        self.assertEqual(row['state'],'undetermined')
        self.assertIn('unknown-paid',json.dumps(row))
        self.assertEqual(sum(call[0]=='fixture-000' for call in self.runtime.calls),1)

    def test_later_ledger_settlement_is_appended_without_overwriting_old_receipt(self):
        original=self.runtime.perform
        def held(request,directory):
            result=original(request,directory)
            if request['case_id']=='fixture-000':
                result['ledger_requests']=[dict(request_id='paid-1',status='unknown',reserved_cny='0.2')]
                self.runtime.results[request['task_id']]=copy.deepcopy(result)
            return result
        self.runtime.perform=held;self.batch.run(self.runtime)
        state=self.batch.case('fixture-000');task=state['rounds'][0]['agent']['request']['task_id']
        receipt=self.batch.folder('fixture-000')/'tasks'/task/'receipt.json';before=receipt.read_bytes()
        self.runtime.results[task]['ledger_requests'][0]['status']='settled'
        self.runtime.perform=original;b.Batch(self.run).run(self.runtime)
        self.assertEqual(b.Batch(self.run).case('fixture-000')['state'],'passed')
        self.assertEqual(receipt.read_bytes(),before)
        self.assertEqual(sum(call[:3]==('fixture-000',1,'agent') for call in self.runtime.calls),1)

    def test_terminal_receipt_cannot_be_replayed_when_external_record_disappears(self):
        original=b.Batch.archive_candidate
        with patch.object(b.Batch,'archive_candidate',side_effect=KeyboardInterrupt('after terminal save')):
            with self.assertRaises(KeyboardInterrupt):self.batch.run(self.runtime)
        state=self.batch.case('fixture-000');state['rounds'][0].pop('candidate');self.batch.persist(state)
        self.runtime.results.clear();b.Batch(self.run).run(self.runtime)
        self.assertEqual(sum(call[:3]==('fixture-000',1,'agent') for call in self.runtime.calls),1)
        self.assertEqual(b.Batch(self.run).case('fixture-000')['state'],'undetermined')

    def test_final_selection_rejects_candidate_rebound_to_other_agent_receipt(self):
        self.batch.run(self.runtime)
        state=self.batch.case('fixture-000');state['rounds'][0]['agent']['receipt']['sha256']='f'*64
        self.batch.persist(state)
        with self.assertRaisesRegex(ValueError,'identity'):self.batch.select_final()

    def test_real_partial_archive_is_preserved_and_not_selected_or_reexecuted(self):
        original=b.shutil.copyfileobj;counter=[0]
        def interrupted(src,dst,*args,**kwargs):
            counter[0]+=1
            if counter[0]==1:
                dst.write(b'partial');raise KeyboardInterrupt('mid-copy')
            return original(src,dst,*args,**kwargs)
        with patch.object(b.shutil,'copyfileobj',interrupted):
            with self.assertRaises(KeyboardInterrupt):self.batch.run(self.runtime)
        partial=list(self.batch.folder('fixture-000').glob('candidates/*.partial-*'))
        self.assertEqual(len(partial),1)
        self.batch.run(self.runtime)
        self.assertTrue(partial[0].is_dir())
        self.assertEqual(sum(call[:3]==('fixture-000',1,'agent') for call in self.runtime.calls),1)
        self.assertEqual(self.batch.case('fixture-000')['state'],'passed')

    def test_transport_exception_after_external_completion_recovers_original_stage(self):
        for stage in ('agent','build'):
            with self.subTest(stage=stage):
                run=self.root/('transport-'+stage);manager=b.Batch.create(run,self.catalog,self.policy)
                runtime=SimulatedRuntime(self.root/('remote-transport-'+stage));original=runtime.perform;failed=[False]
                def transport(request,directory):
                    result=original(request,directory)
                    if request['stage']==stage and not failed[0]:
                        failed[0]=True;raise OSError('transfer failed after external terminal')
                    return result
                runtime.perform=transport;manager.run(runtime)
                self.assertTrue(manager.case('fixture-000')['runner_diagnosis']['evidence'])
                b.Batch(run).run(runtime)
                self.assertEqual(b.Batch(run).case('fixture-000')['state'],'passed')
                self.assertEqual(len(runtime.calls),4)

    def test_archive_io_failure_can_resume_local_copy_without_new_agent(self):
        original=b.shutil.copyfileobj;failed=[False]
        def no_space(src,dst,*args,**kwargs):
            if not failed[0]:failed[0]=True;raise OSError('isolated disk full')
            return original(src,dst,*args,**kwargs)
        with patch.object(b.shutil,'copyfileobj',no_space):self.batch.run(self.runtime)
        b.Batch(self.run).run(self.runtime)
        self.assertEqual(b.Batch(self.run).case('fixture-000')['state'],'passed')
        self.assertEqual(sum(call[:3]==('fixture-000',1,'agent') for call in self.runtime.calls),1)

    def test_invalid_candidate_digest_cannot_become_an_archive_path(self):
        request=self.batch.request('fixture-000',1,'agent')
        value=self.runtime.perform(request,self.root/'task')['candidate']
        value['tree_sha256']='../escape/'+'x'*54
        admission={key:item for key,item in value.items() if key!='admission'}
        value['admission']=file_ref(Path(value['admission']['path']),c.encoded(dict(schema=b.ADMISSION,candidate=admission)))
        with self.assertRaisesRegex(ValueError,'candidate_digest'):
            self.batch.verify_candidate(value,'fixture-000',1)


if __name__=='__main__':unittest.main()
