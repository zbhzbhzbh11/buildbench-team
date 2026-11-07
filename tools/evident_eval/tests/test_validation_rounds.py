import copy
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
import os
from pathlib import Path
import py_compile
import tempfile
import unittest
from unittest.mock import patch

from tools.evident_eval import case_catalog as c


def module():
    from tools.evident_eval import validation_rounds as m
    return m


def config(root,n=1,mode='auto',goal='official_confirmed'):
    return dict(schema='buildbench-validation-rounds-config-v1',experiment_id='isolated-fixture',
        execution_enabled=False,website_write_enabled=False,max_rounds=3,agent_total_seconds=1200,
        mode=mode,stop_goal=goal,allowed_roots=[str(root)],registry_root=str(root/'registry'),
        max_validation_attempts=2,agent={},model={},budget={},cases=[dict(case_id='case-%02d'%i,
            original_sha256=c.digest(['original',i]),local=dict(qualified=True,evidence=['fixture-native-v1'],known_blocked=False),
            official=dict(qualified=True,evidence=['fixture-suite-v1'],suite_id='fixture')) for i in range(n)])


class Rounds(unittest.TestCase):
    def test_export_classifies_actual_routes_instead_of_auto_configuration(self):
        scenarios = [
            ('local', 'local_estimate', 'pure_local_three_rounds'),
            ('official', 'official_confirmed', 'pure_official_three_rounds'),
            ('both', 'official_confirmed', 'mixed_feedback_three_rounds'),
        ]
        for qualified, goal, expected in scenarios:
            with self.subTest(qualified=qualified), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                cfg = config(root, goal=goal)
                cfg['cases'][0]['local']['qualified'] = qualified in ('local', 'both')
                cfg['cases'][0]['official']['qualified'] = qualified in ('official', 'both')
                m = module()
                batch = m.RoundBatch.create(root/'batch', cfg, simulation=True)
                batch.run(m.SimulatedRuntime(root/'service'))
                observed = sorted({item['request']['route'] for row in batch.case('case-00')['rounds']
                                   for item in row['validations']})
                result = batch.export()
                self.assertEqual(result['experiment_route'], expected)
                self.assertEqual(result['mode'], 'auto')
                self.assertEqual(result['observed_validation_routes'], observed)
                self.assertEqual(result['experiment_route_basis'], 'archived_validation_attempts_v1')
                compatible = batch.compat_export()
                self.assertEqual(compatible['experiment_route'], expected)
                self.assertEqual(compatible['mode'], 'auto')
                self.assertEqual(compatible['observed_validation_routes'], observed)

    def test_unvalidated_export_does_not_claim_a_completed_experiment_route(self):
        for mode, goal in [('local', 'local_estimate'), ('official', 'official_confirmed'), ('auto', 'official_confirmed')]:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                batch = self.setup_batch(root, mode=mode, goal=goal)
                result = batch.export()
                self.assertEqual(result['experiment_route'], 'not_yet_validated')
                self.assertEqual(result['mode'], mode)
                self.assertEqual(result['observed_validation_routes'], [])
                batch.run(module().SimulatedRuntime(root/'service', agent_outcomes=['delivery_failed']))
                self.assertEqual(batch.export()['experiment_route'], 'not_yet_validated')

    def command(self, *args):
        with patch('sys.argv', ['validation_rounds', *map(str, args)]), redirect_stdout(StringIO()) as output:
            with redirect_stderr(StringIO()):
                try:
                    module().main()
                except SystemExit as error:
                    self.fail(f'Runner command was rejected by the parser: {error}')
        return json.loads(output.getvalue())

    def authorization(self, cfg):
        now = datetime.now(timezone.utc)
        return dict(explicit_human_start=True, scope='validation_rounds', experiment_id=cfg['experiment_id'],
                    config_sha256=c.digest(cfg), budget_cny='1.25',
                    issued_at=(now-timedelta(hours=1)).isoformat(), expires_at=(now+timedelta(hours=1)).isoformat())

    def test_prepare_authorized_freezes_without_loading_runtime(self):
        m = module()
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            root = parent/'allowed'
            root.mkdir()
            cfg = config(root)
            factory = root/'factory.py'
            factory.write_text('raise AssertionError("preparation imported the runtime factory")\n')
            cfg.update(execution_enabled=True, budget={'limit_cny': '1.25'},
                       runtime_factory={**m.b.ref(factory), 'callable': 'create_runtime'})
            config_path = root/'config.json'
            auth_path = root/'authorization.json'
            target = root/'new-batch'
            m.save(config_path, cfg)
            auth = self.authorization(cfg)
            for change in ({'budget_cny': '0'}, {'budget_cny': '1.24'}, {'scope': 'website_r1'},
                           {'config_sha256': '0'*64}, {'expires_at': auth['issued_at']}):
                with self.subTest(change=change):
                    m.save(auth_path, {**auth, **change})
                    with self.assertRaises(ValueError):
                        self.command('prepare-authorized', config_path, target, '--authorization', auth_path)
                    self.assertFalse(target.exists())
                    self.assertFalse((root/'registry').exists())
            m.save(auth_path, auth)
            outside = parent/'outside'
            with self.assertRaises(ValueError):
                self.command('prepare-authorized', config_path, outside, '--authorization', auth_path)
            self.assertFalse(outside.exists())
            original = factory.read_bytes()
            factory.write_bytes(original+b'# changed\n')
            with self.assertRaises(ValueError):
                self.command('prepare-authorized', config_path, target, '--authorization', auth_path)
            self.assertFalse(target.exists())
            factory.write_bytes(original)
            exported = self.command('prepare-authorized', config_path, target, '--authorization', auth_path)
            self.assertEqual(m.RoundBatch(target).config, cfg)
            self.assertFalse(exported['actual_Agent_executed'])
            self.assertEqual(exported['cases'][0]['rounds'], [])
            self.assertFalse((target/'STOP').exists())
            frozen = (target/'freeze.json').read_bytes()
            with self.assertRaises(ValueError):
                self.command('prepare-authorized', config_path, root/'different-batch', '--authorization', auth_path)
            self.assertEqual((target/'freeze.json').read_bytes(), frozen)
            self.assertFalse((root/'different-batch').exists())

    def test_resume_validation_command_requeues_same_candidate_without_execution(self):
        m = module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            batch = self.setup_batch(root, mode='local', goal='local_estimate', execution_enabled=True,
                                     budget={'limit_cny': '1.25'})
            runtime = m.SimulatedRuntime(root/'service', outcomes={'local': ['environment_blocked', 'passed']})
            batch.run(runtime)
            row = batch.case('case-00')
            current = row['rounds'][0]
            repair = dict(schema='buildbench-validation-infrastructure-repair-v1', experiment_id=batch.config['experiment_id'],
                          case_id='case-00', candidate_sha256=current['candidate']['tree_sha256'],
                          feedback_sha256=c.digest(current['feedback']), route='local',
                          reason='fixture dependency restored', evidence=['fixture-repair-receipt-v1'])
            repair_path = root/'repair.json'
            auth_path = root/'authorization.json'
            m.save(repair_path, repair)
            auth = {**self.authorization(batch.config), 'freeze_sha256': batch.sha}
            command = ('resume-validation', batch.root, 'case-00', repair_path, '--authorization', auth_path)
            for change in ({'budget_cny': '0'}, {'freeze_sha256': '0'*64}, {'expires_at': auth['issued_at']}):
                with self.subTest(change=change):
                    m.save(auth_path, {**auth, **change})
                    with self.assertRaises(ValueError):
                        self.command(*command)
                    self.assertEqual(batch.case('case-00'), row)
            m.save(auth_path, auth)
            stop = batch.root/'STOP'
            stop.write_text('fixture STOP')
            with self.assertRaises(ValueError):
                self.command(*command)
            self.assertEqual(batch.case('case-00'), row)
            stop.unlink()
            before = runtime.counts
            changed = self.command(*command)['cases'][0]
            self.assertEqual(changed['state'], 'validation')
            self.assertEqual(changed['rounds'], row['rounds'])
            self.assertEqual(runtime.counts, before)
            repairs = list((batch.folder('case-00')/'repairs').glob('*.json'))
            with self.assertRaises(ValueError):
                self.command(*command)
            self.assertEqual(list((batch.folder('case-00')/'repairs').glob('*.json')), repairs)
            self.assertEqual(batch.case('case-00'), changed)
            self.assertEqual(runtime.counts, before)
            batch.run(runtime)
            self.assertEqual(batch.case('case-00')['state'], 'passed_local')
            self.assertEqual(runtime.counts['agent'], 1)
            self.assertEqual(runtime.counts['local'], 2)

    def test_input_blocked_and_policy_rejected_keep_valid_legacy_export_states(self):
        import jsonschema
        m=module();schema=c.read(Path(m.__file__).resolve().parents[2]/'docs/evident-buildbench/runner-data.schema.json')
        for status in ('input_blocked','policy_rejected'):
            with self.subTest(status=status),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);batch=self.setup_batch(root);runtime=m.SimulatedRuntime(root/'service',agent_outcomes=[status]);batch.run(runtime)
                self.assertEqual(batch.case('case-00')['state'],status)
                jsonschema.validate(batch.compat_export(),schema)

    def test_pending_same_round_candidates_can_bind_one_new_group_bundle(self):
        m=module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);batch=self.setup_batch(root,n=2,mode='official');runtime=m.SimulatedRuntime(root/'service')
            real=runtime.perform_agent
            def deliver(request,directory):
                result=real(request,directory);folder=root/request['case_id'];folder.mkdir()
                dsc=folder/'fixture.dsc';dsc.write_bytes(b'ISOLATED DSC FIXTURE')
                archive=folder/'fixture.tar.xz';archive.write_bytes(b'ISOLATED SOURCE FIXTURE')
                result['candidate']['delivery']=dict(status='verified',dsc=str(dsc),dsc_sha256=c.sha(dsc),
                    source_origin='this_experiment',source_files=[dict(name=archive.name,bytes=archive.stat().st_size,sha256=c.sha(archive))])
                return result
            with patch.object(runtime,'perform_agent',side_effect=deliver):batch.run(runtime,passes=1)
            original=batch.case('case-00')['rounds'][0]['candidate']
            bundle=batch.make_official_bundle(['case-00','case-01'],root/'group.zip',suite_id='fixture')
            requests=[batch.request(batch.case(cid),'validation',route='official',attempt=1) for cid in ('case-00','case-01')]
            self.assertEqual({r['bundle_sha256'] for r in requests},{bundle['sha256']})
            self.assertEqual(batch.case('case-00')['rounds'][0]['candidate'],original)
            with self.assertRaises(ValueError):batch.make_official_bundle(['case-00'],root/'other.zip',suite_id='wrong-suite')

    def test_disabled_or_changed_runtime_factory_is_refused_before_import(self):
        m=module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);cfg=config(root);factory=root/'factory.py';marker=root/'unexpected'
            factory.write_text('from pathlib import Path\nPath('+repr(str(marker))+').write_text("bad")\n')
            cfg['runtime_factory']={**m.b.ref(factory),'callable':'create_runtime'}
            with self.assertRaises(ValueError):m.load_runtime(cfg,{})
            self.assertFalse(marker.exists())
            cfg['execution_enabled']=True
            auth=dict(explicit_human_start=True,scope='validation_rounds',experiment_id=cfg['experiment_id'],
                config_sha256=c.digest(cfg),issued_at='2020-01-01T00:00:00+00:00',expires_at='2020-01-02T00:00:00+00:00')
            factory.write_text(factory.read_text()+'# changed\n')
            with self.assertRaises(ValueError):m.load_runtime(cfg,auth)
            self.assertFalse(marker.exists())

    def test_runtime_factory_executes_the_pinned_source_even_with_timestamp_bytecode(self):
        m = module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = config(root)
            factory = root/'factory.py'
            cached = b'raise RuntimeError("cached factory bytes")\n'
            pinned = b'raise RuntimeError("pinned factory bytes")\n'
            self.assertEqual(len(cached), len(pinned))
            factory.write_bytes(cached)
            metadata = factory.stat()
            py_compile.compile(str(factory), doraise=True, invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
            factory.write_bytes(pinned)
            os.utime(factory, ns=(metadata.st_atime_ns, metadata.st_mtime_ns))
            cfg.update(execution_enabled=True, budget={'limit_cny': '1.25'},
                       runtime_factory={**m.b.ref(factory), 'callable': 'create_runtime'})
            with self.assertRaisesRegex(RuntimeError, 'pinned factory bytes'):
                m.load_runtime(cfg, self.authorization(cfg))

    def test_initialization_interruption_can_finish_same_registered_directory(self):
        m=module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);cfg=config(root,3);real=m.RoundBatch.persist;counter=[]
            def crash(batch,row):
                real(batch,row);counter.append(row['case_id'])
                if len(counter)==1:raise KeyboardInterrupt('initialization incomplete')
            with patch.object(m.RoundBatch,'persist',crash),self.assertRaises(KeyboardInterrupt):m.RoundBatch.create(root/'batch',cfg,simulation=True)
            freeze=(root/'batch/freeze.json').read_bytes()
            batch=m.RoundBatch.create(root/'batch',cfg,simulation=True)
            self.assertEqual((root/'batch/freeze.json').read_bytes(),freeze)
            self.assertEqual(len(batch.export()['cases']),3)

    def test_nonterminal_feedback_late_terminal_is_observed_not_resubmitted(self):
        m=module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);batch=self.setup_batch(root,mode='official')
            runtime=m.SimulatedRuntime(root/'service',outcomes={'official':['passed']});real=runtime.perform_validation
            def queued(request,directory):
                result=real(request,directory);pending=copy.deepcopy(result)
                pending['feedback']=m.normalize_feedback(request,dict(raw_status='queued'))
                return pending
            with patch.object(runtime,'perform_validation',side_effect=queued):batch.run(runtime)
            batch=m.RoundBatch(root/'batch');batch.run(runtime)
            self.assertEqual(batch.case('case-00')['state'],'passed_official');self.assertEqual(runtime.counts['official'],1)

    def test_unknown_timeout_cancel_and_invalid_worktree_do_not_switch_route(self):
        m=module()
        for status in ('timeout','cancelled','invalid_worktree'):
            with self.subTest(status=status),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);batch=self.setup_batch(root);runtime=m.SimulatedRuntime(root/'service')
                real=runtime.perform_validation
                def blocked(request,directory):
                    result=real(request,directory);result['feedback']=m.normalize_feedback(request,dict(raw_status=status))
                    return result
                with patch.object(runtime,'perform_validation',side_effect=blocked):batch.run(runtime)
                self.assertEqual(batch.case('case-00')['state'],'blocked');self.assertEqual(runtime.counts['official'],0)

    def test_same_candidate_retry_requires_explicit_infrastructure_repair(self):
        m=module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);batch=self.setup_batch(root,mode='local',goal='local_estimate')
            runtime=m.SimulatedRuntime(root/'service',outcomes={'local':['environment_blocked','passed']});batch.run(runtime)
            self.assertEqual(runtime.counts['local'],1);row=batch.case('case-00');candidate=row['rounds'][-1]['candidate']
            repair=dict(schema='buildbench-validation-infrastructure-repair-v1',experiment_id=batch.config['experiment_id'],
                case_id=row['case_id'],candidate_sha256=candidate['tree_sha256'],feedback_sha256=c.digest(row['rounds'][-1]['feedback']),
                route='local',reason='isolated dependency fixture repaired',evidence=['fixture-repair-receipt-v1'])
            batch.resume_validation(row['case_id'],repair);batch.run(runtime)
            self.assertEqual(runtime.counts['agent'],1);self.assertEqual(runtime.counts['local'],2)
            self.assertEqual(batch.case('case-00')['state'],'passed_local')

    def test_revalidate_completed_stage_detects_log_mutation_before_next_Agent(self):
        m=module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);batch=self.setup_batch(root,mode='local',goal='local_estimate')
            runtime=m.SimulatedRuntime(root/'service',outcomes={'local':['source_failure','passed']});batch.run(runtime,passes=2)
            row=batch.case('case-00');Path(row['rounds'][-1]['feedback']['log']['path']).write_text('changed')
            batch.run(runtime);self.assertEqual(runtime.counts['agent'],1);self.assertEqual(batch.case('case-00')['state'],'blocked')

    def setup_batch(self,root,n=1,mode='auto',goal='official_confirmed',**kwargs):
        m=module();cfg=config(root,n,mode,goal)
        cfg.update(kwargs);return m.RoundBatch.create(root/'batch',cfg,simulation=True)

    def test_fixed_set_identity_and_route_rules(self):
        m=module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);cfg=config(root,35);m.validate_config(cfg)
            cfg['cases'].append(cfg['cases'][0])
            with self.assertRaises(ValueError):m.validate_config(cfg)
            cfg=config(root);cfg['cases'][0]['original_sha256']='unknown'
            with self.assertRaises(ValueError):m.validate_config(cfg)
            cfg=config(root);row=cfg['cases'][0]
            self.assertEqual(m.choose_route(cfg,row)['route'],'local')
            row['local']['known_blocked']=True;self.assertEqual(m.choose_route(cfg,row)['route'],'official')
            row['official']['qualified']=False;self.assertIsNone(m.choose_route(cfg,row)['route'])
            with self.assertRaises(ValueError):m.validate_config(config(root,mode='local',goal='official_confirmed'))

    def test_three_failures_exhaust_and_no_fourth_or_repeated_stage(self):
        m=module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);batch=self.setup_batch(root,mode='local',goal='local_estimate')
            runtime=m.SimulatedRuntime(root/'service',outcomes={'local':['source_failure']*3})
            batch.run(runtime);before=copy.deepcopy(runtime.counts);batch.run(runtime)
            self.assertEqual(batch.case('case-00')['state'],'rounds_exhausted')
            self.assertEqual(len(batch.case('case-00')['rounds']),3);self.assertEqual(runtime.counts,before)
            self.assertEqual(runtime.counts['agent'],3)

    def test_success_first_or_second_round_stops(self):
        m=module()
        for outcomes,rounds in [(['passed'],1),(['source_failure','passed'],2)]:
            with self.subTest(rounds=rounds),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);batch=self.setup_batch(root,mode='local',goal='local_estimate')
                runtime=m.SimulatedRuntime(root/'service',outcomes={'local':outcomes});batch.run(runtime)
                self.assertEqual(batch.case('case-00')['state'],'passed_local');self.assertEqual(runtime.counts['agent'],rounds)

    def test_budget_denial_between_rounds_never_revalidates_previous_candidate(self):
        m=module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);batch=self.setup_batch(root,mode='local',goal='local_estimate')
            runtime=m.SimulatedRuntime(root/'service',outcomes={'local':['source_failure','passed']})
            batch.run(runtime,passes=2)
            runtime.blocked_gate='budget'
            batch.run(runtime);batch.run(runtime)
            self.assertEqual(runtime.counts,{'agent':1,'local':1,'official':0})
            self.assertEqual(batch.case('case-00')['reason'],'Agent_budget')
            runtime.blocked_gate=None
            batch.run(runtime)
            self.assertEqual(batch.case('case-00')['state'],'passed_local')
            self.assertEqual(runtime.counts,{'agent':2,'local':2,'official':0})

    def test_local_pass_official_failure_uses_exact_candidate_and_latest_feedback(self):
        m=module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);batch=self.setup_batch(root)
            runtime=m.SimulatedRuntime(root/'service',outcomes={'local':['passed','passed'],'official':['source_failure','passed']})
            batch.run(runtime);state=batch.case('case-00');requests=runtime.agent_requests
            self.assertEqual(state['state'],'passed_official');self.assertEqual(len(requests),2)
            self.assertEqual(requests[1]['previous_candidate'],state['rounds'][0]['candidate'])
            self.assertEqual(requests[1]['feedback']['route'],'official')
            self.assertEqual(requests[1]['history'][0]['feedback'],requests[1]['feedback'])
            self.assertEqual(requests[0]['original_sha256'],requests[1]['original_sha256'])

    def test_infrastructure_switch_same_candidate_without_Agent_round(self):
        m=module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);batch=self.setup_batch(root)
            runtime=m.SimulatedRuntime(root/'service',outcomes={'local':['environment_blocked'],'official':['passed']});batch.run(runtime)
            self.assertEqual(batch.case('case-00')['state'],'passed_official');self.assertEqual(runtime.counts['agent'],1)
            reqs=runtime.validation_requests;self.assertEqual(reqs[0]['candidate_sha256'],reqs[1]['candidate_sha256'])

    def test_duplicate_unchanged_timeout_and_delivery_failure_are_preserved(self):
        m=module()
        for outcome,state in [('unchanged','unchanged'),('timeout','timeout'),('delivery_failed','delivery_failed')]:
            with self.subTest(outcome=outcome),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);batch=self.setup_batch(root);runtime=m.SimulatedRuntime(root/'service',agent_outcomes=[outcome]);batch.run(runtime)
                self.assertEqual(batch.case('case-00')['state'],state);self.assertEqual(len(batch.case('case-00')['rounds']),1)
                self.assertEqual(runtime.counts['local']+runtime.counts['official'],0)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);batch=self.setup_batch(root,mode='local',goal='local_estimate')
            runtime=m.SimulatedRuntime(root/'service',outcomes={'local':['source_failure']},duplicate=True);batch.run(runtime)
            self.assertEqual(batch.case('case-00')['state'],'duplicate');self.assertEqual(runtime.counts['local'],1)

    def test_saved_unknown_does_not_relaunch_and_other_cases_continue(self):
        m=module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);batch=self.setup_batch(root,n=2,mode='local',goal='local_estimate')
            runtime=m.SimulatedRuntime(root/'service',outcomes={'local':['passed']})
            original=runtime.perform_agent
            def fail(request,directory):
                if request['case_id']=='case-00':raise TimeoutError('isolated uncertain request')
                return original(request,directory)
            with patch.object(runtime,'perform_agent',side_effect=fail):batch.run(runtime)
            batch.run(runtime);self.assertEqual(runtime.counts['agent'],1)
            self.assertEqual(batch.case('case-00')['state'],'waiting');self.assertEqual(batch.case('case-01')['state'],'passed_local')

    def test_intent_receipt_and_archive_interrupt_recover_without_new_execution(self):
        m=module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);batch=self.setup_batch(root,mode='local',goal='local_estimate')
            runtime=m.SimulatedRuntime(root/'service',outcomes={'local':['passed']});real=batch.archive_candidate
            with patch.object(batch,'archive_candidate',side_effect=KeyboardInterrupt('receipt committed before archive')),self.assertRaises(KeyboardInterrupt):batch.run(runtime)
            batch=m.RoundBatch(root/'batch');batch.run(runtime)
            self.assertEqual(runtime.counts['agent'],1);self.assertEqual(batch.case('case-00')['state'],'passed_local')

    def test_partial_archive_copy_resumes_from_saved_agent_receipt(self):
        m=module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);batch=self.setup_batch(root,mode='local',goal='local_estimate')
            runtime=m.SimulatedRuntime(root/'service')
            def interrupt(source,target):
                Path(target).write_bytes(Path(source).read_bytes()[:4])
                raise KeyboardInterrupt('source archive copy interrupted')
            with patch.object(m.shutil,'copyfile',side_effect=interrupt),self.assertRaises(KeyboardInterrupt):
                batch.run(runtime)
            batch=m.RoundBatch(root/'batch');batch.run(runtime)
            self.assertEqual(batch.case('case-00')['state'],'passed_local')
            self.assertEqual(runtime.counts,{'agent':1,'local':1,'official':0})

    def test_stop_budget_time_and_unauthorized_real_execution_have_no_side_effects(self):
        m=module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);batch=self.setup_batch(root);runtime=m.SimulatedRuntime(root/'service')
            (batch.root/'STOP').write_text('hold');batch.run(runtime);self.assertEqual(runtime.counts['agent'],0)
            cfg=config(root)
            with self.assertRaises(ValueError):m.authorize(cfg,{},stage='agent')
            for gate in ('budget','time'):
                other=root/gate;other.mkdir();b2=self.setup_batch(other)
                service=m.SimulatedRuntime(other/'service',blocked_gate=gate);b2.run(service)
                self.assertEqual(service.counts['agent'],0);self.assertEqual(len(b2.case('case-00')['rounds']),0)

    def test_registry_does_not_reset_same_experiment_and_official_success_ignores_extra_quality(self):
        m=module()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);batch=self.setup_batch(root,mode='official');cfg=config(root,mode='official')
            with self.assertRaises(ValueError):m.RoundBatch.create(root/'other-batch',cfg,simulation=True)
            runtime=m.SimulatedRuntime(root/'service',outcomes={'official':['passed']},quality='review_required');batch.run(runtime)
            state=batch.case('case-00');self.assertEqual(state['state'],'passed_official');self.assertTrue(state['official_confirmed_success'])
            self.assertFalse(state['local_estimate_success']);self.assertFalse(batch.export()['actual_Agent_executed'])

if __name__=='__main__':unittest.main()
