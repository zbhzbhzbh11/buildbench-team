import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone

from tools.evident_eval import case_catalog as c, official_validation as official
from tools.evident_eval.validation_rounds import RoundBatch, authorize, PUBLIC200_PROFILE
from tools.evident_eval.validation_rounds_service import ServiceRuntime
from tools.evident_eval.tests.test_official_validation import SimulatedTransport
from tools.evident_eval.tests.test_validation_rounds import config
from tools.evident_eval.tests.test_validation_rounds_service import Backend


class DeliveryBackend(Backend):
    """Same delivery shape as a native Driver: archive plus DSC/attachments, no ZIP."""
    def perform_agent(self, request, directory):
        result = super().perform_agent(request, directory)
        candidate = result['candidate']
        candidate.pop('bundle')
        folder = self.root / request['task_id'][:16]
        folder.mkdir()
        dsc = folder / 'fixture.dsc'
        archive = folder / 'fixture.tar.xz'
        archive.write_bytes(request['case_id'].encode() + bytes([request['round']]))
        dsc.write_text('Source: synthetic-fixture\n', encoding='utf-8')
        candidate['delivery'] = dict(status='verified', source_origin='this_experiment',
            dsc=str(dsc), dsc_sha256=c.sha(dsc),
            source_files=[dict(name=archive.name, sha256=c.sha(archive), bytes=archive.stat().st_size)])
        return result


class OperatorBatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = config(self.root, mode='official', n=3)
        self.cfg['official_submission'] = 'operator_batch'
        self.ids = [row['case_id'] for row in self.cfg['cases']]
        self.backend = DeliveryBackend(self.root/'backend')
        self.transport = SimulatedTransport()
        contract = dict(experiment_id=self.cfg['experiment_id'], suite='fixture',
            supported_suites=['fixture'], supported_cases=self.ids, max_bundle_bytes=10000,
            max_batch_size=3, max_active_tasks=1, active_tasks=1)
        self.adapter = official.OfficialAdapter(self.root/'official', contract, self.transport, simulation=True)
        self.runtime = ServiceRuntime(self.cfg, backend=self.backend, official_adapter=self.adapter, simulation=True)
        self.batch = RoundBatch.create(self.root/'batch', self.cfg, simulation=True)

    def test_official_batch_wait_keeps_producing_and_submits_only_as_group(self):
        self.batch.run(self.runtime)
        self.assertEqual(self.backend.counts['agent'], 3)
        self.assertEqual(self.transport.calls, [])
        target = self.root/'g.zip'
        self.batch.make_official_bundle(self.ids[:2], target, suite_id='fixture')
        self.batch.run(self.runtime)
        self.assertEqual(self.transport.calls, [])
        self.assertEqual(self.batch.submit_official_group(self.runtime, target,{'expires_at':'old'})['status'], 'slot_wait')
        with self.assertRaisesRegex(ValueError, 'intent'):
            self.batch.make_official_bundle([self.ids[0]], self.root/'different.zip', suite_id='fixture')
        self.adapter.contract['active_tasks'] = 0
        self.batch.run(self.runtime)
        self.assertEqual(self.transport.calls, [])
        self.transport.receipt = {'task_id': 'website-fixture', 'status': 'queued'}
        self.batch.submit_official_group(self.runtime, target,{'expires_at':'renewed'})
        self.batch.run(self.runtime)
        self.assertEqual(len(self.transport.calls), 1)
        self.assertEqual([x['case_id'] for x in self.transport.calls[0]['candidates']], self.ids[:2])
        with self.assertRaisesRegex(ValueError, 'intent'):
            self.batch.make_official_bundle([self.ids[0]], self.root/'different.zip', suite_id='fixture')
        self.assertEqual(self.backend.counts['agent'], 3)

    def test_stop_blocks_group_before_adapter_intent(self):
        self.batch.run(self.runtime, passes=1)
        target = self.root/'g.zip'
        self.batch.make_official_bundle(self.ids, target, suite_id='fixture')
        (self.batch.root/'STOP').touch()
        with self.assertRaisesRegex(ValueError, 'STOP'):
            self.batch.submit_official_group(self.runtime, target)
        self.assertEqual(self.transport.calls, [])

    def test_bounded_generation_yields_a_first_batch_and_keeps_working_while_website_runs(self):
        self.adapter.contract['active_tasks']=0
        self.batch.run(self.runtime,new_agent_limit=1)
        self.assertEqual(self.backend.counts['agent'],1)
        target=self.root/'first.zip'
        self.batch.make_official_bundle(self.ids[:1],target,suite_id='fixture')
        self.transport.receipt=dict(task_id='first-active',status='running')
        self.batch.submit_official_group(self.runtime,target)
        self.batch.run(self.runtime,new_agent_limit=0)
        self.assertEqual(self.backend.counts['agent'],1)
        self.batch.run(self.runtime,new_agent_limit=1)
        self.assertEqual(self.backend.counts['agent'],2)
        self.assertEqual(self.batch.case(self.ids[0])['state'],'waiting')
        self.assertEqual(len(self.transport.calls),1)
        self.assertEqual(len(self.batch.case(self.ids[2])['rounds']),0)

    def test_incomplete_case_receipt_does_not_block_valid_sibling(self):
        self.adapter.contract['active_tasks']=0
        self.batch.run(self.runtime)
        target=self.root/'group.zip'
        self.batch.make_official_bundle(self.ids[:2],target,suite_id='fixture')
        self.transport.receipt={'task_id':'partial','status':'completed','cases':[
            {'case_id':self.ids[0],'status':'succeeded'},
            {'case_id':self.ids[1],'status':'succeeded','artifact_evidence':{'verified':True,
              'task_id':'partial','candidate_sha256':self.batch.case(self.ids[1])['rounds'][0]['candidate']['tree_sha256']}}]}
        result=self.batch.submit_official_group(self.runtime,target)
        self.assertIn(self.ids[0],result['case_observation_errors'])
        self.batch.run(self.runtime)
        self.assertEqual(self.batch.case(self.ids[0])['state'],'waiting')
        self.assertEqual(self.batch.case(self.ids[1])['state'],'passed_official')
        self.transport.receipt={'status':'external_browser_assistance_required'}
        self.assertEqual(self.adapter.recover(result['intent']['intent_id'])['status'],'completed')
        target=self.root/'second.zip'
        self.batch.make_official_bundle(self.ids[2:],target,suite_id='fixture')
        self.transport.receipt={'task_id':'partial','status':'completed','cases':[]}
        with self.assertRaisesRegex(ValueError,'task_already_bound'):
            self.batch.submit_official_group(self.runtime,target)

    def test_public_profile_cannot_activate_with_a_missing_or_wrong_zip_smoke(self):
        from unittest.mock import patch
        from tools.evident_eval.case_batch import ref
        from tools.evident_eval.source import save
        import hashlib
        local=config(self.root,mode='official',n=200)
        local.update(launch_profile=PUBLIC200_PROFILE,official_submission='operator_batch',execution_enabled=True)
        now=datetime.now(timezone.utc)
        def approval():
            return dict(explicit_human_start=True,scope='validation_rounds',experiment_id=local['experiment_id'],
                config_sha256=c.digest(local),issued_at=(now-timedelta(seconds=10)).isoformat(),
                expires_at=(now+timedelta(minutes=1)).isoformat())
        fixture_hash=hashlib.sha256(''.join(r['case_id']+'\n' for r in local['cases']).encode()).hexdigest()
        with patch('tools.evident_eval.validation_rounds.PUBLIC200_IDS_SHA',fixture_hash):
            with self.assertRaisesRegex(ValueError,'public200_final_qualification_required'):
                authorize(local,approval(),stage='observe',now=now)
            package=self.root/'selected.zip';package.write_bytes(b'isolated current ZIP')
            smoke=self.root/'hosted-smoke.json'
            save(smoke,dict(source_url='https://matrix.cstcloud.cn/build-bench/my-submissions.html',
                zip_sha256='a'*64,submission_id='fixture-sub',run_id='hosted-fixture',status='passed',
                model_access='passed',agent_execution='passed',independent_final_validation='passed'))
            local['agent']=dict(source_commit='a'*40,version='fixture',switches={},zip=ref(package),smoke=ref(smoke))
            local['model']=dict(name='DeepSeek',model='fixture',protocol='fixture',endpoint='https://fixture.invalid')
            local['budget']=dict(limit_cny='20')
            for key in ('production_entry','provider_funding','website_access','runtime_factory'):
                local[key]=ref(package)
            with self.assertRaisesRegex(ValueError,'exact_zip_three_stage_smoke_not_passed'):
                authorize(local,approval(),stage='observe',now=now)

    def test_missing_case_or_log_waits_and_late_feedback_keeps_its_original_receipt(self):
        self.adapter.contract['active_tasks'] = 0
        self.batch.run(self.runtime, passes=1)
        target = self.root/'g.zip'
        self.batch.make_official_bundle(self.ids[:2], target, suite_id='fixture')
        self.transport.receipt = dict(task_id='site-fixture',status='completed',cases=[
            dict(case_id=self.ids[0],status='failed')])
        value=self.batch.submit_official_group(self.runtime, target)
        self.batch.run(self.runtime)
        self.assertEqual([len(self.batch.case(cid)['rounds']) for cid in self.ids], [1,1,1])
        self.assertEqual([self.batch.case(cid)['state'] for cid in self.ids[:2]], ['waiting','waiting'])
        first,second=value['intent']['candidates']
        self.transport.receipt['cases']=[dict(case_id=first['case_id'],status='build_failed',phase='compile',
            category='source_failure',log_completeness='public_excerpt',
            evidence_context=dict(excerpt='main.c:4: error: x',reason='source location compiler diagnostic'),
            structured_evidence=dict(kind='compiler_diagnostic',source='official',phase='compile',location='main.c:4'))]
        self.adapter.recover(value['intent']['intent_id'])
        self.transport.receipt['cases']=[dict(case_id=second['case_id'],status='succeeded',artifact_evidence=dict(
            verified=True,task_id='site-fixture',candidate_sha256=second['candidate_sha256']))]
        self.batch.run(self.runtime)
        row=self.batch.case(first['case_id'])
        self.assertEqual(len(row['rounds']),2)
        proof=c.read(row['rounds'][0]['validations'][0]['official_binding']['receipt']['path'])
        self.assertEqual(c.read(proof['raw_receipt']['path'])['cases'][0]['case_id'],first['case_id'])
        self.assertEqual(self.batch.case(second['case_id'])['state'],'passed_official')
        self.assertEqual(len(self.transport.calls),1)

    def test_downloaded_unclassified_failure_waits_but_known_blockers_remain_explicit(self):
        self.adapter.contract['active_tasks'] = 0
        self.batch.run(self.runtime, passes=1)
        target = self.root/'group.zip'
        self.batch.make_official_bundle(self.ids, target, suite_id='fixture')
        self.transport.receipt = dict(task_id='site-fixture', status='completed', cases=[
            dict(case_id=self.ids[0], status='failed', log_completeness='public_excerpt'),
            dict(case_id=self.ids[1], status='infrastructure_error'),
            dict(case_id=self.ids[2], status='invalid_patch'),
        ])
        self.batch.submit_official_group(self.runtime, target)
        self.batch.run(self.runtime)
        pending, infrastructure, delivery = [self.batch.case(cid) for cid in self.ids]
        self.assertEqual(pending['state'], 'waiting')
        self.assertEqual(infrastructure['reason'], 'environment_blocked')
        self.assertEqual(delivery['reason'], 'runner_blocked')
        self.assertEqual([len(row['rounds']) for row in (pending,infrastructure,delivery)], [1,1,1])

    def test_budget_wait_before_next_round_never_restarts_previous_validation(self):
        local = config(self.root, mode='local', goal='local_estimate')
        local['experiment_id'] = 'admission-fixture'
        backend = Backend(self.root/'local-backend', outcomes={'local':['source_failure','passed']})
        runtime = ServiceRuntime(local, backend=backend, simulation=True)
        batch = RoundBatch.create(self.root/'local', local, simulation=True)
        batch.run(runtime, passes=2)
        self.assertEqual(batch.case('case-00')['state'], 'ready')
        backend.blocked_gate = 'budget_fixture'
        batch.run(runtime)
        self.assertEqual(backend.counts, {'agent':1,'local':1,'official':0})
        backend.blocked_gate = None
        batch.run(runtime)
        self.assertEqual(backend.counts, {'agent':2,'local':2,'official':0})
        self.assertEqual(batch.case('case-00')['state'], 'passed_local')
